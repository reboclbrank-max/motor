"""Memória e contexto por conversa — conversas FICTÍCIAS, sem rede, sem modelo.

Casos que o dono pediu, e os que a correção não pode quebrar:

  1. **cache velho**: a resposta guardada diz "5 dias"; depois, NA MESMA conversa, a decisão muda
     para "7 dias" **sem ninguém repetir a pergunta**; a pergunta original volta. O atalho não pode
     devolver "5 dias" como atual.
  2. **pergunta de calendário**: "hoje", "esta semana", "ontem" — resposta de outro dia não serve.
  3. **cache comprovadamente válido continua servindo** (mesma conversa, conversa parada, mesmo dia
     quando a pergunta depende da data).
  4. **assuntos parecidos em conversas diferentes** e **decisão atualizada depois** (rodada anterior).
  5. **log público sem identificação**: nenhum número de conversa, nenhuma data, nenhum conteúdo.
"""
import json
import os
import re
import sys
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import comum as C  # noqa: E402

PERGUNTA = "qual é o prazo combinado para o devlog #7?"
PERGUNTA_DO_DIA = "quantos seguidores a loja tem hoje?"
RESP_DA_17 = "O prazo combinado é 5 dias, contando da revisão do texto. (assunto: devlog da loja)"
RESP_DA_3 = "O prazo combinado é 10 dias para a feira de inverno. (assunto: feira)"

LOG_17 = ("# Conversa #17 — registro automático\n\n"
          "- **10/12 09:00** — dono: qual é o prazo? → eu: 5 dias.")
LOG_17_DEPOIS = LOG_17 + "\n\n- **12/12 18:40** — dono: mudou: agora são 7 dias. → eu: anotado, 7 dias."
LOG_3 = ("# Conversa #3 — registro automático\n\n"
         "- **11/12 14:00** — dono: e a feira? → eu: 10 dias.")


def _ler_falso(logs):
    """`C.ler` de mentira: só os arquivos de conversa existem, com o texto dado."""
    def ler(caminho, padrao=""):
        m = re.match(r"MEMORIA/conversas/issue-(\d+)\.md$", str(caminho))
        if m and int(m.group(1)) in logs:
            return logs[int(m.group(1))]
        return padrao
    return ler


def _em(dias_atras=0):
    """Instante UTC de `dias_atras` atrás (o cache guarda em UTC; o dia é comparado no fuso local)."""
    return (datetime.now(timezone.utc) - timedelta(days=dias_atras)).strftime("%Y-%m-%d %H:%M")


def _entrada(pergunta, resposta, conversa=None, impressao=None, em=None):
    e = {"p": pergunta, "r": resposta, "em": em or _em(0), "h": C.hash_pergunta(pergunta)}
    if conversa is not None:
        e["n"] = conversa
        e["l"] = impressao
        e["d"] = C._hash_das_fontes_de_decisao()      # carimbo das fontes de decisão
    return e


class Base(unittest.TestCase):
    def setUp(self):
        self.logs_ditos = []
        self._orig = {n: getattr(C, n) for n in ("log", "ler", "ler_remoto", "_ler_remoto_sem_log")}
        C.log = lambda m: self.logs_ditos.append(str(m))
        C._ler_remoto_sem_log = lambda caminho, padrao="": padrao   # nada de rede nos testes
        C.esquecer_fontes_de_decisao()

    def tearDown(self):
        for nome, valor in self._orig.items():
            setattr(C, nome, valor)

    def cenario(self, logs, entradas):
        """`ler` com os logs fictícios; devolve o `l` atual de cada conversa."""
        C.ler = _ler_falso(logs)
        C.ler_remoto = lambda *a, **k: json.dumps(entradas)
        return {n: C._impressao_da_conversa(n) for n in logs}


# ============================================================ 1. cache velho (decisão mudou)
class CacheVencido(Base):
    def test_decisao_muda_sem_ninguem_repetir_a_pergunta(self):
        # 1º momento: conversa parada no log de 10/12, cache diz "5 dias"
        impressao = self.cenario({17: LOG_17}, [])
        entrada = _entrada(PERGUNTA, RESP_DA_17, conversa=17, impressao=impressao[17], em=_em(0))
        with patch.object(C, "ler_remoto", return_value=json.dumps([entrada])):
            self.assertEqual(C.cache_exato(PERGUNTA, 17), RESP_DA_17)   # válido ainda

        # 2º momento: o dono mudou a decisão na MESMA conversa, sem repetir a pergunta
        self.cenario({17: LOG_17_DEPOIS}, [])
        with patch.object(C, "ler_remoto", return_value=json.dumps([entrada])):
            self.assertIsNone(C.cache_exato(PERGUNTA, 17))
        self.assertTrue(any("conversa mudou depois" in d for d in self.logs_ditos), self.logs_ditos)

    def test_entrada_sem_impressao_nao_serve(self):
        self.cenario({17: LOG_17}, [])
        entrada = _entrada(PERGUNTA, RESP_DA_17, conversa=17, impressao=None, em=_em(0))
        with patch.object(C, "ler_remoto", return_value=json.dumps([entrada])):
            self.assertIsNone(C.cache_exato(PERGUNTA, 17))

    def test_registro_guarda_impressao_da_conversa(self):
        self.cenario({17: LOG_17}, [])
        with patch.object(C, "ler_remoto", return_value="[]"), \
                patch.object(C, "escrever_remoto", return_value=True) as escreveu:
            C.registrar_resposta_cache(PERGUNTA, RESP_DA_17, 17)
        gravada = json.loads(escreveu.call_args[0][1])[-1]
        self.assertEqual(gravada["n"], 17)
        self.assertEqual(gravada["l"], C._impressao_da_conversa(17))


