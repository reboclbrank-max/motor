"""Contrato do acionamento imediato — com transporte FICTÍCIO.

Nada aqui chama a API do GitHub, publica mensagem ou acorda provedor. `GitHubFalso` responde em
memória com as mesmas regras que interessam: 404 de arquivo ausente, 409 de escrita condicional
perdida, leitura paginada e lista de runs.

Cenários que este arquivo cobra (pedido de 13/12/2026):
  A. duas verificações simultâneas para a mesma mensagem → um aviso só;
  B. dispatch aceito e falha antes de gravar a marca d'água → próximo tique confirma, não repete;
  C. interrupção superior a 24 h → a mensagem não envelhece para fora da fila;
  D. 404 por arquivo ausente × falta de acesso ao repositório → decisões diferentes.
"""
import base64
import copy
import datetime
import re
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import avisar_novo as N          # noqa: E402
import comum as C                # noqa: E402

AQUI = os.path.dirname(os.path.abspath(__file__))
DONO = C.DONO_GITHUB
CONV = f"https://api.github.com/repos/{C.REPO}/issues"


def _iso(momento):
    return momento.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


AGORA = datetime.datetime(2026, 12, 13, 3, 0, tzinfo=datetime.timezone.utc)


class Banco:
    """Estado em memória com a regra que importa: escrita condicional (sha) e 404/409."""

    def __init__(self, estado=None):
        self.estado = copy.deepcopy(estado)
        self.sha = "sha-0" if estado is not None else None
        self.seq = 0

    def ler(self):
        return copy.deepcopy(self.estado), self.sha

    def gravar(self, novo, sha_enviado):
        if self.estado is not None and sha_enviado != self.sha:
            raise RuntimeError("GitHub API PUT /contents → HTTP 409: conflict")
        if self.estado is None and sha_enviado:
            raise RuntimeError("GitHub API PUT /contents → HTTP 422: sha não corresponde")
        self.estado = copy.deepcopy(novo)
        self.seq += 1
        self.sha = f"sha-{self.seq}"


class GitHubFalso:
    """GitHub de mentira. `congelar=True` devolve o estado como estava na construção — é assim que
    se simula uma verificação que leu antes de a outra gravar."""

    def __init__(self, comentarios=(), issues=(), runs=(), estado=None, banco=None,
                 congelar=False, repo_visivel=True, pasta_visivel=True, ref="main",
                 arquivo_listado=False):
        self.comentarios = [dict(c) for c in comentarios]
        self.issues = [dict(i) for i in issues]
        self.runs = [dict(r) for r in runs]
        self.banco = banco if banco is not None else Banco(estado)
        # Fixtures deste arquivo descrevem o estado ANTERIOR à ampliação de issue nova
        # (14/12/2026). Marcar `ultimo_issue_id: 0` deixa explícito que estes cenários cobram só o
        # caminho de COMENTÁRIO; a migração (campo ausente → semeia, nunca alerta) é cobrada em
        # `teste-aviso-issue-nova.py`.
        if isinstance(self.banco.estado, dict) and "ultimo_issue_id" not in self.banco.estado:
            self.banco.estado["ultimo_issue_id"] = 0
        self.repo_visivel = repo_visivel
        self.pasta_visivel = pasta_visivel
        self.ref = ref
        self.arquivo_listado = arquivo_listado
        self._congelado = self.banco.ler() if congelar else None
        self.posts = []
        self.falhas = {}
        self.chamadas = []

    # ---- utilidades do teste
    def posts_de_dispatch(self):
        return [p for p in self.posts if p[0] == "POST" and p[1].endswith("/dispatches")]

    def gravacoes_de_estado(self):
        return [p for p in self.posts if p[0] == "PUT" and "/contents/" in p[1]]

    def estado_atual(self):
        return self.banco.estado

    def quebrar(self, trecho, erro=None):
        self.falhas[trecho] = erro or RuntimeError("falha simulada")
        return self

    # ---- o "transporte"
    def __call__(self, metodo, caminho, corpo=None):
        self.chamadas.append((metodo, caminho))
        for chave, erro in list(self.falhas.items()):
            if chave in caminho:
                raise erro
        if metodo == "POST" and caminho.endswith("/dispatches"):
            self.posts.append((metodo, caminho, corpo))
            return None
        if metodo == "GET" and caminho.rstrip("/").endswith("/" + C.REPO):
            if not self.repo_visivel:
                raise RuntimeError("GitHub API GET /repos → HTTP 404: Not Found")
            return {"full_name": C.REPO, "default_branch": self.ref}
        if metodo == "GET" and "/contents/MEMORIA?ref=" in caminho:
            if not self.pasta_visivel:
                raise RuntimeError("GitHub API GET /contents/MEMORIA → HTTP 404: Not Found")
            itens = [{"name": "saude.md", "sha": "sha-saude"}]
            if self.banco.estado is not None or self.arquivo_listado:
                itens.append({"name": N.ARQ_ESTADO.rsplit("/", 1)[-1], "sha": self.banco.sha})
            return itens
        if metodo == "GET" and "/contents/" in caminho:
            estado, sha = self._congelado or self.banco.ler()
            if estado is None:
                raise RuntimeError("GitHub API GET /contents → HTTP 404: Not Found")
            bruto = (json.dumps(estado, indent=1) + "\n").encode()
            return {"content": base64.b64encode(bruto).decode("ascii"), "sha": sha,
                    "encoding": "base64"}
        if metodo == "PUT" and "/contents/" in caminho:
            self.posts.append((metodo, caminho, corpo))
            self.banco.gravar(json.loads(base64.b64decode(corpo["content"]).decode()),
                              (corpo or {}).get("sha"))
            return {"content": {"sha": self.banco.sha}}
        if metodo == "GET" and "/issues/comments" in caminho:
            achados = [dict(c) for c in self.comentarios]
            marca = re.search(r"since=([0-9T:\-Z]+)", caminho)
            if marca:
                achados = [c for c in achados
                           if str(c.get("created_at") or "") >= marca.group(1)]
            return achados
        if metodo == "GET" and "/issues?" in caminho:
            return [dict(i) for i in self.issues]
        if metodo == "GET" and "/actions/workflows/chat.yml/runs" in caminho:
            if "event=repository_dispatch" in caminho:
                achados = [r for r in self.runs if r.get("event") == "repository_dispatch"]
                return {"total_count": len(achados), "workflow_runs": achados}
            achados = [r for r in self.runs if r.get("status") in caminho]
            return {"total_count": len(achados), "workflow_runs": achados}
        raise AssertionError(f"chamada não simulada: {metodo} {caminho}")


