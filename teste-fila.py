#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Testa a fila de respostas pendentes (v3.13): adicionar, dedupe, drenar, limites."""
import json
import base64
import sys
import threading
import types
import contextlib
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import comum as C
import responder as R

# Dependência externa ao escopo desta fixture: a fila aqui usa apenas caminhos de resposta.
operacao_leitura = types.ModuleType("operacao_leitura")
operacao_leitura.eh_operacional = lambda texto: False
sys.modules["operacao_leitura"] = operacao_leitura
trabalhos = types.ModuleType("trabalhos")
trabalhos.contexto_mensagem = lambda *a, **k: contextlib.nullcontext()
trabalhos.recuperar_da_origem = lambda: None
sys.modules["trabalhos"] = trabalhos

store = {}
version = 0
lock = threading.Lock()
read_barrier = None
barrier_reads_left = 0
content_mode = "normal"
put_count = 0
def fake_gh(metodo, caminho, corpo=None):
    global version, barrier_reads_left, put_count
    if not caminho.endswith(C.ARQ_FILA_RESPOSTAS):
        raise RuntimeError("HTTP 404")
    if metodo == "GET":
        with lock:
            if C.ARQ_FILA_RESPOSTAS not in store:
                raise RuntimeError("GitHub API → HTTP 404: ausente")
            content = base64.b64encode(store[C.ARQ_FILA_RESPOSTAS].encode()).decode()
            if content_mode == "wrapped":
                content = content[:8] + "\n" + content[8:]
            elif content_mode == "invalid":
                content = content + "!!!"
            result = {"sha": str(version), "content": content}
            wait = read_barrier is not None and barrier_reads_left > 0
            if wait:
                barrier_reads_left -= 1
        if wait:
            read_barrier.wait(timeout=3)
        return result
    if metodo == "PUT":
        with lock:
            put_count += 1
            existe = C.ARQ_FILA_RESPOSTAS in store
            if (existe and corpo.get("sha") != str(version)) or (not existe and corpo.get("sha") is not None):
                raise RuntimeError("GitHub API PUT → HTTP 409")
            store[C.ARQ_FILA_RESPOSTAS] = base64.b64decode(corpo["content"]).decode()
            version += 1
            return {"content": {"sha": str(version)}}
    raise AssertionError(metodo)
C.gh = fake_gh


def fake_escrever(caminho, conteudo, mensagem=""):
    global version
    store[caminho] = conteudo
    version += 1
    return True


C.escrever_remoto = fake_escrever

ok = True


def check(nome, cond):
    global ok
    print(("  ✓ " if cond else "  ✗ FALHOU ") + nome)
    ok = ok and cond


# ---- adicionar + dedupe ----
check("adiciona pendência", C.fila_respostas_adicionar(10, "explique quantum", "c101") is True)
check("dedupe por marca", C.fila_respostas_adicionar(10, "explique quantum de novo", "c101") is False)
C.fila_respostas_adicionar(11, "outra pergunta", "c102")
itens = C.fila_respostas_carregar()
check("2 itens na fila", len(itens) == 2)

# ---- drenar: motores ok → responde e esvazia (máx 2) ----
publicados = []


def fake_responder(numero, texto, marca, extra=""):
    publicados.append((numero, marca))


R.responder = fake_responder
R.ja_respondida = lambda numero, marca: (numero, marca) in publicados
C.responder_com_ferramentas = lambda historico, numero=None, preferir=None: ("resposta ok", "Motor X", [], None)
C.historico_da_conversa = lambda numero, pular_id=None: []
C.registrar_conversa = lambda *a, **k: True
R.drenar_fila_respostas()
check("drenou 2 por execução (e esvaziou)", len(publicados) == 2 and not C.fila_respostas_carregar())
check("respondeu com as marcas originais", {m for _n, m in publicados} == {"c101", "c102"})

# ---- drenar: motores fora → mantém a fila ----
publicados.clear()
C.fila_respostas_salvar([])
C.fila_respostas_adicionar(20, "pergunta pendente", "c200")
C.responder_com_ferramentas = lambda historico, numero=None, preferir=None: (None, None, [], "todos falharam")
R.drenar_fila_respostas()
check("motores fora: nada publicado", not publicados)
check("motores fora: fila mantida", len(C.fila_respostas_carregar()) == 1)

# ---- drenar: pendência já respondida → descarta sem publicar ----
publicados.clear()
R.ja_respondida = lambda numero, marca: True
R.drenar_fila_respostas()
check("já respondida: descarta sem publicar", not publicados and not C.fila_respostas_carregar())

# ---- sem teto de duas respostas ----
R.ja_respondida = lambda numero, marca: (numero, marca) in publicados
C.responder_com_ferramentas = lambda historico, numero=None, preferir=None: ("ok", "M", [], None)
for i in range(5):
    C.fila_respostas_adicionar(30 + i, f"pergunta {i}", f"c30{i}")
publicados.clear()
R.drenar_fila_respostas()
check("drena todas as cinco respostas", len(publicados) == 5)
check("nenhuma pendência restante", len(C.fila_respostas_carregar()) == 0)

# ---- nenhum pedido descartado por quantidade ----
for i in range(40):
    C.fila_respostas_adicionar(100 + i, f"q{i}", f"m{i}")
check("preserva todos os 40 pedidos pendentes", len(C.fila_respostas_carregar()) == 40)
check("preserva a primeira pendência do lote de 40", C.fila_respostas_carregar()[0]["marca"] == "m0")
texto_longo = "X" * 12000
C.fila_respostas_adicionar(999, texto_longo, "longo999")
check("texto longo não é cortado ao enfileirar", C.fila_respostas_carregar()[-1]["texto"] == texto_longo)