# ============================================================ 2. perguntas de calendário
class PerguntaDeCalendario(Base):
    def test_hoje_nao_usa_resposta_de_ontem(self):
        impressao = self.cenario({17: LOG_17}, {})
        entrada = _entrada(PERGUNTA_DO_DIA, "34 seguidores.", conversa=17,
                           impressao=impressao[17], em=_em(1))
        with patch.object(C, "ler_remoto", return_value=json.dumps([entrada])):
            self.assertIsNone(C.cache_exato(PERGUNTA_DO_DIA, 17))
        self.assertTrue(any("depende da data" in d for d in self.logs_ditos), self.logs_ditos)

    def test_hoje_usa_resposta_do_mesmo_dia_com_conversa_parada(self):
        impressao = self.cenario({17: LOG_17}, {})
        entrada = _entrada(PERGUNTA_DO_DIA, "34 seguidores hoje.", conversa=17,
                           impressao=impressao[17], em=_em(0))
        with patch.object(C, "ler_remoto", return_value=json.dumps([entrada])):
            self.assertEqual(C.cache_exato(PERGUNTA_DO_DIA, 17), "34 seguidores hoje.")

    def test_esta_semana_e_ontem_tambem_contam_como_calendario(self):
        for pergunta in ("o que fizemos esta semana?",
                         "quanto vendemos ontem?",
                         "como está a fila agora?"):
            self.assertTrue(C.RE_DEPENDE_DA_DATA.search(pergunta), pergunta)

    def test_pergunta_atemporal_nao_e_tratada_como_calendario(self):
        for pergunta in ("qual é o prazo combinado?",
                         "quem aprovou o orçamento?",
                         "qual o nome do jogo?"):
            self.assertFalse(C.RE_DEPENDE_DA_DATA.search(pergunta), pergunta)


# ============================================================ 3. cache válido preservado
class CacheValidoContinuaServindo(Base):
    def test_conversa_parada_no_mesmo_dia_serve(self):
        impressao = self.cenario({17: LOG_17}, {})
        entrada = _entrada(PERGUNTA, RESP_DA_17, conversa=17, impressao=impressao[17], em=_em(0))
        with patch.object(C, "ler_remoto", return_value=json.dumps([entrada])):
            self.assertEqual(C.cache_exato(PERGUNTA, 17), RESP_DA_17)
            self.assertEqual(C.procedencia_do_cache(PERGUNTA, 17)["em"], entrada["em"])

    def test_entrada_antiga_demais_nao_serve(self):
        impressao = self.cenario({17: LOG_17}, {})
        entrada = _entrada(PERGUNTA, RESP_DA_17, conversa=17,
                           impressao=impressao[17], em=_em(C.CACHE_VALIDADE_DIAS + 5))
        with patch.object(C, "ler_remoto", return_value=json.dumps([entrada])):
            self.assertIsNone(C.cache_exato(PERGUNTA, 17))
        self.assertTrue(any("antiga demais" in d for d in self.logs_ditos), self.logs_ditos)

    def test_decisao_mais_recente_vence(self):
        impressao = self.cenario({17: LOG_17}, {})
        antiga = _entrada(PERGUNTA, "5 dias.", conversa=17, impressao=impressao[17], em=_em(2))
        nova = _entrada(PERGUNTA, "7 dias.", conversa=17, impressao=impressao[17], em=_em(0))
        with patch.object(C, "ler_remoto", return_value=json.dumps([antiga, nova])):
            self.assertEqual(C.cache_exato(PERGUNTA, 17), "7 dias.")