def comentario(ident, corpo="mensagem do dono", quando=None, issue=17, login=DONO, tipo="User"):
    quando = quando or _iso(AGORA)
    return {"id": ident, "body": corpo, "created_at": quando,
            "user": {"login": login, "type": tipo},
            "issue_url": f"{CONV}/{issue}"}


def run(ident, quando, evento="repository_dispatch", status="completed"):
    return {"id": ident, "event": evento, "status": status, "conclusion": "success",
            "created_at": _iso(quando)}


def como_transporte(gh, antes=None):
    """Envolve o falso numa função.

    Precisa ser função: `gh(...)` numa instância chama o `__call__` da CLASSE, então trocar o
    atributo da instância não intercepta nada. `antes(metodo, caminho)` é chamado primeiro e pode
    levantar para simular falha.
    """
    def transporte(metodo, caminho, corpo=None):
        if antes is not None:
            antes(metodo, caminho)
        return gh(metodo, caminho, corpo)
    return transporte


def capturar(funcao, *args, **kwargs):
    """Roda e devolve (resultado, log) capturando o que `comum.log` imprimiria."""
    linhas = []
    original = C.log
    C.log = lambda *partes: linhas.append(" ".join(str(p) for p in partes))
    try:
        resultado = funcao(*args, **kwargs)
    finally:
        C.log = original
    return resultado, "\n".join(linhas)


# ==================================================================== A. mensagem nova acorda
class MensagemNovaAcordaOChat(unittest.TestCase):
    def test_mensagem_do_dono_pede_um_run(self):
        gh = GitHubFalso(comentarios=[comentario(901)], issues=[{"number": 17}],
                         estado={"ultimo_id": 900, "quando": _iso(AGORA - datetime.timedelta(hours=2))})
        r, log = capturar(N.verificar, gh=gh, seco=False, agora=AGORA)
        self.assertEqual(r["estado"], "aviso_enviado")
        self.assertEqual(len(gh.posts_de_dispatch()), 1)
        self.assertEqual(gh.posts_de_dispatch()[0][2]["client_payload"],
                         {"pedido": "mensagem", "origem": "aviso-chat"})
        self.assertIn("NÃO É MENSAGEM RESPONDIDA", log)

    def test_despacho_vem_depois_de_a_mensagem_ser_lida(self):
        gh = GitHubFalso(comentarios=[comentario(901)], issues=[{"number": 17}],
                         estado={"ultimo_id": 900, "quando": _iso(AGORA)})
        N.verificar(gh=gh, seco=False, agora=AGORA)
        ordem = [c[1] for c in gh.chamadas]
        leitura = next(i for i, p in enumerate(ordem) if "/issues/comments" in p)
        disparo = next(i for i, p in enumerate(ordem) if p.endswith("/dispatches"))
        self.assertLess(leitura, disparo)

    def test_duas_mensagens_novas_geram_um_aviso_so(self):
        gh = GitHubFalso(comentarios=[comentario(901), comentario(902)],
                         issues=[{"number": 17}], estado={"ultimo_id": 900, "quando": _iso(AGORA)})
        r, _ = capturar(N.verificar, gh=gh, seco=False, agora=AGORA)
        self.assertEqual(r["avisados"], 2)
        self.assertEqual(len(gh.posts_de_dispatch()), 1)

    def test_marca_d_agua_avanca_para_a_mais_nova(self):
        gh = GitHubFalso(comentarios=[comentario(901), comentario(921)],
                         issues=[{"number": 17}], estado={"ultimo_id": 900, "quando": _iso(AGORA)})
        capturar(N.verificar, gh=gh, seco=False, agora=AGORA)
        self.assertEqual(gh.estado_atual()["ultimo_id"], 921)
        self.assertIsNone(gh.estado_atual()["pendente"])

    def test_payload_e_log_nao_levam_texto_nem_identificador(self):
        segredo = "linha secreta que não pode vazar em log nenhum"
        gh = GitHubFalso(comentarios=[comentario(901, corpo=segredo)],
                         issues=[{"number": 17}], estado={"ultimo_id": 900, "quando": _iso(AGORA)})
        r, log = capturar(N.verificar, gh=gh, seco=False, agora=AGORA)
        corpo = json.dumps(gh.posts_de_dispatch()[0][2])
        self.assertNotIn(segredo, corpo)
        self.assertNotIn("901", corpo)
        self.assertNotIn(segredo, log)
        self.assertNotIn("901", log)

    def test_leitura_truncada_e_anunciada(self):
        muitos = [comentario(900 + i) for i in range(1, 301)]
        gh = GitHubFalso(comentarios=muitos, issues=[{"number": 17}],
                         estado={"ultimo_id": 800, "quando": _iso(AGORA)})
        r, log = capturar(N.verificar, gh=gh, seco=False, agora=AGORA)
        # o falso devolve a mesma lista em todas as páginas → o teto de páginas é atingido
        self.assertTrue(r["truncado"])
        self.assertIn("truncada", log)


