"""FALHAS, CONCORRÊNCIA E REINÍCIO no aviso — dados fictícios, nenhuma rede.

O `teste-aviso-issue-nova.py` cobra o comportamento normal (issue nova acorda, terceiro não
acorda, etc.). Este arquivo cobra o que dá errado — que é onde a perda silenciosa e o disparo
repetido moram:

  A. reserva antiga + leitura de runs que falha → não dispara, não perde a reserva;
  B. reserva confirmada por run existente, com alvo de ISSUE → fecha as DUAS marcas, sem disparar;
  C. dispatch que falha e volta no tique seguinte → exatamente um disparo, uma marca avançada;
  D. duas verificações concorrentes no caminho de ISSUE → uma reserva vence, a outra não dispara;
     e a saída conta a issue avisada (`avisados_total`), não zero;
  E. primeiro run sem acesso ao repositório → não semeia, não dispara, não inventa marca zero;
  F. comentário que chega DEPOIS da leitura → avisa uma vez no tique seguinte, sem repetir o
     anterior;
  G. primeiro run com issue nova dentro da janela → **não dispara** (trava de ativação): o acervo
     antigo não é processado, e o custo disso está medido e declarado — a issue fica para o cron.

Nada aqui chama provedor, publica mensagem, toca credencial ou lê conversa real.
"""
import datetime
import importlib.util
import os
import sys
import unittest

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AQUI)

import avisar_novo as N          # noqa: E402


def _carregar(nome, arquivo):
    spec = importlib.util.spec_from_file_location(nome, os.path.join(AQUI, arquivo))
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


T = _carregar("teste_aviso_de_mensagem", "teste-aviso-de-mensagem.py")
I = _carregar("teste_aviso_issue_nova", "teste-aviso-issue-nova.py")

AGORA = I.AGORA
MINUTO = datetime.timedelta(minutes=1)


def rodar(gh, seco=False, agora=AGORA):
    """Roda o fluxo capturando o log (o log é público: aqui só se conta, não se transcreve)."""
    saida, log = T.capturar(N.verificar, gh=gh, seco=seco, agora=agora)
    return saida, log


class FalhasQueNaoPodemVirarDisparo(unittest.TestCase):
    def test_reserva_antiga_com_runs_ilegiveis_nao_dispara_nem_perde_a_reserva(self):
        estado = I.estado(pendente={"desde": I._iso(AGORA - 10 * MINUTO),
                                    "alvo": 950, "alvo_issue": 0})
        gh = I.GitHubFalsoComRespostas(estado=estado, comentarios=[I.comentario(950, 17)])
        gh.quebrar("/actions/")
        saida, _ = rodar(gh)
        self.assertEqual(saida["estado"], "sem_confirmacao")
        self.assertEqual(len(gh.posts_de_dispatch()), 0)
        # a reserva continua de pé: no próximo tique ainda dá para confirmar
        self.assertIsNotNone(gh.estado_atual()["pendente"])
        self.assertEqual(gh.estado_atual()["ultimo_id"], 900)

    def test_dispatch_que_falha_e_volta_da_um_unico_disparo(self):
        gh = I.GitHubFalsoComRespostas(estado=I.estado(),
                                       comentarios=[I.comentario(950, 17)],
                                       issues=[I.conversa(17, 4000)])
        gh.quebrar("/dispatches")
        saida, _ = rodar(gh)
        self.assertEqual(saida["estado"], "nao_enviado")
        self.assertEqual(gh.estado_atual()["ultimo_id"], 900)      # marca NÃO avançou
        self.assertIsNone(gh.estado_atual()["pendente"])           # reserva desfeita

        gh.falhas.clear()
        saida2, _ = rodar(gh, agora=AGORA + 5 * MINUTO)
        self.assertEqual(saida2["estado"], "aviso_enviado")
        self.assertEqual(len(gh.posts_de_dispatch()), 1)           # um só pedido no total
        self.assertEqual(gh.estado_atual()["ultimo_id"], 950)

        # terceiro tique: nada novo, nada disparado
        saida3, _ = rodar(gh, agora=AGORA + 10 * MINUTO)
        self.assertEqual(saida3["estado"], "sem_acao")
        self.assertEqual(len(gh.posts_de_dispatch()), 1)

    def test_reinicio_com_reserva_confirmada_fecha_as_duas_marcas_sem_disparar(self):
        estado = I.estado(pendente={"desde": I._iso(AGORA - 30 * MINUTO),
                                    "alvo": 950, "alvo_issue": 5000})
        gh = I.GitHubFalsoComRespostas(
            estado=estado, comentarios=[I.comentario(950, 17)], issues=[I.conversa(17, 4000)],
            runs=[T.run(1, AGORA - 25 * MINUTO)])
        saida, _ = rodar(gh)
        self.assertEqual(saida["estado"], "aviso_confirmado")
        self.assertEqual(len(gh.posts_de_dispatch()), 0)
        final = gh.estado_atual()
        self.assertEqual(final["ultimo_id"], 950)
        self.assertEqual(final["ultimo_issue_id"], 5000)
        self.assertIsNone(final["pendente"])

    def test_primeiro_run_sem_acesso_nao_semeia_nem_dispara(self):
        gh = I.GitHubFalsoComRespostas(estado=None, comentarios=[I.comentario(950, 17)],
                                       repo_visivel=False)
        saida, _ = rodar(gh)
        self.assertEqual(saida["estado"], "sem_leitura_de_estado")
        self.assertEqual(len(gh.posts_de_dispatch()), 0)
        self.assertEqual(len(gh.gravacoes_de_estado()), 0)   # nada de marca zero inventada


