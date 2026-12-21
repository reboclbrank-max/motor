"""Testes offline com sentinelas fictícios; não importa nem executa varrer.py."""
import ast
import pathlib
import re
import unittest
import socket

def _bloquear_rede(*args, **kwargs):
    raise AssertionError("teste tentou abrir rede")

socket.socket = _bloquear_rede
socket.create_connection = _bloquear_rede
socket.getaddrinfo = _bloquear_rede

ROOT = pathlib.Path(__file__).parent
SOURCE = (ROOT / "varrer.py").read_text(encoding="utf-8")
TREE = ast.parse(SOURCE)

def compile_fn(name, namespace):
    node = next(n for n in TREE.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name)
    exec(compile(ast.Module(body=[node], type_ignores=[]), "varrer.py", "exec"), namespace)

class SentinelException(Exception):
    pass

class Revisao(Exception):
    pass

class LogsPublicosTests(unittest.TestCase):
    def setUp(self):
        self.logs = []
        self.ns = {"re": re, "os": __import__("os"), "SEGREDO": re.compile(r"SENTINEL_TOKEN_[A-Z0-9]+|ghp_[A-Za-z0-9]{15,}|sk-[A-Za-z0-9]{15,}|github_pat_[A-Za-z0-9_]{20,}"),
                   "Revisao": Revisao, "SentinelException": SentinelException,
                   "log": self.logs.append, "ADIADO": object(),
                   "C": type("C", (), {"REPO_ROBO": "fixture-repo", "gh": staticmethod(lambda *a, **k: (_ for _ in ()).throw(
                       SentinelException("SENTINEL_TOKEN_FAKE private-body https://example.invalid/path")))})(),
                   "responder": type("R", (), {"principal": staticmethod(lambda: (_ for _ in ()).throw(
                       SentinelException("SENTINEL_TOKEN_FAKE private-body https://example.invalid/path")))})(),
                   "entrega_confirmada": lambda *a, **k: False,
                   "_evento_falso": lambda issue: "/tmp/fake-event-unused.json"}
        # Simula o módulo de política sem carregar seus dados ou executar efeitos.
        import sys, types
        fake = types.ModuleType("autonomia_reversivel")
        fake.Revisao = Revisao
        sys.modules["autonomia_reversivel"] = fake
        compile_fn("eh_pausa_por_revisao", self.ns)
        compile_fn("linha_de_bloqueio", self.ns)
        compile_fn("_processar", self.ns)
        compile_fn("acordar_de_novo", self.ns)

    def test_erro_com_conteudo_ficticio_nao_vaza(self):
        e = SentinelException("SENTINEL_TOKEN_FAKE private-body https://example.invalid/path")
        msg = self.ns["linha_de_bloqueio"]("varredura", e)
        self.assertEqual(msg, "varredura indisponível: SentinelException")
        self.assertNotIn("SENTINEL_TOKEN_FAKE", msg)
        self.assertNotIn("private-body", msg)
        self.assertNotIn("example.invalid", msg)

    def test_revisao_nao_publica_mensagem_interna(self):
        e = Revisao("SENTINEL_TOKEN_FAKE anotação privada")
        msg = self.ns["linha_de_bloqueio"]("agenda", e)
        self.assertEqual(msg, "agenda pausada por revisão: motivo privado omitido")
        self.assertNotIn("anotação privada", msg)
        frase = "Worker mudou; agenda aguarda revisão do pin, sem efeitos."
        known = Revisao(frase)
        self.assertEqual(self.ns["linha_de_bloqueio"]("agenda", known),
                         "agenda pausada por revisão: " + frase)
        # Permissão é comparação exata: espaços extras e variações não passam.
        for near_match in (" " + frase, frase + " ", frase[:-1] + "!"):
            near_msg = self.ns["linha_de_bloqueio"]("agenda", Revisao(near_match))
            self.assertNotIn(frase, near_msg)
            self.assertNotIn(near_match, near_msg)
            self.assertIn("motivo privado omitido", near_msg)
        self.assertEqual(self.ns["linha_de_bloqueio"]("agenda", Revisao("   ")),
                         "agenda pausada por revisão: sem motivo declarado")
        secret = Revisao("sentinela ghp_" + "A" * 30 + " trailing-private-text")
        secret_msg = self.ns["linha_de_bloqueio"]("agenda", secret)
        self.assertIn("[omitido]", secret_msg)
        self.assertNotIn("ghp_", secret_msg)
        self.assertNotIn("trailing-private-text", secret_msg)

    def test_processar_registra_so_classe_e_retorna_false(self):
        import sys, types
        fake = types.ModuleType("operacao_leitura")
        fake.eh_operacional = lambda texto: False
        sys.modules["operacao_leitura"] = fake
        self.ns["_processar"]({"number": 17}, {"id": 23, "body": "fixture fictícia"})
        self.assertEqual(self.logs, ["varredura indisponível: SentinelException"])
        self.assertFalse(any(x in self.logs[0] for x in ("SENTINEL_TOKEN_FAKE", "private-body", "example.invalid")))

    def test_dispatch_registra_so_classe_e_retorna_false(self):
        self.assertIs(self.ns["acordar_de_novo"]("fixture"), False)
        self.assertEqual(self.logs[-1], "cadeia: não consegui pedir outra rodada indisponível: SentinelException")
        self.assertFalse(any(x in self.logs[-1] for x in ("SENTINEL_TOKEN_FAKE", "private-body", "example.invalid")))

    def test_dispatch_preserva_caminho_de_sucesso(self):
        self.ns["C"].gh = lambda *a, **k: {"ok": True}
        self.assertIs(self.ns["acordar_de_novo"]("fixture"), True)
        self.assertEqual(self.logs[-1], "cadeia: outra rodada pedida (fixture)")

    def test_processar_preserva_dedupe_confirmado(self):
        import sys, types
        fake = types.ModuleType("operacao_leitura")
        fake.eh_operacional = lambda texto: False
        sys.modules["operacao_leitura"] = fake
        self.ns["entrega_confirmada"] = lambda *a, **k: True
        self.assertIs(self.ns["_processar"]({"number": 17}, {"id": 23, "body": "fixture"}), True)
        self.assertEqual(self.logs, [])

    def test_os_tres_caminhos_usam_formato_seguro_e_preservam_fluxo(self):
        funcs = {n.name: n for n in TREE.body if isinstance(n, ast.FunctionDef)}
        self.assertIn("linha_de_bloqueio", funcs)
        for nome, alvo in [("_processar", "linha_de_bloqueio"), ("acordar_de_novo", "linha_de_bloqueio")]:
            fn = funcs[nome]
            self.assertTrue(any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == alvo
                                for n in ast.walk(fn)), nome)
            self.assertTrue(any(isinstance(n, ast.Return) and isinstance(n.value, ast.Constant)
                                and n.value.value is False for n in ast.walk(fn)), nome)
        self.assertNotIn("str(e)[:120]", SOURCE)
        # Os ramos de sucesso seguem devolvendo True; a sanitização só afeta texto de erro.
        for nome in ("_processar", "acordar_de_novo"):
            self.assertTrue(any(isinstance(n, ast.Return) and isinstance(n.value, ast.Constant)
                                and n.value.value is True for n in ast.walk(funcs[nome])), nome)

if __name__ == "__main__":
    unittest.main()
