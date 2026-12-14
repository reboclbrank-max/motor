"""Memória e contexto por conversa — conversas FICTÍCIAS, sem rede, sem modelo.

O dono pediu três casos, e são exatamente os três blocos deste arquivo:
  1. **continuidade na mesma conversa** — o que já foi respondido volta, com a data;
  2. **assuntos parecidos em conversas diferentes** — a resposta de uma conversa NÃO serve de
     atalho na outra (era o defeito: o cache casava só `hash(pergunta)`);
  3. **decisão antiga atualizada depois** — vale a entrada mais recente, e a data vai no rodapé
     para o dono poder desconfiar de resposta velha.

Mais o que a correção não pode quebrar:
  * entrada antiga sem procedência (`n`) não serve de atalho, mas o cérebro de reserva continua
    usando — **rotulado** com data e conversa, e dizendo que não é autorização;
  * histórico cortado por `MAX_HISTORICO` deixa **nota visível** em vez de sumir calado;
  * nada aqui executa ação: texto guardado não vira ordem.
"""
import json
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import comum as C  # noqa: E402


def _entrada(pergunta, resposta, em="2026-12-10 09:00", n=None, h=None):
    e = {"p": pergunta, "r": resposta, "em": em, "h": h or C.hash_pergunta(pergunta)}
    if n is not None:
        e["n"] = n
    return e


PERGUNTA = "qual é o prazo combinado para o devlog #7?"
# respostas FICTÍCIAS, cada uma com a marca do assunto de onde veio
RESP_DA_17 = "O prazo combinado é 5 dias, contando da revisão do texto. (assunto: devlog da loja)"
RESP_DA_3 = "O prazo combinado é 10 dias para a feira de inverno. (assunto: feira)"


class ContinuidadeNaMesmaConversa(unittest.TestCase):
    def test_mesma_conversa_recebe_a_resposta_guardada(self):
        guardado = json.dumps([_entrada(PERGUNTA, RESP_DA_17, n=17)])
        with patch.object(C, "ler_remoto", return_value=guardado):
            self.assertEqual(C.cache_exato(PERGUNTA, 17), RESP_DA_17)
            self.assertEqual(C.procedencia_do_cache(PERGUNTA, 17)["em"], "2026-12-10 09:00")

    def test_rodape_da_conversa_mostra_a_data(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "responder.py")) as f:
            arquivo = f.read()
        self.assertIn("resposta de ", arquivo)
        self.assertIn('procedencia or {}).get("em")', arquivo)
        self.assertIn("Se a decisão mudou depois disso", arquivo)


class AssuntosParecidosEmConversasDiferentes(unittest.TestCase):
    def test_resposta_de_outra_conversa_nao_serve_de_atalho(self):
        guardado = json.dumps([_entrada(PERGUNTA, RESP_DA_17, n=17)])
        with patch.object(C, "ler_remoto", return_value=guardado):
            self.assertIsNone(C.cache_exato(PERGUNTA, 3))
            self.assertIsNone(C.procedencia_do_cache(PERGUNTA, 3))

    def test_aviso_no_log_diz_de_qual_conversa_veio(self):
        guardado = json.dumps([_entrada(PERGUNTA, RESP_DA_17, n=17)])
        with patch.object(C, "ler_remoto", return_value=guardado), \
                patch.object(C, "log") as log:
            self.assertIsNone(C.cache_exato(PERGUNTA, 3))
        dito = " ".join(str(a) for a in log.call_args_list)
        self.assertIn("#17", dito)
        self.assertIn("não serve de atalho", dito)

    def test_cada_conversa_recebe_a_sua(self):
        guardado = json.dumps([_entrada(PERGUNTA, RESP_DA_17, n=17),
                               _entrada(PERGUNTA, RESP_DA_3, em="2026-12-11 08:30", n=3)])
        with patch.object(C, "ler_remoto", return_value=guardado):
            self.assertEqual(C.cache_exato(PERGUNTA, 17), RESP_DA_17)
            self.assertEqual(C.cache_exato(PERGUNTA, 3), RESP_DA_3)

    def test_registro_grava_a_conversa_de_origem(self):
        with patch.object(C, "ler_remoto", return_value="[]"), \
                patch.object(C, "escrever_remoto", return_value=True) as escreveu:
            self.assertTrue(C.registrar_resposta_cache(PERGUNTA, RESP_DA_17, 17))
        gravado = json.loads(escreveu.call_args[0][1])
        self.assertEqual(gravado[-1]["n"], 17)
        self.assertEqual(gravado[-1]["em"][:4],
                         C.agora().strftime("%Y-%m-%d %H:%M")[:4])


