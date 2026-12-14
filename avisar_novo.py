"""Liga o gatilho: mensagem nova do dono → aviso → run do chat.

O QUE FALTAVA (medido em 12/12/2026): `avisar_chat.py` sabia mandar o evento `mensagem`, mas
ninguém o chamava quando chegava mensagem. O repositório privado não pode hospedar esse chamador
(agendamentos desligados por cobrança desde 31/10/2026), então a ligação mora aqui: este script
**lê a mensagem já registrada** no repositório das conversas e, se for do dono e nova, pede um run
do `chat.yml`.

DESENHO CONTRA PERDA E CONTRA REPETIÇÃO (13/12/2026)
----------------------------------------------------
Duas coisas podem dar errado quando se liga um aviso por fora do chat: a mensagem se perder em
silêncio, ou o mesmo pedido sair duas vezes e o chat responder duas vezes. O desenho trata as duas:

1. **Sem limite por tempo.** A regra é `id > ultimo_id`, não "mais recente que 24 h". Se o relógio
   do GitHub ficar dias sem rodar, a mensagem continua elegível — nada é descartado porque
   envelheceu. O teto de 24 h vale **só no primeiro run** (quando ainda não há marca d'água), para
   não acordar o chat por causa do acervo antigo; o que ficar de fora é contado no log e continua
   pendente para o cron do chat.
2. **Reserva antes do disparo.** Antes de pedir o run, grava-se `pendente` no estado com escrita
   condicional (sha). Só uma verificação vence; a outra vê `conflito` e não faz nada. É o que
   impede duas verificações simultâneas de dispararem o mesmo pedido.
3. **Reconciliação depois.** Se o processo morrer entre o dispatch aceito e a gravação final, o
   estado fica com `pendente`. O tique seguinte **não dispara de novo**: pergunta à API se existe
   run `repository_dispatch` do chat criado depois da reserva. Existe ⇒ confirma e fecha a marca;
   não existe ⇒ o pedido não saiu, e aí sim dispara.
4. **O receptor deduplica por marca, mas não "nunca duplica".** `varrer.pendentes()` só considera
   pendente a mensagem cuja marca (`<!--resp:c<id>-->`) ainda não aparece nas respostas. Isso protege
   repetição **sequencial**; não protege duas execuções simultâneas (a trava aí é o
   `concurrency` do workflow) nem o caso de a escrita aceita não aparecer na leitura seguinte, nem
   resposta publicada sem marca. Os três limites estão testados em `teste-aviso-de-mensagem.py`.
5. **404 de arquivo ausente ≠ falta de acesso.** Arquivo de estado inexistente é marca zero
   (legítimo, primeiro run). 403/401/5xx/estado corrompido é **não sei**: o script não decide, não
   avisa e diz isso no log. Tratar falta de acesso como marca zero é justamente o que faria repetir
   avisos antigos.

O que **não** é garantido (limite conhecido): se o dispatch sair, o run do chat for criado e depois
apagado, e a reconciliação não encontrar o run, o pedido será repetido — sem resposta dupla, por
causa do item 4, mas com um run a mais. E a cadência do relógio do GitHub não é garantida: medido
em 12–13/12/2026, `schedule` de 5 min pode simplesmente não acontecer por horas.

Uso:
    python3 avisar_novo.py            # simula: diz o que faria, não envia
    python3 avisar_novo.py --enviar   # lê, decide e (se couber) dispara o repository_dispatch
"""
import base64
import datetime
import json
import os
import sys

import avisar_chat as A
import comum as C

ARQ_ESTADO = "MEMORIA/aviso-chat.json"
# Teto de tempo só para o primeiro run (sem marca d'água). Depois disso a regra é por id.
JANELA_INICIAL_HORAS = float(os.environ.get("AVISO_JANELA_HORAS", "24"))
# Margem para trás no `since`: uma mensagem escrita entre a leitura e a gravação tem `created_at`
# anterior a `quando` e id acima do alvo. Sem folga, ela nunca apareceria numa leitura futura —
# perda silenciosa. A repetição é inofensiva: quem decide é `id > ultimo_id`.
MARGEM_LEITURA_MINUTOS = float(os.environ.get("AVISO_MARGEM_MIN", "15"))
# Lacuna a partir da qual o log avisa que o relógio ficou parado (não muda a decisão).
LACUNA_ALERTA_HORAS = float(os.environ.get("AVISO_LACUNA_HORAS", "6"))
MAX_LEITURA = 100
MAX_PAGINAS = 3
MAX_CONVERSAS = 3
# Tempo mínimo entre a reserva e a pergunta "o run saiu?", para não decidir no calor do momento.
GRACA_SEGUNDOS = float(os.environ.get("AVISO_GRACA_S", "120"))
# Tolerância de relógio entre a reserva local e o `created_at` que a API devolve.
FOLGA_SEGUNDOS = 60
RUNS_POR_LEITURA = 20
MARCA_CASA = ("<!--robo:", "<!--resp:")


