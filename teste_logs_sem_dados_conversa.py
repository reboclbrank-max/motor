"""Testes offline de sinks de log, com mensagens e rotas totalmente fictícias."""
import ast
import base64
import datetime
import json
import pathlib
import re
import time
import unittest
import urllib.error
import urllib.request
import http
import io
from unittest.mock import patch

ROOT = pathlib.Path(__file__).parent
COMMON_SOURCE = (ROOT / "comum.py").read_text(encoding="utf-8")
RESPONDER_SOURCE = (ROOT / "responder.py").read_text(encoding="utf-8")
COMMON_TREE = ast.parse(COMMON_SOURCE)
RESPONDER_TREE = ast.parse(RESPONDER_SOURCE)


def load_functions(tree, source, names, namespace):
    for name in names:
        node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
        exec(compile(ast.Module(body=[node], type_ignores=[]), "production-source.py", "exec"), namespace)


def common_ns(**extra):
    ns = {"re": re, "json": json, "base64": base64, "time": time,
          "ARQ_PLACAR": "MEMORIA/placar-ficticio.json",
          "ARQ_RESPOSTAS": "MEMORIA/cache-ficticio.json",
          "MAX_RESPOSTAS_CACHE": 10, "REPO": "repositorio-ficticio",
          "MARCA_DO_ROBO": "<!--robo:",
          "log": lambda *args: None}
    ns.update(extra)
    segredo_node = next(n for n in COMMON_TREE.body if isinstance(n, ast.Assign)
                        and any(isinstance(t, ast.Name) and t.id == "SEGREDO" for t in n.targets))
    exec(compile(ast.Module(body=[segredo_node], type_ignores=[]), "production-source.py", "exec"), ns)
    load_functions(COMMON_TREE, COMMON_SOURCE,
                   ["resumo_erro_publico", "comentario_com_id", "editar_comentario",
                    "registrar_placar", "registrar_resposta_cache", "registrar_conversa"], ns)
    return ns