# ==================================================================== B. não acorda sem motivo
class NaoAcordaSemMotivo(unittest.TestCase):
    def test_autor_que_nao_e_o_dono_nao_acorda(self):
        gh = GitHubFalso(comentarios=[comentario(901, login="estranho")],
                         issues=[{"number": 17}], estado={"ultimo_id": 900, "quando": _iso(AGORA)})
        r, _ = capturar(N.verificar, gh=gh, seco=False, agora=AGORA)
        self.assertEqual(r["estado"], "sem_acao")
        self.assertEqual(gh.posts_de_dispatch(), [])

    def test_fala_da_casa_nao_acorda(self):
        for corpo in ("🤖 **Assistente Rebocl** resposta", "texto <!--resp:c901--> fim",
                      "texto <!--robo:robô--> fim",
                      # turno autônomo antigo: login do dono, sem marca invisível
                      "🌅 **Turno autônomo 02/11**\n\n**Missão de hoje:** cuidar da casa\n"
                      "_(🤖 eu acordei sozinha hoje · 06:12)_"):
            gh = GitHubFalso(comentarios=[comentario(901, corpo=corpo)],
                             issues=[{"number": 17}],
                             estado={"ultimo_id": 900, "quando": _iso(AGORA)})
            N.verificar(gh=gh, seco=False, agora=AGORA)
            self.assertEqual(gh.posts_de_dispatch(), [], corpo)

    def test_corpo_vazio_nao_acorda(self):
        gh = GitHubFalso(comentarios=[comentario(901, corpo="   ")],
                         issues=[{"number": 17}], estado={"ultimo_id": 900, "quando": _iso(AGORA)})
        N.verificar(gh=gh, seco=False, agora=AGORA)
        self.assertEqual(gh.posts_de_dispatch(), [])

    def test_comentario_de_pull_request_nao_acorda(self):
        c = comentario(901)
        c["issue_url"] = f"https://api.github.com/repos/{C.REPO}/pulls/81"
        gh = GitHubFalso(comentarios=[c], issues=[{"number": 17}],
                         estado={"ultimo_id": 900, "quando": _iso(AGORA)})
        N.verificar(gh=gh, seco=False, agora=AGORA)
        self.assertEqual(gh.posts_de_dispatch(), [])

    def test_conversa_fechada_nao_acorda(self):
        # o chat só varre `state=open`: acordar por conversa fechada seria run perdido
        gh = GitHubFalso(comentarios=[comentario(901, issue=40)],
                         issues=[{"number": 17}], estado={"ultimo_id": 900, "quando": _iso(AGORA)})
        r, _ = capturar(N.verificar, gh=gh, seco=False, agora=AGORA)
        self.assertEqual(gh.posts_de_dispatch(), [])
        self.assertEqual(r["estado"], "sem_acao")

    def test_mensagem_ja_avisada_nao_repete(self):
        gh = GitHubFalso(comentarios=[comentario(901)],
                         issues=[{"number": 17}], estado={"ultimo_id": 901, "quando": _iso(AGORA)})
        N.verificar(gh=gh, seco=False, agora=AGORA)
        self.assertEqual(gh.posts_de_dispatch(), [])

    def test_chat_na_fila_nao_empilha(self):
        gh = GitHubFalso(comentarios=[comentario(901)], issues=[{"number": 17}],
                         estado={"ultimo_id": 900, "quando": _iso(AGORA)},
                         runs=[run(1, AGORA, status="in_progress")])
        r, _ = capturar(N.verificar, gh=gh, seco=False, agora=AGORA)
        self.assertEqual(r["motivo"], "chat_ja_na_fila")
        self.assertEqual(gh.posts_de_dispatch(), [])

    def test_simulacao_nao_escreve_nada(self):
        """Simulação é só leitura: nem dispatch, nem marca d'água, nem reserva."""
        gh = GitHubFalso(comentarios=[comentario(901)], issues=[{"number": 17}],
                         estado={"ultimo_id": 900, "quando": _iso(AGORA)})
        capturar(N.verificar, gh=gh, seco=True, agora=AGORA)
        self.assertEqual(gh.posts, [])

    def test_simulacao_do_primeiro_run_nao_semeia(self):
        gh = GitHubFalso(comentarios=[comentario(700, quando=_iso(AGORA - datetime.timedelta(days=9)))],
                         issues=[{"number": 17}])
        r, log = capturar(N.verificar, gh=gh, seco=True, agora=AGORA)
        self.assertEqual(r["estado"], "semearia")
        self.assertEqual(gh.posts, [])          # nada gravado no repositório
        self.assertIn("nada foi gravado", log)
        self.assertIsNone(gh.banco.estado)

    def test_simulacao_da_reconciliacao_nao_grava(self):
        gh = GitHubFalso(comentarios=[], issues=[{"number": 17}],
                         estado={"ultimo_id": 900, "quando": _iso(AGORA),
                                 "pendente": {"desde": _iso(AGORA - datetime.timedelta(minutes=30)),
                                              "alvo": 901}},
                         runs=[run(555, AGORA - datetime.timedelta(minutes=29))])
        r, _ = capturar(N.verificar, gh=gh, seco=True, agora=AGORA)
        self.assertEqual(r["estado"], "confirmaria")
        self.assertEqual(gh.posts, [])
        self.assertIsNotNone(gh.banco.estado["pendente"])

    def test_simulacao_nao_despacha_nada(self):
        gh = GitHubFalso(comentarios=[comentario(901)], issues=[{"number": 17}],
                         estado={"ultimo_id": 900, "quando": _iso(AGORA)})
        r, log = capturar(N.verificar, gh=gh, seco=True, agora=AGORA)
        self.assertEqual(r["estado"], "avisaria")
        self.assertIn("simula", log.lower())
        self.assertEqual(gh.posts, [])

    def test_primeiro_run_sem_mensagem_recente_semeia_o_ponto_de_partida(self):
        gh = GitHubFalso(comentarios=[comentario(700, quando=_iso(AGORA - datetime.timedelta(days=9)))],
                         issues=[{"number": 17}])
        r, log = capturar(N.verificar, gh=gh, seco=False, agora=AGORA)
        self.assertEqual(r["estado"], "semente")
        self.assertEqual(gh.posts_de_dispatch(), [])
        self.assertEqual(gh.estado_atual()["ultimo_id"], 700)
        self.assertIn("ponto de partida", log)


# ==================================================================== C. falha é estado
class FalhaViraEstadoENaoResposta(unittest.TestCase):
    def test_dispatch_que_falha_nao_avanca_a_marca_e_nao_afirma_resposta(self):
        gh = GitHubFalso(comentarios=[comentario(901)], issues=[{"number": 17}],
                         estado={"ultimo_id": 900, "quando": _iso(AGORA)})
        gh.falhas["/dispatches"] = RuntimeError("GitHub API POST /dispatches → HTTP 403: Forbidden")
        r, log = capturar(N.verificar, gh=gh, seco=False, agora=AGORA)
        self.assertEqual(r["estado"], "nao_enviado")
        self.assertIn("HTTP 403", r["motivo"])
        self.assertEqual(gh.estado_atual()["ultimo_id"], 900)      # marca NÃO avançou
        self.assertIsNone(gh.estado_atual()["pendente"])           # reserva desfeita
        self.assertIn("nenhuma resposta foi produzida", log)
        self.assertTrue(r["desfeito"])

    def test_leitura_que_falha_nao_avisa_por_engano(self):
        gh = GitHubFalso(issues=[{"number": 17}], estado={"ultimo_id": 900, "quando": _iso(AGORA)})
        gh.falhas["/issues/comments"] = RuntimeError("HTTP 500")
        r, log = capturar(N.verificar, gh=gh, seco=False, agora=AGORA)
        self.assertEqual(r["estado"], "sem_leitura")
        self.assertIn("sem_leitura", log)
        self.assertEqual(gh.posts_de_dispatch(), [])

    def test_nao_sei_se_ocupado_nao_empilha(self):
        gh = GitHubFalso(comentarios=[comentario(901)], issues=[{"number": 17}],
                         estado={"ultimo_id": 900, "quando": _iso(AGORA)})
        gh.falhas["status=in_progress"] = RuntimeError("HTTP 502")
        r, _ = capturar(N.verificar, gh=gh, seco=False, agora=AGORA)
        self.assertEqual(gh.posts_de_dispatch(), [])
        self.assertTrue(r["motivo"].startswith("nao_sei_se_ocupado"))

    def test_estado_que_nao_grava_e_reportado_sem_mentir(self):
        gh = GitHubFalso(comentarios=[comentario(901)], issues=[{"number": 17}],
                         estado={"ultimo_id": 900, "quando": _iso(AGORA)})
        # grava a reserva e falha só na gravação final (segunda PUT)
        contador = {"puts": 0}

        def falha_na_final(metodo, caminho):
            if metodo == "PUT" and "/contents/" in caminho:
                contador["puts"] += 1
                if contador["puts"] >= 2:
                    raise RuntimeError("HTTP 500 na gravação final")
        r, log = capturar(N.verificar, gh=como_transporte(gh, falha_na_final),
                          seco=False, agora=AGORA)
        self.assertEqual(r["estado"], "aviso_enviado_estado_pendente")
        self.assertEqual(len(gh.posts_de_dispatch()), 1)
        self.assertIsNotNone(gh.estado_atual()["pendente"])
        self.assertIn("confirma sem disparar de novo", log)