class Concorrencia(unittest.TestCase):
    def test_duas_verificacoes_no_caminho_de_issue_so_uma_dispara(self):
        banco = T.Banco(I.estado())
        gh1 = I.GitHubFalsoComRespostas(estado=I.estado(), issues=[I.conversa(20, 4100)],
                                        banco=banco)
        gh2 = I.GitHubFalsoComRespostas(estado=I.estado(), issues=[I.conversa(20, 4100)],
                                        banco=banco, congelar=True)   # leu antes da gravação
        primeira, _ = rodar(gh1)
        segunda, _ = rodar(gh2)
        self.assertEqual(primeira["estado"], "aviso_enviado")
        self.assertEqual(segunda["estado"], "reserva_perdida")
        self.assertEqual(len(gh1.posts_de_dispatch()), 1)
        self.assertEqual(len(gh2.posts_de_dispatch()), 0)
        self.assertEqual(banco.estado["ultimo_issue_id"], 4100)

    def test_saida_conta_a_issue_avisada_e_nao_zero(self):
        """`avisados` é só comentário (contrato antigo). Quem dispara por ISSUE precisa de um
        número que não minta para a máquina: `avisados_total`."""
        gh = I.GitHubFalsoComRespostas(estado=I.estado(), issues=[I.conversa(20, 4100)])
        saida, log = rodar(gh)
        self.assertEqual(saida["estado"], "aviso_enviado")
        self.assertEqual(saida["avisados"], 0)          # nenhum comentário novo
        self.assertEqual(saida["avisados_issues"], 1)
        self.assertEqual(saida["avisados_total"], 1)    # <- o número que não mente


class ReinicioEfluxo(unittest.TestCase):
    def test_comentario_que_chega_depois_da_leitura_avisa_uma_vez(self):
        gh = I.GitHubFalsoComRespostas(estado=I.estado(), comentarios=[I.comentario(950, 17)],
                                       issues=[I.conversa(17, 4000)])
        rodar(gh)
        self.assertEqual(len(gh.posts_de_dispatch()), 1)
        gh.comentarios.append(I.comentario(960, 17))
        saida, _ = rodar(gh, agora=AGORA + 5 * MINUTO)
        self.assertEqual(saida["estado"], "aviso_enviado")
        self.assertEqual(saida["avisados"], 1)
        self.assertEqual(len(gh.posts_de_dispatch()), 2)      # um por tique, nunca dois iguais
        self.assertEqual(gh.estado_atual()["ultimo_id"], 960)

        saida3, _ = rodar(gh, agora=AGORA + 10 * MINUTO)
        self.assertEqual(saida3["estado"], "sem_acao")
        self.assertEqual(len(gh.posts_de_dispatch()), 2)

    def test_primeiro_run_com_issue_nova_nao_dispara_mas_semeia(self):
        """TRAVA DE ATIVAÇÃO, cobrada como contrato: no primeiro run o aviso NÃO dispara por
        issue — nem por uma recém-criada. O acervo antigo fica de fora por construção; o preço é
        que a issue nova espera o cron do chat. Preferimos declarar o preço a arriscar disparar
        em cima de tudo que já existe."""
        antigo = I.comentario(800, 17)
        antigo["created_at"] = I._iso(AGORA - datetime.timedelta(days=3))
        gh = I.GitHubFalsoComRespostas(estado=None, comentarios=[antigo],
                                       issues=[I.conversa(21, 4200)])
        saida, _ = rodar(gh)
        self.assertEqual(saida["estado"], "semente")
        self.assertEqual(len(gh.posts_de_dispatch()), 0)
        final = gh.estado_atual()
        self.assertEqual(final["ultimo_issue_id"], 4200)   # a issue nova vira ponto de partida
        self.assertEqual(final["ultimo_id"], 800)

        # e a partir daí só o que for MAIOR acorda
        gh.issues.append(I.conversa(22, 4300))
        saida2, _ = rodar(gh, agora=AGORA + 5 * MINUTO)
        self.assertEqual(saida2["estado"], "aviso_enviado")
        self.assertEqual(saida2["avisados_total"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
