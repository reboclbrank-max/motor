"""Liga o gatilho: mensagem nova do dono → aviso → run do chat.

O QUE FALTAVA (medido em 12/12/2026): `avisar_chat.py` sabia mandar o evento `mensagem`, mas
ninguém o chamava quando chegava mensagem. O repositório privado não pode hospedar esse chamador
(agendamentos desligados por cobrança desde 31/10/2026), então a ligação mora aqui: este script
**lê a mensagem já registrada** no repositório das conversas e, se for do dono e nova, pede um run
do `chat.yml`.

Regras que o código e os testes cobram:

1. **Só depois de registrada.** O aviso nasce de um comentário que a API devolveu — nunca de texto
   que passa por aqui antes de existir no repositório.
2. **Sem conteúdo no evento.** O payload é só `{pedido: "mensagem", origem: "aviso-chat"}`. Nada de
   texto, id de comentário, nome de conversa ou e-mail. Os logs contam, não transcrevem.
3. **Sem duplicar e sem ciclo.** Marca d'água (`MEMORIA/aviso-chat.json`, último comentário já
   avisado) + não avisar se já existe run do chat na fila. O aviso não se auto-aciona: quem ele
   aciona é o `chat.yml`, que não chama este script.
4. **Cron é alternativa, não substituto.** O `chat.yml` continua com o `schedule` e com a cadeia
   `workflow_dispatch` de `varrer`/`sentinela`; este aviso é um caminho a mais.
5. **Falha é estado, não resposta.** Se o dispatch falhar, a marca d'água **não** avança, o motivo
   aparece no log e nada se afirma sobre o motor ter respondido.

Uso:
    python3 avisar_novo.py            # simula: diz o que faria, não envia
    python3 avisar_novo.py --enviar   # lê, decide e (se couber) dispara o repository_dispatch
"""
import datetime
import json
import os
import sys

import avisar_chat as A
import comum as C

ARQ_ESTADO = "MEMORIA/aviso-chat.json"
JANELA_HORAS = float(os.environ.get("AVISO_JANELA_HORAS", "24"))
MAX_LEITURA = 50
MARCA_CASA = ("<!--robo:", "<!--resp:")


def _agora():
    return datetime.datetime.now(datetime.timezone.utc)


def _iso(momento):
    return momento.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def da_casa(corpo):
    """Fala da própria casa (robô publicando com o mesmo login do dono) não é mensagem."""
    texto = (corpo or "").lstrip()
    return (texto.startswith("🤖") or C.MARCA_DO_ROBO in texto
            or any(m in texto for m in MARCA_CASA))


def _do_dono(usuario):
    usuario = usuario or {}
    return usuario.get("login") == C.DONO_GITHUB and usuario.get("type") != "Bot"


def elegivel(comentario, desde_id=0, agora=None, janela_horas=None):
    """Mensagem que merece acordar o chat: do dono, não é fala da casa, é nova e é recente."""
    agora = agora or _agora()
    janela_horas = JANELA_HORAS if janela_horas is None else janela_horas
    try:
        ident = int(comentario.get("id") or 0)
    except (TypeError, ValueError):
        return False
    if ident <= int(desde_id or 0):
        return False
    if not _do_dono(comentario.get("user")):
        return False
    if not str(comentario.get("body") or "").strip():
        return False          # abertura vazia não é pedido
    if da_casa(comentario.get("body")):
        return False
    if "pull" in str(comentario.get("issue_url") or ""):
        return False
    quando = comentario.get("created_at") or ""
    try:
        instante = datetime.datetime.fromisoformat(quando.replace("Z", "+00:00"))
    except ValueError:
        return False
    if janela_horas and (agora - instante).total_seconds() > janela_horas * 3600:
        return False
    return True


def decidir(comentarios, estado, chat_ocupado=False, agora=None, janela_horas=None):
    """Devolve (acao, motivo, novos). `acao` é "avisar" ou "nada"."""
    if chat_ocupado:
        return "nada", "chat_ja_na_fila", []
    desde = int((estado or {}).get("ultimo_id") or 0)
    novos = [c for c in (comentarios or []) if elegivel(c, desde, agora, janela_horas)]
    if not novos:
        return "nada", "nenhuma_mensagem_nova", []
    novos.sort(key=lambda c: int(c.get("id") or 0))
    return "avisar", "mensagem_nova", novos


def ler_estado():
    """Marca d'água. Ausente ou ilegível = zero (a janela de tempo evita ressuscitar o acervo)."""
    bruto = C.ler_remoto(ARQ_ESTADO, "")
    if not bruto:
        return {"ultimo_id": 0, "quando": ""}
    try:
        dados = json.loads(bruto)
        return {"ultimo_id": int(dados.get("ultimo_id") or 0), "quando": str(dados.get("quando") or "")}
    except (ValueError, TypeError):
        return {"ultimo_id": 0, "quando": ""}