# ---- regressão CAS: dois trabalhadores adicionam em paralelo ----
C.fila_respostas_salvar([])
read_barrier = threading.Barrier(2)
barrier_reads_left = 2
errors = []
def worker(numero):
    try:
        C.fila_respostas_adicionar(numero, "pergunta sintética", f"race-{numero}")
    except Exception as e:
        errors.append(type(e).__name__)
threads = [threading.Thread(target=worker, args=(n,)) for n in (501, 502)]
for t in threads: t.start()
for t in threads: t.join(timeout=5)
read_barrier = None
check("dois workers concorrentes terminam sem erro", not errors and all(not t.is_alive() for t in threads))
check("CAS preserva as duas inclusões concorrentes", {i["numero"] for i in C.fila_respostas_carregar()} == {501, 502})

# ---- Contents API: whitespace base64 válido e lixo realmente inválido ----
content_mode = "wrapped"
check("base64 Content com quebra de linha é aceito", C.fila_respostas_adicionar(503, "wrap", "wrap-503") is True)
content_mode = "invalid"
puts_before = put_count
try:
    C.fila_respostas_adicionar(504, "bad", "bad-504")
    invalid_rejected = False
except RuntimeError as e:
    invalid_rejected = "fila_invalida" in str(e)
check("base64 corrompido é rejeitado sem PUT", invalid_rejected and put_count == puts_before)
try:
    C.fila_respostas_carregar()
    load_invalid_rejected = False
except RuntimeError as e:
    load_invalid_rejected = "fila_invalida" in str(e)
check("leitura da fila também rejeita base64 corrompido", load_invalid_rejected)
content_mode = "normal"

# ---- transporte incerto: mutação concorrente entre PUT aceito e releitura ----
def run_uncertain_queue_operation(operation, concurrent_change):
    global version
    original = C.gh
    calls = {"put": 0}
    def interleaved(metodo, caminho, corpo=None):
        if metodo == "GET":
            return original(metodo, caminho, corpo)
        if metodo == "PUT":
            calls["put"] += 1
            result = original(metodo, caminho, corpo)  # PUT foi aceito pelo Contents fake
            concurrent_change()
            raise TimeoutError("resposta perdida após gravação aceita")
        raise AssertionError(metodo)
    C.gh = interleaved
    try:
        try:
            operation()
            return "unexpected_success", calls["put"]
        except RuntimeError as e:
            return str(e), calls["put"]
    finally:
        C.gh = original

C.fila_respostas_salvar([])
def remove_after_add():
    global version
    with lock:
        store[C.ARQ_FILA_RESPOSTAS] = "[]"
        version += 1
message, puts = run_uncertain_queue_operation(
    lambda: C.fila_respostas_adicionar(601, "pendência sintética", "lost-add-601"),
    remove_after_add)
check("inclusão aceita e removida pelo concorrente não é recriada após timeout",
      message == "fila_gravacao_ambigua" and puts == 1 and
      all(i.get("marca") != "lost-add-601" for i in C.fila_respostas_carregar()))

C.fila_respostas_salvar([])
C.fila_respostas_adicionar(602, "pendência original", "lost-remove-602")
def recreate_after_remove():
    global version
    with lock:
        store[C.ARQ_FILA_RESPOSTAS] = json.dumps([{"numero":602,"texto":"novo trabalho","marca":"lost-remove-602","em":"depois"}])
        version += 1
message, puts = run_uncertain_queue_operation(
    lambda: C.fila_respostas_remover(602, "lost-remove-602"), recreate_after_remove)
check("remoção aceita não apaga recriação concorrente após timeout",
      message == "fila_gravacao_ambigua" and puts == 1 and
      C.fila_respostas_carregar()[0].get("texto") == "novo trabalho")

C.fila_respostas_salvar([])
original_gh = C.gh
ambiguous_puts = {"n":0}
def unreadable_after_accept(metodo, caminho, corpo=None):
    if metodo == "PUT":
        ambiguous_puts["n"] += 1
        original_gh(metodo, caminho, corpo)
        raise TimeoutError("resposta PUT perdida")
    if metodo == "GET" and ambiguous_puts["n"]:
        raise TimeoutError("releitura indisponível")
    return original_gh(metodo, caminho, corpo)
C.gh = unreadable_after_accept
try:
    try:
        C.fila_respostas_adicionar(603, "ambígua", "unreadable-603")
        unreadable_message = "unexpected_success"
    except RuntimeError as e:
        unreadable_message = str(e)
finally:
    C.gh = original_gh
check("releitura indisponível após PUT não repete e retorna ambíguo",
      unreadable_message == "fila_gravacao_ambigua" and ambiguous_puts["n"] == 1)

C.fila_respostas_salvar([])
original_gh = C.gh
permanent_puts = {"n":0}
def permanent_422(metodo, caminho, corpo=None):
    if metodo == "PUT":
        permanent_puts["n"] += 1
        raise urllib.error.HTTPError("https://api.github.invalid/contents", 422, "validation failed", {}, None)
    return original_gh(metodo, caminho, corpo)
C.gh = permanent_422
try:
    try:
        C.fila_respostas_adicionar(604, "erro permanente", "http-422-604")
        permanent_message = "unexpected_success"
    except urllib.error.HTTPError as e:
        permanent_message = str(e)
finally:
    C.gh = original_gh
check("HTTP 422 permanente propaga sem retry", "422" in permanent_message and permanent_puts["n"] == 1)

print("\nTESTE FILA DE RESPOSTAS:", "TUDO OK ✓" if ok else "FALHOU ✗")
sys.exit(0 if ok else 1)
