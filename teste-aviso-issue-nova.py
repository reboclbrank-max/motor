"""Contrato do aviso para ISSUE NOVA — dados fictícios, nenhum contato com a rede.

Ampliação de 14/12/2026: o aviso passava a acordar o chat só por COMENTÁRIO novo
(`avisar_novo.ler_comentarios()` lê `/issues/comments`). Uma conversa aberta como ISSUE nova — o
caso da #297 — não era enxergada por ele; só a varredura agendada a pegava.

O que este arquivo cobra (tudo em memória, com `GitHubFalso`):
  A. issue nova do dono acorda o chat — uma vez só;
  B. procedência: terceiro, bot, fala da casa, corpo vazio e ensaio isolado não acordam;
  C. conversa fechada (fora da listagem ou com `state: closed`) não acorda;
  D. duplicados: mesma issue em dois tiques, issue já respondida, reserva pendente sem run e
     reserva confirmada por run existente;
  E. ATIVAÇÃO: estado antigo (sem `ultimo_issue_id`) semeia e **não alerta** — é o que impede a
     estreia de disparar em cima do acervo antigo (inclusive a #297);
  F. o caminho de comentário continua funcionando, e comentário + issue no mesmo tique gera
     **um** pedido de run, não dois;
  G. simulação (`--enviar` ausente) não grava nem dispara; chat ocupado não empilha.

Nada aqui chama provedor, publica mensagem ou toca credencial.
"""
import datetime
import importlib.util
import os
import re
import sys
import unittest

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AQUI)

import avisar_novo as N          # noqa: E402
import comum as C                # noqa: E402


def _carregar(nome, arquivo):
    spec = importlib.util.spec_from_file_location(nome, os.path.join(AQUI, arquivo))
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


T = _carregar("teste_aviso_de_mensagem", "teste-aviso-de-mensagem.py")

DONO = C.DONO_GITHUB
AGORA = datetime.datetime(2026, 12, 14, 12, 0, tzinfo=datetime.timezone.utc)


def _iso(momento):
    return momento.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def conversa(numero, ident, corpo="Qual é a diferença entre um workflow e uma resposta?",
             quando=None, login=DONO, tipo="User", estado="open", **extra):
    """Issue FICTÍCIA no mesmo formato que a API devolve na listagem de conversas abertas."""
    item = {"id": ident, "number": numero, "body": corpo,
            "created_at": _iso(quando or AGORA), "state": estado,
            "user": {"login": login, "type": tipo}}
    item.update(extra)
    return item


def comentario(ident, issue, corpo="mensagem do dono", login=DONO):
    """Comentário FICTÍCIO no instante deste arquivo (o harness usa outro `AGORA`)."""
    return {"id": ident, "body": corpo, "created_at": _iso(AGORA),
            "user": {"login": login, "type": "User"},
            "issue_url": f"https://api.github.com/repos/{C.REPO}/issues/{issue}"}


def resposta(numero):
    """Comentário de resposta final deixada pelo chat (a marca que o consumidor usa)."""
    return {"id": 90000 + numero, "body": f"Resposta. <!--resp:a{numero}-->",
            "created_at": _iso(AGORA), "user": {"login": DONO, "type": "User"},
            "issue_url": f"https://api.github.com/repos/{C.REPO}/issues/{numero}"}


class GitHubFalsoComRespostas(T.GitHubFalso):
    """`GitHubFalso` + a única rota que a ampliação usa a mais: comentários de UMA conversa."""

    def __init__(self, respostas=None, falhar_resposta=False, migracao=False, **kwargs):
        super().__init__(**kwargs)
        # `migracao=True` devolve o estado como o de HOJE: sem a chave `ultimo_issue_id`.
        # (O harness anterior marca 0 por padrão para isolar os cenários de comentário.)
        if migracao and isinstance(self.banco.estado, dict):
            self.banco.estado.pop("ultimo_issue_id", None)
        self.respostas = dict(respostas or {})
        self.falhar_resposta = falhar_resposta
        self.leituras_de_resposta = []

    def __call__(self, metodo, caminho, corpo=None):
        achado = re.search(r"/issues/(\d+)/comments", caminho)
        if metodo == "GET" and achado:
            numero = int(achado.group(1))
            self.leituras_de_resposta.append(numero)
            self.chamadas.append((metodo, caminho))
            if self.falhar_resposta:
                raise RuntimeError("GitHub API GET /issues/N/comments → HTTP 502")
            return [dict(c) for c in self.respostas.get(numero, [])]
        return super().__call__(metodo, caminho, corpo)


