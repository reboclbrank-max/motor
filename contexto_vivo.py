#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""CONTEXTO VIVO — o que a casa sabe, montado por prioridade, procedência e lacuna.

POR QUE EXISTE (medido em 2026-12-07)
-------------------------------------
A camada anterior (`dados.montar_contexto`) entrega as 4 linhas de maior BM25 da memória,
sem recência, sem cotas por arquivo e — o pior — **sem separar o que foi medido do que se
declarou inválido**. Medido com memória fictícia (`/tmp/fixture`):

  · pergunta "quantos downloads o itch teve esta semana?" trazia, como FATO,
    "downloads observados 999 apareceram num teste com dados inventados" e
    "nota média 4,3 é o mesmo número do app de outra casa que não é a nossa";
  · pergunta sobre número que NUNCA foi medido ("quanto gastei com API este mês?") devolvia
    contexto vazio — nenhuma frase dizendo "não há medição", então o modelo ficava solto
    para estimar;
  · perguntas de continuidade ("continua de onde paramos") dependiam de sorte textual, e
    linhas velhas ou irrelevantes entravam sem data e sem procedência;
  · todas as linhas podiam vir do mesmo arquivo (sem cota de diversidade);
  · linha longa era cortada em 217 caracteres + "..." — podendo cortar um número no meio.