# ==================================================================== D. concorrência e repetição
class ConcorrenciaERepeticao(unittest.TestCase):
    def test_duas_verificacoes_simultaneas_so_uma_dispara(self):
        """A é (concorrente): leem o mesmo estado e a mesma mensagem; só a reserva vencedora sai."""
        banco = Banco({"ultimo_id": 900, "quando": _iso(AGORA)})
        a = GitHubFalso(comentarios=[comentario(901)], issues=[{"number": 17}], banco=banco)
        # B leu o estado ANTES de A gravar (é o que acontece com dois relógios simultâneos)
        b = GitHubFalso(comentarios=[comentario(901)], issues=[{"number": 17}], banco=banco,
                        congelar=True)
        r_a, _ = capturar(N.verificar, gh=a, seco=False, agora=AGORA)
        r_b, log_b = capturar(N.verificar, gh=b, seco=False, agora=AGORA)
        self.assertEqual(r_a["estado"], "aviso_enviado")
        self.assertEqual(len(a.posts_de_dispatch()), 1)
        self.assertEqual(r_b["estado"], "reserva_perdida")
        self.assertEqual(b.posts_de_dispatch(), [])
        self.assertIn("outra verificação", log_b)

    def test_dispatch_aceito_com_falha_na_gravacao_nao_repete_no_tique_seguinte(self):
        estado = {"ultimo_id": 900, "quando": _iso(AGORA)}
        gh = GitHubFalso(comentarios=[comentario(901)], issues=[{"number": 17}], estado=estado)
        contador = {"puts": 0}

        def sem_final(metodo, caminho):
            if metodo == "PUT" and "/contents/" in caminho:
                contador["puts"] += 1
                if contador["puts"] >= 2:
                    raise RuntimeError("caiu antes de gravar a marca")

        r1, _ = capturar(N.verificar, gh=como_transporte(gh, sem_final), seco=False, agora=AGORA)
        self.assertEqual(r1["estado"], "aviso_enviado_estado_pendente")
        self.assertEqual(len(gh.posts_de_dispatch()), 1)

        # tique seguinte, 3 min depois, agora com o run que nasceu do dispatch
        depois = AGORA + datetime.timedelta(minutes=3)
        gh.runs.append(run(555, AGORA + datetime.timedelta(seconds=2)))
        r2, log2 = capturar(N.verificar, gh=gh, seco=False, agora=depois)
        self.assertEqual(r2["estado"], "aviso_confirmado")
        self.assertEqual(len(gh.posts_de_dispatch()), 1)     # NÃO disparou de novo
        self.assertEqual(gh.estado_atual()["ultimo_id"], 901)
        self.assertIsNone(gh.estado_atual()["pendente"])
        self.assertIn("nada foi disparado de novo", log2)

    def test_reserva_recente_aguarda_sem_disparar(self):
        gh = GitHubFalso(comentarios=[comentario(901)], issues=[{"number": 17}],
                         estado={"ultimo_id": 900, "quando": _iso(AGORA),
                                 "pendente": {"desde": _iso(AGORA - datetime.timedelta(seconds=20)),
                                              "alvo": 901}})
        r, log = capturar(N.verificar, gh=gh, seco=False, agora=AGORA)
        self.assertEqual(r["estado"], "aguardando_confirmacao")
        self.assertEqual(gh.posts_de_dispatch(), [])
        self.assertIn("esperando", log)

    def test_reserva_antiga_sem_run_dispara_de_novo_sem_perder(self):
        # processo morreu ANTES do dispatch: a mensagem continua elegível
        gh = GitHubFalso(comentarios=[comentario(901)], issues=[{"number": 17}],
                         estado={"ultimo_id": 900, "quando": _iso(AGORA - datetime.timedelta(hours=3)),
                                 "pendente": {"desde": _iso(AGORA - datetime.timedelta(minutes=30)),
                                              "alvo": 901}})
        r, _ = capturar(N.verificar, gh=gh, seco=False, agora=AGORA)
        self.assertEqual(r["estado"], "aviso_enviado")
        self.assertEqual(len(gh.posts_de_dispatch()), 1)
        self.assertEqual(gh.estado_atual()["ultimo_id"], 901)

    def test_nao_sei_ler_os_runs_nao_dispara(self):
        gh = GitHubFalso(comentarios=[comentario(901)], issues=[{"number": 17}],
                         estado={"ultimo_id": 900, "quando": _iso(AGORA),
                                 "pendente": {"desde": _iso(AGORA - datetime.timedelta(minutes=30)),
                                              "alvo": 901}})
        gh.falhas["event=repository_dispatch"] = RuntimeError("HTTP 503")
        r, _ = capturar(N.verificar, gh=gh, seco=False, agora=AGORA)
        self.assertEqual(r["estado"], "sem_confirmacao")
        self.assertEqual(gh.posts_de_dispatch(), [])

    def test_mensagem_escrita_durante_a_leitura_nao_se_perde(self):
        """Mensagem criada 1 min antes do último aviso, com id acima do alvo: o `since` com folga
        precisa devolvê-la; sem folga ela nunca mais apareceria (perda silenciosa)."""
        quando = AGORA - datetime.timedelta(minutes=1)
        gh = GitHubFalso(comentarios=[comentario(905, quando=_iso(quando))],
                         issues=[{"number": 17}],
                         estado={"ultimo_id": 900, "quando": _iso(AGORA)} | {"quando": _iso(AGORA)})
        r, _ = capturar(N.verificar, gh=gh, seco=False, agora=AGORA)
        self.assertEqual(r["estado"], "aviso_enviado")
        self.assertEqual(gh.estado_atual()["ultimo_id"], 905)

    def test_mensagem_fora_da_folga_nao_volta(self):
        # o oposto: bem antes da folga e já abaixo da marca → não repete
        gh = GitHubFalso(comentarios=[comentario(899, quando=_iso(AGORA - datetime.timedelta(hours=3)))],
                         issues=[{"number": 17}],
                         estado={"ultimo_id": 900, "quando": _iso(AGORA)})
        N.verificar(gh=gh, seco=False, agora=AGORA)
        self.assertEqual(gh.posts_de_dispatch(), [])

    def test_escopo_truncado_nao_silencia_mensagem(self):
        # 300 conversas abertas na última página cheia: escopo não confirmado, avisa mesmo assim
        issues = [{"number": i} for i in range(1, 101)]
        gh = GitHubFalso(comentarios=[comentario(901, issue=999)], issues=issues,
                         estado={"ultimo_id": 900, "quando": _iso(AGORA)})
        r, _ = capturar(N.verificar, gh=gh, seco=False, agora=AGORA)
        self.assertEqual(r["escopo"], "nao_confirmado")
        self.assertEqual(r["estado"], "aviso_enviado")

    def test_duas_execucoes_do_consumidor_antes_da_marca_veem_a_mesma_mensagem(self):
        """O consumidor NÃO tem trava própria: sua dedupe é ler-e-depois-agir.

        Duas execuções que leiam antes de qualquer marca publicada veem a mesma pendência — é por
        isso que a serialização tem de vir do workflow (`concurrency`), não do código do chat.
        Este teste existe para que ninguém confunda o teste sequencial com prova de concorrência.
        """
        import responder as R
        import varrer as V

        comentarios = [{"id": 901, "body": "mensagem do dono", "created_at": _iso(AGORA),
                        "user": {"login": DONO, "type": "User"}}]
        issue = {"number": 17, "title": "conversa", "body": "abertura", "state": "open",
                 "user": {"login": DONO, "type": "User"},
                 "updated_at": _iso(AGORA), "created_at": _iso(AGORA)}

        def falso(metodo, caminho, corpo=None):
            if "/issues/" in caminho and "/comments" in caminho:
                return [dict(c) for c in comentarios]
            if "/issues?" in caminho:
                return [issue]
            raise AssertionError(caminho)

        original_gh = C.gh
        original_ver = getattr(C, "comentarios_da_conversa_verificados", None)
        C.gh = falso
        if original_ver is not None:
            C.comentarios_da_conversa_verificados = lambda n: [dict(c) for c in comentarios]
        try:
            primeira = V.pendentes()
            segunda = V.pendentes()          # segunda execução, ainda sem marca publicada
            duplicavel = [R.ja_respondida(17, "c901"), R.ja_respondida(17, "c901")]
        finally:
            C.gh = original_gh
            if original_ver is not None:
                C.comentarios_da_conversa_verificados = original_ver
        self.assertTrue(primeira and segunda, "sem marca, as duas leem a mensagem")
        self.assertEqual(duplicavel, [False, False],
                         "sem marca, as duas respondem: a trava não está no código do chat")

    def test_a_serializacao_vem_do_concurrency_do_workflow(self):
        chat = self._arquivo(".github", "workflows", "chat.yml") if hasattr(self, "_arquivo") \
            else open(os.path.join(AQUI, ".github", "workflows", "chat.yml"), encoding="utf-8").read()
        self.assertIn("concurrency:", chat)
        self.assertIn("group: motor-chat", chat)
        self.assertIn("cancel-in-progress: false", chat)

    def test_outbox_daria_trava_de_escrita_mas_esta_desligado(self):
        """O caminho de publicação idempotente existe; hoje é opt-in e nenhum workflow o liga."""
        chat = open(os.path.join(AQUI, ".github", "workflows", "chat.yml"), encoding="utf-8").read()
        self.assertNotIn("REBOCL_OUTBOX_COMENTARIOS", chat)
        fonte = open(os.path.join(AQUI, "responder.py"), encoding="utf-8").read()
        self.assertIn('REBOCL_OUTBOX_COMENTARIOS") == "1"', fonte)

    def test_repeticao_nao_produz_resposta_dupla_no_receptor(self):
        """O chat não responde duas vezes: `varrer.pendentes()` ignora marca já respondida."""
        import varrer as V

        comentarios = [
            {"id": 901, "body": "mensagem do dono", "created_at": _iso(AGORA),
             "user": {"login": DONO, "type": "User"}},
            {"id": 950, "body": f"{C.ASSINATURA} resposta ao comentário\n\n<!--resp:c901-->",
             "created_at": _iso(AGORA), "user": {"login": DONO, "type": "User"}},
            {"id": 951, "body": f"{C.ASSINATURA} resposta à abertura\n\n<!--resp:a17-->",
             "created_at": _iso(AGORA), "user": {"login": DONO, "type": "User"}},
        ]
        issue = {"number": 17, "title": "conversa", "body": "abertura",
                 "state": "open", "user": {"login": DONO, "type": "User"},
                 "updated_at": _iso(AGORA), "created_at": _iso(AGORA)}
        chamadas = {"issues?": [issue], "comentarios": comentarios}

        def falso(metodo, caminho, corpo=None):
            if "/issues/" in caminho and "/comments" in caminho:
                return chamadas["comentarios"]
            if "/issues?" in caminho:
                return chamadas["issues?"]
            raise AssertionError(caminho)

        original = C.gh
        C.gh = falso
        try:
            pendentes = V.pendentes()
        finally:
            C.gh = original
        self.assertEqual(pendentes, [], "mensagem já respondida voltou como pendente")


