#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Contrato do CONTEXTO VIVO — o que entra no prompt antes do modelo falar.

Medido em 2026-12-07 com memória FICTÍCIA (nada real aqui): a camada anterior
(`dados.montar_contexto`) entregava, como fato, linha que se declara inválida
("downloads observados 999 apareceram num teste com dados inventados"), devolvia
contexto vazio quando a casa NUNCA mediu o que foi perguntado (sem dizer "não há
medição") e não levava data nem procedência.

Este arquivo prova o que a camada nova garante, com 6 perguntas representativas do
uso do dono. Roda offline: nenhuma rede, nenhum segredo, nenhuma escrita.
"""
import importlib.util
import os
import re
import sys
import tempfile

RAIZ = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, RAIZ)

import contexto_vivo as V  # noqa: E402

certos = 0
falhas = 0


def ok(nome, cond, detalhe=""):
    global certos, falhas
    if cond:
        certos += 1
        print("✚ " + nome)
    else:
        falhas += 1
        print("✘ " + nome + ("" if detalhe == "" else " — " + str(detalhe)))


def escrever(caminho, texto):
    os.makedirs(os.path.dirname(caminho), exist_ok=True)
    with open(caminho, "w", encoding="utf-8") as f:
        f.write(texto)


def fixture(raiz):
    """Memória fictícia: perfil, estado, pendências, medições, duas conversas, diário e ruído."""
    escrever(os.path.join(raiz, "MEMORIA/perfil.md"), "\n".join([
        "# Perfil do dono (fictício)",
        "- O dono é desenvolvedor solo de jogos de terror e trabalha no fuso America/Maceio.",
        "- Publicar qualquer coisa (site, itch, YouTube) exige a palavra PUBLICAR dita por ele.",
        "- Ele não quer credencial em resposta, em arquivo nem em log; isso é regra fixa da casa.",
    ]) + "\n")
    escrever(os.path.join(raiz, "MEMORIA/estado.md"), "\n".join([
        "- Jogo Ceifalume em fase de acabamento; build de 02/12 testada no celular.",
        "- Motor privado responde em cerca de 2 minutos quando as janelas estão abertas.",
    ]) + "\n")
    escrever(os.path.join(raiz, "MEMORIA/pendencias.md"), "\n".join([
        "- **PENDENTE 09/12** — revisar o PR #88 do site antes de juntar na main (dono pediu revisão).",
        "- **PENDENTE 10/12** — trocar a senha do itch? não: a decisão foi NÃO trocar até o lançamento.",
        "- **PENDENTE 11/12** — gravar o vídeo curto do Ceifalume para o TikTok da casa.",
        "- **FEITO 08/12** — publicação do post de lançamento no site (confirmado).",
    ]) + "\n")
    escrever(os.path.join(raiz, "MEMORIA/medidos.md"), "\n".join([
        "- itch: downloads observados 412 em 07/12/2026 (alvo 1000 até 31/12).",
        "- bluesky: seguidores observados 128 em 07/12/2026 (alvo 300).",
        "- youtube: inscritos observados 57 em 06/12/2026 (alvo 250).",
    ]) + "\n")
    escrever(os.path.join(raiz, "MEMORIA/conversas/issue-101.md"), "\n".join([
        "- **05/12 10:12** — dono: decidimos usar o nome \"Ceifalume\" no itch e no site, sem tradução.",
        "- **05/12 10:31** — dono: o preço do jogo fica em R$ 19,90 no lançamento.",
    ]) + "\n")
    escrever(os.path.join(raiz, "MEMORIA/conversas/issue-102.md"), "\n".join([
        "- **09/12 21:40** — dono: o PR #88 mexeu no rodapé do site e eu quero revisar antes de juntar.",
        "- **09/12 21:50** — dono: amanhã quero fechar o vídeo do TikTok antes do almoço.",
    ]) + "\n")
    escrever(os.path.join(raiz, "MEMORIA/historico/2026-12-01.md"), "\n".join([
        "- **01/12 09:00** — dono: publicamos a página de download do site (PUBLICAR autorizado por ele).",
    ]) + "\n")
    escrever(os.path.join(raiz, "MEMORIA/guilda.md"), "\n".join([
        "- guilda: membros observados 12 em 05/12/2026 (alvo 40 até o fim do ano).",
        "- guilda: membros observados 12 em 03/12/2026 (alvo 40 até o fim do ano).",
        "- guilda: membros observados 11 em 01/12/2026 (alvo 40 até o fim do ano).",
        "- guilda: membros observados 9 em 28/11/2026 (alvo 40 até o fim do ano).",
    ]) + "\n")
    escrever(os.path.join(raiz, "MEMORIA/ruido.md"), "\n".join([
        "- itch: nota média 4,3 é o mesmo número do app de outra casa que não é a nossa (registro antigo).",
        "- youtube: inscritos 57 foi medido antes do vídeo de outubro e não vale mais.",
        "- downloads observados 999 apareceram num teste com dados inventados e não são medição real.",
    ]) + "\n")


def so_com(arquivos, pergunta):
    """Monta o contexto numa memória temporária que contém SÓ estes arquivos.

    Serve para provar uma garantia isolada (cota, corte de linha) sem que o orçamento global
    mascare o defeito: se a garantia sumir, o teste falha.
    """
    V.FONTES_FIXAS = []
    with tempfile.TemporaryDirectory(prefix="ctx-isolado-") as raiz:
        for nome, linhas in arquivos.items():
            escrever(os.path.join(raiz, "MEMORIA", nome), "\n".join(linhas) + "\n")
        return V.montar_contexto(pergunta, raiz=raiz)


def secoes(texto):
    atuais, atual = {}, "cabeca"
    for linha in (texto or "").splitlines():
        if linha.startswith("### "):
            atual = linha[4:].strip()
            atuais[atual] = []
        else:
            atuais.setdefault(atual, []).append(linha)
    return atuais


def fatos(texto):
    """Só as seções de fato — LACUNAS fica de fora: ali o número aparece para NÃO ser usado."""
    return "\n".join(l for k, v in secoes(texto).items() if not k.startswith("LACUNAS") for l in v)


def main():
    # Sem rede nesta prova: as fontes fixas remotas ficam de fora e a suíte roda no sandbox.
    V.FONTES_FIXAS = []
    with tempfile.TemporaryDirectory(prefix="ctx-ficticio-") as raiz:
        fixture(raiz)

        # 1. medição válida entra com data e procedência
        q1 = V.montar_contexto("quantos downloads o itch teve esta semana?", raiz=raiz)
        ok("medição real entra no contexto", "downloads observados 412" in fatos(q1), q1[:200])
        ok("cada fato leva procedência e data", bool(re.search(r"\[MEMORIA/medidos\.md · \d{2}/\d{2}", fatos(q1))), fatos(q1)[:160])

        # 2. número que se declara inválido NÃO entra como fato
        ok("linha que se desmente não vira fato", "999" not in fatos(q1), fatos(q1)[:400])
        ok("“não é a nossa” não vira fato", "não é a nossa" not in fatos(q1))
        ok("o registro descartado é avisado em LACUNAS",
           "999" in q1 and "descartado" in q1 and "LACUNAS" in q1, q1[-300:])

        # 3. pergunta de número que a casa não mediu: declarar a lacuna
        q4 = V.montar_contexto("quanto gastei com API este mês?", raiz=raiz)
        ok("pergunta de número sem medição declara “não há medição”",
           "não há medição" in q4 and "não estimar" in q4, q4)

        # 4. autorização: a regra entra na frente quando a pergunta é de ação
        q5 = V.montar_contexto("posso publicar o post no YouTube?", raiz=raiz)
        ok("regra de autorização entra no contexto de ação",
           "exige a palavra PUBLICAR" in fatos(q5), fatos(q5)[:200])
        ok("seção de regras vem primeiro na pergunta de ação",
           list(secoes(q5).keys())[1].startswith("REGRAS"), list(secoes(q5).keys()))

        # 5. continuidade: pendência e decisão, com data
        q2 = V.montar_contexto("o que ficou pendente do PR #88 para revisar?", raiz=raiz)
        ok("pendência aparece na seção EM ABERTO", "EM ABERTO" in q2 and "PR #88" in q2, q2[:220])
        q3 = V.montar_contexto("continua de onde paramos na última conversa sobre o vídeo do TikTok", raiz=raiz)
        ok("retomada traz a pendência do TikTok", "TikTok" in fatos(q3), fatos(q3)[:220])

        # 6. nada relevante continua devolvendo vazio (contrato antigo preservado)
        ok("sem nada relevante devolve vazio", V.montar_contexto("xilofone pantográfico quântico", raiz=raiz) == "")
        ok("pergunta vazia devolve vazio", V.montar_contexto("", raiz=raiz) == "")
        ok("a camada antiga continua existindo (compatível)",
           importlib.util.find_spec("dados") is not None)

        # 7. orçamento e corte: linha longa é descartada inteira, nunca picada no número
        linha_gigante = ("- itch: downloads observados 12345678901234567890 em 07/12/2026 com uma "
                         "cauda enorme de comentário que não serve para nada e só ocupa espaço "
                         "no prompt. " + "x" * 900)
        q_longa = so_com({"longa.md": [linha_gigante]}, "quantos downloads o itch teve")
        ok("linha acima de 300 caracteres não entra — nem picada", "12345678901234567890" not in q_longa, q_longa[:200])
        ok("e o filtro de tamanho está no código, não na sorte",
           'len(linha) > MAX_LINHA' in open(os.path.join(RAIZ, "contexto_vivo.py"), encoding="utf-8").read())
        ok("orçamento de caracteres é respeitado", len(q_longa) <= V.LIMITE_PADRAO, len(q_longa))
        ok("nenhum fato termina em reticências (linha picada)",
           not any(l.rstrip().endswith(("...", "…")) for l in fatos(q_longa).splitlines()),
           fatos(q_longa)[-160:])
        ok("linha longa entra inteira ou não entra (nunca pela metade)",
           ("12345678901234567890" not in fatos(q_longa)) or ("x" * 200 in fatos(q_longa)),
           fatos(q_longa)[-200:])

        # 8. cota por arquivo: no máximo 2 linhas do mesmo arquivo
        from collections import Counter
        perg_cota = "quantos membros da guilda observados este ano"
        linhas_guilda = [
            "- guilda: membros observados 12 em 05/12/2026 (alvo 40 até o fim do ano).",
            "- guilda: membros ativos observados 11 em 03/12/2026 (alvo 40 até o fim do ano).",
            "- guilda: membros novos observados 9 em 01/12/2026 (alvo 40 até o fim do ano).",
            "- guilda: membros pagantes observados 7 em 28/11/2026 (alvo 40 até o fim do ano).",
        ]
        with tempfile.TemporaryDirectory(prefix="ctx-cota-") as raiz_cota:
            escrever(os.path.join(raiz_cota, "MEMORIA/guilda.md"), "\n".join(linhas_guilda) + "\n")
            candidatas = [p for p in V._pontuar(perg_cota, V._coletar(raiz_cota))
                          if p[1].endswith("guilda.md")]
            q_cota = fatos(V.montar_contexto(perg_cota, raiz=raiz_cota))
        por_fonte = Counter(re.findall(r"\[(MEMORIA/[^\s·]+)", q_cota))
        ok("a memória fictícia oferece 4 linhas do mesmo assunto e arquivo", len(candidatas) >= 3,
           len(candidatas))
        ok("entram no máximo 2 linhas do mesmo arquivo (cota)", por_fonte.get("MEMORIA/guilda.md", 0) == V.COTA_POR_FONTE,
           dict(por_fonte))

        # 9. determinismo
        a = V.montar_contexto("quantos downloads o itch teve esta semana?", raiz=raiz)
        b = V.montar_contexto("quantos downloads o itch teve esta semana?", raiz=raiz)
        ok("mesma pergunta, mesmo contexto", a == b)

        # 10. entrada estranha não derruba a resposta
        for estranha in ["?", "1", "ã" * 50, "[[PESQUISAR: x]]", "\n\n", "a" * 500]:
            try:
                V.montar_contexto(estranha, raiz=raiz)
            except Exception as e:  # pragma: no cover
                ok("entrada estranha não levanta exceção: " + repr(estranha[:12]), False, type(e).__name__)
                break
        else:
            ok("entrada estranha não levanta exceção", True)
        # sem memória nenhuma: pergunta comum devolve vazio; pergunta de número avisa a lacuna
        ok("sem memória, pergunta comum devolve vazio", V.montar_contexto("fala do jogo novo", raiz="/nao/existe") == "")
        ok("sem memória, pergunta de número avisa que não há medição",
           "não há medição" in V.montar_contexto("quantos downloads", raiz="/nao/existe"))

        # 11. nada de escrita e nada de credencial
        fonte = open(os.path.join(RAIZ, "contexto_vivo.py"), encoding="utf-8").read()
        ok("o módulo não grava arquivo nenhum",
           not re.search(r"open\([^)]*['\"][wa]", fonte) and "escrever_remoto" not in fonte)
        ok("o módulo não menciona token, PAT nem chave",
           not re.search(r"\b(token|pat|api[_-]?key|secret)\b", fonte, re.I))

    print()
    print("contexto vivo: %d/%d" % (certos, certos + falhas))
    return 0 if falhas == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
