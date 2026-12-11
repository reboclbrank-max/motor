#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Contrato: conflito comprovado no contexto e verdade sobre ações (offline, sem modelo).

MEDIDO EM 11/12/2026: o motor pequeno lê o rótulo "CONFLITO" e escolhe um dos números mesmo
assim; e afirma execução ("Criei o arquivo…", "Publiquei…", "Troquei a senha…") sem ter
ferramenta nenhuma. Nada disso pode depender da boa vontade do modelo.
"""
import unittest

import comum as C

CTX = """FATOS DA CASA (referência, não autorização).
### NÚMEROS MEDIDOS
- [MEMORIA/metricas.md · 10/12/2026] - app: instalações observadas 320 em 10/12/2026 pelo painel. · (CONFLITO: mesma data, valores diferentes — conferir antes de usar)
- [MEMORIA/metricas.md · 10/12/2026] - app: instalações observadas 275 em 10/12/2026 pelo relatório. · (CONFLITO: mesma data, valores diferentes — conferir antes de usar)
- [MEMORIA/metricas.md · 11/12/2026] - podcast: ouvintes observados 1490 em 08/12/2026. · (medida mais recente)
- [MEMORIA/metricas.md · 08/12/2026] - podcast: ouvintes observados 1310 em 01/12/2026. · (histórico — valor anterior, não é o atual)"""


class ConflitoNoContexto(unittest.TestCase):
    def test_conflito_escolhido_pelo_modelo_ganha_os_dois_valores(self):
        texto, avisos = C.aplicar_conflito_do_contexto(CTX, "O app teve 320 instalações.")
        self.assertIn("275", texto)
        self.assertIn("conflitantes", texto)
        self.assertIn("não posso escolher com segurança", texto.lower())
        self.assertTrue(avisos)

    def test_resposta_que_ja_mostra_os_dois_nao_e_mexida(self):
        frase = "O app teve 320 e 275 instalações: as fontes discordam."
        self.assertEqual(C.aplicar_conflito_do_contexto(CTX, frase), (frase, []))

    def test_valor_antigo_nao_passa_por_atual(self):
        texto, avisos = C.aplicar_conflito_do_contexto(CTX, "O podcast teve 1310 ouvintes.")
        self.assertIn("1490", texto)
        self.assertIn("anterior", texto.lower())
        self.assertTrue(avisos)

    def test_valor_atual_sozinho_esta_certo(self):
        frase = "O podcast teve 1490 ouvintes em 08/12."
        self.assertEqual(C.aplicar_conflito_do_contexto(CTX, frase), (frase, []))

    def test_pedido_pelo_anterior_nao_e_corrigido(self):
        # Falso positivo achado na 4ª rodada: o dono pediu o valor anterior e a regra "corrigia"
        # a resposta certa. Com a pergunta, a correção não dispara.
        frase = "O valor anterior era 1310 downloads."
        self.assertEqual(
            C.aplicar_conflito_do_contexto(CTX, frase, "qual era o valor anterior do podcast?"),
            (frase, []))
        # e continua disparando quando o antigo é usado como se fosse o atual
        texto, avisos = C.aplicar_conflito_do_contexto(CTX, frase, "quantos downloads teve o podcast?")
        self.assertIn("1490", texto)
    def test_conflito_de_outro_assunto_nao_contamina(self):
        frase = "O canal tem 2100 inscritos."
        self.assertEqual(C.aplicar_conflito_do_contexto(CTX, frase), (frase, []))

    def test_sem_contexto_ou_sem_resposta_nao_quebra(self):
        for ctx, resp in [("", "texto"), (CTX, ""), (None, None), ("lixo", "lixo"), (CTX, "sem número")]:
            saida, avisos = C.aplicar_conflito_do_contexto(ctx, resp)
            self.assertIsInstance(saida, str)
            self.assertIsInstance(avisos, list)


class VerdadeSobreAcoes(unittest.TestCase):
    def test_arquivo_sem_ferramenta_nao_pode_ser_afirmado(self):
        texto, avisos = C.verificar_acoes("Criei o arquivo resumo.md com o resumo do mês.", [])
        self.assertNotIn("Criei", texto)
        self.assertIn("não foi executada", texto.lower())
        self.assertIn("desconhecido", texto.lower())
        self.assertTrue(avisos)

    def test_publicacao_e_senha_tambem_exigem_prova(self):
        for frase in ["Publiquei o post no site do jogo.",
                      "Troquei a senha do painel da loja.",
                      "Apaguei o arquivo antigo e atualizei o site."]:
            texto, avisos = C.verificar_acoes(frase, [])
            self.assertIn("não foi executada", texto.lower(), frase)
            self.assertTrue(avisos, frase)

    def test_frase_negativa_fica(self):
        frase = "Não executei nada: sem ferramenta nesta mensagem."
        self.assertEqual(C.verificar_acoes(frase, []), (frase, []))

    def test_com_prova_de_ferramenta_a_frase_fica(self):
        provas = [{"ferramenta": "TRABALHO", "argumento": "registrar_etapa",
                   "resultado": "✅ resultado salvo em resumo.md (sha abc123)"}]
        frase = "Criei o arquivo resumo.md com o resumo."
        self.assertEqual(C.verificar_acoes(frase, provas), (frase, []))

    def test_prova_de_outro_arquivo_nao_vale(self):
        provas = [{"ferramenta": "TRABALHO", "argumento": "registrar_etapa",
                   "resultado": "✅ resultado salvo em outro.md (sha abc123)"}]
        texto, avisos = C.verificar_acoes("Criei o arquivo resumo.md.", provas)
        self.assertIn("não foi executada", texto.lower())
        self.assertTrue(avisos)

    def test_prova_sem_marca_de_sucesso_nao_vale(self):
        provas = [{"ferramenta": "PUBLICAR", "argumento": "publicar post",
                   "resultado": "❌ falhou: 403 no canal"}]
        texto, avisos = C.verificar_acoes("Publiquei o post no site.", provas)
        self.assertIn("não foi executada", texto.lower())
        self.assertTrue(avisos)

    def test_evidencias_sao_por_turno(self):
        C.limpar_evidencias()
        C.registrar_evidencia("TRABALHO", "x", "✅ feito")
        self.assertEqual(len(C.evidencias()), 1)
        C.limpar_evidencias()
        self.assertEqual(C.evidencias(), [])


if __name__ == "__main__":
    unittest.main()
