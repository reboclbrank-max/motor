"""Gatilho imediato: o evento `mensagem` que o `chat.yml` declara tem emissor? — tudo offline.

Regra desta prova: nenhum run de verdade é pedido. O transporte é sempre falso; o caminho `--enviar`
real só existe na linha de comando e nenhum teste o exercita com a API de verdade.
"""
import os
import re
import sys
import unittest

RAIZ = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, RAIZ)

import avisar_chat as A  # noqa: E402
import comum as C  # noqa: E402


def _yaml_chat():
    with open(os.path.join(RAIZ, ".github", "workflows", "chat.yml"), encoding="utf-8") as f:
        return f.read()


class _Transporte:
    """Coleta o que o emissor pediria ao GitHub."""

    def __init__(self, falha=None):
        self.chamadas = []
        self.falha = falha

    def __call__(self, metodo, caminho, corpo=None):
        self.chamadas.append((metodo, caminho, corpo))
        if self.falha:
            raise self.falha
        return None


class ReceptorDeclaraOEvento(unittest.TestCase):
    """O workflow que DEVE receber o `mensagem` declara esse evento, e só com o dono."""

    def test_chat_yml_declara_repository_dispatch_mensagem(self):
        y = _yaml_chat()
        bloco = re.search(r"repository_dispatch:\s*\n\s*types:\s*\[([^\]]*)\]", y)
        self.assertIsNotNone(bloco, "chat.yml não declara repository_dispatch com types")
        self.assertIn("mensagem", [t.strip() for t in bloco.group(1).split(",")])

    def test_gate_do_job_aceita_repository_dispatch_do_dono(self):
        y = _yaml_chat()
        gate = re.search(r"^\s*if:\s*(.+)$", y, re.M)
        self.assertIsNotNone(gate)
        cond = gate.group(1)
        # o gate precisa barrar ator estranho e aceitar o dono (PAT do dono = actor do dispatch)
        self.assertIn("github.actor == 'reboclbrank-max'", cond)
        self.assertIn("github.event_name == 'schedule'", cond)
        self.assertIn("github.event_name == 'workflow_dispatch'", cond)

    def test_destino_do_emissor_e_o_repositorio_do_workflow(self):
        # o evento é enviado para o repositório onde está o chat.yml, não para o das conversas
        self.assertEqual(A.destino(), C.REPO_ROBO)
        self.assertEqual(A.destino(), "reboclbrank-max/motor")
        self.assertNotEqual(A.destino(), C.REPO)


class EmissorNaoEnviaPorAcidente(unittest.TestCase):
    """Import, teste ou chamada sem `--enviar` não pode pedir run nenhum."""

    def test_padrao_e_seco_e_nao_toca_o_transporte(self):
        t = _Transporte()
        r = A.avisar(gh=t, seco=True)
        self.assertEqual(t.chamadas, [], "simulação chamou o transporte")
        self.assertFalse(r["enviado"])
        self.assertTrue(r["seco"])
        self.assertIn("/dispatches", r["caminho"])

    def test_cli_sem_enviar_nao_chama_api(self):
        t = _Transporte()
        original = C.gh
        C.gh = t
        try:
            self.assertEqual(A.main([]), 0)
        finally:
            C.gh = original
        self.assertEqual(t.chamadas, [])

    def test_cli_com_enviar_manda_o_evento_certo(self):
        t = _Transporte()
        original = C.gh
        C.gh = t
        try:
            self.assertEqual(A.main(["--enviar", "--pedido", "Fila-2026"]), 0)
        finally:
            C.gh = original
        self.assertEqual(len(t.chamadas), 1)
        metodo, caminho, corpo = t.chamadas[0]
        self.assertEqual(metodo, "POST")
        self.assertEqual(caminho, "/repos/reboclbrank-max/motor/dispatches")
        self.assertEqual(corpo["event_type"], "mensagem")
        self.assertEqual(corpo["client_payload"]["pedido"], "fila-2026")


