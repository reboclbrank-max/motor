"""Acionamento imediato do chat: o evento `mensagem` que o `chat.yml` declara.

DEFEITO MEDIDO (12/12/2026): `chat.yml` declara

    on:
      repository_dispatch:
        types: [mensagem]

mas **nenhum componente emite esse evento para mensagem real**. Varredura de 12/12:
  - nos 45 workflows do repositório privado (`agente`) não existe nenhum gatilho `issue_comment`
    nem nenhum emissor de `repository_dispatch` — e os agendamentos de lá estão desligados por
    cobrança (comentário no topo de `rotinas.yml`/`sonho.yml`, medido em 31/10/2026);
  - no código deste repositório, o único `event_type: 'mensagem'` é o de
    `ci_projeto_autonomo.py`, que avisa o projeto autônomo (`pedido='autonomia-retomada-…'`),
    não a mensagem do dono;
  - 100 runs de `chat.yml` entre 08/11 e 12/12: 96 `schedule` + 4 `workflow_dispatch`,
    **zero `repository_dispatch`**.

Consequência: o caminho "na hora" existe no papel e não tem quem o acione. Quem responde hoje é o
relógio (cron `*/10`, que na prática entrega ~1 run/dia) e a cadeia `workflow_dispatch` de
`varrer.acordar_de_novo()`/`sentinela.disparar_reprocessamento()` — esse **fallback continua
intacto** e não é substituído por este módulo.

O que este arquivo faz: um emissor pequeno, testável e **seco por padrão**, para que qualquer
acionador futuro (máquina do dono, webhook, cron externo) mande o evento certo sem inventar payload:

    python3 avisar_chat.py                 # simula: mostra o destino e o corpo, NÃO envia
    python3 avisar_chat.py --enviar        # envia repository_dispatch (event_type=mensagem)
    python3 avisar_chat.py --enviar --pedido fila

Regras de privacidade (testadas em `teste-gatilho-imediato.py`):
  - o payload **nunca** leva texto de mensagem, prompt, e-mail ou nome de conversa: `pedido` é
    reduzido a `[a-z0-9-]`, no máximo 40 caracteres — o `run-name` do `chat.yml` fica público no
    repositório do código;
  - nada de token, URL de provedor ou segredo no corpo, na saída ou no retorno;
  - falha de transporte devolve dicionário com o **tipo** do erro, sem levantar exceção e sem
    reenviar (escrita não se repete: o efeito pode ter sido aceito).
"""
import os
import re
import sys

import comum as C

EVENTO = "mensagem"
ORIGEM = "avisar-chat"
PEDIDO_PADRAO = "mensagem"
RE_PEDIDO = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")


def pedido_seguro(valor):
    """Só passa RÓTULO; qualquer coisa parecida com frase, URL ou texto de mensagem vira o padrão.

    Validação, não limpeza: `"fila-2026"` passa; `"mensagem do dono: ..."` — ou qualquer coisa com
    espaço, dois-pontos, barra, arroba, ponto ou mais de 40 caracteres — cai em `"mensagem"`. É
    assim que o `run-name` público do `chat.yml` nunca recebe conteúdo.
    """
    texto = str(valor or "").strip().lower()
    return texto if RE_PEDIDO.match(texto) else PEDIDO_PADRAO


def corpo_do_aviso(pedido=None):
    """Corpo do `POST /repos/{repo}/dispatches` — só rótulo curto, nunca conteúdo."""
    return {
        "event_type": EVENTO,
        "client_payload": {"pedido": pedido_seguro(pedido), "origem": ORIGEM},
    }


def destino():
    """Repositório que hospeda o `chat.yml` (o do código, não o das conversas)."""
    return C.REPO_ROBO


def avisar(pedido=None, gh=None, seco=True):
    """Pede ao GitHub um run de `chat.yml` pelo evento `mensagem`.

    `seco=True` (padrão) **não** chama a API: devolve o que seria enviado. Só `seco=False` envia,
    e esse caminho é chamado exclusivamente pela linha de comando com `--enviar`, para que nenhum
    teste, import ou rotina dispare um run de verdade por acidente.
    """
    corpo = corpo_do_aviso(pedido)
    caminho = f"/repos/{destino()}/dispatches"
    saida = {"destino": destino(), "caminho": caminho, "corpo": corpo, "enviado": False,
             "seco": bool(seco)}
    if seco:
        return saida
    enviar = gh or C.gh
    try:
        enviar("POST", caminho, corpo)
        saida["enviado"] = True
    except Exception as e:  # noqa: BLE001 — falha de transporte nunca derruba quem chamou
        saida["erro"] = type(e).__name__
        # motivo curto e saneado (sem token/URL de serviço): o estado precisa ser informável
        saneador = getattr(C, "sem_segredo", None)
        texto = saneador(str(e), 120) if callable(saneador) else str(e)[:120]
        saida["detalhe"] = texto
    return saida


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    enviar = "--enviar" in argv
    pedido = PEDIDO_PADRAO
    if "--pedido" in argv:
        i = argv.index("--pedido")
        if i + 1 < len(argv):
            pedido = argv[i + 1]
    r = avisar(pedido, seco=not enviar)
    if r["enviado"]:
        C.log(f"aviso enviado: evento {EVENTO} para {r['destino']} "
              f"(pedido={r['corpo']['client_payload']['pedido']})")
    elif "erro" in r:
        C.log(f"aviso NÃO enviado: {r['erro']} — o fallback (relógio/cadeia) continua valendo")
    else:
        C.log(f"simulação (nada enviado): POST {r['caminho']} corpo={r['corpo']} — use --enviar "
              f"para pedir um run de verdade")
    return 0 if (r["enviado"] or r["seco"] or "erro" in r) else 1


if __name__ == "__main__":
    sys.exit(main())