# ==================================================================== E. interrupção > 24 h
class InterrupcaoLonga(unittest.TestCase):
    def test_mensagem_de_30_horas_ainda_e_avisada(self):
        gh = GitHubFalso(comentarios=[comentario(901, quando=_iso(AGORA - datetime.timedelta(hours=30)))],
                         issues=[{"number": 17}],
                         estado={"ultimo_id": 900, "quando": _iso(AGORA - datetime.timedelta(hours=40))})
        r, _ = capturar(N.verificar, gh=gh, seco=False, agora=AGORA)
        self.assertEqual(r["estado"], "aviso_enviado")
        self.assertEqual(len(gh.posts_de_dispatch()), 1)

    def test_mensagem_de_dias_ainda_e_avisada(self):
        gh = GitHubFalso(comentarios=[comentario(901, quando=_iso(AGORA - datetime.timedelta(days=4)))],
                         issues=[{"number": 17}],
                         estado={"ultimo_id": 900, "quando": _iso(AGORA - datetime.timedelta(days=5))})
        r, _ = capturar(N.verificar, gh=gh, seco=False, agora=AGORA)
        self.assertEqual(r["estado"], "aviso_enviado")

    def test_primeiro_run_nao_ressuscita_o_acervo(self):
        # sem marca d'água, só o que está dentro da janela inicial acorda o chat
        antigo = comentario(800, quando=_iso(AGORA - datetime.timedelta(days=30)))
        gh = GitHubFalso(comentarios=[antigo, comentario(950, quando=_iso(AGORA - datetime.timedelta(hours=40)))],
                         issues=[{"number": 17}])
        r, _ = capturar(N.verificar, gh=gh, seco=False, agora=AGORA,
                        janela_inicial_horas=24)
        self.assertEqual(r["estado"], "semente")
        self.assertEqual(gh.posts_de_dispatch(), [])
        self.assertEqual(gh.estado_atual()["ultimo_id"], 950)

    def test_lacuna_nao_muda_a_decisao_e_nao_perde_mensagem(self):
        # o relógio ficou 30 h parado: a mensagem de 30 h atrás não envelheceu
        gh = GitHubFalso(comentarios=[comentario(901, quando=_iso(AGORA - datetime.timedelta(hours=29)))],
                         issues=[{"number": 17}],
                         estado={"ultimo_id": 900, "quando": _iso(AGORA - datetime.timedelta(hours=30)),
                                 "verificado": _iso(AGORA - datetime.timedelta(hours=30))})
        r, _ = capturar(N.verificar, gh=gh, seco=False, agora=AGORA)
        self.assertTrue(r["estado"].startswith("aviso_"))