def estado(**campos):
    base = {"ultimo_id": 900, "ultimo_issue_id": 0,
            "quando": _iso(AGORA - datetime.timedelta(hours=2)),
            "pendente": None, "verificado": _iso(AGORA - datetime.timedelta(hours=2))}
    base.update(campos)
    return base


# ======================================================================== A. issue nova acorda
class IssueNovaAcorda(unittest.TestCase):
    def test_issue_do_dono_pede_um_run(self):
        gh = GitHubFalsoComRespostas(issues=[conversa(298, 5001)], estado=estado())
        r, log = T.capturar(N.verificar, gh=gh, seco=False, agora=AGORA)
        self.assertEqual(r["estado"], "aviso_enviado")
        self.assertEqual(r["motivo"], "issue_nova")
        self.assertEqual(r["avisados_issues"], 1)
        self.assertEqual(len(gh.posts_de_dispatch()), 1)
        self.assertEqual(gh.posts_de_dispatch()[0][2]["client_payload"],
                         {"pedido": "mensagem", "origem": "aviso-chat"})
        self.assertEqual(gh.estado_atual()["ultimo_issue_id"], 5001)
        self.assertIsNone(gh.estado_atual()["pendente"])
        self.assertIn("issue(s) nova(s)", log)

    def test_issue_antiga_abaixo_da_marca_nao_acorda(self):
        gh = GitHubFalsoComRespostas(issues=[conversa(298, 5001)], estado=estado(ultimo_issue_id=5001))
        r, _ = T.capturar(N.verificar, gh=gh, seco=False, agora=AGORA)
        self.assertEqual(gh.posts_de_dispatch(), [])
        self.assertNotEqual(r["motivo"], "issue_nova")
        self.assertEqual(r["estado"], "sem_acao")

    def test_despacho_vem_depois_de_ler_a_conversa(self):
        gh = GitHubFalsoComRespostas(issues=[conversa(298, 5001)], estado=estado())
        N.verificar(gh=gh, seco=False, agora=AGORA)
        ordem = [c[1] for c in gh.chamadas]
        leitura = next(i for i, p in enumerate(ordem) if p.startswith("/repos/") and "/issues?" in p
                       or "issues?state=open" in p)
        disparo = next(i for i, p in enumerate(ordem) if p.endswith("/dispatches"))
        self.assertLess(leitura, disparo)


# ================================================================= B. procedência e formato
class Procedencia(unittest.TestCase):
    def _nao_acorda(self, item, **kwargs):
        gh = GitHubFalsoComRespostas(issues=[item], estado=estado(), **kwargs)
        r, _ = T.capturar(N.verificar, gh=gh, seco=False, agora=AGORA)
        self.assertEqual(gh.posts_de_dispatch(), [])
        self.assertNotEqual(r.get("motivo"), "issue_nova")

    def test_terceiro_nao_acorda(self):
        self._nao_acorda(conversa(298, 5001, login="estranho"))

    def test_bot_nao_acorda(self):
        self._nao_acorda(conversa(298, 5001, tipo="Bot"))

    def test_fala_da_casa_nao_acorda(self):
        for corpo in ("🤖 **Assistente Rebocl** resposta", "texto <!--robo:x--> fim",
                      "texto <!--resp:a298--> fim"):
            self._nao_acorda(conversa(298, 5001, corpo=corpo))

    def test_corpo_vazio_nao_acorda(self):
        self._nao_acorda(conversa(298, 5001, corpo="   \n "))

    def test_ensaio_isolado_nao_acorda(self):
        self._nao_acorda(conversa(298, 5001, corpo="<!--ensaio-retomada:isolado--> ensaio"))

    def test_pull_request_nao_acorda(self):
        self._nao_acorda(conversa(298, 5001, pull_request={"url": "x"}))

    def test_terceiro_com_texto_igual_ao_do_dono_nao_acorda(self):
        # mesmo corpo, mesmo formato, mesmo número: quem decide é a PROCEDÊNCIA, não o texto
        legitimo = conversa(298, 5001)
        impostor = conversa(298, 5001, login="estranho")
        self.assertNotEqual(legitimo["user"], impostor["user"])
        self._nao_acorda(impostor)


# ================================================================= C. conversa fechada
class ConversaFechada(unittest.TestCase):
    def test_issue_fechada_fora_da_listagem_nao_acorda(self):
        # a listagem de `state=open` simplesmente não traz a conversa fechada
        gh = GitHubFalsoComRespostas(issues=[], estado=estado())
        r, _ = T.capturar(N.verificar, gh=gh, seco=False, agora=AGORA)
        self.assertEqual(gh.posts_de_dispatch(), [])
        self.assertNotEqual(r.get("motivo"), "issue_nova")

    def test_issue_com_state_closed_na_listagem_nao_acorda(self):
        # defensivo: se a API devolver `state: closed`, também não acorda
        gh = GitHubFalsoComRespostas(issues=[conversa(298, 5001, estado="closed")], estado=estado())
        r, _ = T.capturar(N.verificar, gh=gh, seco=False, agora=AGORA)
        self.assertEqual(gh.posts_de_dispatch(), [])
        self.assertNotEqual(r.get("motivo"), "issue_nova")