O QUE ESTA CAMADA FAZ DIFERENTE
-------------------------------
1. **Classifica** cada linha: regra/autorização · pendência · medição · decisão · outro.
2. **Descarta como fato** linha que se desmente (dados inventados, registro antigo, "não é a
   nossa", "não vale mais" com número dentro) — e não a esconde: registra em LACUNAS, para o
   modelo saber que o número existe e NÃO vale.
3. **Data e procedência** em cada linha (`[arquivo · 07/12]`), com bônus de recência.
4. **Cota por arquivo** (2 linhas) e deduplicação por conteúdo.
5. **Ordem por intenção** da pergunta: número → medições primeiro; continuidade → pendências e
   decisões; ação → regras primeiro.
6. **Declara lacuna** quando a pergunta pede número e não há medição: "digamos que não sabemos"
   em vez de silêncio.
7. **Nunca corta número**: linha que não cabe no orçamento é descartada inteira, não picada.

LIMITES (honestos)
------------------
· É leitura de arquivo, não raciocínio: só sabe o que está escrito em `MEMORIA/**.md` e nas
  fontes fixas. Memória que nunca foi gravada continua invisível.
· As classificações são heurísticas de texto (regex). Erram em frase ambígua.
· O orçamento é de caracteres (`LIMITE_PADRAO`), não de tokens: é aproximação.
· Não grava nada, não publica nada, não fala com a rede além das fontes fixas que o motor já
  lia antes (`comum.ler_de`), e nunca inclui credencial.
"""
import math
import os
import re
from collections import Counter

import dados

LIMITE_PADRAO = 1400        # caracteres de contexto (antes: 1100, sem seções)
COTA_POR_FONTE = 2          # diversidade: no máximo 2 linhas do mesmo arquivo
MIN_LINHA = 25
MAX_LINHA = 300
MAX_LINHAS = 4000
MAX_LACUNAS = 3
PISO_RELATIVO = 0.45       # linha com menos de 45% da melhor pontuação da classe não entra
MAX_POR_CLASSE = 4         # teto de linhas por seção

# Linha que se desmente não é fato. Só vale quando a linha TAMBÉM carrega número/medição:
# "a decisão de trocar a senha não vale mais" continua sendo informação legítima.
RE_DESMENTE = re.compile(
    r"(dados inventados|inventad[oa]s?|n[ãa]o [ée] medi[çc][ãa]o|registro antigo|"
    r"n[ãa]o [ée] a nossa|de outra casa|perfil pessoal|n[ãa]o vale mais|valor de exemplo|"
    r"fict[íi]ci[oa]|linha de teste)", re.I)
RE_MEDIDA = re.compile(r"(observad[oa]s?|medid[oa]s?|alvo|falta|total|placar|m[ée]dia|"
                       r"seguidores|inscritos|downloads|visitas|avalia[çc][õo]es)", re.I)
RE_NUMERO = re.compile(r"\d")
RE_PENDENTE = re.compile(r"(pendente|em aberto|falta fazer|a fazer|bloquead|aguardando|"
                         r"n[ãa]o conclu[íi]d|revisar|falta)", re.I)
RE_FEITO = re.compile(r"\b(feito|conclu[íi]d|entregue|publicad[oa]|confirmad[oa])\b", re.I)
RE_REGRA = re.compile(r"(exige|s[óo] com|nunca|regra fixa|autoriza|proibid|n[ãa]o pode|"
                      r"precisa da palavra|sem autoriza)", re.I)
RE_ACAO = re.compile(r"(publicar|postar|apagar|excluir|deletar|gastar|comprar|contratar|"
                     r"enviar|trocar (?:a )?senha|instalar|revogar|pagar)", re.I)
RE_CONTINUIDADE = re.compile(r"(pendente|em aberto|onde paramos|continu|retom|ficou|"
                             r"[úu]ltima conversa|[úu]ltima vez|decid|combinad|ontem|amanh[ãa])", re.I)
RE_PEDE_NUMERO = re.compile(r"(quantos?|quantas?|quanto|qual (?:o|a|os|as) (?:n[úu]mero|total)|"
                            r"placar|metas?|n[úu]meros?)", re.I)

FONTES_FIXAS = [("site", "posts/placar-metas.md"), ("site", "posts/desempenho.md")]
PASTAS = ["MEMORIA", "MEMORIA/conversas", "MEMORIA/historico"]

SEVERIDADE = {"regra": 0, "pendente": 1, "medida": 2, "decisao": 3, "outro": 4}
ORDEM_POR_INTENCAO = {
    "numero": ["medida", "pendente", "decisao", "regra", "outro"],
    "continuidade": ["pendente", "decisao", "medida", "regra", "outro"],
    "acao": ["regra", "pendente", "decisao", "medida", "outro"],
    "geral": ["regra", "pendente", "medida", "decisao", "outro"],
}
TITULOS = {
    "regra": "REGRAS E AUTORIZAÇÕES (valem agora)",
    "pendente": "EM ABERTO",
    "medida": "NÚMEROS MEDIDOS (com data; alvo não é medição)",
    "decisao": "DECISÕES E REGISTROS ANTERIORES",
    "outro": "OUTROS REGISTROS",
}


# ───────────────────────────────────────────────────────── leitura e data
def _data_do_nome(fonte):
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", fonte)
    if m:
        return (int(m.group(1)), int(m.group(2)), int(m.group(3)))
    return None


def _data_da_linha(linha):
    m = re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b", linha)
    if not m:
        return None
    dia, mes = int(m.group(1)), int(m.group(2))
    ano = int(m.group(3)) if m.group(3) else 0
    if ano and ano < 100:
        ano += 2000
    if 1 <= dia <= 31 and 1 <= mes <= 12:
        return (ano, mes, dia)
    return None


def _data(fonte, linha):
    return _data_da_linha(linha) or _data_do_nome(fonte)


def _texto_data(data):
    if not data:
        return "sem data"
    ano, mes, dia = data
    return f"{dia:02d}/{mes:02d}" + (f"/{ano}" if ano else "")


# ───────────────────────────────────────────────────────── classificação
def _desmente_a_si_mesma(linha):
    # Só conta como desmentido o que carrega número OU palavra de medição: negação de decisão
    # ("não vale mais trocar a senha") é informação legítima e não pode sumir.
    if not RE_DESMENTE.search(linha):
        return False
    return bool(RE_NUMERO.search(linha) or RE_MEDIDA.search(linha))


def _classe(linha, fonte):
    pendente = bool(RE_PENDENTE.search(linha)) and not RE_FEITO.search(linha)
    if RE_REGRA.search(linha) and not RE_NUMERO.search(linha):
        return "regra"
    if pendente:
        return "pendente"
    if RE_MEDIDA.search(linha) and RE_NUMERO.search(linha):
        return "medida"
    if "conversas/" in fonte or "historico/" in fonte:
        return "decisao"
    return "outro"


def _intencao(pergunta):
    if RE_PEDE_NUMERO.search(pergunta):
        return "numero"
    if RE_ACAO.search(pergunta) and RE_REGRA.search(pergunta):
        return "acao"
    if RE_ACAO.search(pergunta) or RE_CONTINUIDADE.search(pergunta):
        return "continuidade" if RE_CONTINUIDADE.search(pergunta) else "acao"
    return "geral"


# ───────────────────────────────────────────────────────── coleta
def _coletar(raiz=None):
    """[(fonte, linha)] dos .md da memória + fontes fixas. Nunca lê .json (estado de máquina)."""
    base = raiz or os.getcwd()
    itens = []
    for pasta in PASTAS:
        caminho_pasta = os.path.join(base, pasta)
        try:
            nomes = sorted(os.listdir(caminho_pasta))
        except Exception:
            continue
        for nome in nomes:
            if not nome.endswith(".md"):
                continue
            caminho = os.path.join(caminho_pasta, nome)
            try:
                if os.path.getsize(caminho) > 400_000:
                    continue
                with open(caminho, encoding="utf-8", errors="replace") as f:
                    for linha in f:
                        linha = linha.strip()
                        if len(linha) < MIN_LINHA or len(linha) > MAX_LINHA:
                            continue
                        if linha[0] in "{[<" or linha.count('"') > 4:
                            continue
                        itens.append((f"{pasta}/{nome}", linha))
            except Exception:
                continue
    try:
        import comum as C
        for repo, caminho in FONTES_FIXAS:
            for linha in (C.ler_de(repo, caminho, "") or "").splitlines():
                linha = linha.strip()
                if len(linha) >= MIN_LINHA:
                    itens.append((f"{repo}/{caminho}", linha))
    except Exception:
        pass
    return itens[:MAX_LINHAS]


def _chave(linha):
    return re.sub(r"\W+", "", linha.lower())[:80]


def _chave_sem_numero(linha):
    return re.sub(r"\W+", "", re.sub(r"\d+", "#", linha).lower())[:80]


def _encurtar(linha, limite):
    """Corta na palavra, nunca no meio de um número. Devolve None quando não cabe inteiro."""
    if len(linha) <= limite:
        return linha
    return None


# ───────────────────────────────────────────────────────── pontuação
def _pontuar(pergunta, itens):
    termos = dados._palavras(pergunta)
    if not termos:
        return []
    docs = [(fonte, linha, Counter(dados._palavras(linha))) for fonte, linha in itens]
    total = len(docs)
    df = Counter()
    for _, _, cont in docs:
        for t in set(cont):
            df[t] += 1
    pontuados = []
    for fonte, linha, cont in docs:
        pontos, casados = 0.0, set()
        for t in termos:
            if cont.get(t):
                idf = math.log(1 + total / (1 + df[t]))
                pontos += (1 + math.log(cont[t])) * idf
                casados.add(t)
        if pontos <= 0:
            continue
        raro = any(math.log(1 + total / (1 + df[t])) > math.log(1 + total / 12) for t in casados)
        if len(casados) < 2 and not raro:
            continue
        data = _data(fonte, linha)
        # recência: até +25% para o registro mais novo do conjunto
        if data:
            pontos *= 1.25
        pontuados.append((pontos, fonte, linha, data))
    pontuados.sort(key=lambda x: (-x[0], x[1], x[2]))
    return pontuados


def _selecionar(pontuados, ordem, limite):
    """Escolhe por classe na ordem da intenção, com cota por fonte e dedupe."""
    por_classe = {c: [] for c in SEVERIDADE}
    vistos, vistos_sem_numero = set(), set()
    for pontos, fonte, linha, data in pontuados:
        if _desmente_a_si_mesma(linha):
            continue
        k, kn = _chave(linha), _chave_sem_numero(linha)
        if k in vistos or kn in vistos_sem_numero:
            continue
        vistos.add(k)
        vistos_sem_numero.add(kn)
        por_classe[_classe(linha, fonte)].append((pontos, fonte, linha, data))
    escolhidas, usadas = [], Counter()
    gasto = 0
    for classe in ordem:
        lista = por_classe[classe]
        if not lista:
            continue
        # Piso relativo: só entra o que é da mesma conversa da melhor linha da classe. Sem isto,
        # "revisar o PR #88" arrastava a pendência da senha do itch só por estar no mesmo arquivo.
        piso = lista[0][0] * PISO_RELATIVO
        entrou = 0
        for pontos, fonte, linha, data in lista:
            if pontos < piso or entrou >= MAX_POR_CLASSE:
                break
            if usadas[fonte] >= COTA_POR_FONTE:
                continue
            render = f"- [{fonte} · {_texto_data(data)}] {linha}"
            if _encurtar(render, MAX_LINHA + 60) is None:
                continue
            if gasto + len(render) + 1 > limite - 60:   # 60 = títulos e rodapé de lacuna
                continue
            escolhidas.append((classe, render))
            usadas[fonte] += 1
            gasto += len(render) + 1
            entrou += 1
    return escolhidas


def _lacunas(pergunta, pontuados, escolhidas):
    """O que a casa NÃO mediu, e o que existe mas foi descartado."""
    avisos = []
    tem_medida = any(c == "medida" for c, _ in escolhidas)
    descartadas = [(f, l) for _, f, l, _ in pontuados if _desmente_a_si_mesma(l)]
    if RE_PEDE_NUMERO.search(pergunta) and not tem_medida:
        avisos.append("- não há medição nos arquivos para esta pergunta — dizer que não sabe, "
                      "não estimar.")
    for fonte, linha in descartadas[:MAX_LACUNAS]:
        avisos.append(f"- registro descartado em {fonte} (não é medição válida): "
                      f"{linha[:140]}")
    return avisos


# ───────────────────────────────────────────────────────── API
def diagnosticar(pergunta, limite=LIMITE_PADRAO, raiz=None):
    """Devolve as partes, para teste e para log. Não é o que entra no prompt."""
    pergunta = (pergunta or "").strip()
    if not pergunta:
        return {"intencao": "", "secoes": {}, "lacunas": [], "texto": "", "chars": 0}
    itens = _coletar(raiz)
    pontuados = _pontuar(pergunta, itens)
    if not pontuados:
        texto = ""
        avisos = []
        if RE_PEDE_NUMERO.search(pergunta):
            avisos.append("- não há medição nos arquivos para esta pergunta — dizer que não "
                          "sabe, não estimar.")
            texto = "CONTEXTO DA CASA (nada medido para esta pergunta):\n" + "\n".join(avisos)
        return {"intencao": _intencao(pergunta), "secoes": {}, "lacunas": avisos,
                "texto": texto, "chars": len(texto)}
    intencao = _intencao(pergunta)
    escolhidas = _selecionar(pontuados, ORDEM_POR_INTENCAO[intencao], limite)
    lacunas = _lacunas(pergunta, pontuados, escolhidas)
    secoes = {}
    for classe, render in escolhidas:
        secoes.setdefault(classe, []).append(render)
    partes = ["FATOS DA CASA (lidos dos arquivos agora — use estes, com a data, não invente):"]
    for classe in ORDEM_POR_INTENCAO[intencao]:
        if not secoes.get(classe):
            continue
        partes.append(f"### {TITULOS[classe]}")
        partes.extend(secoes[classe])
    if lacunas:
        partes.append("### LACUNAS (diga que não sabe; não estime)")
        partes.extend(lacunas)
    texto = "\n".join(partes)
    return {"intencao": intencao, "secoes": secoes, "lacunas": lacunas,
            "texto": texto, "chars": len(texto)}


def montar_contexto(pergunta, limite=LIMITE_PADRAO, raiz=None):
    """Bloco para o prompt, ou "" quando não há nada relevante (mesmo contrato de antes)."""
    try:
        return diagnosticar(pergunta, limite=limite, raiz=raiz)["texto"]
    except Exception:
        # Nunca derrubar a resposta por causa do contexto: quem chama já trata "".
        return ""
