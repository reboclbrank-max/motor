"""Ligação do acionamento imediato — mensagem fictícia, transporte simulado, nada publicado.

Regra desta prova: nenhuma chamada real. `comum.gh` é substituído por um GitHub falso que serve
comentários, conteúdo, runs e recebe os POSTs; o texto da mensagem fictícia nunca pode aparecer no
payload, no log ou no nome do run.
"""
import base64
import datetime
import io
import json
import os
import sys
import unittest
from contextlib import redirect_stdout
from unittest import mock

RAIZ = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, RAIZ)

import avisar_chat as A  # noqa: E402
import avisar_novo as N  # noqa: E402
import comum as C  # noqa: E402

TEXTO_FICTICIO = "Mensagem ficticia de teste: segredo-do-teste-42 nao pode vazar"
DONO = C.DONO_GITHUB
AGORA = datetime.datetime(2026, 12, 12, 12, 0, tzinfo=datetime.timezone.utc)


def _comentario(ident, corpo=TEXTO_FICTICIO, login=DONO, minutos=5, tipo="User", issue=17):
    quando = (AGORA - datetime.timedelta(minutes=minutos)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"id": ident, "body": corpo, "created_at": quando,
            "user": {"login": login, "type": tipo},
            "issue_url": f"https://api.github.com/repos/{C.REPO}/issues/{issue}"}


class GitHubFalso:
    """Guarda a ordem das chamadas e responde como o GitHub responderia."""

    def __init__(self, comentarios=None, estado=None, ocupado=False, falha_dispatch=None,
                 falha_estado=None, total_runs=0):
        self.chamadas = []
        self.comentarios = list(comentarios or [])
        self.estado = estado
        self.ocupado = ocupado
        self.falha_dispatch = falha_dispatch
        self.falha_estado = falha_estado
        self.total_runs = total_runs

    def __call__(self, metodo, caminho, corpo=None):
        self.chamadas.append((metodo, caminho, corpo))
        if metodo == "GET" and "/issues/comments" in caminho:
            return self.comentarios
        if metodo == "GET" and "/actions/workflows/chat.yml/runs" in caminho:
            esta_ocupado = self.ocupado and "status=in_progress" in caminho
            return {"total_count": 1 if esta_ocupado else 0, "workflow_runs": []}
        if metodo == "GET" and "/contents/" in caminho:
            if self.estado is None:
                raise RuntimeError("GitHub API GET /contents → HTTP 404: Not Found")
            conteudo = json.dumps(self.estado).encode()
            return {"sha": "abc123", "content": base64.b64encode(conteudo).decode()}
        if metodo == "PUT" and "/contents/" in caminho:
            if self.falha_estado:
                raise self.falha_estado
            self.estado = json.loads(base64.b64decode(corpo["content"]).decode())
            return {"content": {"sha": "def456"}}
        if metodo == "POST" and caminho.endswith("/dispatches"):
            if self.falha_dispatch:
                raise self.falha_dispatch
            return None
        return None

    # ajudantes de leitura do que aconteceu
    def posts_de_dispatch(self):
        return [c for c in self.chamadas if c[0] == "POST" and c[1].endswith("/dispatches")]

    def ordem(self, trecho):
        for i, (metodo, caminho, _) in enumerate(self.chamadas):
            if trecho in caminho:
                return i
        return -1


def _rodar(gh, seco=False, agora=AGORA):
    with mock.patch.object(C, "gh", gh), \
            mock.patch.object(C, "_gravar_local_memoria", lambda *a, **k: None):
        saida = io.StringIO()
        with redirect_stdout(saida):
            r = N.verificar(gh=gh, seco=seco, agora=agora)
        return r, saida.getvalue()


