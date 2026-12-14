#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Autocrítica diária: ela lê o próprio diário e os feedbacks "ruim" do dono
e escreve (no máximo) 3 lições de correção de comportamento — assinadas (auto).
Assim ela se melhora sozinha, todos os dias, sem ninguém mandar.

De onde vem o feedback negativo (corrigido em 14/12/2026): do PLACAR agregado
(`usos`/`ok`/`ruim` por motor e por categoria), escrito por `marcar_ultima_resposta_ruim`.
Antes o código procurava `pergunta`/`ruim` no cache de respostas — duas chaves que nunca
existiram —, então a lista saía vazia SEMPRE. Texto de pergunta marcada não é guardado: o
sinal é só contagem, e nenhuma conversa é misturada neste prompt por causa disto."""
import re

import comum as C


def feedback_negativo_agregado(limite=5):
    """O que o dono marcou como ruim — do PLACAR, em contagem, sem nenhum texto de conversa.

    Desencontro que existia aqui (corrigido em 14/12/2026): o código procurava as chaves
    `pergunta` e `ruim` nas entradas do cache de respostas. Nenhuma das duas jamais existiu —
    o cache grava `p`/`r`, e o feedback `/ruim` NÃO escreve no cache: `marcar_ultima_resposta_ruim`
    anota no placar do motor (`usos`/`ok`/`ruim`, por categoria). Ou seja: a lista de "perguntas
    ruins" era estruturalmente vazia, sempre, e o texto da pergunta marcada não existe guardado
    em lugar nenhum — de propósito.

    O sinal que EXISTE e é autorizado é agregado: qual motor, em qual tipo de pergunta, quantas
    respostas o dono marcou como ruins. Nada de pergunta, resposta, número de conversa ou data.
    """
    try:
        placar = C.carregar_placar()
    except Exception:
        return []
    piores = []
    for motor, categorias in (placar or {}).items():
        if not isinstance(categorias, dict):
            continue
        for categoria, contas in categorias.items():
            if not isinstance(contas, dict):
                continue
            try:
                ruins = int(contas.get("ruim", 0) or 0)
                usos = int(contas.get("usos", 0) or 0)
            except (TypeError, ValueError):
                continue
            if ruins <= 0:
                continue
            piores.append((ruins, usos, str(motor)[:40], str(categoria)[:20]))
    piores.sort(key=lambda item: (-item[0], item[1], item[2], item[3]))
    return [f"{motor} · {categoria} — {ruins} de {usos} marcada(s) como ruim"
            for ruins, usos, motor, categoria in piores[:limite]]


def autocriticar():
    diario = C.ler_remoto(C.ARQ_DIARIO, "")
    # SÓ AGREGADO: as linhas do diário são "dono: <fala> → eu: <resposta>" de conversas variadas.
    # Mandá-las ao motor misturava conversas dentro do prompt (e mandava conteúdo privado a um
    # serviço de fora). Aqui fica a contagem: quantas interações, com quais motores, em que período.
    resumo = C.resumo_do_diario(diario, 25)
    ruins = feedback_negativo_agregado()
    if not resumo and not ruins:
        return "Sem material para autocrítica hoje (diário vazio e nenhum feedback negativo)."
    prompt = (
        "Você é a Assistente Rebocl, fazendo sua AUTOCRÍTICA noturna.\n\n"
        "O que aconteceu hoje, em contagem (sem falas de conversa nenhuma):\n"
        + (resumo or "(sem registro)")
        + "\n\nMotores e tipos de pergunta que o dono marcou como resposta ruim "
          "(contagem; sem texto de conversa):\n"
        + ("\n".join("- " + r for r in ruins) if ruins else "(nenhuma)")
        + "\n\nEscreva NO MÁXIMO 3 lições curtas e CONCRETAS de correção de comportamento "
          "para amanhã (só a lista, cada linha começando com '- '; se estiver tudo bem, "
          "escreva apenas '- manter o rumo')."
    )
    texto, motor, _erro = C.chamar_llm([{"role": "user", "content": prompt}])
    if not texto:
        return "Nenhum motor respondeu para a autocrítica; tento amanhã."
    texto = C._limpar_pensar(texto)
    licoes = ["- (auto) " + re.sub(r"^[-*\s\d.]*", "", l).strip()[:180]
              for l in texto.splitlines() if l.strip().startswith(("-", "*", "1.", "2.", "3."))]
    licoes = licoes[:3] or ["- (auto) manter o rumo"]
    # `acrescentar_licoes` compara com o que já está gravado: lição repetida não entra de novo
    # (o arquivo real tinha 57 linhas repetidas em 14/12/2026). Nada é apagado.
    gravadas = C.acrescentar_licoes(licoes)
    if not gravadas:
        return (f"🪞 Autocrítica feita via {motor}: as lições de hoje já estavam na memória "
                f"— nada repetido.")
    return f"🪞 Autocrítica gravada ({gravadas} lição/ões novas, de {len(licoes)}) via {motor}."


if __name__ == "__main__":
    print(autocriticar())