class LogsSemDadosDaConversa(unittest.TestCase):
    def test_resumo_de_excecao_preserva_classe_e_codigo_sem_texto(self):
        ns = common_ns()
        erro = RuntimeError("SENTINEL_BODY HTTP 503 /repos/rota-ficticia/SENTINEL_ROUTE")
        resumo = ns["resumo_erro_publico"](erro)
        self.assertEqual(resumo, "RuntimeError (HTTP 503)")
        self.assertNotIn("SENTINEL", resumo)
        self.assertNotIn("rota-ficticia", resumo)
        comum = ns["resumo_erro_publico"](ValueError("SENTINEL_BODY privado"))
        self.assertEqual(comum, "ValueError")
        self.assertNotIn("privado", comum)

    def test_registrar_placar_em_falha_emite_diagnostico_fechado(self):
        logs = []
        erro = RuntimeError("HTTP 502 /rota/SENTINEL_ROUTE corpo SENTINEL_BODY")
        ns = common_ns(carregar_placar=lambda: {},
                       escrever_remoto=lambda *a, **k: (_ for _ in ()).throw(erro),
                       log=logs.append)
        self.assertIs(ns["registrar_placar"]("motor-ficticio", "rapida"), False)
        self.assertEqual(logs, ["placar: falha ao registrar (RuntimeError (HTTP 502))"])
        self.assertFalse(any("SENTINEL" in x or "rota" in x for x in logs))

    def test_registrar_placar_sucesso_preserva_escrita(self):
        writes = []
        ns = common_ns(carregar_placar=lambda: {},
                       escrever_remoto=lambda *a: writes.append(a) or True)
        self.assertIs(ns["registrar_placar"]("motor-ficticio", "rapida"), True)
        self.assertEqual(len(writes), 1)
        self.assertIn("motor-ficticio", writes[0][1])

    def test_cache_em_falha_na_leitura_nao_registra_texto_de_excecao(self):
        logs = []
        erro = RuntimeError("HTTP 503 SENTINEL_QUERY /cache/SENTINEL_ROUTE")
        ns = common_ns(log=logs.append, _cache_e_informativo=lambda _: True,
                       ler_remoto=lambda *a: (_ for _ in ()).throw(erro))
        self.assertIs(ns["registrar_resposta_cache"]("pergunta fictícia longa", "resposta fictícia"), False)
        self.assertEqual(logs, ["cache de respostas: falha ao registrar (RuntimeError (HTTP 503))"])
        self.assertFalse(any("SENTINEL" in x for x in logs))

    def test_cache_sucesso_preserva_gravacao(self):
        writes = []
        agora = datetime.datetime(2026, 1, 2, 3, 4, tzinfo=datetime.timezone.utc)
        ns = common_ns(log=lambda *a: None, _cache_e_informativo=lambda _: True,
                       ler_remoto=lambda *a: "[]", escrever_remoto=lambda *a: writes.append(a) or True,
                       ARQ_RESPOSTAS="MEMORIA/cache-ficticio.json", MAX_RESPOSTAS_CACHE=10,
                       hash_pergunta=lambda _: "hash-ficticio", agora=lambda: agora)
        self.assertIs(ns["registrar_resposta_cache"]("pergunta fictícia longa", "resposta fictícia"), True)
        registro = json.loads(writes[0][1])[0]
        self.assertEqual(registro["p"], "pergunta fictícia longa")
        self.assertEqual(registro["r"], "resposta fictícia")

    def test_registrar_conversa_em_falha_omite_rota_e_corpo(self):
        logs = []
        erro = RuntimeError("GitHub API PUT /repos/REPO-FAKE/MEMORIA/conversas/issue-987654.md HTTP 502 SENTINEL_BODY")
        ns = common_ns(log=logs.append, agora=lambda: datetime.datetime(2026, 1, 2, tzinfo=datetime.timezone.utc),
                       ler=lambda *a: "# fixture\n", sha_arquivo=lambda _: None,
                       gh=lambda *a, **k: (_ for _ in ()).throw(erro))
        self.assertIs(ns["registrar_conversa"](987654, "SENTINEL_QUERY", "resposta fictícia"), False)
        self.assertEqual(logs, ["registro da conversa falhou: RuntimeError (HTTP 502)"])
        self.assertFalse(any("SENTINEL" in x or "987654" in x or "issue-" in x for x in logs))

    def test_registrar_conversa_sucesso_preserva_escrita(self):
        writes = []
        ns = common_ns(log=lambda *a: None,
                       agora=lambda: datetime.datetime(2026, 1, 2, tzinfo=datetime.timezone.utc),
                       ler=lambda *a: "# fixture\n", sha_arquivo=lambda _: None,
                       gh=lambda metodo, caminho, dados: writes.append((metodo, caminho, dados)) or {})
        self.assertIs(ns["registrar_conversa"](987654, "pergunta fictícia", "resposta fictícia", "teste"), True)
        self.assertEqual(len(writes), 1)
        self.assertEqual(writes[0][0], "PUT")
        self.assertIn("issue-987654.md", writes[0][1])
        self.assertIn("pergunta fictícia", base64.b64decode(writes[0][2]["content"]).decode())

    def test_gh_http_error_mantem_status_sem_rota_ou_body(self):
        ns = common_ns(urllib=urllib, http=http, API="https://api.github.com", GH_TOKEN="TOKEN-FICTICIO")
        load_functions(COMMON_TREE, COMMON_SOURCE, ["gh"], ns)
        rota = "https://api.github.com/repos/REPO-FAKE/issues/987654/comments?SENTINEL_QUERY"
        fake_credential = "ghp_" + "A" * 30
        erro = urllib.error.HTTPError(rota, 404, "SENTINEL_BODY", {}, io.BytesIO(("SENTINEL_BODY " + fake_credential).encode()))
        with patch("urllib.request.urlopen", side_effect=erro), patch("time.sleep"):
            with self.assertRaises(RuntimeError) as capturado:
                ns["gh"]("GET", "/repos/REPO-FAKE/issues/987654/comments?SENTINEL_QUERY")
        self.assertEqual(str(capturado.exception), "GitHub API GET → HTTP 404 : [omitido]")
        for sentinela in ("REPO-FAKE", "987654", "SENTINEL", "comments?"):
            self.assertNotIn(sentinela, str(capturado.exception))

    def test_gh_transport_error_preserva_classe_sem_host_ou_motivo(self):
        ns = common_ns(urllib=urllib, http=http, API="https://api.github.com", GH_TOKEN="TOKEN-FICTICIO")
        load_functions(COMMON_TREE, COMMON_SOURCE, ["gh"], ns)
        erro = urllib.error.URLError("SENTINEL_HOST_REASON")
        with patch("urllib.request.urlopen", side_effect=erro), patch("time.sleep"):
            with self.assertRaises(urllib.error.URLError) as capturado:
                ns["gh"]("GET", "/repos/REPO-FAKE/contents/private-path")
        self.assertIn("GitHub API GET: transporte indisponível", str(capturado.exception))
        self.assertNotIn("SENTINEL", str(capturado.exception))
        self.assertNotIn("REPO-FAKE", str(capturado.exception))

    def test_retorno_de_excecao_nao_carrega_texto_bruto(self):
        for node in ast.walk(COMMON_TREE):
            if not isinstance(node, ast.Return):
                continue
            trecho = ast.get_source_segment(COMMON_SOURCE, node) or ""
            self.assertNotRegex(trecho, r"str\((?:e[0-9]*|ultimo_erro)\)")

    def test_logs_estaticos_nao_interpolam_excecao_ou_rota(self):
        for node in ast.walk(COMMON_TREE):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "log"):
                continue
            trecho = ast.get_source_segment(COMMON_SOURCE, node) or ""
            self.assertNotRegex(trecho, r"(?:str|repr)\(e[0-9]*\)")
            self.assertNotRegex(trecho, r"\{e[0-9]*\}")
            self.assertNotIn("{caminho}", trecho)
            self.assertNotIn("{repo}", trecho)

    def test_logs_de_comentario_omitem_corpo_rota_e_ids_em_falha(self):
        logs = []
        erro = RuntimeError("HTTP 502 /repos/REPO-FAKE/issues/987654/comments/SENTINEL_ROUTE SENTINEL_BODY")
        ns = common_ns(log=logs.append, REPO="repo-ficticio",
                       comentar=lambda *a, **k: (_ for _ in ()).throw(erro),
                       gh=lambda *a, **k: (_ for _ in ()).throw(erro))
        self.assertIsNone(ns["comentario_com_id"](987654, "SENTINEL_QUERY", "owner-ficticio"))
        self.assertIs(ns["editar_comentario"](987654, "texto fictício", "owner-ficticio"), False)
        self.assertEqual(len(logs), 2)
        for linha in logs:
            self.assertIn("RuntimeError (HTTP 502)", linha)
            for sentinela in ("SENTINEL", "987654", "REPO-FAKE", "/issues/"):
                self.assertNotIn(sentinela, linha)

    def test_log_modo_pensar_nao_recebe_a_pergunta_e_o_fluxo_o_chama(self):
        logs = []
        ns = {"C": type("FakeC", (), {"log": staticmethod(logs.append)})()}
        load_functions(RESPONDER_TREE, RESPONDER_SOURCE, ["_log_inicio_modo_pensar"], ns)
        fn = next(n for n in RESPONDER_TREE.body if isinstance(n, ast.FunctionDef)
                  and n.name == "_log_inicio_modo_pensar")
        self.assertEqual(len(fn.args.args), 0)
        ns["_log_inicio_modo_pensar"]()
        self.assertEqual(logs, ["modo pensar: solicitação iniciada"])
        main = next(n for n in RESPONDER_TREE.body if isinstance(n, ast.FunctionDef)
                    and n.name == "_principal_com_origem")
        calls = [n for n in ast.walk(main) if isinstance(n, ast.Call)
                 and isinstance(n.func, ast.Name) and n.func.id == "_log_inicio_modo_pensar"]
        self.assertEqual(len(calls), 1)
        self.assertNotIn('pergunta[:80]', RESPONDER_SOURCE)


if __name__ == "__main__":
    unittest.main()