# ==================================================================== F. 404 × sem acesso
class AusenteVersusSemAcesso(unittest.TestCase):
    def test_404_com_repositorio_invisivel_nao_e_ausencia(self):
        # mesmo token, repositório invisível → a API devolve 404; não pode virar "marca zero"
        gh = GitHubFalso(comentarios=[comentario(901)], issues=[{"number": 17}],
                         repo_visivel=False)
        r, log = capturar(N.verificar, gh=gh, seco=False, agora=AGORA)
        self.assertEqual(r["estado"], "sem_leitura_de_estado")
        self.assertIn("repositorio", r["motivo"])
        self.assertIsNone(gh.banco.estado)          # nada foi gravado: marca não reiniciada
        self.assertEqual(gh.posts_de_dispatch(), [])

    def test_404_com_pasta_invisivel_nao_e_ausencia(self):
        gh = GitHubFalso(comentarios=[comentario(901)], issues=[{"number": 17}],
                         pasta_visivel=False)
        estado, situacao, _ = N.ler_estado(gh)
        self.assertIsNone(estado)
        self.assertTrue(situacao.startswith("sem_acesso"))

    def test_404_com_arquivo_listado_mas_ilegivel_nao_e_ausencia(self):
        # a pasta lista o arquivo e o GET falha: é leitura quebrada, não marca ausente
        gh = GitHubFalso(comentarios=[comentario(901)], issues=[{"number": 17}],
                         estado={"ultimo_id": 900, "quando": _iso(AGORA)}, arquivo_listado=True)
        gh.falhas["/contents/MEMORIA/aviso-chat.json"] = RuntimeError("HTTP 404")
        r, _ = capturar(N.verificar, gh=gh, seco=False, agora=AGORA)
        self.assertEqual(r["estado"], "sem_leitura_de_estado")
        self.assertIn("404_com_arquivo_listado", r["motivo"])
        self.assertEqual(gh.posts_de_dispatch(), [])

    def test_ausencia_confirmada_pela_listagem_vira_primeiro_run(self):
        gh = GitHubFalso(comentarios=[], issues=[{"number": 17}])     # pasta ok, arquivo fora
        estado, situacao, sha = N.ler_estado(gh)
        self.assertEqual(situacao, "ausente")
        self.assertEqual(estado["ultimo_id"], 0)

    def test_leitura_de_estado_usa_o_ref_padrao(self):
        gh = GitHubFalso(comentarios=[], issues=[{"number": 17}], ref="main")
        N.ler_estado(gh)
        alvos = [c for c in gh.chamadas if "/contents/" in c[1]]
        self.assertTrue(alvos)
        for _, caminho in alvos:
            self.assertIn("?ref=main", caminho)

    def test_404_de_arquivo_ausente_e_primeiro_run(self):
        gh = GitHubFalso(comentarios=[], issues=[{"number": 17}])
        estado, situacao, sha = N.ler_estado(gh)
        self.assertEqual(situacao, "ausente")
        self.assertIsNone(sha)
        self.assertEqual(estado["ultimo_id"], 0)

    def test_falta_de_acesso_nao_vira_marca_zero(self):
        gh = GitHubFalso(comentarios=[comentario(901)], issues=[{"number": 17}],
                         estado={"ultimo_id": 900, "quando": _iso(AGORA)})
        gh.falhas["/contents/"] = RuntimeError("GitHub API GET /contents → HTTP 403: Forbidden")
        r, log = capturar(N.verificar, gh=gh, seco=False, agora=AGORA)
        self.assertEqual(r["estado"], "sem_leitura_de_estado")
        self.assertIn("403", r["motivo"])
        self.assertEqual(gh.posts_de_dispatch(), [])
        self.assertIn("repetiria avisos antigos", log)

    def test_estado_corrompido_nao_vira_marca_zero(self):
        gh = GitHubFalso(comentarios=[comentario(901)], issues=[{"number": 17}],
                         estado={"ultimo_id": 900})
        gh.banco.estado = "isto não é um objeto"
        r, _ = capturar(N.verificar, gh=gh, seco=False, agora=AGORA)
        self.assertEqual(r["estado"], "sem_leitura_de_estado")
        self.assertEqual(gh.posts_de_dispatch(), [])

    def test_sem_acesso_no_meio_do_fluxo_nao_derruba_o_script(self):
        gh = GitHubFalso(comentarios=[comentario(901)], issues=[{"number": 17}],
                         estado={"ultimo_id": 900, "quando": _iso(AGORA)})
        gh.falhas["state=open"] = RuntimeError("HTTP 403")
        r, _ = capturar(N.verificar, gh=gh, seco=False, agora=AGORA)
        # sem escopo de conversas abertas, avisa mesmo assim (avisar a mais > silenciar)
        self.assertEqual(r["estado"], "aviso_enviado")
        self.assertEqual(r["escopo"], "nao_confirmado")