class DecisaoAntigaAtualizadaDepois(unittest.TestCase):
    def test_vale_a_mais_recente_e_a_data_acompanha(self):
        antiga = _entrada(PERGUNTA, "O prazo combinado é 5 dias.", em="2026-12-10 09:00", n=17)
        nova = _entrada(PERGUNTA, "O prazo combinado mudou para 7 dias.", em="2026-12-12 18:40", n=17)
        with patch.object(C, "ler_remoto", return_value=json.dumps([antiga, nova])):
            self.assertEqual(C.cache_exato(PERGUNTA, 17), "O prazo combinado mudou para 7 dias.")
            self.assertEqual(C.procedencia_do_cache(PERGUNTA, 17)["em"], "2026-12-12 18:40")

    def test_decisao_de_ontem_sem_atualizacao_avisa_a_data(self):
        antiga = _entrada(PERGUNTA, "O prazo combinado é 5 dias.", em="2026-12-10 09:00", n=17)
        with patch.object(C, "ler_remoto", return_value=json.dumps([antiga])):
            proc = C.procedencia_do_cache(PERGUNTA, 17)
        self.assertEqual(proc["em"], "2026-12-10 09:00")
        self.assertEqual(proc["n"], 17)


class EntradaAntigaSemProcedencia(unittest.TestCase):
    def test_nao_serve_de_atalho_com_conversa_conhecida(self):
        legado = json.dumps([_entrada(PERGUNTA, RESP_DA_17)])       # sem "n"
        with patch.object(C, "ler_remoto", return_value=legado), patch.object(C, "log") as log:
            self.assertIsNone(C.cache_exato(PERGUNTA, 17))
        self.assertIn("sem conversa registrada", " ".join(str(a) for a in log.call_args_list))

    def test_continua_servindo_ao_cerebro_de_reserva(self):
        legado = json.dumps([_entrada(PERGUNTA, RESP_DA_17)])
        with patch.object(C, "ler_remoto", return_value=legado):
            self.assertEqual(C.resposta_de_reserva(PERGUNTA), RESP_DA_17)
            self.assertIsNone(C.procedencia_da_reserva(PERGUNTA)["n"])

    def test_reserva_rotula_origem_e_nao_e_autorizacao(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "responder.py")) as f:
            fonte = f.read()
        self.assertIn("não é autorização para executar", fonte)
        self.assertIn("pode estar desatualizado", fonte)
        self.assertIn("de conversa não registrada", fonte)


class HistoricoCortadoNaoSomeCalado(unittest.TestCase):
    def _comentarios(self, quantos, tamanho):
        return [{"id": 1000 + i, "user": {"login": "reboclbrank-max"},
                 "body": f"mensagem fictícia {i} " + "x" * tamanho} for i in range(quantos)]

    def test_nota_aparece_quando_o_comeco_fica_fora(self):
        comentarios = self._comentarios(6, 15000)      # 90.000 > MAX_HISTORICO (60.000)
        with patch.object(C, "comentarios_da_conversa_verificados", return_value=comentarios):
            h = C.historico_da_conversa(17)
        self.assertIn("NOTA DO SISTEMA", h[0]["content"])
        self.assertIn("não é fala do dono", h[0]["content"])
        self.assertIn("não couberam no histórico", h[0]["content"])
        import re as _re
        fora = int(_re.search(r"\]\s*(\d+)\s+mensagem", h[0]["content"]).group(1))
        self.assertGreaterEqual(fora, 2)
        self.assertGreaterEqual(len(h) - 1, 1)

    def test_sem_corte_nao_entra_nota(self):
        comentarios = self._comentarios(3, 100)
        with patch.object(C, "comentarios_da_conversa_verificados", return_value=comentarios):
            h = C.historico_da_conversa(17)
        self.assertEqual(len(h), 3)
        self.assertNotIn("NOTA DO SISTEMA", h[0]["content"])

    def test_conversa_vazia_continua_vazia(self):
        with patch.object(C, "comentarios_da_conversa_verificados", return_value=[]):
            self.assertEqual(C.historico_da_conversa(17), [])

    def test_leitura_falha_nao_vira_conversa_vazia(self):
        def explode(_n):
            raise RuntimeError("comentarios_nao_observaveis")
        with patch.object(C, "comentarios_da_conversa_verificados", side_effect=explode):
            with self.assertRaises(RuntimeError):
                C.historico_da_conversa(17)


if __name__ == "__main__":
    unittest.main(verbosity=2)