class TransporteSimulado(unittest.TestCase):
    """Falha de rede devolve o tipo do erro, não levanta, não reenvia."""

    def test_falha_de_transporte_nao_levanta_e_nao_reenvia(self):
        t = _Transporte(falha=RuntimeError("GitHub API POST … → HTTP 422"))
        r = A.avisar(gh=t, seco=False)
        self.assertFalse(r["enviado"])
        self.assertEqual(r["erro"], "RuntimeError")
        self.assertEqual(len(t.chamadas), 1, "escrita não se repete")

    def test_evento_ficticio_de_ponta_a_ponta(self):
        # evento fictício: o corpo que o GitHub entregaria ao workflow
        corpo = A.corpo_do_aviso("teste")
        evento = {"action": "mensagem", "client_payload": dict(corpo["client_payload"])}
        self.assertEqual(evento["action"], corpo["event_type"])
        self.assertEqual(evento["client_payload"]["pedido"], "teste")
        self.assertEqual(evento["client_payload"]["origem"], "avisar-chat")


class PrivacidadeDoPayload(unittest.TestCase):
    """O `run-name` do chat.yml é público: payload não leva conteúdo nem segredo."""

    def test_pedido_aceita_so_rotulo_curto(self):
        # rótulo passa; frase vira o padrão (validação, não limpeza)
        self.assertEqual(A.pedido_seguro("Fila-2026"), "fila-2026")
        self.assertEqual(A.pedido_seguro("Mensagem do dono: qual o faturamento?"), A.PEDIDO_PADRAO)
        self.assertEqual(A.pedido_seguro(""), A.PEDIDO_PADRAO)
        self.assertEqual(A.pedido_seguro("x" * 300), A.PEDIDO_PADRAO)
        self.assertEqual(len(A.pedido_seguro("a" * 40)), 40)

    def test_payload_sem_url_token_ou_email(self):
        corpo = str(A.corpo_do_aviso("veja https://api.telegram.org/bot123:ABC/x dono@exemplo.com"))
        self.assertNotIn("http", corpo)
        self.assertNotIn("123:ABC", corpo)
        self.assertNotIn("@", corpo)

    def test_arquivo_nao_carrega_segredo(self):
        with open(os.path.join(RAIZ, "avisar_chat.py"), encoding="utf-8") as f:
            fonte = f.read()
        for padrao in (r"sk-[A-Za-z0-9]{10,}", r"ghp_[A-Za-z0-9]{10,}", r"bot\d+:[A-Za-z0-9_-]{10,}"):
            self.assertIsNone(re.search(padrao, fonte), padrao)


class FallbackIntacto(unittest.TestCase):
    """O acionamento por relógio e a cadeia existente não foram contornados nem removidos."""

    def test_cron_e_dispatch_manual_continuam_no_chat_yml(self):
        y = _yaml_chat()
        self.assertIn("schedule:", y)
        self.assertRegex(y, r"cron:\s*'\*/10 \* \* \* \*'")
        self.assertIn("workflow_dispatch:", y)

    def test_cadeia_existente_continua_chamando_workflow_dispatch(self):
        for arq in ("varrer.py", "sentinela.py"):
            with open(os.path.join(RAIZ, arq), encoding="utf-8") as f:
                fonte = f.read()
            self.assertIn("actions/workflows/chat.yml/dispatches", fonte, arq)

    def test_emissor_nao_substitui_o_fallback(self):
        # avisar_chat.py não pode estar plugado no laço de varredura: é ferramenta, não atalho
        for arq in ("varrer.py", "sentinela.py", "responder.py"):
            with open(os.path.join(RAIZ, arq), encoding="utf-8") as f:
                self.assertNotIn("avisar_chat", f.read(), arq)


class NadaSaiParaRede(unittest.TestCase):
    def test_construir_o_corpo_nao_faz_requisicao(self):
        original = C.gh

        def _nao_pode(*a, **k):
            raise AssertionError("corpo do aviso não deve falar com a rede")

        C.gh = _nao_pode
        try:
            A.corpo_do_aviso("x")
            A.pedido_seguro("y")
            A.avisar("z", seco=True)
        finally:
            C.gh = original


if __name__ == "__main__":
    unittest.main(verbosity=2)