# ==================================================================== H. duplicação do consumidor
class DuplicacaoDoConsumidor(unittest.TestCase):
    """Cenário pedido: o servidor ACEITA o comentário e a resposta se perde no caminho.

    Duas perguntas diferentes, e a resposta não é a mesma:
      (a) o comentário aceito aparece na leitura seguinte? então a segunda execução vê a marca e
          não duplica;
      (b) ele não aparece (leitura atrasada/consistência)? então a segunda execução duplica — e
          isso é um limite real, não um detalhe.
    """

    def _servidor(self, comentarios, aceita_mas_perde=False, esconde_escrita=False):
        estado = {"comentarios": [dict(c) for c in comentarios], "publicados": [],
                  "esconde": esconde_escrita}

        def publicar(numero, corpo):
            novo = {"id": 900 + len(estado["publicados"]),
                    "body": corpo, "created_at": _iso(AGORA),
                    "user": {"login": DONO, "type": "User"}}
            estado["comentarios"].append(novo)
            estado["publicados"].append(novo)
            if aceita_mas_perde:
                raise RuntimeError("conexão caiu depois de o servidor aceitar")
            return novo

        def ler(numero):
            itens = [dict(c) for c in estado["comentarios"]]
            if estado["esconde"]:
                itens = [c for c in itens if c["id"] < 900]   # o aceito ainda não aparece
            return itens

        return estado, publicar, ler

    def test_aceito_e_resposta_perdida_nao_duplica_na_proxima_execucao(self):
        import responder as R
        estado, publicar, ler = self._servidor([], aceita_mas_perde=True)
        corpo = f"{C.ASSINATURA} resposta\n\n<!--resp:c901-->"
        with self.assertRaises(RuntimeError):
            publicar(17, corpo)                    # aceito no servidor, resposta perdida
        self.assertEqual(len(estado["comentarios"]), 1)
        original = C.comentarios_da_conversa_verificados
        C.comentarios_da_conversa_verificados = ler
        try:
            ja = R.ja_respondida(17, "c901")
        finally:
            C.comentarios_da_conversa_verificados = original
        self.assertTrue(ja, "a leitura seguinte tem de enxergar o comentário aceito")

    def test_aceito_mas_invisivel_na_leitura_seguinte_duplica_e_isso_esta_documentado(self):
        import responder as R
        estado, publicar, ler = self._servidor([], esconde_escrita=True)
        corpo = f"{C.ASSINATURA} resposta\n\n<!--resp:c901-->"
        publicar(17, corpo)
        original = C.comentarios_da_conversa_verificados
        C.comentarios_da_conversa_verificados = ler
        try:
            ja = R.ja_respondida(17, "c901")
        finally:
            C.comentarios_da_conversa_verificados = original
        self.assertFalse(ja)
        publicar(17, corpo)                        # segunda execução responderia de novo
        self.assertEqual(len(estado["publicados"]), 2,
                         "sem ver a escrita anterior, a trava de leitura não protege")

    def test_resposta_sem_marca_nao_protege(self):
        """Resposta publicada por caminho antigo, sem `<!--resp:...-->`, não conta como respondida."""
        import responder as R
        antiga = {"id": 901, "body": "resposta antiga sem marca", "created_at": _iso(AGORA),
                  "user": {"login": DONO, "type": "User"}}
        original = C.comentarios_da_conversa_verificados
        C.comentarios_da_conversa_verificados = lambda n: [dict(antiga)]
        try:
            self.assertFalse(R.ja_respondida(17, "c901"))
        finally:
            C.comentarios_da_conversa_verificados = original

    def test_caminho_de_reprocessamento_ignora_a_trava_e_nao_esta_ligado(self):
        """`responder` pula a trava quando a origem é reprocessamento — mas nenhum workflow liga isso."""
        fonte = open(os.path.join(AQUI, "responder.py"), encoding="utf-8").read()
        self.assertIn('origem == "reprocessamento"', fonte)
        self.assertIn("ignoro a trava anti-duplicado", fonte)
        pasta = os.path.join(AQUI, ".github", "workflows")
        ligados = []
        for nome in sorted(os.listdir(pasta)):
            if not nome.endswith(".yml"):
                continue
            with open(os.path.join(pasta, nome), encoding="utf-8") as f:
                if "REPROCESSAR_ISSUE" in f.read():
                    ligados.append(nome)
        self.assertEqual(ligados, [], "algum workflow passou a ligar o caminho que ignora a trava")

    def test_grupo_de_concorrencia_so_cobre_este_repositorio(self):
        """`concurrency` do GitHub vale por repositório: outra cópia do chat.yml não é serializada."""
        import re
        chat = open(os.path.join(AQUI, ".github", "workflows", "chat.yml"), encoding="utf-8").read()
        grupo = re.search(r"group:\s*(\S+)", chat)
        self.assertIsNotNone(grupo)
        aviso = open(os.path.join(AQUI, "avisar_novo.py"), encoding="utf-8").read()
        self.assertIn("C.REPO_ROBO", aviso)          # o aviso só aponta para o repositório do código
        self.assertNotIn("REPO_CONVERSAS}/actions", aviso)

    def test_pedido_aceito_nao_e_resposta_publicada(self):
        """O aviso não lê o resultado do run: aceito ≠ executado ≠ respondido."""
        fonte = open(os.path.join(AQUI, "avisar_novo.py"), encoding="utf-8").read()
        self.assertIn("PEDIDO ACEITO PELA API", fonte)
        self.assertIn("RESPONDIDA", fonte)
        # nada no aviso publica comentário: o único POST dele é o dispatch
        self.assertEqual(fonte.count('"POST"'), 0, "o aviso passou a fazer POST próprio")
        self.assertIn('A.avisar("mensagem"', fonte)


