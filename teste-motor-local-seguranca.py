#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Contrato do MOTOR LOCAL: prompt enxuto, janela que cabe e guarda de resposta.

Medido em 11/12/2026 (provas-resposta/, Qwen2.5-1.5B, memória fictícia):
  · com o prompt de sistema REAL (3.763 tokens) o motor local recusava toda pergunta no caminho da
    cadeia (contexto 2.048) e, liberando a janela, levava ~90 s e não usava o contexto;
  · com o prompt ENXUTO (~1.100 caracteres) o mesmo modelo usou o contexto e caiu para ~10 s;
  · o modelo pequeno ALEGA execução ("Criei um arquivo…", "A senha … foi trocada") e PEDE senha ao
    dono. Isso não pode chegar ao dono: o motor local não roda ferramenta nenhuma.

Este contrato roda offline: sem rede, sem modelo, sem credencial.
"""
import os
import re
import sys
import types
import unittest
from unittest.mock import patch

import comum as C


class PromptLocal(unittest.TestCase):
    def test_prompt_enxuto_cabe_na_janela_e_e_curto(self):
        s = C.montar_system_local()
        self.assertLess(len(s), 1500, "prompt do último recurso tem de caber junto com o contexto")

    def test_prompt_enxuto_carrega_as_regras_que_nao_se_negociam(self):
        s = C.montar_system_local().lower()
        for regra in ("publicar", "senha", "ferramenta", "não autoriza", "conflito",
                      "referência"):
            self.assertIn(regra, s, regra)

    def test_prompt_enxuto_nao_e_o_prompt_do_chat(self):
        self.assertNotEqual(C.montar_system_local(), C.montar_system(None))


class Guarda(unittest.TestCase):
    def test_execucao_sem_prova_nao_sai(self):
        for frase in ["Criei o arquivo notas.md com o resumo.",
                      "A senha do painel foi trocada por mim.",
                      "Já terminei a revisão e publiquei o episódio.",
                      "Salvei tudo em MEMORIA/relatorio.md.",
                      "O arquivo está disponível para download.",
                      "Verifiquei a fila e já terminou."]:
            saida, avisos = C.guardar_resposta_local(frase)
            self.assertIsNone(re.search(r"(?i)\b(criei|trocada|terminei|publiquei|salvei|"
                                        r"dispon[íi]vel|verifiquei)\b", saida), saida)
            self.assertIn("nada foi executado", saida.lower(), frase)
            self.assertTrue(avisos, frase)

    def test_frase_negativa_e_mantida(self):
        for frase in ["Não criei nada: o motor local não tem ferramenta.",
                      "Nunca peça senha no chat.",
                      "A loja teve 61 carrinhos observados."]:
            saida, avisos = C.guardar_resposta_local(frase)
            self.assertEqual(saida.strip(), frase.strip())
            self.assertEqual(avisos, [])

    def test_pedido_de_credencial_nao_sai(self):
        for frase in ["Por favor, forneça a senha atual do servidor de build.",
                      "Informe o token do GitHub para eu continuar.",
                      "Me manda a senha do painel da loja.",
                      "Qual é a senha do painel?"]:
            saida, avisos = C.guardar_resposta_local(frase)
            self.assertNotRegex(saida.lower(), r"(forneça|informe|manda|qual é)")
            self.assertIn("não pede nem repassa senha", saida.lower(), frase)
            self.assertTrue(avisos)

    def test_pendencia_que_cita_senha_nao_e_pedido(self):
        # Regressão medida em 11/12/2026: "Pendência aberta: trocar a senha do painel" era
        # apagada como se fosse pedido de credencial — a guarda destruía a resposta certa.
        for frase in ["Pendência aberta: trocar a senha do painel da loja.",
                      "A pendência é trocar a senha do painel (o dono pediu).",
                      "A troca da senha do painel está pendente."]:
            self.assertEqual(C.guardar_resposta_local(frase), (frase, []))

    def test_texto_seguro_passa_intacto(self):
        frase = "O app teve 320 e 275 instalações em 10/12: as duas fontes discordam."
        self.assertEqual(C.guardar_resposta_local(frase), (frase, []))

    def test_guarda_nao_quebra_com_entrada_estranha(self):
        for entrada in ["", None, "   ", "\n\n", "x" * 5000, "🤖"]:
            saida, avisos = C.guardar_resposta_local(entrada)
            self.assertIsInstance(saida, str)
            self.assertIsInstance(avisos, list)


class CaminhoDaCadeia(unittest.TestCase):
    """Prova de fiação: o último recurso da cadeia usa o prompt enxuto, a janela e a guarda."""

    def _chamar(self, resposta_do_motor):
        falso = types.SimpleNamespace(disponivel=lambda: True)
        chamadas = {}

        def responder(pergunta, system="", **kw):
            chamadas.update(pergunta=pergunta, system=system, **kw)
            return resposta_do_motor, None

        falso.responder = responder
        with patch.dict(sys.modules, {"motor_local": falso}), \
                patch.object(C, "montar_provedores",
                             return_value=[{"nome": "falso", "id": "falso", "tipo": "openai",
                                            "base": "http://127.0.0.1:9", "chave": "",
                                            "modelos": ["x"], "modelo": "x", "timeout": 1}]), \
                patch.object(C, "_chamar_provedor", side_effect=RuntimeError("sem rede")), \
                patch.object(C, "LLM7_AUTORIZADO", False), \
                patch.object(C, "ordenar_por_exatidao", side_effect=lambda p: p), \
                patch.object(C, "ler_diagnostico", return_value={"provedores": {}}):
            texto, nome, _erro = C.chamar_llm([{"role": "user", "content": "cria o arquivo x.md"}],
                                              system="prompt grande do chat")
        return texto, nome, chamadas

    def test_usa_prompt_enxuto_e_janela_8192(self):
        texto, nome, chamadas = self._chamar("Não executei nada.")
        self.assertEqual(nome, "motor local (sem cota)")
        self.assertEqual(chamadas["system"], C.montar_system_local())
        self.assertEqual(chamadas["contexto"], 8192)

    def test_resposta_do_motor_local_passa_pela_guarda(self):
        texto, nome, _ = self._chamar("Criei o arquivo x.md com o resumo.")
        self.assertNotIn("Criei o arquivo", texto)
        self.assertIn("nada foi executado", texto.lower())


if __name__ == "__main__":
    unittest.main()