def gravar_estado(estado):
    """Grava a marca d'água. Só é chamada DEPOIS de o aviso sair."""
    C.escrever_remoto(ARQ_ESTADO, json.dumps(estado, indent=1) + "\n",
                      "aviso-chat: marca d'água do último comentário avisado")


def ler_comentarios(gh=None, desde=None):
    """Comentários de conversa (não de PR), mais recentes, a partir de `desde` quando possível."""
    gh = gh or C.gh
    caminho = (f"/repos/{C.REPO}/issues/comments?per_page={MAX_LEITURA}"
               "&sort=created&direction=desc")
    if desde:
        caminho += f"&since={desde}"
    dados = gh("GET", caminho)
    if not isinstance(dados, list):
        raise RuntimeError("lista_de_comentarios_invalida")
    return [c for c in dados if isinstance(c, dict)]


def chat_ocupado(gh=None):
    """Já existe run do chat na fila ou rodando? Então não empilha outro."""
    gh = gh or C.gh
    for situacao in ("in_progress", "queued"):
        dados = gh("GET", f"/repos/{C.REPO_ROBO}/actions/workflows/chat.yml/runs"
                          f"?status={situacao}&per_page=1")
        if isinstance(dados, dict) and int(dados.get("total_count") or 0) > 0:
            return True
    return False


def verificar(gh=None, seco=True, agora=None):
    """Fluxo completo. Devolve dict com `estado` final e o que foi feito — nunca levanta."""
    gh = gh or C.gh
    agora = agora or _agora()
    saida = {"seco": bool(seco), "estado": "sem_acao", "motivo": "", "avisados": 0,
             "destino": A.destino()}
    estado = ler_estado()
    desde = estado.get("quando") or _iso(agora - datetime.timedelta(hours=JANELA_HORAS))
    try:
        comentarios = ler_comentarios(gh, desde)
    except Exception as e:  # noqa: BLE001
        saida.update(estado="sem_leitura", motivo=type(e).__name__)
        relatar(saida)
        return saida
    try:
        ocupado = chat_ocupado(gh)
    except Exception as e:  # noqa: BLE001 — na dúvida, NÃO empilha
        saida.update(estado="sem_acao", motivo="nao_sei_se_ocupado:" + type(e).__name__)
        relatar(saida)
        return saida
    acao, motivo, novos = decidir(comentarios, estado, ocupado, agora)
    saida["motivo"] = motivo
    if acao != "avisar":
        relatar(saida)
        return saida
    if seco:
        saida.update(estado="avisaria", avisados=len(novos))
        relatar(saida)
        return saida
    r = A.avisar("mensagem", gh=gh, seco=False)
    if not r.get("enviado"):
        # marca d'água NÃO avança: o próximo tique tenta de novo; nada se afirma sobre resposta
        detalhe = str(r.get("detalhe") or "")
        saida.update(estado="nao_enviado",
                     motivo="dispatch_" + str(r.get("erro") or "falhou")
                            + ((": " + detalhe) if detalhe else ""))
        relatar(saida)
        return saida
    novo_estado = {"ultimo_id": max(int(c.get("id") or 0) for c in novos),
                   "quando": _iso(agora)}
    try:
        gravar_estado(novo_estado)
    except Exception as e:  # noqa: BLE001 — aviso saiu; só o registro falhou
        saida.update(estado="aviso_enviado_estado_nao_gravado", motivo=type(e).__name__,
                     avisados=len(novos))
        relatar(saida)
        return saida
    saida.update(estado="aviso_enviado", avisados=len(novos))
    relatar(saida)
    return saida


def relatar(r):
    """Conta o que aconteceu. Conta — não transcreve mensagem, não afirma resposta."""
    estado = r.get("estado")
    if estado == "aviso_enviado":
        C.log(f"aviso pedido: {r['avisados']} mensagem(ns) nova(s) → run do chat solicitado "
              f"(evento mensagem, destino {r['destino']}). Nada se afirma sobre resposta.")
    elif estado == "aviso_enviado_estado_nao_gravado":
        C.log(f"aviso pedido ({r['avisados']} mensagem(ns)), mas a marca d'água não foi gravada "
              f"({r['motivo']}) — o próximo tique pode repetir o pedido; o chat ignora repetição.")
    elif estado == "nao_enviado":
        C.log(f"aviso NÃO enviado ({r['motivo']}) — o cron do chat continua valendo; "
              f"nenhuma resposta foi produzida.")
    elif estado == "avisaria":
        C.log(f"simulação: {r['avisados']} mensagem(ns) nova(s) — usaria --enviar para pedir o run")
    elif estado == "sem_leitura":
        C.log(f"sem aviso (sem_leitura: {r['motivo']}) — o cron do chat continua valendo")
    else:
        C.log(f"sem aviso ({estado}: {r.get('motivo')})")


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    seco = "--enviar" not in argv
    verificar(seco=seco)   # verificar() já relata o estado
    return 0


if __name__ == "__main__":
    sys.exit(main())