class MensagemNovaAcordaOChat(unittest.TestCase):
    def test_mensagem_do_dono_pede_um_run(self):
        gh = GitHubFalso(comentarios=[_comentario(900)])
        r, log = _rodar(gh)
        self.assertEqual(r["estado"], "aviso_enviado")
        posts = gh.posts_de_dispatch()
        self.assertEqual(len(posts), 1)
        metodo, caminho, corpo = posts[0]
        self.assertEqual(caminho, f"/repos/{C.REPO_ROBO}/dispatches")
        self.assertEqual(corpo["event_type"], "mensagem")
        self.assertEqual(set(corpo["client_payload"]), {"pedido", "origem"})
        self.assertEqual(r["avisados"], 1)

    def test_despacho_vem_depois_de_a_mensagem_ser_lida(self):
        # "só depois de registrada": primeiro a leitura dos comentários, depois o pedido de run
        gh = GitHubFalso(comentarios=[_comentario(901)])
        _rodar(gh)
        self.assertLess(gh.ordem("/issues/comments"), gh.ordem("/dispatches"))
        self.assertGreaterEqual(gh.ordem("/issues/comments"), 0)

    def test_payload_e_log_nao_levam_texto_nem_identificador(self):
        gh = GitHubFalso(comentarios=[_comentario(902)])
        r, log = _rodar(gh)
        corpo = json.dumps(gh.posts_de_dispatch()[0][2])
        self.assertNotIn("segredo-do-teste", corpo)
        self.assertNotIn("902", corpo)
        self.assertNotIn("segredo-do-teste", log)
        self.assertNotIn("segredo-do-teste", json.dumps(r))

    def test_duas_mensagens_novas_geram_um_aviso_so(self):
        gh = GitHubFalso(comentarios=[_comentario(910, minutos=9), _comentario(911, minutos=2)])
        r, _ = _rodar(gh)
        self.assertEqual(len(gh.posts_de_dispatch()), 1)
        self.assertEqual(r["avisados"], 2)

    def test_marca_d_agua_avanca_para_a_mais_nova(self):
        gh = GitHubFalso(comentarios=[_comentario(920, minutos=9), _comentario(921, minutos=1)])
        _rodar(gh)
        self.assertEqual(gh.estado["ultimo_id"], 921)


class NaoAcordaSemMotivo(unittest.TestCase):
    def test_fala_da_casa_nao_acorda(self):
        for corpo in ("🤖 **Assistente Rebocl**\n\nbom dia", "texto\n\n<!--robo:boletim-->",
                      "resposta\n\n<!--resp:c123-->"):
            gh = GitHubFalso(comentarios=[_comentario(930, corpo=corpo)])
            r, _ = _rodar(gh)
            self.assertEqual(gh.posts_de_dispatch(), [], corpo[:20])
            self.assertEqual(r["estado"], "sem_acao")

    def test_mensagem_ja_avisada_nao_repete(self):
        gh = GitHubFalso(comentarios=[_comentario(940)],
                         estado={"ultimo_id": 940, "quando": "2026-12-12T11:55:00Z"})
        r, _ = _rodar(gh)
        self.assertEqual(gh.posts_de_dispatch(), [])
        self.assertEqual(r["motivo"], "nenhuma_mensagem_nova")

    def test_chat_na_fila_nao_empilha(self):
        gh = GitHubFalso(comentarios=[_comentario(950)], ocupado=True)
        r, _ = _rodar(gh)
        self.assertEqual(gh.posts_de_dispatch(), [])
        self.assertEqual(r["motivo"], "chat_ja_na_fila")

    def test_mensagem_antiga_fora_da_janela_nao_acorda(self):
        gh = GitHubFalso(comentarios=[_comentario(960, minutos=60 * 30)])
        r, _ = _rodar(gh)
        self.assertEqual(gh.posts_de_dispatch(), [])
        self.assertEqual(r["motivo"], "nenhuma_mensagem_nova")

    def test_autor_que_nao_e_o_dono_nao_acorda(self):
        gh = GitHubFalso(comentarios=[_comentario(970, login="estranho")])
        _rodar(gh)
        self.assertEqual(gh.posts_de_dispatch(), [])

    def test_corpo_vazio_nao_acorda(self):
        gh = GitHubFalso(comentarios=[_comentario(980, corpo="   ")])
        _rodar(gh)
        self.assertEqual(gh.posts_de_dispatch(), [])

    def test_simulacao_nao_despacha_nada(self):
        gh = GitHubFalso(comentarios=[_comentario(990)])
        r, log = _rodar(gh, seco=True)
        self.assertEqual(gh.posts_de_dispatch(), [])
        self.assertEqual(r["estado"], "avisaria")
        self.assertIn("simula", log.lower())