# ============================================================ 4. conversas diferentes
class AssuntosParecidosEmConversasDiferentes(Base):
    def test_resposta_de_outra_conversa_nao_serve(self):
        impressao = self.cenario({17: LOG_17, 3: LOG_3}, {})
        entrada = _entrada(PERGUNTA, RESP_DA_17, conversa=17, impressao=impressao[17])
        with patch.object(C, "ler_remoto", return_value=json.dumps([entrada])):
            self.assertIsNone(C.cache_exato(PERGUNTA, 3))
        self.assertTrue(any("outra conversa" in d for d in self.logs_ditos), self.logs_ditos)

    def test_cada_conversa_recebe_a_sua(self):
        impressao = self.cenario({17: LOG_17, 3: LOG_3}, {})
        entradas = [_entrada(PERGUNTA, RESP_DA_17, conversa=17, impressao=impressao[17]),
                    _entrada(PERGUNTA, RESP_DA_3, conversa=3, impressao=impressao[3])]
        with patch.object(C, "ler_remoto", return_value=json.dumps(entradas)):
            self.assertEqual(C.cache_exato(PERGUNTA, 17), RESP_DA_17)
            self.assertEqual(C.cache_exato(PERGUNTA, 3), RESP_DA_3)

    def test_entrada_legada_sem_procedencia_nao_serve_de_atalho(self):
        self.cenario({17: LOG_17}, {})
        legado = json.dumps([_entrada(PERGUNTA, RESP_DA_17)])
        with patch.object(C, "ler_remoto", return_value=legado):
            self.assertIsNone(C.cache_exato(PERGUNTA, 17))
        self.assertTrue(any("sem procedência" in d for d in self.logs_ditos), self.logs_ditos)

    def test_legado_nao_vai_para_a_reserva_sem_procedencia(self):
        """Mudou no 3º ciclo: sem saber de que conversa veio, a reserva NÃO mostra a resposta.

        Antes o cérebro de reserva atravessava conversas e só rotulava; o dono pediu que não
        misture assunto sem autorização — e procedência desconhecida não é autorização.
        """
        self.cenario({17: LOG_17}, {})
        with patch.object(C, "ler_remoto", return_value=json.dumps([_entrada(PERGUNTA, RESP_DA_17)])):
            self.assertIsNone(C.resposta_de_reserva(PERGUNTA, 17))
            self.assertIsNone(C.resposta_de_reserva(PERGUNTA))


# ============================================================ 5. log público
class LogPublicoSemIdentificacao(Base):
    def test_nenhum_log_do_cache_tem_numero_ou_data_de_conversa(self):
        self.cenario({17: LOG_17_DEPOIS}, {})
        casos = [
            ("17", [entrada_qualquer(17, "sem procedência")]),
            ("17", [entrada_qualquer(3, "outra conversa")]),
            ("17", [entrada_qualquer(17, "conversa mudou depois")]),
        ]
        for conv, entradas in casos:
            with patch.object(C, "ler_remoto", return_value=json.dumps(entradas)):
                C.cache_exato(PERGUNTA, int(conv))
        for linha in self.logs_ditos:
            self.assertNotIn("#", linha, linha)
            self.assertNotIn(str(datetime.now().year), linha, linha)
            self.assertRegex(linha, r"\(motivo: [^)]+\)$")
            self.assertNotRegex(linha, r"\d")

    def test_fonte_do_chat_nao_imprime_numero_de_conversa(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "responder.py")) as f:
            fonte = f.read()
        self.assertNotIn('conversa #{numero}', fonte)
        self.assertNotIn("| marca: {marca}", fonte)

    def test_outras_varreduras_tambem_sem_numero(self):
        pasta = os.path.dirname(os.path.abspath(__file__))
        for nome in ("varrer.py", "sentinela.py"):
            with open(os.path.join(pasta, nome)) as f:
                fonte = f.read()
            self.assertNotIn("conversa #{", fonte, nome)
            self.assertNotIn("conversa #{numero}", fonte, nome)

    def test_pedido_de_credencial_nao_aparece_em_log(self):
        self.cenario({17: LOG_17}, {})
        with patch.object(C, "ler_remoto", return_value=json.dumps([_entrada(PERGUNTA, RESP_DA_17)])):
            C.cache_exato(PERGUNTA, 17)
        juntos = " ".join(self.logs_ditos).lower()
        for proibido in ("senha", "token", "ghp_", "sk-"):
            self.assertNotIn(proibido, juntos)


def entrada_qualquer(conversa, cenario):
    """Entrada que força cada porta de recusa (o motivo é o que interessa no log)."""
    if cenario == "sem procedência":
        return _entrada(PERGUNTA, RESP_DA_17)
    if cenario == "outra conversa":
        return _entrada(PERGUNTA, RESP_DA_17, conversa=3, impressao="ffffffffffffffff")
    # conversa mudou depois: impressão que não corresponde ao log atual
    return _entrada(PERGUNTA, RESP_DA_17, conversa=conversa, impressao="0000000000000000")


if __name__ == "__main__":
    unittest.main(verbosity=2)