# ================================================================= D. duplicados
class Duplicados(unittest.TestCase):
    def test_mesma_issue_em_dois_tiques_dispara_uma_vez(self):
        gh = GitHubFalsoComRespostas(issues=[conversa(298, 5001)], estado=estado())
        N.verificar(gh=gh, seco=False, agora=AGORA)
        N.verificar(gh=gh, seco=False, agora=AGORA + datetime.timedelta(minutes=5))
        self.assertEqual(len(gh.posts_de_dispatch()), 1)

    def test_issue_ja_respondida_nao_acorda(self):
        gh = GitHubFalsoComRespostas(issues=[conversa(298, 5001)], estado=estado(),
                                     respostas={298: [resposta(298)]})
        r, _ = T.capturar(N.verificar, gh=gh, seco=False, agora=AGORA)
        self.assertEqual(gh.posts_de_dispatch(), [])
        self.assertNotEqual(r.get("motivo"), "issue_nova")
        self.assertEqual(gh.leituras_de_resposta, [298])

    def test_leitura_da_resposta_que_falha_nao_dispara_as_cegas(self):
        gh = GitHubFalsoComRespostas(issues=[conversa(298, 5001)], estado=estado(),
                                     falhar_resposta=True)
        r, _ = T.capturar(N.verificar, gh=gh, seco=False, agora=AGORA)
        self.assertEqual(gh.posts_de_dispatch(), [])
        self.assertNotEqual(r.get("motivo"), "issue_nova")

    def test_reserva_recente_nao_dispara_de_novo(self):
        gh = GitHubFalsoComRespostas(
            issues=[conversa(298, 5001)],
            estado=estado(ultimo_issue_id=5000,
                          pendente={"desde": _iso(AGORA - datetime.timedelta(seconds=10)),
                                    "alvo": 900, "alvo_issue": 5001}))
        r, _ = T.capturar(N.verificar, gh=gh, seco=False, agora=AGORA)
        self.assertEqual(gh.posts_de_dispatch(), [])
        self.assertEqual(r["estado"], "aguardando_confirmacao")

    def test_reserva_confirmada_por_run_existente_nao_repete(self):
        gh = GitHubFalsoComRespostas(
            issues=[conversa(298, 5001)],
            runs=[T.run(7, AGORA - datetime.timedelta(minutes=3))],
            estado=estado(ultimo_issue_id=5000,
                          pendente={"desde": _iso(AGORA - datetime.timedelta(minutes=5)),
                                    "alvo": 900, "alvo_issue": 5001}))
        r, _ = T.capturar(N.verificar, gh=gh, seco=False, agora=AGORA)
        self.assertEqual(gh.posts_de_dispatch(), [])
        self.assertEqual(r["estado"], "aviso_confirmado")
        self.assertEqual(gh.estado_atual()["ultimo_issue_id"], 5001)   # marca fechada

    def test_reserva_antiga_sem_run_tenta_de_novo_uma_vez(self):
        gh = GitHubFalsoComRespostas(
            issues=[conversa(298, 5001)],
            estado=estado(ultimo_issue_id=5000,
                          pendente={"desde": _iso(AGORA - datetime.timedelta(minutes=10)),
                                    "alvo": 900, "alvo_issue": 5001}))
        N.verificar(gh=gh, seco=False, agora=AGORA)
        self.assertEqual(len(gh.posts_de_dispatch()), 1)