class FalhaViraEstadoENaoResposta(unittest.TestCase):
    def test_dispatch_que_falha_nao_avanca_a_marca_e_nao_afirma_resposta(self):
        gh = GitHubFalso(comentarios=[_comentario(1000)],
                         falha_dispatch=RuntimeError("GitHub API POST … → HTTP 403"))
        r, log = _rodar(gh)
        self.assertEqual(r["estado"], "nao_enviado")
        self.assertIn("HTTP 403", r["motivo"] + " " + log)
        self.assertIsNone(gh.estado, "marca d'água não pode avançar sem aviso enviado")
        self.assertNotIn("respondeu", log.lower())
        self.assertIn("cron do chat continua valendo", log)
        self.assertIn("nenhuma resposta foi produzida", log)

    def test_estado_que_nao_grava_e_reportado_sem_mentir(self):
        gh = GitHubFalso(comentarios=[_comentario(1010)], falha_estado=RuntimeError("HTTP 500"))
        r, log = _rodar(gh)
        self.assertEqual(r["estado"], "aviso_enviado_estado_nao_gravado")
        self.assertEqual(len(gh.posts_de_dispatch()), 1)
        self.assertIn("marca d'água não foi gravada", log)
        self.assertNotIn("respondeu", log.lower())

    def test_leitura_que_falha_nao_avisa_por_engano(self):
        class Quebrado:
            def __call__(self, metodo, caminho, corpo=None):
                raise RuntimeError("HTTP 500 na leitura")
        r, log = _rodar(Quebrado())
        self.assertEqual(r["estado"], "sem_leitura")
        self.assertIn("sem_leitura", log)

    def test_nao_sei_se_ocupado_nao_empilha(self):
        class MeioQuebrado(GitHubFalso):
            def __call__(self, metodo, caminho, corpo=None):
                if "/actions/workflows/chat.yml/runs" in caminho:
                    raise RuntimeError("HTTP 502")
                return super().__call__(metodo, caminho, corpo)
        gh = MeioQuebrado(comentarios=[_comentario(1020)])
        r, _ = _rodar(gh)
        self.assertEqual(gh.posts_de_dispatch(), [])
        self.assertIn("nao_sei_se_ocupado", r["motivo"])


class AlternativaEPreservacao(unittest.TestCase):
    """O cron continua; o agente não é tocado; nada de ciclo."""

    def _arquivo(self, *partes):
        with open(os.path.join(RAIZ, *partes), encoding="utf-8") as f:
            return f.read()

    def test_chat_continua_com_cron_e_cadeia(self):
        y = self._arquivo(".github", "workflows", "chat.yml")
        self.assertIn("cron: '*/10 * * * *'", y)
        self.assertIn("workflow_dispatch:", y)
        for arq in ("varrer.py", "sentinela.py"):
            self.assertIn("actions/workflows/chat.yml/dispatches", self._arquivo(arq))

    def test_aviso_e_caminho_a_mais_e_nao_substitui_nada(self):
        # nenhum outro caminho chama o emissor: nada de ciclo (o aviso aciona o chat, não o inverso)
        for arq in ("varrer.py", "sentinela.py", "responder.py"):
            self.assertNotIn("avisar_novo", self._arquivo(arq), arq)
        self.assertNotIn("python3 avisar_novo.py", self._arquivo(".github", "workflows", "chat.yml"))

    def test_receptor_aceita_o_aviso_marcado(self):
        y = self._arquivo(".github", "workflows", "chat.yml")
        self.assertIn("client_payload.origem == 'aviso-chat'", y)

    def test_workflow_do_aviso_e_barato_e_travado(self):
        y = self._arquivo(".github", "workflows", "aviso.yml")
        self.assertIn("cron:", y)
        self.assertIn("concurrency:", y)
        self.assertIn("timeout-minutes:", y)
        self.assertIn("permissions:", y)
        self.assertNotIn("PAT_MEMORIA:", y.split("permissions:")[0])  # nada de segredo no cabeçalho
        self.assertIn("avisar_novo.py", y)

    def test_modulo_nao_tem_segredo_nem_url_de_terceiro(self):
        fonte = self._arquivo("avisar_novo.py")
        for padrao in ("sk-", "ghp_", "bot1", "https://api.telegram", "@gmail"):
            self.assertNotIn(padrao, fonte)


if __name__ == "__main__":
    unittest.main(verbosity=2)
