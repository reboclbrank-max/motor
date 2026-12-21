#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Assistente Rebocl — v3.1 (blindado). Responde as conversas do repositório.

Garantias desta versão:
  - NUNCA fica em silêncio: qualquer falha vira uma resposta explicando (com caminho de volta).
  - NUNCA responde duas vezes: cada resposta leva uma marca invisível (dedupe).
  - Sem motor nenhum? Ainda responde o que der com as próprias ferramentas (modo direto).
  - Motores: cadeia com troca automática + duas passadas + reservas sem chave.
  - Reprocessamento: o vigia (sentinela) pode disparar a resposta de uma mensagem específica.
"""
import json
import os
import re
import sys
import threading
import time

import comum as C

MARCA_ABERTURA = "<!--resp:"
MARCA_EMERGENCIA = "<!-- rebocl-emergencia -->"
MAX_RESUMO = 160


def contexto_da_casa(pergunta, com_origem=False):
    """Contexto da casa para o prompt: contexto vivo primeiro, camada antiga como queda.

    POR QUE (07/12/2026): a camada antiga (`dados.montar_contexto`) entregava como FATO linha
    que se declara inválida e ficava calada quando a casa nunca mediu o que foi perguntado.
    O `contexto_vivo` classifica (regra · pendência · medição · decisão), põe data e procedência,
    cota por arquivo e declara a lacuna. Se ele falhar por qualquer motivo, a camada antiga
    responde: perder qualidade de contexto é ruim, ficar sem resposta é pior.
    Devolve o texto, ou (texto, "quem respondeu") quando com_origem=True.
    """
    texto, origem = "", ""
    try:
        import contexto_vivo as _vivo
        # `diagnosticar` (e não `montar_contexto`) porque quem engole exceção não avisa a queda:
        # se der erro aqui, a reserva entra com os cuidados mínimos.
        texto = (_vivo.diagnosticar(pergunta) or {}).get("texto") or ""
        origem = "contexto vivo"
    except Exception as e:
        try:
            import comum as _C
            _C.log(f"contexto vivo falhou ({type(e).__name__}); "
                   "usando a reserva com cuidados mínimos")
        except Exception:
            pass
        try:
            import contexto_vivo as _vivo_reserva
            texto = _vivo_reserva.contexto_de_reserva(pergunta) or ""
            origem = "contexto de reserva" if texto else ""
        except Exception:
            texto, origem = "", ""
    return (texto, origem) if com_origem else texto


def eh_resposta_emergencia(corpo, login):
    """Só a resposta marcada e publicada pela conta do dono é recuperação local.

    O marcador sozinho não autoriza descartar uma mensagem: alguém poderia digitá-lo
    por acidente ou de propósito. A interface web publica pelo PAT do dono.
    """
    return login == C.DONO_GITHUB and (corpo or "").lstrip().startswith(MARCA_EMERGENCIA)


def ler_evento():
    caminho = os.environ.get("GITHUB_EVENT_PATH", "")
    if caminho and os.path.exists(caminho):
        with open(caminho, encoding="utf-8") as f:
            return C.json.load(f)
    return {}


def evento_de_texto(texto, numero, marca):
    """Junta o texto e a informação de rastreio (dedupe)."""
    return {"texto": texto, "numero": numero, "marca": marca}


def _autoria_do_autor(usuario):
    """Identidade conferida: login do dono e não é conta de robô.

    Ausente, vazio ou ilegível => NÃO confiável (fecha por omissão). Antes, `do_evento` aceitava
    qualquer comentário que não fosse de bot: a autoria só era checada uma camada acima, no
    `varrer`, e a execução (`casa.disparar`) confiava no texto. Agora a conferência chega até aqui.
    """
    usuario = usuario if isinstance(usuario, dict) else {}
    login = (usuario.get("login") or "").strip()
    return bool(login) and login == C.DONO_GITHUB and usuario.get("type") != "Bot"


def do_evento():
    evento = ler_evento()
    nome = os.environ.get("GITHUB_EVENT_NAME", "")
    issue = evento.get("issue") or {}
    comentario = evento.get("comment") or {}

    # reprocessamento disparado pelo vigia
    repro_issue = os.environ.get("REPROCESSAR_ISSUE", "").strip()
    repro_comentario = os.environ.get("REPROCESSAR_COMMENT", "").strip()
    if repro_issue and repro_comentario:
        num = int(repro_issue)
        import varrer
        if (num,f'c{repro_comentario}') in varrer.revisao_historica():
            C.log("reprocessamento ignorado: origem em revisão histórica")
            return None
        dados = C.gh("GET", f"/repos/{C.REPO}/issues/comments/{repro_comentario}")
        corpo = (dados.get("body") or "").strip()
        login = (dados.get("user") or {}).get("login")
        if login == "github-actions[bot]" or eh_resposta_emergencia(corpo, login):
            return None
        return {"texto": corpo or "(mensagem vazia)", "numero": num,
                "marca": f"c{repro_comentario}", "origem": "reprocessamento",
                "autoria_confiavel": _autoria_do_autor(dados.get("user"))}

    if nome == "issues" and evento.get("action") == "opened":
        return {"texto": (issue.get("body") or "").strip() or "(conversa iniciada sem texto)",
                "numero": issue.get("number"), "marca": f"a{issue.get('number')}",
                "origem": "nova conversa", "autoria_confiavel": _autoria_do_autor(issue.get("user"))}
    if nome == "issue_comment":
        autor = comentario.get("user") or {}
        if autor.get("type") == "Bot" or autor.get("login") == "github-actions[bot]":
            return None
        corpo_txt = (comentario.get("body") or "").strip()
        if corpo_txt.startswith("[sync-local]") or eh_resposta_emergencia(corpo_txt, autor.get("login")):
            return None  # sync local ou recuperação marcada do navegador — já é resposta, não pergunta
        return {"texto": corpo_txt, "numero": issue.get("number"),
                "marca": f"c{comentario.get('id')}", "origem": "comentário",
                "autoria_confiavel": _autoria_do_autor(autor)}
    return None


def ja_respondida(numero, marca):
    """Verdadeiro quando a resposta para esta mensagem já existe (evita duplicatas)."""
    alvo = MARCA_ABERTURA + marca + "-->"
    comentarios = C.comentarios_da_conversa_verificados(numero)
    import casa,operacao_leitura as O
    return any(
        C.comentario_e_resposta_final(c) and alvo in (c.get("body") or "")
        and (not casa.exigir_recibo_operacional() or O.marcador(marca) in (c.get("body") or ""))
        for c in comentarios)



def _parar_batida():
    """Desliga o sinal de vida antes de publicar (o comentário vai virar a resposta)."""
    global _BATIDA
    if _BATIDA is not None:
        _BATIDA.parar()
        _BATIDA = None


def _outbox_comentarios_ativo():
    """Opt-in explícito; nenhum workflow define esta variável neste corte."""
    return os.environ.get("REBOCL_OUTBOX_COMENTARIOS") == "1"


def _publicar_com_outbox(numero, corpo, marca, pendente, editar):
    """Fiação real isolada; só é alcançada após o opt-in explícito."""
    import outbox_comentarios as A

    def paginar(conversa, pagina):
        return C.gh("GET", f"/repos/{C.REPO}/issues/{conversa}/comments?per_page=100&page={pagina}")

    def publicar(conversa, payload):
        # POST direto preserva byte a byte o payload reconciliado; C.comentar poderia
        # acrescentar outra marca depois que o hash da outbox já tivesse sido fixado.
        resposta = C.gh("POST", f"/repos/{C.REPO}/issues/{conversa}/comments", {"body": payload})
        if not isinstance(resposta, dict) or not resposta.get("id"):
            raise RuntimeError("comentário publicado sem id observável")
        return resposta

    def editar_existente(ident, payload):
        return {"id": ident} if C.editar_comentario(ident, payload) else None

    return A.executar(numero, corpo, marca, pendente=pendente, editar=editar, shadow=False,
                      publicar=publicar, editar_comentario=editar_existente, paginar=paginar)


_CONTEXTO_DO_TURNO = ""
_PERGUNTA_DO_TURNO = ""


def responder(numero, texto, marca, extra="", editar=None, pendente=False):
    """Publica a resposta — com rodapé e marca invisível de dedupe.

    `editar=<id do comentário>` reescreve o aviso "estou pensando" no lugar de criar outro
    comentário. Foi o que resolveu a espera cega (31/10/2026): a resposta demora ~2 min, e o
    dono ficava sem sinal nenhum nesse tempo. Agora existe UMA mensagem que nasce como
    "pensando" e vira a resposta — sem lixo na conversa.
    """
    _parar_batida()
    # Verdade sobre conflito e sobre ação — aplicada ao TEXTO FINAL, em qualquer caminho
    # (motor remoto, motor local, modo direto). Conflito comprovado no contexto aparece na
    # resposta; afirmação de execução só passa com resultado de ferramenta por trás.
    try:
        texto, _av_c = C.aplicar_conflito_do_contexto(_CONTEXTO_DO_TURNO, texto,
                                                     _PERGUNTA_DO_TURNO)
        texto, _av_a = C.verificar_acoes(texto, C.evidencias())
        if _av_c or _av_a:
            C.log("correções na resposta: " + "; ".join((_av_c + _av_a)[:4]))
    except Exception as e:
        C.log(f"correções de resposta não aplicadas ({type(e).__name__}: {str(e)[:80]})")
    corpo = f"{C.ASSINATURA}\n\n{texto}"
    if extra:
        corpo += f"\n\n---\n{extra}"
    if pendente:
        corpo += f"\n\n<!--estado:pendente--><!--pendente:{marca}-->"
        if not editar:
            for c in C.comentarios_da_conversa_verificados(numero):
                autor = (c.get("user") or {}).get("login")
                if (autor in (C.DONO_GITHUB, "github-actions[bot]")
                        and (c.get("body") or "").startswith(C.ASSINATURA)
                        and f"<!--pendente:{marca}-->" in (c.get("body") or "")):
                    editar = c.get("id")
                    break
    else:
        corpo += f"\n\n{MARCA_ABERTURA}{marca}-->"
    # Credencial reconhecida não sai daqui — nem por citação, nem por eco, nem por engano do
    # modelo. Não é bloqueio de conteúdo: só o VALOR com formato de credencial vira [omitido].
    corpo, _segredos = C.omitir_segredo(corpo)
    if _segredos:
        C.log(f"publicação: {_segredos} credencial(is) substituída(s) por [omitido]")
    if _outbox_comentarios_ativo():
        # Não existe fallback para POST depois de um resultado incerto de edição.
        return _publicar_com_outbox(numero, corpo, marca, pendente, editar)
    if editar and C.editar_comentario(editar, corpo):
        return
    C.comentar(numero, corpo)


class BatidaDoPensando:
    """Sinal de vida: reescreve o aviso enquanto o motor pensa.

    POR QUE EXISTE (31/10/2026): o aviso imediato acabou com a espera muda, mas ele fica
    congelado por ~2 min — do lado de quem escreveu, um texto parado é igual a travado. A
    resposta chega inteira (o motor devolve tudo de uma vez, não há token a token a mostrar),
    então o que dá para publicar a cada quarenta segundos é o que é verdade: **há quanto tempo
    estou nisto e em que etapa estou**. Cada batida é uma edição do MESMO comentário, nunca um
    comentário novo.

    Silencioso por desenho: falha de edição não pode derrubar a resposta. `BATIDA_S=0` desliga.
    """

    TEXTO = ("🧠 **_ainda pensando…_** há {dur} · {etapa}\n\n"
             "Nada de reenviar: esta mensagem vira a resposta assim que o motor terminar.")

    def __init__(self, numero, comentario_id, etapa="lendo o que a casa já sabe",
                 intervalo=None, editor=None, agora=None, dormir=None):
        self.numero = numero
        self.comentario_id = comentario_id
        self.etapa = etapa
        self.intervalo = intervalo
        self._editor = editor
        self._agora = agora or time.time
        self._dormir = dormir or time.sleep
        self._inicio = self._agora()
        self._parar = threading.Event()
        self._thread = None

    # -- texto -------------------------------------------------------------
    def duracao(self):
        segundos = max(0, int(self._agora() - self._inicio))
        if segundos < 60:
            return f"{segundos} s"
        minutos = segundos // 60
        if minutos < 60:
            return f"{minutos} min {segundos % 60} s"
        return f"{minutos // 60} h {minutos % 60} min"

    def texto(self):
        return self.TEXTO.format(dur=self.duracao(), etapa=self.etapa)

    # -- ciclo -------------------------------------------------------------
    def _editar(self):
        try:
            if self._editor is not None:
                return self._editor(self.comentario_id, self.texto())
            return C.editar_comentario(self.comentario_id, self.texto(), autor="pensando")
        except Exception as e:  # noqa: BLE001
            C.log(f"batida do pensando: não editei ({type(e).__name__}: {str(e)[:80]})")
            return False

    def _ciclo(self):
        while not self._parar.wait(self.intervalo):
            self._editar()

    def comecar(self):
        if not self.comentario_id:
            return self
        if self.intervalo is None:
            try:
                self.intervalo = float(os.environ.get("BATIDA_S", "45"))
            except ValueError:
                self.intervalo = 45.0
        if self.intervalo <= 0:
            return self
        self._thread = threading.Thread(target=self._ciclo, name="batida-pensando", daemon=True)
        self._thread.start()
        C.log(f"aviso: sinal de vida a cada {self.intervalo:g} s enquanto o motor pensa")
        return self

    def parar(self):
        self._parar.set()
        return self


_BATIDA = None


def aviso_de_pensamento(numero):
    """Publica o aviso imediato e devolve o id (None se não deu).

    POR QUE EXISTE: medido em 31/10/2026, o caminho completo leva ~2 min (dispatch → motor →
    resposta). Do lado de quem escreveu, esse tempo é indistinguível de "não enviou". Este
    aviso aparece em segundos e é reescrito com a resposta no final.
    """
    try:
        texto_id = (f"🧠 **_pensando…_** o dono escreveu e eu já estou nisto.\n\n"
                    f"Nada de reenviar: esta mensagem vira a resposta assim que o motor terminar.")
        global _BATIDA
        _id = C.comentario_com_id(numero, texto_id, autor="pensando")
        _parar_batida()
        _BATIDA = BatidaDoPensando(numero, _id).comecar() if _id else None
        return _id
    except Exception as e:  # noqa: BLE001
        C.log(f"aviso de pensamento: não publiquei ({e})")
        return None


def ajuda():
    return (
        "**Motores disponíveis (" + str(len(C.montar_provedores())) + " robôs na casa):** "
        + " · ".join(p["nome"] for p in C.montar_provedores()[:8])
        + (" … +" + str(len(C.montar_provedores()) - 8) if len(C.montar_provedores()) > 8 else "") + "\n\n"
        "**Como falar comigo:** mande uma mensagem normal (pesquiso, gero imagem, vejo o clima… quando precisar).\n\n"
        "| Comando | O que faz |\n|---|---|\n"
        "| `pesquisar: termo` | busca na internet |\n"
        "| `abrir: url` | lê uma página (HTML ou PDF; usa o arquivo se estiver fora do ar) |\n"
        "| `arquivo: url` | lê a versão arquivada de uma página (Internet Archive) |\n"
        "| `cep: 00000-000` | endereço a partir do CEP |\n"
        "| `feriados: [ano]` | feriados nacionais |\n"
        "| `clima: [cidade]` | clima agora (padrão: sua cidade) |\n"
        "| `cambio: [moeda]` | cotação (padrão USD) |\n"
        "| `noticias: [termo]` | manchetes |\n"
        "| `hora: [fuso]` | hora em outro lugar |\n"
        "| `youtube: url` | dados de um vídeo |\n"
        "| `imagem: descrição` | gera uma imagem |\n"
        "| `verificar: url` | confere se um site está no ar |\n"
        "| `memoria: termo` | procura na memória |\n"
        "| `dados:` | mostra o banco de dados (atualiza na hora) |\n"
        "| `banco: termo` | procura no banco (clima, cotações, buscas guardadas) |\n"
        "| `placar:` | painel: motores, velocidade, uso, banco |\n"        "| `janelas:` | 📊 histórico de caçadas: IPs sorteados, vivos, fila |\n"        "| `cacar:` | 🏹 dispara a caça de motores AGORA (IP novo) |\n"        "| `pagos:` | 💳 mapa dos motores pagos (o que uma chave destrava) |\n"
        "| `modomaximo: pergunta` | 🏛 COMITÊ TOTAL: todos os motores ao mesmo tempo + juiz |\n"
        "| `melhorias:` | lista o que o vigia anotou para consertar |\n"
        "| `panorama:` / `resumir:` | panorama geral da memória (gera de novo agora) |\n"
        "| `avise quando: o dólar passar de 6` | cria um aviso automático (cotação, clima, site, página, notícia) |\n"
        "| `avisos:` / `avisos: apagar 2` | lista / cancela os avisos |\n"
        "| `vigiar: https://…` | avisa quando a página mudar |\n"
        "| `lembrete: pagar a conta \\| amanhã 9h` | marca um lembrete |\n"
        "| `lembretes:` / `lembretes: apagar 3` | lista / cancela lembretes |\n"
        "| `aviso teste:` | testa se os avisos chegam em você |\n"
        "| `anotar: texto` / `lembrar: fato` | grava na memória |\n"
        "| `/status` | motores + uso + banco |\n\n"
        "_Todos os comandos funcionam mesmo se os motores estiverem fora do ar._"
    )


def status():
    linhas = C.testar_provedores()
    diag = C.ler_diagnostico()
    usos = diag.get("usos", {})
    hoje = C.agora().strftime("%Y-%m-%d")
    corpo = ["**Motores:**", ""]
    corpo += ["- " + l for l in linhas]
    corpo += ["", f"**Uso:** {usos.get(hoje, 0)} hoje · {sum(usos.values())} no total (30 dias)."]
    saude = diag.get("saude", {})
    if saude:
        corpo.append(f"**Saúde:** {saude.get('estado','?')} (desde {saude.get('desde','?')})")
    try:
        dados_avisos = C.ler_avisos()
        n_ativos = len([a for a in dados_avisos.get("avisos", []) if a.get("ativo")])
        n_lembretes = len([l for l in dados_avisos.get("lembretes", []) if not l.get("feito")])
        if n_ativos or n_lembretes:
            corpo.append(f"**🔔 Avisos:** {n_ativos} ativo(s) · **⏰ Lembretes:** {n_lembretes} pendente(s) "
                         "— veja com `avisos:`")
    except Exception as e:
        C.log(f"status avisos: {e}")
    if diag.get("ultima_falha"):
        f = diag["ultima_falha"]
        corpo.append(f"**Última falha de motor:** {f.get('quando','?')[:16]} — `{f.get('erro','?')[:120]}`")
    banco = C.ler_banco()
    if banco:
        corpo.append(f"**🗄 Banco de dados:** atualizado {str(banco.get('atualizado','?'))[:16].replace('T',' ')} UTC "
                     f"(por {banco.get('atualizado_por','?')}) — use `dados:` para ver tudo")
    else:
        corpo.append("**🗄 Banco de dados:** ainda vazio (atualiza sozinho de hora em hora; ou use `dados:`)")
    import diagnostico_autonomia
    corpo.append(diagnostico_autonomia.texto())
    return "\n".join(corpo)


def janelas_cmd():
    """Diário de caçadas: cada linha = 1 IP sorteado pelo GitHub."""
    try:
        conteudo = C.ler("MEMORIA/janelas.md", "")
    except Exception:
        conteudo = ""
    linhas = [l.strip() for l in (conteudo or "").splitlines()
              if l.strip().startswith("|") and "---" not in l]
    dados = linhas[1:][-12:]
    if not dados:
        return ("**📊 Diário de janelas:** ainda vazio — a primeira caçada com o diário "
                "grava a 1ª linha (a cada caçada entra 1 linha: 4 por dia).")
    total_caçadas = len(linhas) - 1
    corpo = ["**📊 Diário de janelas** — cada linha = 1 caçada = 1 IP novo sorteado:", "",
             "| hora UTC | catalogados | llm7 vivos | keyless abertos | fila acumulada |",
             "|---|---|---|---|---|"] + dados
    corpo += ["", f"**{total_caçadas} caçadas registradas** · a fila é acumulativa (só cresce) · "
              f"caça roda 4×/dia (06:00, 12:00, 18:30 e agora também a cada guarda de 6 h)."]
    return "\n".join(corpo)


def pensar_bem_com_ferramentas(resposta, numero, motor_nome, pedido=""):
    """Se o 'pensar bem' devolveu marcadores [[...]], EXECUTA (o sistema faz a requisição,
    não a IA) e pede a versão final — até 3 rodadas de ferramenta."""
    usos = []
    for _ in range(3):
        m = C.RE_FERRAMENTA.search(resposta or "")
        if not m:
            break
        tipo, argumento = m.group(1).upper(), m.group(2).strip()
        try:
            resultado = C.executar_ferramenta(tipo, argumento)
        except Exception as e:
            resultado = f"A ferramenta falhou: {str(e)[:150]}"
        usos.append(f"{tipo.lower()}: {argumento[:50]}")
        C.rastrear_entrega_trabalho(tipo, resultado, usos)
        try:
            novo, motor2, _e = C.chamar_llm(
                [{"role": "user", "content": (
                    ("PEDIDO ATUAL DO DONO:\n"+pedido+"\n\n" if pedido else "") + resposta + f"\n\n[resultado da ferramenta {tipo}]\n{str(resultado)[:4000]}\n\n"
                    "Continue: se precisar de MAIS UMA ferramenta, escreva o próximo marcador numa linha; "
                    "se não, responda o dono de forma final e completa (sem citar marcadores).")}],
                C.montar_system(numero))
        except Exception:
            break
        if not novo:
            break
        resposta, motor_nome = novo, (motor2 or motor_nome)
    return C.RE_FERRAMENTA.sub("", resposta or "").strip(), motor_nome, usos


def cacar_cmd():
    """Dispara a caça de motores AGORA — o GitHub sorteia um IP novo."""
    import casa as _casa
    if not _casa.autoria_confiavel():
        return ("⛔ Caçada exige pedido de autoria confirmada do dono nesta mensagem. "
                "Nada foi disparado.")
    try:
        # O workflow mora no repositório do CÓDIGO (público). Mirar no repositório das
        # conversas devolvia 404 e o comando "caçar" nunca caçava (medido em 31/10/2026).
        C.gh("POST", f"/repos/{C.REPO_ROBO}/actions/workflows/caca-motores.yml/dispatches",
             {"ref": "main"})
        return ("🏹 **Caçada disparada!** O GitHub sorteia um IP novo e sonda todos os motores "
                "(~4 min). Depois digite `janelas:` pra ver o que o IP novo trouxe.")
    except Exception as e:
        return f"⚠️ Não consegui disparar a caçada agora: `{str(e)[:120]}`"


def robos_cmd(filtro=""):
    """Saúde dos robôs. Lê o repositório que REALMENTE roda (motor), não o privado parado."""
    filtro = (filtro or "").strip().lower()
    import urllib.request as _u
    try:
        tok = os.environ.get("GITHUB_TOKEN") or os.environ.get("PAT_MEMORIA") or ""
        req = _u.Request("https://api.github.com/repos/reboclbrank-max/motor/actions/workflows",
                         headers={"Authorization": "Bearer " + tok,
                                  "Accept": "application/vnd.github+json"})
        with _u.urlopen(req, timeout=40) as r:
            fluxos = json.loads(r.read().decode()).get("workflows", [])
    except Exception as e:
        return f"⚠️ Não consegui ler os robôs agora: `{str(e)[:120]}`"
    if filtro:
        fluxos = [f for f in fluxos if filtro in (f.get("name") or "").lower()]
    if not fluxos:
        return f"Nenhum robô corresponde a \"{filtro}\"."
    linhas = ["**Robôs do motor (repositório público, minutos ilimitados)**", ""]
    for f in fluxos:
        estado = "🟢 ativo" if f.get("state") == "active" else "⚪ " + str(f.get("state"))
        linhas.append(f"- **{f.get('name')}** — {estado}")
    linhas.append("")
    linhas.append("_São estes que rodam. Os 32 do repositório privado seguem parados pela cota._")
    return "\n".join(linhas)


# Instrução curta que o motor local recebe no `!local` (o modelo pequeno ignora system grande).
SISTEMA_LOCAL_CMD = ("Responda em português do Brasil, direto. Use SOMENTE os fatos fornecidos "
                     "quando eles existirem; não invente número. Se não souber, diga que não sabe.")


def local_cmd(pergunta):
    """Responde usando SÓ o motor local (roda na CPU do runner, sem chave e sem cota).

    Serve para dois fins: quando o dono quer garantir que nenhuma API foi chamada, e para
    medir a qualidade do modelo local com pergunta de verdade.
    """
    pergunta = (pergunta or "").strip()
    if not pergunta:
        return "Me diga a pergunta: `!local: por que o céu é azul?`"
    try:
        import time as _t
        import motor_local as _ml
        if not _ml.disponivel():
            return ("O motor local não está pronto nesta execução "
                    f"(`{_ml.info()['motivo']}`). Ele é preparado pelo workflow do chat; "
                    "se a instalação falhou, o Chat segue com os motores da nuvem.")
        # Modelo pequeno é gerador de LINGUAGEM, não fonte de FATO: o 1.5B afirmou que a
        # pressão é menor ao nível do mar. Por isso os fatos da casa entram antes, e a
        # instrução proíbe completar número de cabeça.
        contexto = ""
        try:
            contexto = contexto_da_casa(pergunta)
        except Exception:
            pass
        pedido = (contexto + "\n\nPergunta do dono: " + pergunta) if contexto else pergunta
        sistema = SISTEMA_LOCAL_CMD
        t0 = _t.time()
        texto, motivo = _ml.responder(pedido, sistema)
        dur = _t.time() - t0
        if texto:
            # Mesma limpeza do caminho de último recurso: o modelo pequeno devolve o bloco de
            # contexto/instruções antes de responder. O que é citação curta, número ou data
            # continua; e se o dono pediu a citação, nada é removido.
            texto, avisos = C.tirar_eco_local(texto, pergunta=pergunta, system=sistema,
                                              contexto=contexto)
            if avisos:
                C.log("motor local (!local): " + "; ".join(sorted(set(avisos))))
        if texto:
            # Paridade com o caminho de último recurso: o `!local` também não executa nada e não
            # pede credencial. A guarda só reescreve quando tem o que remover, para não achatar o
            # formato da resposta à toa.
            _seguro, _avisos_guarda = C.guardar_resposta_local(texto)
            if _avisos_guarda:
                C.log("motor local (!local): " + "; ".join(sorted(set(_avisos_guarda))))
                texto = _seguro
        if not texto:
            return (f"O motor local não respondeu ({motivo})."
                    + (" Ele repetiu o contexto em vez de responder; nada foi publicado no lugar."
                       if motivo is None else ""))
        return f"{texto}\n\n---\n_(💻 motor local · {dur:.0f}s · sem chave, sem API, sem cota)_"
    except Exception as e:
        return f"⚠️ motor local falhou: `{str(e)[:160]}`"


def motores_cmd():
    """Mostra quais motores REALMENTE pensam, medidos pelo desafio — não por HTTP 200."""
    diag = C.ler_diagnostico()
    estados = diag.get("provedores", {})
    if not estados:
        return ("Nenhum teste ainda. Rode o workflow **motores** "
                "(Actions → *motores (teste de verdade)* → Run workflow) e eu mostro aqui.")
    ultimo = diag.get("ultimo_teste", {})
    vivos = [(k, v) for k, v in estados.items() if v.get("cerebro")]
    mortos = [(k, v) for k, v in estados.items() if v.get("cerebro") is False]
    linhas = ["**Motores — medidos pelo desafio** (conta verificável, não HTTP 200)", ""]
    if ultimo.get("quando"):
        linhas.append(f"Último teste: {str(ultimo['quando'])[:16].replace('T', ' ')}")
        linhas.append("")
    linhas.append(f"**Pensam: {len(vivos)}**")
    for k, v in sorted(vivos, key=lambda kv: kv[1].get("ms_ultimo") or 99999)[:10]:
        acertos = v.get("acertos_cerebro")
        testes = v.get("testes_cerebro")
        extra = f" · cérebro {acertos}/{testes}" if acertos is not None else ""
        linhas.append(f"- `{k}` — {v.get('ms_ultimo', '?')} ms{extra}")
    if mortos:
        linhas.append("")
        linhas.append(f"**Não pensam: {len(mortos)}**")
        for k, v in mortos[:10]:
            linhas.append(f"- `{k}` — {str(v.get('erro') or 'falhou')[:60]}")
    try:
        import motor_local as _ml
        _i = _ml.info()
        estado = "pronto" if _i["pronto"] else f"não pronto ({_i['motivo']})"
        linhas.append("")
        linhas.append(f"**Motor local (roda no próprio runner, sem cota): {estado}**")
        if _i["mb"]:
            linhas.append(f"- `{_i['arquivo']}` — {_i['mb']} MB · medido a 26 tok/s "
                          f"(~11 s para 300 tokens)")
        linhas.append("- entra quando todos os remotos falham; não substitui a conta, "
                      "que continua saindo de código")
    except Exception:
        pass
    linhas.append("")
    linhas.append("_Um motor só entra aqui se acertar a conta do desafio. Endpoint que devolve "
                  "texto fixo é reprovado, mesmo respondendo 200._")
    return "\n".join(linhas)


def pagos_cmd():
    """Mapa dos motores pagos (401) — o que uma chave do dono destrava."""
    try:
        pagos = json.loads(C.ler("MEMORIA/motores-pagos.json", "[]") or "[]")
    except Exception:
        pagos = []
    if not pagos:
        return ("**💳 Mapa de pagos:** ainda vazio — a próxima caçada registra os motores "
                "que deram 401 (pagos). O 2º strike seguido os aposenta do catálogo.")
    amostra = ", ".join("`" + p + "`" for p in pagos[:12])
    return (f"**💳 Mapa de pagos: {len(pagos)} motores** que existem mas exigem chave "
            f"(aposentados do catálogo no 2º strike para não desperdiçar sonda)." + chr(10) + chr(10)
            + f"Destraváveis com UMA chave grátis (llm7 token, Groq, Airforce): "
            + amostra + ("…" if len(pagos) > 12 else "") + chr(10) + chr(10)
            + "_Lista completa: `MEMORIA/motores-pagos.json` no repositório `agente`._")


# ------------------------------------------------------------- rede de segurança

RE_COMANDO_SOLTO = re.compile(r"^\s*(anotar|lembrar)\s*:\s*(.+)$", re.IGNORECASE | re.MULTILINE)


def executar_comandos_soltos(resposta):
    """Se o motor escreveu 'anotar: ...'/'lembrar: ...' como texto (em vez do marcador),
    executa de verdade e troca a linha pela confirmação. Nada se perde."""
    achados = RE_COMANDO_SOLTO.findall(resposta or "")
    if not achados:
        return resposta, []

    def trocar(m):
        verbo, conteudo = m.group(1).lower(), m.group(2).strip()
        conteudo = conteudo.strip("“”\"' “”")
        try:
            if verbo == "anotar":
                C.acrescentar_memoria(C.ARQ_ANOT, f"- **{C.agora().strftime('%d/%m/%Y %H:%M')}** — {conteudo}",
                                      titulo="# Anotações da memória (via chat)\n")
                C.registrar_evidencia("ANOTAR", conteudo, f"✅ Anotado em {C.ARQ_ANOT}")
                return f"✅ Anotado: “{conteudo[:200]}”"
            C.acrescentar_memoria(C.ARQ_LONGA, f"- ({C.agora().strftime('%d/%m/%Y')}) {conteudo}",
                                  titulo="# Memória longa — fatos e preferências\n")
            C.registrar_evidencia("LEMBRAR", conteudo, f"✅ Guardado em {C.ARQ_LONGA}")
            return f"✅ Guardei na memória longa: “{conteudo[:200]}”"
        except Exception as e:
            return f"⚠️ Não consegui guardar isso agora (`{str(e)[:120]}`)"

    usos = [f"{v.lower()}: {c.strip()[:50]}" for v, c in achados[:2]]
    return RE_COMANDO_SOLTO.sub(trocar, resposta), usos


# ------------------------------------------------- rede de segurança da memória

RE_PEDE_GUARDAR = [
    re.compile(r"\b(guarde?|salve?|anote?|registre?|memorize?|lembre(?:-se)?)\b[^?\n]{0,60}"
               r"\b(mem[óo]ria|guardar|anotar|lembrar|memorizar|registrar)\b", re.IGNORECASE),
    re.compile(r"\b(mem[óo]ria)\b[^?\n]{0,40}"
               r"\b(guarde?|salve?|anote?|registre?|memorize?|lembre(?:-se)?)\b", re.IGNORECASE),
    re.compile(r"\b(lembre(?:-se)?|anote|guarde|salve|registre|memorize)\b[^?\n]{0,15}?\bque\b", re.IGNORECASE),
]
RE_NAO_GUARDAR = re.compile(r"\b(n[ãa]o\s+(?:precisa|quero|guarde|salve|anote|registre|memorize|lembre)"
                            r"|esque[çc]a|esquece)\b", re.IGNORECASE)

def pede_guardar(texto):
    """Verdadeiro quando o dono claramente pediu para guardar algo."""
    if RE_NAO_GUARDAR.search(texto):
        return False
    return any(padrao.search(texto) for padrao in RE_PEDE_GUARDAR)


def guardar_direto(numero, texto, marca):
    """Pedido claro de guardar: grava sem depender do motor (rápido e sem risco de recusa)."""
    if not pede_guardar(texto) or len(texto) > 300 or "?" in texto:
        return False
    fato = extrair_fato(texto)
    e_anotacao = bool(re.search(r"\banot", texto, re.IGNORECASE))
    try:
        if e_anotacao:
            C.acrescentar_memoria(C.ARQ_ANOT, f"- **{C.agora().strftime('%d/%m/%Y %H:%M')}** — {fato}",
                                  titulo="# Anotações da memória (via chat)\n")
            confirmacao = f"✅ Anotado: “{fato[:200]}”"
        else:
            C.acrescentar_memoria(C.ARQ_LONGA, f"- ({C.agora().strftime('%d/%m/%Y')}) {fato}",
                                  titulo="# Memória longa — fatos e preferências\n")
            confirmacao = f"✅ Guardei na memória longa: “{fato[:200]}”"
    except Exception:
        return False
    extra = "_Guardei direto na memória, sem depender dos motores._"
    responder(numero, confirmacao, marca, extra=extra)
    C.registrar_conversa(numero, texto, confirmacao, "modo direto")
    C.registrar_diario(f"- **{C.agora().strftime('%d/%m %H:%M')}** — dono: {texto[:MAX_RESUMO].replace(chr(10), ' ')} "
                       f"→ eu: {confirmacao[:MAX_RESUMO].replace(chr(10), ' ')} (modo direto de memória)")
    return True



def extrair_fato(texto):
    """Tira o fato a guardar da mensagem do dono (aspas > depois dos ':' > depois de 'que')."""
    m = re.search(r"[“\"']([^”\"']{8,400})[”\"']", texto)
    if m:
        return m.group(1).strip(" .")
    m = re.search(r":\s*([^:]{8,400})$", texto, re.DOTALL)
    if m and not m.group(1).strip().lower().startswith("http"):
        return m.group(1).strip(" .")
    m = re.search(r"\bque\s+(.{8,400})$", texto, re.DOTALL | re.IGNORECASE)
    if m:
        return m.group(1).strip(" .")
    return texto.strip()[:400]


def garantir_memoria(texto_dono, resposta, usos):
    """Se o dono pediu para guardar e o motor não guardou (ou mentiu que guardou),
    a gravação acontece de verdade e a resposta recebe a confirmação."""
    if RE_NAO_GUARDAR.search(texto_dono):
        return resposta, usos
    if not any(padrao.search(texto_dono) for padrao in RE_PEDE_GUARDAR):
        return resposta, usos
    usos = usos or []
    ja_salvou = any(u.lower().startswith(("anotar", "lembrar")) for u in usos) \
        or "✅ Anotado" in resposta or "✅ Guardei" in resposta
    if ja_salvou:
        return resposta, usos
    fato = extrair_fato(texto_dono)
    e_anotacao = bool(re.search(r"\banot", texto_dono, re.IGNORECASE))
    try:
        if e_anotacao:
            C.acrescentar_memoria(C.ARQ_ANOT, f"- **{C.agora().strftime('%d/%m/%Y %H:%M')}** — {fato}",
                                  titulo="# Anotações da memória (via chat)\n")
            confirmacao = f"✅ Anotado: “{fato[:200]}”"
        else:
            C.acrescentar_memoria(C.ARQ_LONGA, f"- ({C.agora().strftime('%d/%m/%Y')}) {fato}",
                                  titulo="# Memória longa — fatos e preferências\n")
            confirmacao = f"✅ Guardei na memória longa: “{fato[:200]}”"
        return resposta.rstrip() + "\n\n" + confirmacao, usos + [f"memória (rede de segurança): {fato[:40]}"]
    except Exception as e:
        return resposta.rstrip() + f"\n\n⚠️ Tentei guardar na memória e falhou: `{str(e)[:120]}`", usos


# ------------------------------------------------------------------ modo direto

INTENCOES = [
    (r"\b(me avise|avise quando|avisa quando|quero ser avisado|me avisa)\b", "AVISAR", r"(.*)$"),
    (r"\b(me lembr\w+|cria?r? lembrete|lembrete)\b", "LEMBRETE", r"(.*)$"),
    (r"\b(vigiar|acompanhar a p[áa]gina|ficar de olho na p[áa]gina)\b", "VIGIAR", r"(https?://\S+)$"),
    (r"\b(meus avisos|avisos ativos|tem aviso|o que voc[êe] est[áa] vigiando)\b", "AVISOS", r"(.*)$"),
    (r"\b(meus lembretes|lembretes marcados)\b", "LEMBRETES", r"(.*)$"),
    (r"\b(clima|tempo|temperatura|vai chover|chover)\b", "CLIMA", r"(?:d[eoa]\s+)?([A-Za-zÀ-ÿ\s]{3,40})?$"),
    (r"\b(d[óo]lar|cota[çc][ãa]o|c[âa]mbio|euro|bitcoin)\b", "CAMBIO", r"(?:d[eoa]\s+)?(\w+)?$"),
    (r"\b(not[íi]cias?|manchetes?|o que est[áa] acontecendo)\b", "NOTICIAS", r"(.*)$"),
    (r"\b(que horas|horas? em|hora agora)\b", "HORA", r"(.*)$"),
    (r"\b(pesquis[ae]r?|buscar?|procur[ae]r? na internet)\b", "PESQUISAR", r"(.*)$"),
    (r"\b(verificar|checar|est[áa] no ar|site fora)\b", "VERIFICAR", r"(https?://\S+|\S+\.\w+.*)$"),
    (r"\b(cep)\b", "CEP", r"(\d{5}-?\d{3})"),
    (r"\b(feriado|feriados)\b", "FERIADOS", r"(\d{4})"),
    (r"\b(vers[ãa]o arquivada|arquivo do site|wayback|internet archive)\b", "ARQUIVO", r"(https?://\S+)$"),
    (r"\b(abr[ae]|ler|leia|veja|visite|confira)\b.*https?://", "ABRIR", r"(https?://\S+)$"),
    (r"\b(imagem|desenho|desenhar|figura)\b", "IMAGEM", r"(.*)$"),
    (r"\b(banco de dados|seus dados|seu banco|estat[íi]sticas|os n[úu]meros)\b", "DADOS", r"(.*)$"),
    (r"\b(mem[óo]ria|lembrar de|o que voc[êe] sabe)\b", "MEMORIA", r"(.*)$"),
    (r"\b(youtube|v[íi]deo)\b", "YOUTUBE", r"(https?://\S+)$"),
]


def modo_direto(texto):
    """Sem motor: entende pedidos comuns e responde com as ferramentas. Sempre devolve algo."""
    baixo = texto.lower()
    for padrao, ferramenta, extra_padrao in INTENCOES:
        if re.search(padrao, baixo):
            m = re.search(extra_padrao, texto.strip(), re.IGNORECASE)
            argumento = (m.group(1).strip() if m and m.group(1) else "")
            try:
                resultado = C.executar_ferramenta(ferramenta, argumento)
            except Exception as e:
                resultado = f"(a ferramenta {ferramenta} falhou: {str(e)[:100]})"
            return f"{resultado}\n\n_Meus motores gratuitos estão oscilando agora, mas isto eu consegui fazer com as minhas ferramentas._"
    return None


# ------------------------------------------------------------------ principal

def garantir_pendencia(numero, texto, marca):
    """Não anunciar persistência sem gravar ou conferir item já existente."""
    if C.fila_respostas_adicionar(numero, texto, marca):
        return
    if not any(i.get("numero") == numero and i.get("marca") == marca
               for i in C.fila_respostas_carregar()):
        raise RuntimeError("nao consegui persistir a pendencia")


def drenar_fila_respostas(orcamento_s=180):
    """Drena sem teto de contagem; confirma entrega e salva progresso por item.

    O prazo é entre tarefas: não interrompe chamada de motor já iniciada e não
    cria continuação automática nem transação entre GitHub e fila JSON.
    """
    inicio = time.monotonic()
    itens = C.fila_respostas_carregar()
    restantes = list(itens)
    import varrer
    revisao = varrer.revisao_historica()

    def retirar(item):
        novo = list(restantes)
        novo.remove(item)
        if not C.fila_respostas_salvar(novo):
            raise RuntimeError("fila: checkpoint nao confirmado")
        restantes[:] = novo

    for item in itens:
        if time.monotonic() - inicio >= orcamento_s:
            C.log("fila: prazo da rodada; pendências preservadas para próxima execução")
            return
        numero_p = item.get("numero")
        texto_p = item.get("texto")
        marca_p = item.get("marca")
        if not (numero_p and texto_p and marca_p):
            C.log("fila: item inválido preservado para revisão")
            continue
        if (numero_p,marca_p) in revisao or str(texto_p).startswith("<!--ensaio-retomada:isolado-->"):
            C.log("fila: origem histórica/ensaio preservada para revisão, sem executar")
            continue
        import operacao_leitura as O
        if O.eh_operacional(texto_p):
            import trabalhos
            with trabalhos.contexto_mensagem(numero_p,marca_p,texto_p):
                if responder_operacao_leitura(numero_p,texto_p,marca_p)==0:
                    restantes[:]=[i for i in restantes if i is not item]
            continue
        if ja_respondida(numero_p, marca_p):
            retirar(item)
            continue
        historico_p = C.historico_da_conversa(numero_p) + [{"role": "user", "content": texto_p}]
        import trabalhos
        with trabalhos.contexto_mensagem(numero_p, marca_p, texto_p):
            resposta_p, motor_p, _usos_p, _erro_p = C.responder_com_ferramentas(historico_p, numero_p)
            trabalho_p = trabalhos.recuperar_da_origem()
            if trabalho_p is not None:
                if trabalho_p['estado'] != 'entregue_para_revisao':
                    C.log('fila: trabalho incompleto preservado para retomada; avalio a próxima origem')
                    continue
                resposta_p = trabalhos.recibo(trabalho_p['id'])
        if resposta_p is None:
            C.log("fila: motores ainda fora do ar — mantenho a fila para a próxima execução")
            return
        responder(numero_p, resposta_p, marca_p,
                  extra="chequei a fila e respondi agora que os motores voltaram "
                        f"(motor {motor_p or 'modo direto'})")
        if not ja_respondida(numero_p, marca_p):
            raise RuntimeError("fila: entrega nao confirmada; pendencia preservada")
        retirar(item)
        try:
            C.registrar_conversa(numero_p, texto_p, resposta_p, motor_p or "modo direto")
            C.registrar_resposta_cache(texto_p, resposta_p, numero_p)
        except Exception as e:
            C.log(f"fila: entregue e salva; registro auxiliar falhou ({type(e).__name__})")


def atalho_serve(pergunta, resposta, rotulo):
    """O atalho responde à pergunta? — medido antes de publicar, nunca levanta.

    DEFEITO MEDIDO (31/10/2026, conversa #75): a pergunta foi "quantos jogos a casa tem
    publicados e qual é o próximo passo do roadmap?". Dois atalhos saíram na frente do motor,
    porque casam com uma palavra da frase:
      * `casa.pede_decisao` casa em "próximo passo"  → devolveu o relatório de retorno por post;
      * `dados.resposta_direta` casa em "quantos/publicados" → devolveu números de outro assunto.
    Nos dois casos: verdadeiro, rápido e fora da pergunta. Atalho que erra o assunto é pior que
    espera, então todo atalho passa por aqui; se não cobrir a pergunta, o motor responde.
    """
    if not (resposta or "").strip():
        return False
    if os.environ.get("REFORCO_RELEVANCIA", "1") == "0":
        return True
    try:
        import relevancia as _rel_a
        nota = _rel_a.cobre(pergunta, resposta)["nota"]
        if _rel_a.aproveitar_atalho(pergunta, resposta):
            C.log(f"relevância: atalho '{rotulo}' cobriu {nota:.0%} da pergunta — publicando")
            return True
        C.log(f"relevância: atalho '{rotulo}' cobriu {nota:.0%} da pergunta — deixei o motor "
              f"responder em vez de publicar assunto vizinho")
        return False
    except Exception as e:  # noqa: BLE001
        C.log(f"relevância do atalho '{rotulo}' não medida ({type(e).__name__}: {str(e)[:80]})")
        return True


def retomar_trabalho_da_mensagem(numero, texto, marca, registro):
    import trabalhos
    if registro['estado'] != 'entregue_para_revisao':
        historico = C.historico_da_conversa(numero) + [{"role": "user", "content": texto}]
        # montar_system injeta o estado observado da origem atual.
        C.responder_com_ferramentas(historico, numero)
        registro = trabalhos.recuperar_da_origem()
    if registro['estado'] == 'entregue_para_revisao':
        recibo = trabalhos.recibo(registro['id'])
        responder(numero, 'Recuperei o trabalho desta mensagem.\n\n'+recibo, marca)
        return 0
    garantir_pendencia(numero, texto, marca)
    responder(numero, f"O trabalho `{registro['id']}` continua em `{registro['estado']}`. "
              "As etapas e evidências estão salvas. Ainda não confirmo a entrega; a mensagem permanece pendente.",
              marca, pendente=True)
    return 1


def responder_operacao_leitura(numero,texto,marca):
    import operacao_leitura as O
    try:
        import planejamento_operacional as P
        recibo=O.executar(texto) if texto.lstrip().startswith(O.PREFIXO) else P.executar(texto)
        resposta="Conferência operacional concluída com fontes reais. Uma resposta anterior sem este recibo não comprovava a entrega.\n\n"+recibo+"\n\n"+O.marcador(marca)
        if not ja_respondida(numero,marca):responder(numero,resposta,marca)
        if not ja_respondida(numero,marca):raise RuntimeError('entrega nao confirmada')
        fila=C.fila_respostas_carregar();nova=[i for i in fila if not(i.get('numero')==numero and i.get('marca')==marca)]
        if len(nova)!=len(fila) and not C.fila_respostas_salvar(nova):raise RuntimeError('checkpoint de fila nao confirmado')
        return 0
    except Exception as e:
        C.log('leitura operacional: bloqueio verificavel ('+type(e).__name__+')')
        motivo='Pedido mistura leitura e alteração: nenhuma alteração foi executada; é necessária revisão do plano de ação.' if str(e)=='pedido_misto_leitura_e_alteracao_requer_revisao' else 'A leitura ou o plano não pôde ser confirmado; a origem permanece pendente para revisão.'
        garantir_pendencia(numero,texto,marca)
        responder(numero,motivo+' A origem e os checkpoints foram preservados; não há recibo novo confirmado. Nenhuma ação externa é autorizada por esta falha.',marca,pendente=True)
        return 1



def responder_autonomia(numero,texto,marca):
    import autonomia_reversivel as A
    try:
        if A.comando_controle(texto) is not None:
            responder(numero,A.controlar(texto),marca)
            return 0
        recibo=A.executar(texto)
        resposta="Execução interna concluída no escopo autorizado; resultado conferido tecnicamente e disponível para revisão.\n\n"+recibo+"\n\n<!--entrega-autonomia-verificada:"+marca+"-->"
        if not ja_respondida(numero,marca):responder(numero,resposta,marca)
        if not ja_respondida(numero,marca):raise RuntimeError('entrega não confirmada')
        fila=C.fila_respostas_carregar();nova=[i for i in fila if not(i.get('numero')==numero and i.get('marca')==marca)]
        if len(nova)!=len(fila) and not C.fila_respostas_salvar(nova):raise RuntimeError('fila não confirmada')
        return 0
    except A.Aguardar as e:
        garantir_pendencia(numero,texto,marca)
        responder(numero,str(e).replace('<!--','&lt;!--'),marca,pendente=True)
        return 0
    except A.Revisao as e:
        # Bloqueio é explícito, não é recibo de sucesso. Não repetir efeitos incertos.
        responder(numero,"**Não executei integralmente este objetivo. Revisão necessária:** "+str(e).replace('<!--','&lt;!--'),marca)
        fila=C.fila_respostas_carregar();nova=[i for i in fila if not(i.get('numero')==numero and i.get('marca')==marca)]
        if len(nova)!=len(fila):C.fila_respostas_salvar(nova)
        return 0

def principal():
    import trabalhos
    dados = do_evento()
    if not dados or not dados.get("numero"):
        C.log("evento ignorado")
        return 0
    with trabalhos.contexto_mensagem(dados["numero"], dados["marca"], dados["texto"],
                                     autoria=dados.get("autoria_confiavel") is True):
        return _principal_com_origem(dados)


def _log_inicio_modo_pensar():
    """Sinal operacional sem copiar pergunta ou conteúdo da conversa para stdout público."""
    C.log("modo pensar: solicitação iniciada")


def _principal_com_origem(dados):
    t_inicio = time.time()

    def segundos():
        return int(time.time() - t_inicio)

    def registrar_tempo():
        """Guarda quanto tempo a resposta levou (o banco mostra a velocidade típica)."""
        try:
            diag = C.ler_diagnostico()
            tempos = [x for x in (diag.get("tempos") or []) if isinstance(x, dict)][-49:]
            tempos.append({"quando": C.agora().isoformat(timespec="seconds"), "s": segundos()})
            diag["tempos"] = tempos
            C.salvar_diagnostico(diag)
        except Exception as e:
            C.log(f"tempo: não consegui registrar ({e})")

    numero, texto, marca, origem = dados["numero"], dados["texto"], dados["marca"], dados.get("origem", "?")
    # LOG PÚBLICO (o chat roda no repositório público): nada de número de conversa, marca de
    # mensagem nem conteúdo — só o agregado que serve para diagnóstico.
    C.log(f"origem: {origem} | caracteres: {len(texto)}")
    if not numero:
        return 0

    try:
        if origem == "reprocessamento":
            C.log(f"reprocessamento: ignoro a trava anti-duplicado de propósito (marca {marca})")
        elif ja_respondida(numero, marca):
            C.log(f"já respondida (marca {marca}) — ignorando para não duplicar")
            return 0

        import casa,autonomia_reversivel as A
        if A.comando_controle(texto) is not None:
            return responder_autonomia(numero,texto,marca)
        if casa.escopo_leitura_operacional():
            return responder_operacao_leitura(numero,texto,marca)

        import trabalhos
        trabalho_anterior = trabalhos.recuperar_da_origem()
        if A.eh_objetivo(texto) and (trabalho_anterior is None or A.tem_estado_da_origem()):
            return responder_autonomia(numero,texto,marca)
        if trabalho_anterior is not None:
            return retomar_trabalho_da_mensagem(numero, texto, marca, trabalho_anterior)

        baixo = texto.lower().strip()

        # EXATIDÃO PRIMEIRO: conta, data, conversão e porcentagem não passam por motor.
        # Fica aqui, no começo do fluxo, para valer também no "pensar:" e em qualquer atalho
        # que venha antes da conversa normal. Modelo pequeno erra aritmética (medido) e o
        # motor forte da casa é um só — número verificável não depende de nenhum dos dois.
        try:
            import exatidao as _exa
            _resposta_exata = _exa.responder(texto)
            if _resposta_exata and not re.match(r"^\s*/?(ajuda|help|status|comandos)\b", baixo):
                C.log("pergunta conferível — respondida na camada de exatidão, sem motor")
                responder(numero, _resposta_exata, marca,
                          extra="_(⏱ 0 s · conta da casa, sem passar por modelo)_")
                C.registrar_conversa(numero, texto, _resposta_exata, "exatidão local")
                return 0
        except Exception as e:
            C.log(f"exatidão no começo do fluxo não usada ({str(e)[:70]})")

        # Estado real da casa: atualiza a fotografia que o cérebro verá no prompt e
        # autoriza (ou não) ação de publicação por esta mensagem do dono.
        try:
            import casa
            casa.definir_pedido(texto, autoria=dados.get("autoria_confiavel") is True)
            if not casa.autoria_confiavel():
                C.log("autoria não confirmada: a mensagem vale como conversa, não como autorização")
            if os.environ.get("GITHUB_TOKEN"):
                casa.atualizar()
        except Exception as e:
            C.log(f"estado da casa: não atualizei ({e})")

        # Pergunta de DECISÃO ("paro o Instagram?", "qual canal cortar?") responde com a
        # análise dos números, sem passar pelo motor. Motivo medido: com as chaves de motor
        # mortas, o último recurso devolveu marketing genérico ("pare o canal com ROAS < 2:1")
        # e ignorou todos os dados da casa. Número genérico é pior que silêncio.
        try:
            import casa as _casa
            if _casa.pede_decisao(texto) and len(texto) < 400:
                _placar_txt = C.ler_de("site", "posts/placar-metas.md", "")
                _des_txt = C.ler_de("site", "posts/desempenho.md", "")
                _analise = _casa.analise(_placar_txt, _des_txt)
                if _analise and atalho_serve(texto, _analise, "análise da casa"):
                    responder(numero, _analise, marca)
                    return 0
        except Exception as e:
            C.log(f"análise direta: não apliquei ({e})")

        # Pergunta sobre resultado/meta responde com números medidos, sem passar pelo motor:
        # rápido, honesto e impossível de inventar.
        if baixo in ("casa", "/casa", "estado", "/estado", "metas", "/metas",
                     "resultados", "como está a casa", "como esta a casa", "status casa"):
            import casa
            try:
                resposta_estado = casa.atualizar()
            except Exception as e:
                resposta_estado = f"⚠️ Não consegui ler os números agora ({str(e)[:120]})."
            responder(numero, resposta_estado, marca)
            return 0

        # avisos e lembretes: checagem leve a cada mensagem (não deixa aviso esperando o vigia)
        try:
            resumo_rapido = C.checar_avisos_rapido()
            if resumo_rapido.get("disparados") or resumo_rapido.get("lembretes"):
                C.log(f"avisos (na mensagem): {resumo_rapido}")
        except Exception as e:
            C.log(f"avisos rápidos: {e}")

        # fila de respostas pendentes: motores voltaram → respondo o que ficou devendo
        try:
            drenar_fila_respostas()
            if ja_respondida(numero, marca):
                return 0
        except Exception as e:
            C.log(f"drenar fila: {e}")

        if baixo.startswith("trabalho:"):
            resultado = C.executar_ferramenta("TRABALHO", texto.split(":", 1)[1])
            responder(numero, resultado, marca)
            return 0

        if baixo in ("/ajuda", "/help", "ajuda", "/comandos") and len(texto) < 20:
            responder(numero, ajuda(), marca)
            return 0
        if baixo in ("/status", "status"):
            responder(numero, status(), marca)
            return 0
        if baixo in ("/ruim", "ficou ruim", "resposta ruim", "não gostei", "nao gostei"):
            responder(numero, C.marcar_ultima_resposta_ruim(numero), marca)
            return 0
        m = re.match(r"^/?piloto\s*:?\s*(ligar|desligar|status|on|off)?\s*$", texto, re.IGNORECASE)
        if m:
            responder(numero, C.ferramenta_piloto((m.group(1) or "status").lower()), marca)
            return 0
        m = re.match(r"^/?postar\s+agora\s*:?\s*(ceifalume|prancheta)\s*$", texto, re.IGNORECASE)
        if m:
            import piloto
            responder(numero, piloto.postar_agora(m.group(1).lower()), marca)
            return 0
        if re.match(r"^/?medir\s+(agora)?\s*:?\s*$", baixo):
            import piloto
            responder(numero, piloto.medir_e_resistrar_texto(), marca)
            return 0
        m = re.match(r"^/?pensar\s*:?\s+(.+)$", texto, re.IGNORECASE | re.DOTALL)
        if m:
            pergunta = m.group(1).strip()
            _log_inicio_modo_pensar()
            resposta_p, info = C.pensar_bem(pergunta, C.montar_system(numero))
            if resposta_p:
                responder(numero, resposta_p, marca, extra=f"🧠 modo pensar — {info}")
                try:
                    C.registrar_resposta_cache(pergunta, resposta_p, numero)
                except Exception:
                    pass
            else:
                responder(numero, "⚠️ Não consegui pensar agora: " + str(info), marca)
            return 0

        m = re.match(r"^/?(?:anotar)\s*:?\s+(.+)$", texto, re.IGNORECASE | re.DOTALL)
        if m:
            conteudo = m.group(1).strip()
            try:
                C.acrescentar_memoria(C.ARQ_ANOT, f"- **{C.agora().strftime('%d/%m/%Y %H:%M')}** — {conteudo}",
                                      titulo="# Anotações da memória (via chat)\n")
                responder(numero, f"✅ Anotado: “{conteudo[:200]}”", marca)
            except Exception as e:
                responder(numero, f"⚠️ Não consegui anotar agora: `{str(e)[:150]}`", marca)
            return 0

        m = re.match(r"^/?(?:lembrar)\s*:?\s+(.+)$", texto, re.IGNORECASE | re.DOTALL)
        if m:
            conteudo = m.group(1).strip()
            try:
                C.acrescentar_memoria(C.ARQ_LONGA, f"- ({C.agora().strftime('%d/%m/%Y')}) {conteudo}",
                                      titulo="# Memória longa — fatos e preferências\n")
                responder(numero, f"✅ Guardei na memória longa: “{conteudo[:200]}”", marca)
            except Exception as e:
                responder(numero, f"⚠️ Não consegui guardar agora: `{str(e)[:150]}`", marca)
            return 0

        comandos = (
            (r"^/?(?:avise|avisa|avisar)\s*(?:quando)?\s*:?\s*(.+)$", "🔔", "aviso", C.ferramenta_avisar),
            (r"^/?(?:avisos)\s*:?\s*(.*)$", "", "avisos", C.ferramenta_avisos),
            (r"^/?(?:aviso\s+teste|testar?\s+aviso|teste\s+de\s+aviso)\s*:?\s*$", "", "teste de aviso",
             lambda _a: C.ferramenta_aviso_teste()),
            (r"^/?(?:vigiar|vigia)\s*:?\s*(https?://\S+)$", "👁", "vigia de página", C.ferramenta_vigiar),
            (r"^/?(?:lembrete|me\s+lembre)\s*:?\s*(.+)$", "", "lembrete", C.ferramenta_lembrete),
            (r"^/?(?:lembretes)\s*:?\s*(.*)$", "", "lembretes", C.ferramenta_lembretes),
            (r"^/?apagar\s+(?:o\s+)?aviso\s*:?\s*(\d+|todos)$", "", "aviso",
             lambda a: C.ferramenta_avisos("apagar " + a)),
            (r"^/?apagar\s+(?:o\s+)?lembrete\s*:?\s*(\d+|todos)$", "", "lembrete",
             lambda a: C.ferramenta_lembretes("apagar " + a)),
            (r"^/?(?:pesquisar|buscar|search)\s*:?\s+(.+)$", "🌐", "busca", C._ferramenta_pesquisar),
            (r"^/?(?:abrir|ler)\s*:?\s+(https?://\S+)$", "📄", "página", C._ferramenta_abrir),
            (r"^/?(?:arquivo|wayback|archive)\s*:?\s+(https?://\S+)$", "", "arquivo", C.ferramenta_arquivo),
            (r"^/?(?:cep)\s*:?\s*(\d{5}-?\d{3})?$", "", "CEP", C.ferramenta_cep),
            (r"^/?(?:feriados?)\s*:?\s*(\d{4})?$", "", "feriados", C.ferramenta_feriados),
            (r"^/?(?:clima|tempo)\s*:?\s*(.*)$", "🌤", "clima", C.ferramenta_clima),
            (r"^/?(?:cambio|câmbio|cotacao|cotação|dolar|dólar)\s*:?\s*(.*)$", "💱", "cotação", C.ferramenta_cambio),
            (r"^/?(?:noticias|notícias)\s*:?\s*(.*)$", "📰", "notícias", C.ferramenta_noticias),
            (r"^/?(?:hora|horas)\s*:?\s*(.*)$", "🕐", "hora", C.ferramenta_hora),
            (r"^/?(?:youtube)\s*:?\s+(https?://\S+)$", "▶️", "vídeo", C.ferramenta_youtube),
            (r"^/?(?:imagem|desenhar|gerar imagem|desenho)\s*:?\s+(.+)$", "🎨", "imagem", C.ferramenta_imagem),
            (r"^/?(?:verificar|checar|cheque)\s*:?\s+(https?://\S+)$", "🔎", "verificação", C.ferramenta_verificar),
            (r"^/?(?:memoria|memória)\s*:?\s+(.+)$", "🧠", "memória", C.ferramenta_memoria),
            (r"^/?(?:dados|banco de dados)\s*:?\s*$", "", "banco de dados", lambda _a: C.ferramenta_dados_agora()),
            (r"^/?(?:banco\s+fresco|atualizar\s+banco|dados\s+agora)\s*:?\s*$", "🗄", "banco fresco", lambda _a: C.ferramenta_dados("")),
            (r"^/?(?:banco)\s*:?\s+(.+)$", "🗄", "banco de dados", C.buscar_no_banco),
            (r"^/?(?:placar|painel)\s*:?\s*$", "", "painel", lambda _a: C.ferramenta_placar()),
            (r"^/?(?:janelas|caçadas|cacas)\s*:?\s*$", "📊", "diário de janelas",
             lambda _a: janelas_cmd()),
            (r"^/?(?:cacar|caçar)\s*:?\s*$", "🏹", "caçada de motores", lambda _a: cacar_cmd()),
            (r"^/?(?:pagos|pagas)\s*:?\s*$", "💳", "mapa de pagos", lambda _a: pagos_cmd()),
            (r"^[!/]?(?:motores|motor|engines)\s*:?\s*$", "⚙️", "motores", lambda _a: motores_cmd()),
            (r"^[!/]?local\s*:?\s+(.+)$", "💻", "motor local", lambda a: local_cmd(a)),
            # --- ferramentas que JÁ EXISTIAM no código e estavam órfãs (nenhum comando as chamava) ---
            (r"^[!/]?(?:email|e-?mail|correio)\s*:?\s*(.+)$", "📧", "e-mail", C.ferramenta_email),
            (r"^[!/]?(?:caixa|inbox|entrada)\s*:?\s*(.*)$", "📥", "caixa de entrada", C.ferramenta_caixa),
            (r"^[!/]?(?:olhar|ver\s+imagem|descrever\s+imagem)\s*:?\s*(https?://\S+)$", "👁", "olhar", C.ferramenta_olhar),
            (r"^[!/]?(?:aprender|regra)\s*:?\s+(.+)$", "🎓", "aprender", C.ferramenta_aprender),
            (r"^[!/]?(?:traduzir|traduza|translate)\s*:?\s+(.+)$", "🌐", "traduzir", C.ferramenta_traduzir),
            (r"^[!/]?(?:cnpj)\s*:?\s*([\d./-]{14,20})$", "🏢", "CNPJ", C.ferramenta_cnpj),
            (r"^[!/]?(?:museu|censo)\s*:?\s*(.*)$", "🏛", "censo de motores", C._ferramenta_museu),
            (r"^[!/]?(?:testar\s+motor|motor\s+testar)\s*:?\s*(.+)$", "🧪", "testar motor", C._ferramenta_testar),
            (r"^[!/]?(?:plantar)\s*:?\s*(.+)$", "🌱", "plantar motor", C._ferramenta_plantar),
            (r"^[!/]?(?:espiar)\s*:?\s*(.+)$", "🔭", "espiar arquivo da casa", C._ferramenta_espiar),
            (r"^[!/]?(?:repo|arquivo\s+do\s+repo)\s*:?\s*([\w-]+/\S+)$", "📂", "arquivo de repositório", C._ferramenta_repo),
            (r"^[!/]?(?:acoes|ações|robos|robôs)\s*:?\s*(.*)$", "🤖", "saúde dos robôs", robos_cmd),
            (r"^[!/]?(?:ghbusca|github\s+busca|buscar\s+repo)\s*:?\s+(.+)$", "🐙", "busca no GitHub", C._ferramenta_ghsearch),
            (r"^/?(?:melhorias)\s*:?\s*$", "", "melhorias", lambda _a: C.ferramenta_melhorias()),
            (r"^/?(?:panorama|resumir)\s*:?\s*$", "", "panorama",
             lambda _a: C.resumir_memoria() if "resumir" in texto.lower() else C.ferramenta_panorama()),
        )
        for padrao, emoji, rotulo, funcao in comandos:
            m = re.match(padrao, texto, re.IGNORECASE | re.DOTALL)
            if m:
                argumento = (m.group(1) if m.groups() else "").strip()
                try:
                    resultado = funcao(argumento)
                except Exception as e:
                    resultado = f"⚠️ {rotulo} falhou: `{str(e)[:200]}`"
                responder(numero, (f"{emoji} {resultado}").strip(), marca)
                return 0

        # pedido claro de guardar memória → atende direto, sem motor
        if guardar_direto(numero, texto, marca):
            return 0

        # cache exato: mesma pergunta já respondida NESTA conversa → responde do próprio
        # arquivo, sem motor. Resposta de outra conversa NÃO serve de atalho: ela pode carregar
        # decisão de outro assunto (ver `comum._entrada_do_cache`).
        try:
            cache = C.cache_exato(texto, numero)
            procedencia = C.procedencia_do_cache(texto, numero) if cache else None
        except Exception:
            cache, procedencia = None, None
        # O cache também é atalho: se o que está guardado não responde à pergunta (foi resposta
        # errada de um dia ruim), ele não é reutilizado — o motor responde e sobrescreve a entrada.
        if cache and not atalho_serve(texto, cache, "cache exato"):
            cache = None
        if cache:
            quando = ((procedencia or {}).get("em") or "").strip()
            rodape_cache = ("_(🗄 do meu cache **desta conversa** — resposta de "
                            + (quando or "data não registrada")
                            + ". Se a decisão mudou depois disso, me diga que eu refaço.)_")
            responder(numero, cache + "\n\n---\n\n" + rodape_cache, marca)
            C.registrar_diario(f"- **{C.agora().strftime('%d/%m %H:%M')}** — dono: "
                               f"{texto[:MAX_RESUMO].replace(chr(10), ' ')} → CACHE EXATO")
            return 0

        # COMITÊ TOTAL: "modomaximo: pergunta" — TODOS os motores ao mesmo tempo + juiz
        if texto.lstrip().lower().startswith(("modomaximo:", "modo máximo:", "comite:", "comitê:")):
            pergunta_mm = texto.split(":", 1)[1].strip() or "diga ok"
            C.log("COMITÊ TOTAL: todos os motores em paralelo")
            try:
                txt_mm, desc_mm = C.comite_total(C.montar_system(numero), pergunta_mm)
            except Exception as e:
                txt_mm, desc_mm = None, f"comitê falhou: {str(e)[:100]}"
            if txt_mm:
                responder(numero, txt_mm + "\n\n---\n_(🏛 " + desc_mm + ")_", marca)
            else:
                responder(numero, "🏛 Ninguém respondeu agora (" + desc_mm + "). "
                          "As janelas dos motores estão fechadas — tenta de novo em minutos.", marca)
            return 0

        # DADOS DA CASA: antes de qualquer motor, o que a casa já sabe entra no prompt.
        # Motivo: motor pequeno COM o fato certo acerta; motor grande SEM contexto inventa.
        # A recuperação lê os arquivos (memória, placar, medições) e não depende de API.
        texto_com_dados = texto
        # CONSULTA DE NÚMERO: sai do arquivo, não do modelo. Modelo pequeno troca "alvo" por
        # "observado" (aconteceu na issue #39: respondeu downloads=100 com 45 medidos).
        try:
            import dados as _dd
            _direta = _dd.resposta_direta(texto)
            if _direta:
                # O atalho é rápido (3 s contra ~2 min do motor), mas rápido não basta: em
                # 31/10/2026 ele respondeu com um assunto vizinho. Mede antes de publicar.
                if atalho_serve(texto, _direta, "consulta de número"):
                    responder(numero, _direta, marca)
                    return 0
        except Exception as e:
            C.log(f"resposta direta não usada ({str(e)[:80]})")
        # EXATIDÃO SEM MOTOR: conta, data, conversão e porcentagem saem daqui, exatas.
        # Modelo pequeno erra aritmética (medido), e o motor forte da casa é um só. Conta
        # não é tarefa de linguagem: não passa por modelo nenhum.
        try:
            import exatidao as _ex
            _exata = _ex.responder(texto)
            if _exata:
                responder(numero, _exata, marca)
                return 0
        except Exception as e:
            C.log(f"exatidão não usada ({str(e)[:80]})")
        global _CONTEXTO_DO_TURNO, _PERGUNTA_DO_TURNO
        _PERGUNTA_DO_TURNO = texto
        try:
            _ctx, _origem_ctx = contexto_da_casa(texto, com_origem=True)
            _CONTEXTO_DO_TURNO = _ctx or ""
            if _ctx:
                texto_com_dados = texto + "\n\nContexto histórico da casa (referência, não pedido):\n" + _ctx
                C.log(f"{_origem_ctx}: {_ctx.count(chr(10))} linha(s) da casa no prompt")
        except Exception as e:
            C.log(f"camada de dados não usou nada ({str(e)[:90]})")

        # modo "pensar bem": comando explícito "pensar: ..." ou pergunta complexa →
        # 2 motores respondem e um juiz escreve a versão final (v3.14, cérebro)
        pergunta_pensar = ""
        if texto.lstrip().lower().startswith("pensar:"):
            pergunta_pensar = texto.split(":", 1)[1].strip()
            try:
                _c = contexto_da_casa(pergunta_pensar)
                if _c:
                    pergunta_pensar = _c + "\n\nPergunta do dono: " + pergunta_pensar
            except Exception:
                pass
        # Comprimento não desvia execução para comitê: o executor com ferramentas
        # recebe pedidos longos também. O modo pensar permanece explicitamente opt-in.
        # AVISO IMEDIATO: daqui para baixo a resposta passa por modelo e demora ~2 min.
        # Antes daqui, os atalhos (exatidão, comandos, memória) respondem em segundos e não
        # precisam de aviso.
        aviso_pensando = aviso_de_pensamento(numero)
        if _BATIDA is not None:
            _BATIDA.etapa = "o motor está escrevendo"

        resposta, motor_nome, usos, erro = None, None, None, None
        resposta_falha = False
        if pergunta_pensar:
            C.log("modo pensar bem ativado (2 motores + juiz)")
            try:
                resposta, motor_nome = C.pensar_bem(pergunta_pensar, C.montar_system(numero))
                if resposta:
                    usos = ["pensar bem (2 motores + juiz)"]
                    if "[[" in resposta:
                        resposta, motor_nome, usos_pb = pensar_bem_com_ferramentas(resposta, numero, motor_nome, pedido=texto)
                        usos += usos_pb
            except Exception as e:
                C.log(f"pensar bem falhou ({str(e)[:90]}) — cai para o fluxo normal")
                resposta = None

        # resposta com motor (o orquestrador escolhe o melhor para o tipo de pergunta)
        if resposta is None:
            categoria = C.categoria_da_pergunta(texto)
            preferido = C.escolher_motor(categoria)
            if preferido:
                C.log(f"orquestrador: categoria '{categoria}' → motor preferido '{preferido}'")
            historico = C.historico_da_conversa(numero) + [{"role": "user", "content": texto_com_dados}]
            _preciso = False
            try:
                import exatidao as _exp
                _preciso = _exp.precisa_exatidao(texto)
                if _preciso:
                    C.log("pergunta exige exatidão — usando a ordem medida no desafio")
            except Exception:
                _preciso = False
            resposta, motor_nome, usos, erro = C.responder_com_ferramentas(
                historico, numero, preferir=preferido, preciso=_preciso)

            if resposta is None:
                resposta = modo_direto(texto)

        # self-refine: resposta muito curta para pergunta longa → tenta outro motor
        if resposta and len(resposta.strip()) < 40 and len(texto.strip()) > 100:
            C.log("resposta muito curta — tentando de novo com outro motor")
            try:
                outra, motor_outro, _e = C.chamar_llm(
                    [{"role": "user", "content": texto}], C.montar_system(numero), excluir=(motor_nome,))
                if outra and len(outra.strip()) > len(resposta.strip()):
                    resposta, motor_nome = outra, motor_outro
            except Exception as e:
                C.log(f"self-refine: {e}")

        if not resposta:
            # NUNCA mais silêncio: falla com honestidade (a marca só grava COM resposta).
            # A frase vem de comum.mensagem_de_falha: recusa por política NÃO pode ser contada
            # como "janelas fechadas, tente de novo" — seria mentir sobre o motivo.
            resposta = C.mensagem_de_falha(erro)
            motor_nome = None
            resposta_falha = True

        if resposta and pergunta_pensar == "":
            # CONFERÊNCIA DE NÚMERO: quando a pergunta pede conta, o número do modelo é
            # conferido contra a conta exata. Se divergir, vale a conta — é o que impede
            # o motor fraco (que assume quando o forte cai) de inventar aritmética.
            try:
                import exatidao as _exc
                _ok, _corrigida = _exc.conferir(texto, resposta)
                if not _ok:
                    C.log(f"número do motor ({motor_nome}) não bateu com a conta — corrigido")
                    resposta = _corrigida
                    motor_nome = f"{motor_nome or 'motor'} → conferido pela casa"
            except Exception as e:
                C.log(f"conferência de número não usada ({str(e)[:70]})")

        # CONSENSO em pergunta aberta: se quem respondeu não é motor de confiança (ou a
        # pergunta é aberta e a resposta veio de reserva), a casa pergunta a mais de um e
        # fica com a que a maioria sustenta. Antes, o primeiro a responder respondia.
        if resposta and not resposta_falha and pergunta_pensar == "":
            try:
                import confianca as _cfc
                _nota_quem = _cfc.nota_do_motor(motor_nome)
                if _nota_quem is not None and _nota_quem < _cfc.NOTA_BAIXA and len(texto) < 400:
                    C.log(f"resposta veio de motor de nota baixa ({_nota_quem}/8) — abrindo consenso")
                    _cons = _cfc.consenso(texto, C.montar_system(numero))
                    if _cons.get("resposta"):
                        resposta = _cons["resposta"]
                        motor_nome = _cons["motor"]
                        C.log(f"consenso: {_cons['votos']} de {_cons['tentativas']} "
                              f"sustentam {_cons['motor']}")
                        if _cons.get("incerta"):
                            resposta += ("\n\n⚠️ _Nenhum motor confirmou esta resposta: "
                                         f"perguntei a {_cons['tentativas']} e eles divergiram._")
            except Exception as e:
                C.log(f"consenso não usado ({str(e)[:80]})")

        if resposta and not resposta_falha and pergunta_pensar == "":
            # RESPOSTA ABERTA também é auditada: nota do motor, sinais de risco (promessa de
            # ação que não foi feita, resposta vazia) e segunda opinião quando há dúvida.
            # Sem isso, o motor fraco respondia conversa aberta sem ninguém saber que era ele.
            try:
                import confianca as _cf
                _antes = motor_nome
                resposta, motor_nome, _aval = _cf.melhor_resposta(
                    texto, resposta, motor_nome, C.montar_system(numero))
                if _aval.get("confianca") == "baixa":
                    C.log(f"resposta de confiança baixa ({'; '.join(_aval.get('motivos') or [])[:120]})")
                if _aval.get("motivos"):
                    resposta = resposta + _cf.aviso(_aval)
                elif motor_nome != _antes:
                    C.log(f"resposta trocada: {_antes} → {motor_nome} (nota melhor)")
            except Exception as e:
                C.log(f"confiança não usada ({str(e)[:80]})")

        # ---------------------------------------------------------------- resposta x pergunta
        # DEFEITO MEDIDO (31/10/2026): perguntei "quantos jogos a casa tem publicados e qual o
        # próximo passo do roadmap?" e voltou um relatório de retorno por tipo de post — números
        # verdadeiros, assunto errado, e nada no caminho percebeu. Aqui a cobertura é medida
        # (relevancia.cobre) e, quando a resposta mudou de assunto, o motor tem UMA segunda
        # chance com a pergunta explícita; fica a candidata que cobre mais.
        if resposta and os.environ.get("REFORCO_RELEVANCIA", "1") != "0":
            try:
                import relevancia as _rel
                _nota = _rel.cobre(texto, resposta)["nota"]
                if _rel.fora_do_assunto(texto, resposta):
                    C.log(f"relevância: resposta cobriu {_nota:.0%} da pergunta — pedindo de novo")
                    if _BATIDA is not None:
                        _BATIDA.etapa = "conferindo se a resposta responde à pergunta"
                    _historico2 = C.historico_da_conversa(numero) + [
                        {"role": "user", "content": texto + "\n\n" + _rel.reforco(texto)}]
                    _outra, _motor2, _usos2, _erro2 = C.responder_com_ferramentas(
                        _historico2, numero, preferir=motor_nome)
                    # Ferramentas executadas têm efeitos reais mesmo se o texto
                    # candidato não vencer a comparação de relevância.
                    usos = list(dict.fromkeys((usos or []) + (_usos2 or [])))
                    if _outra:
                        _escolhida, _rotulo, _aval = _rel.melhor(
                            texto, [(resposta, "primeira"), (_outra, "reforçada")])
                        if _escolhida == _outra:
                            C.log(f"relevância: adotei a resposta reforçada "
                                  f"({_nota:.0%} → {_aval['nota']:.0%})")
                            resposta = _outra
                            motor_nome = _motor2 or motor_nome
                            usos = (usos or []) + ["segunda tentativa por relevância"]
                        else:
                            C.log(f"relevância: mantive a primeira "
                                  f"({_nota:.0%} vs {_aval['nota']:.0%})")
                else:
                    C.log(f"relevância: resposta cobriu {_nota:.0%} da pergunta")
            except Exception as e:  # noqa: BLE001
                C.log(f"relevância: não apliquei ({type(e).__name__}: {str(e)[:90]})")

        if resposta:
            resposta, usos_extras = executar_comandos_soltos(resposta)
            if usos_extras:
                usos = (usos or []) + usos_extras
            resposta, usos = garantir_memoria(texto, resposta, usos)
            trabalho_atual = trabalhos.recuperar_da_origem()
            if trabalho_atual is not None:
                if trabalho_atual['estado'] != 'entregue_para_revisao':
                    resposta_falha = True
                    resposta = (f"Trabalho `{trabalho_atual['id']}` salvo em `{trabalho_atual['estado']}`, "
                                "mas ainda não entregue. Etapas e evidências preservadas para a próxima tentativa.")
                else:
                    usos = list(dict.fromkeys((usos or []) + ["recibo-trabalho:"+trabalho_atual['id']]))
            resposta = C.anexar_recibos_trabalho(resposta, usos)
            _rotulo_motor = motor_nome or 'modo direto, sem motor'
            try:
                import confianca as _cfr
                _n = _cfr.nota_do_motor(motor_nome)
                if _n is not None and _n < _cfr.NOTA_BAIXA:
                    _rotulo_motor += f" ⚠️ reserva, nota {_n}/8"
            except Exception:
                pass
            rodape = f"_(⏱ {segundos()} s · {_rotulo_motor}"
            if usos:
                rodape += " · usei: " + "; ".join(usos)
            rodape += ")_"
            if resposta_falha:
                garantir_pendencia(numero, texto, marca)
            responder(numero, resposta, marca, extra=rodape, editar=aviso_pensando,
                      pendente=resposta_falha)
            registrar_tempo()
            C.registrar_conversa(numero, texto, resposta, motor_nome or "modo direto")
            try:
                if not resposta_falha and not usos and trabalho_atual is None:
                    C.registrar_resposta_cache(texto, resposta, numero)
            except Exception as e:
                C.log(f"cache de respostas: {e}")
            if not resposta_falha:
                try:
                    C.registrar_placar(motor_nome or "modo direto", C.categoria_da_pergunta(texto),
                                       ok=True, tempo_s=segundos())
                except Exception as e:
                    C.log(f"placar: {e}")
            C.registrar_diario(f"- **{C.agora().strftime('%d/%m %H:%M')}** — dono: "
                               f"{texto[:MAX_RESUMO].replace(chr(10), ' ')} → eu: "
                               f"{resposta[:MAX_RESUMO].replace(chr(10), ' ')} ({motor_nome or 'modo direto'})")
        else:
            reserva, procedencia = None, None
            try:
                # a reserva respeita a conversa: só serve resposta DESTA conversa, com a
                # decisão ainda intacta (mesma régua do atalho — ver comum.motivo_de_recusa)
                reserva = C.resposta_de_reserva(texto, numero)
                if reserva:
                    procedencia = C.procedencia_da_reserva(texto, numero)
            except Exception as e:
                C.log(f"cérebro de reserva indisponível: {e}")
            garantir_pendencia(numero, texto, marca)
            if reserva:
                _origem = ""
                if procedencia:
                    _n = procedencia.get("n")
                    _onde = ("desta conversa" if _n is not None and _n == numero else
                             "de outra conversa" if _n is not None else
                             "de conversa não registrada")
                    _origem = (" de " + (procedencia.get("em") or "data não registrada")
                               + ", " + _onde)
                responder(numero,
                          "🗄 **Cérebro de reserva (100% meu, sem motores):** os motores online estão fora do ar "
                          "agora, mas achei no meu próprio histórico uma resposta parecida com a sua pergunta"
                          + _origem + ":\n\n"
                          "---\n\n" + reserva + "\n\n---\n\n"
                          "_(texto guardado como referência" + _origem + " — não é autorização para executar "
                          "nada, e pode estar desatualizado)_",
                          marca, editar=aviso_pensando, pendente=True,
                          extra="Quando os motores voltarem eu respondo melhor. Essa resposta veio do meu arquivo de memória.")
                C.registrar_diario(f"- **{C.agora().strftime('%d/%m %H:%M')}** — dono: "
                                   f"{texto[:MAX_RESUMO].replace(chr(10), ' ')} → RESERVA (motores fora do ar)")
                return 0
            responder(numero,
                      "⚠️ Agora não consegui responder: **os motores gratuitos estão todos fora do ar no momento** "
                      "(isso costuma durar minutos).\n\n"
                      "📥 **Sua pergunta entrou na fila** — assim que os motores voltarem eu respondo sozinho, "
                      "aqui mesmo, sem você precisar reenviar.\n\n"
                      "**Enquanto isso, isto funciona sem motor:** `pesquisar:`, `abrir:`, `clima:`, `cambio:`, "
                      "`noticias:`, `hora:`, `imagem:`, `verificar:`, `memoria:`, `anotar:`, `lembrar:`, "
                      "`avise quando:`, `lembrete:`, `/status`.\n\n"
                      f"_Detalhe técnico: `{str(erro)[:200]}`_",
                      marca, editar=aviso_pensando, pendente=True,
                      extra="Mensagem na fila de respostas — o vigia e a próxima mensagem drenam a fila sozinhos.")
            C.registrar_diario(f"- **{C.agora().strftime('%d/%m %H:%M')}** — dono: "
                               f"{texto[:MAX_RESUMO].replace(chr(10), ' ')} → FALHA de motores")
        return 0

    except Exception as e:
        C.log(f"erro inesperado: {e!r}")
        try:
            C.comentar(numero, f"{C.ASSINATURA}\n\n⚠️ Tive um erro interno inesperado: `{str(e)[:300]}`\n\n"
                               f"Vou reprocessar essa mensagem automaticamente.\n\n{MARCA_ABERTURA}erro:{marca}-->")
        except Exception as e2:
            C.log(f"nem o aviso de erro consegui postar: {e2!r}")
        return 0


if __name__ == "__main__":
    sys.exit(principal())

