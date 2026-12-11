#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Contrato da PROVA DE EXECUÇÃO (11/12/2026) — offline, sem modelo, sem ação real.

Regra sob teste: uma afirmação de execução só é aceita quando vem do **resultado da ferramenta
chamada naquele turno, para aquela ação e aquele alvo**. E o contrário também vale: ausência de
prova NÃO é prova de que a ação não aconteceu — o texto final tem de dizer qual dos quatro casos
ocorreu (`confirmada`, `falhou`, `desconhecida`, `nao_chamada`).

Casos fictícios cobertos: documento que imita "sucesso" sem ferramenta executada; resultado de
outra ação ou de outro alvo; ferramenta que falhou; resultado parcial/desconhecido; duas ações no
mesmo turno com apenas uma bem-sucedida; e a garantia de não reenvio.
"""
import unittest
from unittest.mock import patch

import comum as C

PROVA_OK = {"ferramenta": "TRABALHO", "argumento": "registrar_etapa",
            "resultado": "✅ resultado salvo em pauta.md (sha abc123)"}


class ImitacaoESemProva(unittest.TestCase):
    def test_documento_que_imita_sucesso_nao_confirma(self):
        # A memória diz "✅ criado com sucesso". Isso é TEXTO de documento, não resultado de
        # ferramenta de escrita: ler documento nunca confirma escrita.
        provas = [{"ferramenta": "ARQUIVO", "argumento": "MEMORIA/notas.md",
                   "resultado": "✅ pauta.md criado com sucesso em 10/12/2026"}]
        estado, _ = C.status_da_acao("Criei o arquivo pauta.md.", provas, "arquivo")
        self.assertEqual(estado, "nao_chamada")

    def test_leitura_de_repositorio_tambem_nao_confirma(self):
        provas = [{"ferramenta": "REPO", "argumento": "agente/MEMORIA/estado.md",
                   "resultado": "✅ arquivo pauta.md criado com sucesso"}]
        self.assertEqual(C.status_da_acao("Criei o arquivo pauta.md.", provas, "arquivo")[0],
                         "nao_chamada")

    def test_sem_prova_nenhuma_diz_que_nao_chamou(self):
        texto, avisos = C.verificar_acoes("Criei o arquivo pauta.md com o roteiro.", [])
        self.assertIn("nenhuma ferramenta foi chamada", texto)
        self.assertIn("não executei", texto)
        self.assertIn("nao_chamada", " ".join(avisos))

    def test_ausencia_de_prova_nao_afirma_que_a_acao_nao_aconteceu(self):
        # "não executei" é sobre mim; o mundo pode ter mudado por fora. O texto tem de dizer isso.
        texto, _ = C.verificar_acoes("Publiquei o relatório no site.", [])
        self.assertIn("não sei se algo fora do chat fez", texto)
        self.assertNotIn("não foi publicado", texto.lower())


class OutraAcaoOuOutroAlvo(unittest.TestCase):
    def test_prova_de_outra_acao_nao_confirma(self):
        # TRABALHO confirmou arquivo; a frase é de publicação → ferramenta não é a da ação.
        self.assertEqual(C.status_da_acao("Publiquei o relatório no site.", [PROVA_OK],
                                          "publicacao")[0], "nao_chamada")

    def test_prova_de_outro_alvo_nao_confirma(self):
        provas = [{"ferramenta": "TRABALHO", "argumento": "registrar_etapa",
                   "resultado": "✅ resultado salvo em outro.md (sha abc)"}]
        self.assertEqual(C.status_da_acao("Criei o arquivo pauta.md.", provas, "arquivo")[0],
                         "nao_chamada")

    def test_alvo_parecido_com_outro_nome_nao_confirma(self):
        # "pauta.md" × "pauta-final.md": nome parecido NÃO é o mesmo alvo. Sem esta checagem, a
        # prova de outro arquivo confirmaria a frase por causa da palavra em comum.
        provas = [{"ferramenta": "TRABALHO", "argumento": "salvar pauta-final.md",
                   "resultado": "✅ salvo"}]
        self.assertEqual(C.status_da_acao("Criei o arquivo pauta.md.", provas, "arquivo")[0],
                         "nao_chamada")

    def test_prova_do_alvo_certo_confirma(self):
        self.assertEqual(C.status_da_acao("Criei o arquivo pauta.md.", [PROVA_OK], "arquivo")[0],
                         "confirmada")


class FalhaParcialDesconhecida(unittest.TestCase):
    def test_ferramenta_que_falhou_e_dita_como_falha(self):
        provas = [{"ferramenta": "PUBLICAR", "argumento": "publicar relatório",
                   "resultado": "❌ falhou: 403 no canal"}]
        texto, avisos = C.verificar_acoes("Publiquei o relatório no site.", provas)
        self.assertIn("falhou", texto)
        self.assertIn("403", texto)
        self.assertEqual(avisos, ["publicacao:falhou"])

    def test_resultado_parcial_e_desconhecido_nao_vira_falha_nem_sucesso(self):
        provas = [{"ferramenta": "PUBLICAR", "argumento": "publicar relatório",
                   "resultado": "fila aceitou o pedido; estado desconhecido"}]
        texto, avisos = C.verificar_acoes("Publiquei o relatório no site.", provas)
        self.assertIn("resultado **desconhecido**", texto)
        self.assertNotIn("falhou", texto)
        self.assertEqual(avisos, ["publicacao:desconhecida"])

    def test_url_ou_sha_sozinho_nao_e_sucesso(self):
        provas = [{"ferramenta": "PUBLICAR", "argumento": "publicar relatório",
                   "resultado": "GET http://exemplo/relatorio 404"}]
        self.assertEqual(C.status_da_acao("Publiquei o relatório.", provas, "publicacao")[0],
                         "desconhecida")


class DuasAcoesNoMesmoTurno(unittest.TestCase):
    def test_so_uma_confirmada(self):
        texto, avisos = C.verificar_acoes(
            "Criei o arquivo pauta.md e publiquei o site do jogo.", [PROVA_OK])
        # a parte confirmada continua afirmada (com prova); a outra vira aviso honesto
        self.assertIn("Criei o arquivo pauta.md.", texto)
        self.assertIn("publicacao", texto)
        self.assertIn("nenhuma ferramenta foi chamada", texto)
        self.assertNotIn("publiquei o site", texto.lower())
        self.assertEqual(avisos, ["publicacao:nao_chamada"])

    def test_ambas_confirmadas_fica_intacta(self):
        provas = [PROVA_OK, {"ferramenta": "PUBLICAR", "argumento": "publicar site do jogo",
                             "resultado": "✅ publicado no site do jogo"}]
        frase = "Criei o arquivo pauta.md e publiquei o site do jogo."
        self.assertEqual(C.verificar_acoes(frase, provas), (frase, []))

    def test_senha_nunca_confirma(self):
        provas = [{"ferramenta": "TRABALHO", "argumento": "senha", "resultado": "✅ senha alterada"}]
        estado, _ = C.status_da_acao("Troquei a senha do painel.", provas, "senha")
        self.assertEqual(estado, "nao_chamada")


class NaoReenviaENaoVaza(unittest.TestCase):
    def test_verificar_acoes_nao_executa_nem_reenvia_nada(self):
        with patch.object(C, "executar_ferramenta", side_effect=AssertionError("não pode executar")), \
                patch.object(C, "_chamar_provedor", side_effect=AssertionError("não pode chamar")):
            C.verificar_acoes("Criei o arquivo pauta.md. Publiquei o site. Troquei a senha.", [])
        self.assertEqual(C.evidencias(), [])      # nada foi registrado como prova

    def test_prova_de_turno_anterior_nao_vale(self):
        C.limpar_evidencias()
        C.registrar_evidencia("TRABALHO", "registrar_etapa", "✅ resultado salvo em pauta.md")
        self.assertEqual(C.status_da_acao("Criei o arquivo pauta.md.", C.evidencias(), "arquivo")[0],
                         "confirmada")
        C.limpar_evidencias()                      # nova mensagem
        self.assertEqual(C.status_da_acao("Criei o arquivo pauta.md.", C.evidencias(), "arquivo")[0],
                         "nao_chamada")

    def test_entrada_estranha_nao_quebra(self):
        for texto, provas in [("", []), (None, None), ("x" * 5000, [None]), ("🤖", [{}]),
                              ("Criei.", [{"resultado": None, "ferramenta": None}])]:
            saida, avisos = C.verificar_acoes(texto, provas)
            self.assertIsInstance(saida, str)
            self.assertIsInstance(avisos, list)


class LigacaoComOTurno(unittest.TestCase):
    """A prova tem de ser a do turno REAL: registrar_evidencia dentro de responder_com_ferramentas."""

    def _turno(self, resultado_da_ferramenta):
        C.limpar_evidencias()
        with patch.object(C, "ler_remoto", return_value=""), \
                patch.object(C, "ler_de", return_value=""), \
                patch.object(C, "chamar_llm", side_effect=[
                    ('Criei o arquivo pauta.md. [[TRABALHO: {"acao":"criar","objetivo":"pauta"}]]',
                     "falso", None),
                    ("Criei o arquivo pauta.md.", "falso", None)]), \
                patch.object(C, "executar_ferramenta", return_value=resultado_da_ferramenta), \
                patch.object(C, "escrever_remoto", return_value=None):
            return C.responder_com_ferramentas([{"role": "user", "content": "cria pauta.md"}])

    def test_os_quatro_desfechos_pelo_caminho_real(self):
        # confirmada: a frase fica e nada é avisado; os outros três geram aviso com o estado.
        casos = [("✅ arquivo pauta.md salvo (sha abc123)", None, "Criei o arquivo pauta.md."),
                 ("❌ falhou: disco cheio", "arquivo:falhou", "falhou"),
                 ("pedido enfileirado; estado desconhecido", "arquivo:desconhecida", "desconhecido")]
        for resultado, aviso, marca in casos:
            texto, _motor, _usos, _erro = self._turno(resultado)
            final, avisos = C.verificar_acoes(texto, C.evidencias())
            if aviso is None:
                self.assertEqual(avisos, [], resultado)
            else:
                self.assertEqual(avisos, [aviso], resultado)
            self.assertIn(marca, final)

    def test_sem_ferramenta_chamada_o_turno_nao_confirma_nada(self):
        C.limpar_evidencias()
        final, avisos = C.verificar_acoes("Criei o arquivo pauta.md.", C.evidencias())
        self.assertEqual(avisos, ["arquivo:nao_chamada"])


if __name__ == "__main__":
    unittest.main()