# ================================================================= E. ativação (a #297)
class AtivacaoNaoseDisparaAcervo(unittest.TestCase):
    """O estado de hoje NÃO tem `ultimo_issue_id`. Ligar a ampliação não pode alertar o acervo."""

    def test_estado_antigo_semeia_e_nao_alerta(self):
        antigo = {"ultimo_id": 900, "quando": _iso(AGORA - datetime.timedelta(hours=2))}
        gh = GitHubFalsoComRespostas(
            issues=[conversa(297, 5001, corpo="pergunta de teste ainda pendente"),
                    conversa(296, 5000), conversa(290, 4990)],
            estado=antigo, migracao=True)
        r, log = T.capturar(N.verificar, gh=gh, seco=False, agora=AGORA)
        self.assertEqual(gh.posts_de_dispatch(), [])          # NADA é disparado
        self.assertEqual(r["estado"], "semente")
        self.assertEqual(gh.estado_atual()["ultimo_issue_id"], 5001)   # ponto de partida = teto
        self.assertEqual(gh.estado_atual()["ultimo_id"], 900)          # marca de comentário intacta
        self.assertIn("nada foi avisado", log)

    def test_depois_da_semente_issue_nova_acorda(self):
        antigo = {"ultimo_id": 900, "quando": _iso(AGORA - datetime.timedelta(hours=2))}
        gh = GitHubFalsoComRespostas(issues=[conversa(297, 5001)], estado=antigo, migracao=True)
        N.verificar(gh=gh, seco=False, agora=AGORA)                    # semeia
        gh.issues.append(conversa(298, 5002, corpo="pergunta nova de verdade"))
        N.verificar(gh=gh, seco=False, agora=AGORA + datetime.timedelta(minutes=5))
        self.assertEqual(len(gh.posts_de_dispatch()), 1)
        self.assertEqual(gh.estado_atual()["ultimo_issue_id"], 5002)

    def test_simulacao_com_estado_antigo_nao_grava(self):
        antigo = {"ultimo_id": 900, "quando": _iso(AGORA - datetime.timedelta(hours=2))}
        gh = GitHubFalsoComRespostas(issues=[conversa(297, 5001)], estado=antigo, migracao=True)
        r, _ = T.capturar(N.verificar, gh=gh, seco=True, agora=AGORA)
        self.assertEqual(gh.posts, [])
        self.assertEqual(r["estado"], "semearia")


# ================================================================= F. comentário continua
class ComentarioContinua(unittest.TestCase):
    def test_comentario_do_dono_continua_acordando(self):
        gh = GitHubFalsoComRespostas(comentarios=[comentario(901, issue=17)],
                                     issues=[{"number": 17, "id": 5000}], estado=estado())
        r, _ = T.capturar(N.verificar, gh=gh, seco=False, agora=AGORA)
        self.assertEqual(r["motivo"], "mensagem_nova")
        self.assertEqual(len(gh.posts_de_dispatch()), 1)
        self.assertEqual(gh.estado_atual()["ultimo_id"], 901)

    def test_comentario_e_issue_no_mesmo_tique_geram_um_pedido(self):
        gh = GitHubFalsoComRespostas(comentarios=[comentario(901, issue=17)],
                                     issues=[{"number": 17, "id": 5000}, conversa(298, 5001)],
                                     estado=estado())
        N.verificar(gh=gh, seco=False, agora=AGORA)
        self.assertEqual(len(gh.posts_de_dispatch()), 1)      # um run cobre os dois
        estado_final = gh.estado_atual()
        self.assertEqual(estado_final["ultimo_id"], 901)
        self.assertEqual(estado_final["ultimo_issue_id"], 5001)


# ================================================================= G. travas gerais
class Travas(unittest.TestCase):
    def test_simulacao_nao_grava_nem_dispara(self):
        gh = GitHubFalsoComRespostas(issues=[conversa(298, 5001)], estado=estado())
        capturar = T.capturar(N.verificar, gh=gh, seco=True, agora=AGORA)[0]
        self.assertEqual(capturar["estado"], "avisaria")
        self.assertEqual(gh.posts, [])

    def test_chat_ocupado_nao_empilha(self):
        gh = GitHubFalsoComRespostas(issues=[conversa(298, 5001)], estado=estado(),
                                     runs=[T.run(1, AGORA, status="in_progress")])
        r, _ = T.capturar(N.verificar, gh=gh, seco=False, agora=AGORA)
        self.assertEqual(gh.posts_de_dispatch(), [])
        self.assertEqual(r["motivo"], "chat_ja_na_fila")

    def test_estado_sem_leitura_nao_alerta(self):
        gh = GitHubFalsoComRespostas(issues=[conversa(298, 5001)], estado=estado(),
                                     pasta_visivel=False)
        r, _ = T.capturar(N.verificar, gh=gh, seco=False, agora=AGORA)
        self.assertEqual(gh.posts_de_dispatch(), [])
        self.assertTrue(str(r["estado"]).startswith("sem_leitura"))

    def test_nao_existe_caminho_de_rede_escondido(self):
        """`verificar(gh=fake)` só fala pelo transporte injetado: com `C.gh` quebrado, funciona."""
        original = C.gh
        C.gh = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("rede proibida no teste"))
        try:
            gh = GitHubFalsoComRespostas(issues=[conversa(298, 5001)], estado=estado())
            r, _ = T.capturar(N.verificar, gh=gh, seco=False, agora=AGORA)
        finally:
            C.gh = original
        self.assertEqual(r["estado"], "aviso_enviado")
        self.assertTrue(gh.chamadas)


if __name__ == "__main__":
    unittest.main(verbosity=2)