# ==================================================================== G. preservação
class AlternativaEPreservacao(unittest.TestCase):
    def _arquivo(self, *partes):
        with open(os.path.join(AQUI, *partes), encoding="utf-8") as f:
            return f.read()

    def test_classificacao_de_fala_da_casa_igual_a_do_consumidor(self):
        """O aviso não pode ter opinião própria sobre o que é fala da casa: usa a do chat."""
        import varrer as V
        amostras = ["mensagem de verdade do dono, pedindo algo",
                    "🤖 **Assistente Rebocl**\n\nresposta",
                    "🌅 **Turno autônomo 02/11**\n\n**Missão de hoje:** x\n"
                    "_(🤖 eu acordei sozinha hoje · 06:12)_",
                    "🌙 **Sonho da noite** de ontem",
                    "texto qualquer com <!--robo:reboc--> no fim"]
        for corpo in amostras:
            self.assertEqual(N.da_casa(corpo), V._do_robo(corpo), corpo[:40])

    def test_janela_inicial_conta_o_que_ficou_de_fora(self):
        antigas = [comentario(700 + i, quando=_iso(AGORA - datetime.timedelta(days=10 + i)))
                   for i in range(3)]
        gh = GitHubFalso(comentarios=antigas, issues=[{"number": 17}])
        r, log = capturar(N.verificar, gh=gh, seco=False, agora=AGORA)
        self.assertEqual(r["estado"], "semente")
        self.assertEqual(r["fora_da_janela"], 3)
        self.assertIn("3 mensagem(ns) do dono de fora", log)
        self.assertIn("cron do chat, que não tem janela", log)

    def test_aviso_e_caminho_a_mais_e_nao_substitui_nada(self):
        for arq in ("varrer.py", "sentinela.py", "responder.py"):
            self.assertNotIn("avisar_novo", self._arquivo(arq), arq)
        self.assertNotIn("python3 avisar_novo.py",
                         self._arquivo(".github", "workflows", "chat.yml"))

    def test_chat_continua_com_cron_e_cadeia(self):
        chat = self._arquivo(".github", "workflows", "chat.yml")
        self.assertIn("cron:", chat)
        self.assertIn("workflow_dispatch:", chat)
        self.assertIn("repository_dispatch:", chat)

    def test_receptor_aceita_o_aviso_marcado(self):
        chat = self._arquivo(".github", "workflows", "chat.yml")
        self.assertIn("client_payload.origem == 'aviso-chat'", chat)

    def test_workflow_do_aviso_e_barato_e_travado(self):
        wf = self._arquivo(".github", "workflows", "aviso.yml")
        for exigido in ("cron:", "concurrency:", "timeout-minutes:", "permissions:",
                        "actions: write"):
            self.assertIn(exigido, wf, exigido)
        self.assertNotIn("PAT_MEMORIA:", wf.split("permissions:")[0])
        self.assertIn("python3 avisar_novo.py --enviar", wf)

    def test_origem_do_emissor_bate_com_o_gate_do_receptor(self):
        """Se o emissor mandar uma marca e o gate exigir outra, o dispatch é ignorado em silêncio."""
        import re

        import avisar_chat as A
        chat = self._arquivo(".github", "workflows", "chat.yml")
        gate = re.search(r"client_payload\.origem == '([^']+)'", chat)
        self.assertIsNotNone(gate, "chat.yml sem gate por origem")
        emitido = A.corpo_do_aviso("mensagem")["client_payload"]["origem"]
        self.assertEqual(emitido, gate.group(1))

    def test_log_separa_pedido_aceito_de_mensagem_respondida(self):
        gh = GitHubFalso(comentarios=[comentario(901)], issues=[{"number": 17}],
                         estado={"ultimo_id": 900, "quando": _iso(AGORA)})
        _, log = capturar(N.verificar, gh=gh, seco=False, agora=AGORA)
        self.assertIn("PEDIDO ACEITO PELA API NÃO É MENSAGEM RESPONDIDA", log)

    def test_aviso_pega_caronas_nos_relogios_que_o_github_entrega(self):
        wf = self._arquivo(".github", "workflows", "aviso.yml")
        self.assertIn("workflow_run:", wf)
        self.assertIn("types: [completed]", wf)
        self.assertIn("'sentinela (vigia e auto-cura)'", wf)
        self.assertIn("'rotina (a casa te procura)'", wf)

    def test_gatilho_workflow_run_nao_roda_codigo_de_pr(self):
        """`workflow_run` roda o workflow da branch PADRÃO; a trava é o filtro + o `if` do job."""
        wf = self._arquivo(".github", "workflows", "aviso.yml")
        bloco = wf.split("workflow_run:", 1)[1].split("workflow_dispatch:", 1)[0]
        self.assertIn("branches: [main]", bloco)
        self.assertIn("github.event.workflow_run.event != 'pull_request'", wf)
        self.assertIn("github.event.workflow_run.head_branch == 'main'", wf)
        # nada de artefato da execução que disparou
        for proibido in ("download-artifact", "gh run download", "workflow_run.id",
                         "workflow_run.head_sha"):
            self.assertNotIn(proibido, wf, proibido)
        # o código roda a partir da branch padrão, com o PAT fora do .git
        self.assertIn("persist-credentials: false", wf)
        self.assertIn("github.event.repository.default_branch", wf)
        self.assertIn("actions/checkout@" + "11d5960a326750d5838078e36cf38b85af677262", wf)

    def test_nenhum_workflow_da_carona_e_disparado_por_pull_request(self):
        """Se algum dos 14 ganhar `pull_request`, a carona passa a reagir a código de PR."""
        import glob

        texto = self._arquivo(".github", "workflows", "aviso.yml")
        bloco = texto.split("workflow_run:", 1)[1].split("workflow_dispatch:", 1)[0]
        nomes = re.findall(r"^\s+- '([^']+)'", bloco, re.M)
        self.assertTrue(nomes)
        for nome in nomes:
            arquivo = None
            for caminho in glob.glob(os.path.join(AQUI, ".github", "workflows", "*.yml")):
                if f"name: {nome}" in open(caminho, encoding="utf-8").read():
                    arquivo = caminho
                    break
            self.assertIsNotNone(arquivo, f"workflow listado não existe: {nome}")
            corpo = open(arquivo, encoding="utf-8").read()
            trecho = corpo.split("\non:", 1)[-1]
            gatilhos = trecho.split("\njobs:", 1)[0]
            self.assertNotIn("pull_request", gatilhos, nome)

    def test_pega_carona_nao_cria_ciclo(self):
        """Se o aviso escutasse o chat, seria ciclo: chat → aviso → chat.

        Sem `yaml` de propósito: o runner de CI não tem PyYAML, e contrato offline não instala nada.
        """
        texto = self._arquivo(".github", "workflows", "aviso.yml")
        bloco = texto.split("workflow_run:", 1)[1].split("workflow_dispatch:", 1)[0]
        nomes = re.findall(r"^\s+- '([^']+)'", bloco, re.M)
        self.assertNotIn("chat (motor público)", nomes)
        self.assertNotIn("aviso (mensagem nova → chat)", nomes)
        self.assertTrue(nomes, "workflow_run sem lista de workflows")
        for nome in nomes:
            self.assertNotIn("testes", nome)     # nada de caminho vindo de pull_request

    def test_modulo_nao_tem_segredo_nem_url_de_terceiro(self):
        fonte = self._arquivo("avisar_novo.py")
        for proibido in ("ghp_", "github_pat_", "sk-", "api.telegram.org", "https://api."):
            self.assertNotIn(proibido, fonte, proibido)


if __name__ == "__main__":
    unittest.main(verbosity=2)