def _agora():
    return datetime.datetime.now(datetime.timezone.utc)


def _iso(momento):
    return momento.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _instante(texto):
    """ISO da API → datetime UTC. Devolve None quando não dá para ler."""
    try:
        return datetime.datetime.fromisoformat(str(texto).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


_REGRA_DO_CONSUMIDOR = None


def _regra_do_consumidor():
    """A classificação de fala da casa que o PRÓPRIO chat usa (`varrer._do_robo`).

    Medido em 13/12/2026: um turno autônomo antigo (`🌅 **Turno autônomo …`, publicado com o login
    do dono e **sem** a marca invisível) passaria pelo filtro local e acordaria o chat para nada.
    Import preguiçoso: se o módulo do consumidor não estiver disponível, vale a regra local.
    """
    global _REGRA_DO_CONSUMIDOR
    if _REGRA_DO_CONSUMIDOR is None:
        try:
            import varrer as V
            _REGRA_DO_CONSUMIDOR = getattr(V, "_do_robo", False)
        except Exception:  # noqa: BLE001
            _REGRA_DO_CONSUMIDOR = False
    return _REGRA_DO_CONSUMIDOR


def da_casa(corpo):
    """Fala da própria casa (robô publicando com o mesmo login do dono) não é mensagem."""
    texto = (corpo or "").lstrip()
    if (texto.startswith("🤖") or C.MARCA_DO_ROBO in texto
            or any(m in texto for m in MARCA_CASA)):
        return True
    regra = _regra_do_consumidor()
    if callable(regra):
        try:
            return bool(regra(corpo))
        except Exception:  # noqa: BLE001
            return False
    return False


def _do_dono(usuario):
    usuario = usuario or {}
    return usuario.get("login") == C.DONO_GITHUB and usuario.get("type") != "Bot"


def conversa_de(comentario):
    """Número da conversa a que o comentário pertence (`.../issues/17` → 17)."""
    texto = str((comentario or {}).get("issue_url") or "")
    if "/pull/" in texto:
        return None
    try:
        return int(texto.rstrip("/").rsplit("/", 1)[1])
    except (IndexError, ValueError):
        return None


def elegivel(comentario, desde_id=0, agora=None, janela_horas=None, abertas=None):
    """Mensagem que merece acordar o chat: do dono, não é fala da casa, é nova — e, se houver
    `abertas`, pertence a uma conversa que o chat realmente varre (issue aberta)."""
    agora = agora or _agora()
    try:
        ident = int((comentario or {}).get("id") or 0)
    except (TypeError, ValueError):
        return False
    if ident <= int(desde_id or 0):
        return False
    if not _do_dono((comentario or {}).get("user")):
        return False
    if conversa_de(comentario) is None:
        return False                       # comentário de pull request
    if abertas is not None and conversa_de(comentario) not in abertas:
        return False                       # conversa fechada: o chat não a varre
    if not str((comentario or {}).get("body") or "").strip():
        return False                       # abertura vazia não é pedido
    if da_casa((comentario or {}).get("body")):
        return False
    if not janela_horas:
        return True
    instante = _instante((comentario or {}).get("created_at"))
    if instante is None:
        return False
    return (agora - instante).total_seconds() <= janela_horas * 3600


def decidir(comentarios, estado, chat_ocupado=False, agora=None, abertas=None,
            janela_horas=None):
    """Devolve (acao, motivo, novos). `acao` é "avisar" ou "nada"."""
    if chat_ocupado:
        return "nada", "chat_ja_na_fila", []
    desde = int((estado or {}).get("ultimo_id") or 0)
    novos = [c for c in (comentarios or [])
             if elegivel(c, desde, agora, janela_horas, abertas)]
    if not novos:
        return "nada", "nenhuma_mensagem_nova", []
    novos.sort(key=lambda c: int(c.get("id") or 0))
    return "avisar", "mensagem_nova", novos


MARCA_ENSAIO_ISOLADO = "<!--ensaio-retomada:isolado-->"


def elegivel_issue(issue, desde_id=0, agora=None, janela_horas=None, respondida="nao"):
    """Issue NOVA que merece acordar o chat.

    Regras, todas fechadas:
      * aberta (campo `state`, quando vem) e não é pull request;
      * `id` acima da marca d'água **de issue** (espaço próprio, separado do de comentário);
      * autor é o dono (`_do_dono`) — terceiro e bot ficam de fora, mesmo escrevendo igual;
      * corpo não vazio, não é fala da casa (`da_casa`) e não é o ensaio isolado;
      * não respondida: `respondida="sim"` exclui; `"nao_sei"` também exclui (não repetir às cegas).
    A janela inicial existe só para o primeiro run, igual aos comentários.
    """
    item = issue or {}
    if not isinstance(item, dict) or item.get("pull_request"):
        return False
    try:
        ident = int(item.get("id") or 0)
    except (TypeError, ValueError):
        return False
    if ident <= int(desde_id or 0):
        return False
    if str(item.get("state") or "open").lower() != "open":
        return False
    if not _do_dono(item.get("user")):
        return False
    corpo = str(item.get("body") or "")
    if not corpo.strip() or corpo.startswith(MARCA_ENSAIO_ISOLADO):
        return False
    if da_casa(corpo):
        return False
    if respondida != "nao":
        return False
    if not janela_horas:
        return True
    instante = _instante(item.get("created_at"))
    if instante is None:
        return False
    return ((agora or _agora()) - instante).total_seconds() <= janela_horas * 3600


def decidir_issues(issues, estado, chat_ocupado=False, agora=None, respondidas=None,
                   janela_horas=None):
    """Devolve (acao, motivo, novos) para issues novas — no mesmo formato de `decidir`.

    TRAVA DE ATIVAÇÃO: enquanto `ultimo_issue_id` for `None` (estado de antes desta ampliação),
    esta função **não avisa nada** — quem fixa o ponto de partida é `verificar()`, semeando com o
    maior id já existente. É o que impede a estreia de disparar um run em cima do acervo antigo.
    """
    if chat_ocupado:
        return "nada", "chat_ja_na_fila", []
    if estado.get("ultimo_issue_id") is None:
        return "nada", "marca_de_issue_ainda_nao_fixada", []
    desde = int(estado.get("ultimo_issue_id") or 0)
    novos = [i for i in (issues or [])
             if elegivel_issue(i, desde, agora, janela_horas,
                               (respondidas or {}).get(int(i.get("number") or 0), "nao"))]
    if not novos:
        return "nada", "nenhuma_issue_nova", []
    novos.sort(key=lambda i: int(i.get("id") or 0))
    return "avisar", "issue_nova", novos


# ------------------------------------------------------------------ estado (marca d'água)

def _resumo(erro, limite=80):
    return C.sem_segredo(str(erro), limite)


def acesso_ao_repositorio(gh=None):
    """Prova que o token vê o repositório E a pasta da memória, no ref certo.

    POR QUE: a API responde **404** tanto para "arquivo não existe" quanto para "repositório
    invisível para este token". Tratar 404 isolado como "marca ausente" transformaria falta de
    acesso em primeiro run — e primeiro run pode disparar aviso em cima de acervo antigo. Aqui a
    ausência só é aceita depois de duas provas: o repositório responde com o nome esperado e a
    listagem de `MEMORIA` abre.

    Devolve (True, ref, {nome: sha}) ou (False, motivo, None).
    """
    gh = gh or C.gh
    try:
        repo = gh("GET", f"/repos/{C.REPO}")
    except Exception as e:  # noqa: BLE001
        return False, "repositorio_" + _resumo(e), None
    if not isinstance(repo, dict) or \
            str(repo.get("full_name") or "").strip().lower() != C.REPO.strip().lower():
        return False, "repositorio_inesperado", None
    ref = str(repo.get("default_branch") or "main")
    try:
        pasta = gh("GET", f"/repos/{C.REPO}/contents/MEMORIA?ref={ref}")
    except Exception as e:  # noqa: BLE001
        return False, "pasta_memoria_" + _resumo(e), None
    if not isinstance(pasta, list):
        return False, "pasta_memoria_ilegivel", None
    nomes = {str(item.get("name")): item.get("sha") for item in pasta if isinstance(item, dict)}
    return True, ref, nomes


def ler_estado(gh=None):
    """Lê a marca d'água e diz o que aconteceu: ("ok" | "ausente" | "sem_acesso").

    A ordem é deliberada: **primeiro** acesso (repositório + pasta), **depois** o arquivo.
    404 só vira "ausente" quando a listagem da pasta, lida com o mesmo token e o mesmo ref, não
    traz o arquivo. Qualquer outra coisa é "não sei" — e "não sei" nunca vira marca zero.
    """
    gh = gh or C.gh
    # `ultimo_issue_id` é SEPARADO de `ultimo_id` de propósito: id de issue e id de comentário são
    # sequências independentes. `None` = nunca semeado (estado antigo, anterior a esta ampliação).
    vazio = {"ultimo_id": 0, "ultimo_issue_id": None, "quando": "", "pendente": None,
             "verificado": ""}
    nome = ARQ_ESTADO.rsplit("/", 1)[-1]
    ok, ref, listados = acesso_ao_repositorio(gh)
    if not ok:
        return None, "sem_acesso:" + str(ref), None
    try:
        info = gh("GET", f"/repos/{C.REPO}/contents/{ARQ_ESTADO}?ref={ref}")
    except Exception as e:  # noqa: BLE001
        texto = str(e)
        if "404" in texto:
            if nome in listados:
                # a pasta lista o arquivo e o GET não abre: não é ausência, é leitura que falhou
                return None, "sem_acesso:404_com_arquivo_listado", None
            return dict(vazio), "ausente", None
        return None, "sem_acesso:arquivo_" + _resumo(texto), None
    if not isinstance(info, dict) or not info.get("content"):
        return None, "sem_acesso:conteudo_ilegivel", (info or {}).get("sha")
    try:
        dados = json.loads(base64.b64decode(info["content"]).decode("utf-8"))
    except (ValueError, TypeError, KeyError):
        return None, "sem_acesso:estado_corrompido", info.get("sha")
    if not isinstance(dados, dict):
        return None, "sem_acesso:estado_corrompido", info.get("sha")
    pendente = dados.get("pendente")
    bruto_issue = dados.get("ultimo_issue_id", None)
    try:
        ultimo_issue = None if bruto_issue is None else int(bruto_issue)
    except (TypeError, ValueError):
        ultimo_issue = None
    return ({"ultimo_id": int(dados.get("ultimo_id") or 0),
             "ultimo_issue_id": ultimo_issue,
             "quando": str(dados.get("quando") or ""),
             "pendente": pendente if isinstance(pendente, dict) else None,
             "verificado": str(dados.get("verificado") or "")}, "ok", info.get("sha"))


def gravar_cas(gh, estado, sha):
    """Grava o estado SÓ se ninguém gravou no meio (sha condicional).

    Sem repetição às cegas de propósito: aqui a escrita condicional é usada como trava, não como
    retry. Devolve "gravado" | "conflito".
    """
    corpo = {"message": "aviso-chat: marca d'água do último comentário avisado",
             "content": base64.b64encode(
                 (json.dumps(estado, indent=1, sort_keys=True) + "\n").encode("utf-8")
             ).decode("ascii")}
    if sha:
        corpo["sha"] = sha
    try:
        gh("PUT", f"/repos/{C.REPO}/contents/{ARQ_ESTADO}", corpo)
        return "gravado"
    except Exception as e:  # noqa: BLE001
        texto = str(e)
        if "409" in texto or "422" in texto:
            return "conflito"
        raise


# ------------------------------------------------------------------ leituras

def ler_comentarios(gh=None, desde=None):
    """Comentários de TODAS as conversas (não só uma), mais recentes, a partir de `desde`.

    Devolve (lista, truncado). `truncado` avisa que a leitura parou no teto de páginas — sem isso,
    uma rajada de comentários poderia esconder uma mensagem do dono em silêncio.
    """
    gh = gh or C.gh
    juntos, truncado = [], False
    for pagina in range(1, MAX_PAGINAS + 1):
        caminho = (f"/repos/{C.REPO}/issues/comments?per_page={MAX_LEITURA}"
                   f"&sort=created&direction=desc&page={pagina}")
        if desde:
            caminho += f"&since={desde}"
        dados = gh("GET", caminho)
        if not isinstance(dados, list):
            raise RuntimeError("lista_de_comentarios_invalida")
        juntos.extend(c for c in dados if isinstance(c, dict))
        if len(dados) < MAX_LEITURA:
            break
        truncado = pagina == MAX_PAGINAS
    return juntos, truncado


def conversas_abertas_detalhadas(gh=None):
    """Conversas abertas COM o conteúdo — a MESMA chamada que `conversas_abertas()` já fazia.

    Devolve (lista, completo). `completo=False` significa leitura truncada no teto de páginas.
    Ampliação de 14/12/2026: para reconhecer issue NOVA é preciso `id`, `created_at`, autor e
    corpo — dados que a lista de conversas abertas já traz. Assim a detecção de issue nova **não
    acrescenta nenhuma chamada de API** ao caminho que já existia; quem lê o espaço de ids de
    issue é esta mesma listagem (o id de issue não se mistura com o de comentário).
    """
    gh = gh or C.gh
    itens = []
    try:
        for pagina in range(1, MAX_CONVERSAS + 1):
            dados = gh("GET", f"/repos/{C.REPO}/issues?state=open&sort=updated&direction=desc"
                              f"&per_page=100&page={pagina}")
            if not isinstance(dados, list):
                return [], False
            itens.extend(i for i in dados
                         if isinstance(i, dict) and i.get("number") and not i.get("pull_request"))
            if len(dados) < 100:
                return itens, True
        return itens, False   # lista truncada: escopo não confirmado
    except Exception:  # noqa: BLE001
        return [], False


def conversas_abertas(gh=None):
    """Números das conversas abertas — o mesmo universo que `varrer.pendentes()` percorre.

    Se a leitura falhar, devolve None: aí o filtro de conversa não é aplicado (avisar a mais é
    mais seguro do que silenciar) e o log conta que o escopo não foi confirmado.
    """
    itens, completo = conversas_abertas_detalhadas(gh)
    if not completo:
        return None
    return {int(i["number"]) for i in itens}


def ja_respondida(gh, numero):
    """A conversa `numero` já tem resposta final do chat? ("sim" | "nao" | "nao_sei")

    Lida só para CANDIDATA a issue nova (em geral zero ou uma por tique), então não pesa. A marca é
    a mesma que o chat deixa na resposta (`<!--resp:a{numero}-->`). Leitura que falha devolve
    "nao_sei" e o aviso **não** dispara por ela: repetir um aviso custa run; esperar um tique custa
    nada, porque a varredura do chat segue valendo para toda conversa.
    """
    try:
        dados = gh("GET", f"/repos/{C.REPO}/issues/{int(numero)}/comments?per_page=100")
    except Exception:  # noqa: BLE001
        return "nao_sei"
    if not isinstance(dados, list):
        return "nao_sei"
    marca = f"<!--resp:a{int(numero)}-->"
    return "sim" if any(marca in str(c.get("body") or "") for c in dados) else "nao"


def chat_ocupado(gh=None):
    """Já existe run do chat na fila ou rodando? Então não empilha outro."""
    gh = gh or C.gh
    for situacao in ("in_progress", "queued"):
        dados = gh("GET", f"/repos/{C.REPO_ROBO}/actions/workflows/chat.yml/runs"
                          f"?status={situacao}&per_page=1")
        if isinstance(dados, dict) and int(dados.get("total_count") or 0) > 0:
            return True
    return False


def runs_avisados(gh=None):
    """Runs do chat criados por `repository_dispatch` — a prova de que um aviso saiu."""
    gh = gh or C.gh
    dados = gh("GET", f"/repos/{C.REPO_ROBO}/actions/workflows/chat.yml/runs"
                      f"?event=repository_dispatch&per_page={RUNS_POR_LEITURA}")
    if not isinstance(dados, dict) or not isinstance(dados.get("workflow_runs"), list):
        raise RuntimeError("runs_ilegiveis")
    return dados["workflow_runs"]


# ------------------------------------------------------------------ reconciliação

def reconciliar(gh, estado, agora=None):
    """Resolve uma reserva pendente: o pedido saiu ou não?

    "confirmado" — existe run de dispatch criado depois da reserva: não dispara de novo.
    "nao_saiu"  — não existe run: o pedido não saiu, pode disparar.
    "aguardando" — reserva recente: não decide agora (o run pode ainda estar nascendo).
    "nao_seu"   — não deu para ler os runs: não decide, não dispara.
    """
    agora = agora or _agora()
    pendente = (estado or {}).get("pendente") or {}
    desde = _instante(pendente.get("desde"))
    if desde is None:
        return "sem_pendencia"
    idade = (agora - desde).total_seconds()
    if idade < GRACA_SEGUNDOS:
        return "aguardando"
    try:
        runs = runs_avisados(gh)
    except Exception:  # noqa: BLE001
        return "nao_seu"
    limite = desde - datetime.timedelta(seconds=FOLGA_SEGUNDOS)
    for run in runs:
        if str(run.get("event") or "") != "repository_dispatch":
            continue
        criado = _instante(run.get("created_at"))
        if criado is not None and criado >= limite:
            return "confirmado"
    return "nao_saiu"


# ------------------------------------------------------------------ fluxo

def verificar(gh=None, seco=True, agora=None, janela_inicial_horas=None):
    """Fluxo completo. Devolve dict com `estado` final e o que foi feito — nunca levanta."""
    gh = gh or C.gh
    agora = agora or _agora()
    janela = JANELA_INICIAL_HORAS if janela_inicial_horas is None else janela_inicial_horas
    saida = {"seco": bool(seco), "estado": "sem_acao", "motivo": "", "avisados": 0,
             "destino": A.destino(), "truncado": False, "reconciliacao": "",
             "escopo": "confirmado", "fora_da_janela": 0}

    estado, situacao, sha = ler_estado(gh)
    if situacao.startswith("sem_acesso"):
        # Não sei o que já foi avisado: avisar agora poderia repetir; calar não perde nada porque
        # o cron do chat continua valendo. Fica registrado, não se decide.
        saida.update(estado="sem_leitura_de_estado", motivo=situacao)
        relatar(saida)
        return saida

    # 1) Reserva anterior: antes de qualquer decisão, saber se aquele pedido saiu.
    if estado.get("pendente"):
        veredito = reconciliar(gh, estado, agora)
        saida["reconciliacao"] = veredito
        if veredito == "confirmado":
            # A reserva NÃO avança `ultimo_id` (ver comentário em `reserva`): quem avança é este
            # fechamento, com o alvo que estava reservado.
            _pend = estado["pendente"] or {}
            novo = {"ultimo_id": int(_pend.get("alvo") or estado.get("ultimo_id") or 0),
                    "ultimo_issue_id": _pend.get("alvo_issue", estado.get("ultimo_issue_id")),
                    "quando": str(_pend.get("desde") or estado.get("quando")),
                    "pendente": None, "verificado": _iso(agora)}
            if seco:
                saida.update(estado="confirmaria", motivo="reserva_confirmada")
                relatar(saida)
                return saida
            try:
                gravar_cas(gh, novo, sha)
            except Exception as e:  # noqa: BLE001
                saida.update(estado="aviso_confirmado", motivo="estado_" + type(e).__name__)
                relatar(saida)
                return saida
            saida.update(estado="aviso_confirmado", avisados=0)
            relatar(saida)
            return saida
        if veredito == "aguardando":
            saida.update(estado="aguardando_confirmacao", motivo="reserva_recente")
            relatar(saida)
            return saida
        if veredito == "nao_seu":
            saida.update(estado="sem_confirmacao", motivo="runs_ilegiveis")
            relatar(saida)
            return saida
        # "nao_saiu": segue o fluxo e tenta de novo com o mesmo alvo (nada foi perdido).

    primeira_vez = situacao == "ausente"
    base = _instante(estado.get("quando")) if estado.get("quando") else None
    desde = _iso(base - datetime.timedelta(minutes=MARGEM_LEITURA_MINUTOS)) if base else None
    try:
        # Primeiro run lê sem `since`: é a única forma de fixar o ponto de partida no teto já
        # existente (e de contar direito o que ficou de fora da janela inicial).
        comentarios, truncado = ler_comentarios(gh, desde)
    except Exception as e:  # noqa: BLE001
        saida.update(estado="sem_leitura", motivo=type(e).__name__)
        relatar(saida)
        return saida
    saida["truncado"] = truncado

    itens_abertas, completo = conversas_abertas_detalhadas(gh)
    abertas = {int(i["number"]) for i in itens_abertas} if completo else None
    saida["escopo"] = "confirmado" if abertas is not None else "nao_confirmado"

    try:
        ocupado = chat_ocupado(gh)
    except Exception as e:  # noqa: BLE001 — na dúvida, NÃO empilha
        saida.update(estado="sem_acao", motivo="nao_sei_se_ocupado:" + type(e).__name__)
        relatar(saida)
        return saida

    acao, motivo, novos = decidir(comentarios, estado, ocupado, agora, abertas,
                                  janela if primeira_vez else None)
    saida["motivo"] = motivo

    # --- ISSUE NOVA (ampliação de 14/12/2026) ------------------------------------------------
    # Espaço de ids separado do de comentário. `None` = estado de antes desta ampliação: não se
    # alerta nada; o ponto de partida é fixado abaixo (semente), fora do caminho de disparo.
    marca_issue = estado.get("ultimo_issue_id")
    ids_issue = [int(i.get("id") or 0) for i in itens_abertas]
    semente_issue = max(ids_issue) if ids_issue else 0
    respondidas = {}
    if marca_issue is not None and not ocupado:
        # Só para CANDIDATAS (id acima da marca, autor dono, corpo com algo escrito): em geral
        # zero ou uma por tique. "Já respondida" evita acordar o chat para o que ele já respondeu.
        for cand in itens_abertas:
            if int(cand.get("id") or 0) <= int(marca_issue) or not _do_dono(cand.get("user")):
                continue
            corpo_cand = str(cand.get("body") or "")
            if not corpo_cand.strip() or da_casa(corpo_cand):
                continue
            respondidas[int(cand.get("number") or 0)] = ja_respondida(gh, cand.get("number"))
    acao_i, motivo_i, novos_i = decidir_issues(itens_abertas, estado, ocupado, agora, respondidas,
                                               janela if primeira_vez else None)
    saida["avisados_issues"] = len(novos_i)
    # `avisados` conta só comentários (contrato antigo); `avisados_total` conta os dois. Sem isso,
    # um tique que acordou o chat por ISSUE sai com `avisados: 0` e quem lê a máquina entende
    # "nada avisado" — foi o que a sonda de 15/12 mostrou no cenário de concorrência.
    saida["avisados_total"] = len(novos_i)
    if acao_i == "avisar":
        saida["motivo"] = motivo_i

    if acao != "avisar" and acao_i != "avisar":
        # Primeiro run sem nada recente: semeia a marca com o teto já lido, para não acordar o
        # chat pelo acervo antigo depois. Não avisa ninguém; só fixa o ponto de partida.
        # A marca de ISSUE segue a mesma regra: enquanto não existir, nenhuma issue acorda o chat
        # — e é aqui que ela nasce, com o maior id já aberto (acervo antigo fica de fora).
        precisa_semear_issue = marca_issue is None
        if (primeira_vez and motivo == "nenhuma_mensagem_nova" and comentarios) \
                or precisa_semear_issue:
            # A janela inicial de 24 h deixa mensagens mais antigas de fora do AVISO. Elas não se
            # perdem (a fila do chat é independente e não tem janela), mas o número tem que sair
            # no log: silêncio aqui viraria "nada pendente" quando há.
            fora = [c for c in comentarios
                    if _do_dono(c.get("user")) and conversa_de(c) is not None
                    and (abertas is None or conversa_de(c) in abertas)
                    and str(c.get("body") or "").strip() and not da_casa(c.get("body"))
                    and int(c.get("id") or 0) > int(estado.get("ultimo_id") or 0)]
            saida["fora_da_janela"] = len(fora)
            if seco:
                saida.update(estado="semearia", motivo="ponto_de_partida_seria_fixado")
                relatar(saida)
                return saida
            teto = max(int(c.get("id") or 0) for c in comentarios) if comentarios \
                else int(estado.get("ultimo_id") or 0)
            semente = {"ultimo_id": teto,
                       "ultimo_issue_id": semente_issue if precisa_semear_issue else marca_issue,
                       "quando": _iso(agora), "pendente": None,
                       "verificado": _iso(agora)}
            try:
                if gravar_cas(gh, semente, sha) == "gravado":
                    saida.update(estado="semente", motivo="ponto_de_partida_fixado")
                    relatar(saida)
                    return saida
            except Exception:  # noqa: BLE001 — sem semente o próximo run decide pela janela
                pass
        relatar(saida)
        return saida

    if seco:
        saida.update(estado="avisaria", avisados=len(novos),
                     avisados_total=len(novos) + saida.get("avisados_issues", 0))
        relatar(saida)
        return saida

    alvo = max(int(c.get("id") or 0) for c in novos) if novos \
        else int(estado.get("ultimo_id") or 0)
    alvo_issue = max(int(i.get("id") or 0) for i in novos_i) if novos_i \
        else (marca_issue if marca_issue is not None else semente_issue)
    if truncado:
        # A leitura parou no teto: pode haver mensagem entre `estado.ultimo_id` e `alvo` que não
        # foi vista. Não se perde (o chat continua com a fila dele), mas fica escrito.
        saida["motivo"] = "mensagem_nova_leitura_truncada"

    # A reserva marca `pendente` mas NÃO move a marca d'água: se o processo morrer entre o
    # dispatch e a gravação final, a mensagem continua elegível — e só a reconciliação decide se
    # ela já foi avisada. Avançar a marca aqui é o que produziria perda em silêncio.
    reserva = {"ultimo_id": int(estado.get("ultimo_id") or 0),
               "ultimo_issue_id": marca_issue if marca_issue is not None else semente_issue,
               "quando": str(estado.get("quando") or ""),
               "pendente": {"desde": _iso(agora), "alvo": alvo, "alvo_issue": alvo_issue},
               "verificado": estado.get("verificado") or ""}
    try:
        if gravar_cas(gh, reserva, sha) == "conflito":
            saida.update(estado="reserva_perdida", motivo="outra_verificacao_ganhou")
            relatar(saida)
            return saida
    except Exception as e:  # noqa: BLE001 — sem reserva não se dispara: seria disparo sem trava
        saida.update(estado="sem_reserva", motivo=type(e).__name__)
        relatar(saida)
        return saida

    r = A.avisar("mensagem", gh=gh, seco=False)
    if not r.get("enviado"):
        # Marca d'água NÃO pode ficar avançada: volta o estado anterior. Nada se afirma sobre
        # resposta, e o próximo tique tenta de novo.
        anterior = {"ultimo_id": int(estado.get("ultimo_id") or 0),
                    "ultimo_issue_id": estado.get("ultimo_issue_id"),
                    "quando": str(estado.get("quando") or ""), "pendente": None,
                    "verificado": estado.get("verificado") or ""}
        # a reserva não moveu a marca, então "desfazer" é só limpar o `pendente`
        volta = "nao_voltou"
        try:
            volta = gravar_cas(gh, anterior, _sha_atual(gh))
        except Exception:  # noqa: BLE001
            pass
        detalhe = str(r.get("detalhe") or "")
        saida.update(estado="nao_enviado",
                     motivo="dispatch_" + str(r.get("erro") or "falhou")
                            + ((": " + detalhe) if detalhe else ""),
                     desfeito=(volta == "gravado"))
        relatar(saida)
        return saida

    final = {"ultimo_id": alvo, "ultimo_issue_id": alvo_issue,
             "quando": _iso(agora), "pendente": None, "verificado": _iso(agora)}
    try:
        if gravar_cas(gh, final, _sha_atual(gh)) == "conflito":
            raise RuntimeError("conflito_na_gravacao_final")
    except Exception as e:  # noqa: BLE001 — aviso saiu; só o registro não fechou
        saida.update(estado="aviso_enviado_estado_pendente", motivo=type(e).__name__,
                     avisados=len(novos),
                     avisados_total=len(novos) + len(novos_i))
        relatar(saida)
        return saida
    saida.update(estado="aviso_enviado", avisados=len(novos),
                 avisados_total=len(novos) + len(novos_i))
    relatar(saida)
    return saida


def _sha_atual(gh):
    """sha do arquivo de estado agora (a reserva acabou de ser gravada)."""
    try:
        info = gh("GET", f"/repos/{C.REPO}/contents/{ARQ_ESTADO}")
        return info.get("sha") if isinstance(info, dict) else None
    except Exception:  # noqa: BLE001
        return None


def relatar(r):
    """Conta o que aconteceu. Conta — não transcreve mensagem, não afirma resposta."""
    estado = r.get("estado")
    extra = " · leitura truncada (mensagem entre a marca e o alvo pode ter escapado)" \
        if r.get("truncado") else ""
    if r.get("escopo") == "nao_confirmado":
        extra += " · escopo de conversas abertas não confirmado (avisei por comentário)"
    if estado == "aviso_enviado":
        C.log(f"aviso pedido: {r['avisados']} mensagem(ns) nova(s)"
              + (f" + {r['avisados_issues']} issue(s) nova(s)" if r.get("avisados_issues") else "")
              + f" → run do chat solicitado "
              f"(evento mensagem, destino {r['destino']}). PEDIDO ACEITO PELA API NÃO É MENSAGEM "
              f"RESPONDIDA: o run ainda vai começar, e o que ele fizer não é observado aqui.{extra}")
    elif estado == "aviso_confirmado":
        C.log("reserva anterior confirmada: o run do chat já tinha sido pedido — nada foi "
              "disparado de novo (marca d'água fechada). Run existente NÃO prova resposta.")
    elif estado == "aguardando_confirmacao":
        C.log("reserva recente: esperando o run aparecer para confirmar — nada foi disparado.")
    elif estado == "sem_confirmacao":
        C.log("não deu para ler os runs do chat: reserva mantida, nada foi disparado.")
    elif estado == "aviso_enviado_estado_pendente":
        C.log(f"aviso pedido ({r['avisados']} mensagem(ns)), mas a gravação final falhou "
              f"({r['motivo']}) — o estado ficou com reserva pendente; o próximo tique confirma "
              f"sem disparar de novo.")
    elif estado == "nao_enviado":
        desfeito = "marca d'água restaurada" if r.get("desfeito") else \
            "marca d'água NÃO restaurada — a reserva fica pendente e o próximo tique confirma"
        C.log(f"aviso NÃO enviado ({r['motivo']}) — {desfeito}; o cron do chat continua valendo e "
              f"nenhuma resposta foi produzida.")
    elif estado == "reserva_perdida":
        C.log("outra verificação gravou o estado antes: esta não dispara nada.")
    elif estado == "sem_reserva":
        C.log(f"não gravei a reserva ({r['motivo']}): não disparei, para não disparar sem trava.")
    elif estado == "avisaria":
        C.log(f"simulação: {r['avisados']} mensagem(ns) nova(s)"
              + (f" + {r['avisados_issues']} issue(s) nova(s)" if r.get("avisados_issues") else "")
              + f" — usaria --enviar para pedir o run{extra}")
    elif estado == "semearia":
        C.log(f"simulação: fixaria o ponto de partida na marca d'água — nada foi gravado. "
              f"A janela inicial de 24 h deixaria {r.get('fora_da_janela', 0)} mensagem(ns) do "
              f"dono de fora do aviso (elas seguem pendentes para o cron do chat).")
    elif estado == "confirmaria":
        C.log("simulação: a reserva pendente seria confirmada — nada foi gravado.")
    elif estado == "semente":
        C.log(f"ponto de partida fixado (comentário e issue): nada foi avisado; "
              f"(acervo antigo não acorda o chat). A janela inicial de 24 h deixou "
              f"{r.get('fora_da_janela', 0)} mensagem(ns) do dono de fora DESTE aviso — elas "
              f"continuam pendentes para o cron do chat, que não tem janela.")
    elif estado == "sem_leitura":
        C.log(f"sem aviso (sem_leitura: {r['motivo']}) — o cron do chat continua valendo")
    elif estado == "sem_leitura_de_estado":
        C.log(f"sem aviso (estado ilegível: {r['motivo']}) — não decidi nada: tratar isso como "
              f"marca zero repetiria avisos antigos. O cron do chat continua valendo.")
    else:
        C.log(f"sem aviso ({estado}: {r.get('motivo')})")


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    seco = "--enviar" not in argv
    verificar(seco=seco)   # verificar() já relata o estado
    return 0


if __name__ == "__main__":
    sys.exit(main())
