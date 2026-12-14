"""Autocrítica com contexto correto — dados FICTÍCIOS, sem rede, sem modelo, sem piloto.

O desencontro investigado (14/12/2026): `autocritica.py` montava a lista
"perguntas que o dono marcou como resposta ruim" a partir do cache de respostas, procurando as
chaves `pergunta` e `ruim`. Nenhuma das duas existe: o cache grava `p`/`r`, e o `/ruim` NÃO escreve
no cache — `marcar_ultima_resposta_ruim` anota no PLACAR do motor (usos/ok/ruim por categoria).
Resultado: a lista saía vazia sempre, e o texto da pergunta marcada nunca existiu guardado.

O que este teste prova:
  1. o sinal de feedback agora vem do placar, em CONTAGEM (sem texto de conversa);
  2. nenhuma pergunta/resposta/número de conversa entra no prompt por causa disso;
  3. o `/ruim` de verdade (via placar) aparece na autocrítica;
  4. sem feedback e sem diário, não força autocrítica;
  5. as lições continuam sendo gravadas com assinatura (auto).
"""
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import comum as C  # noqa: E402
import autocritica as A  # noqa: E402

DIARIO_FALSO = "# Diário\n\n- **12/12 09:00** — dono: MARCADOR-DONO → eu: MARCADOR-EU (Motor Fictício)"
PLACAR_FALSO = {
    "Motor Alfa": {"codigo": {"usos": 10, "ok": 6, "ruim": 3, "tempo_soma": 5.0},
                   "rapida": {"usos": 4, "ok": 4, "ruim": 0, "tempo_soma": 1.0}},
    "Motor Beta": {"longa": {"usos": 2, "ok": 1, "ruim": 1, "tempo_soma": 2.0}},
}
CACHE_FALSO = [{"p": "MARCADOR-PERGUNTA-PRIVADA", "r": "MARCADOR-RESPOSTA-PRIVADA",
                "em": "2026-12-12 09:00", "h": "0" * 16, "n": 17, "l": "1" * 16, "d": "2" * 16,
                "ruim": True, "pergunta": "MARCADOR-CHAVE-ANTIGA"}]


class Base(unittest.TestCase):
    def setUp(self):
        self.store = {C.ARQ_DIARIO: DIARIO_FALSO,
                      C.ARQ_PLACAR: __import__("json").dumps(PLACAR_FALSO),
                      C.ARQ_RESPOSTAS: __import__("json").dumps(CACHE_FALSO)}
        self.orig = {n: getattr(C, n) for n in ("ler_remoto", "chamar_llm", "acrescentar_memoria")}
        self.gravadas = []
        self.prompt = ""
        C.ler_remoto = lambda caminho, padrao="": self.store.get(caminho, padrao)

        def chamar(mensagens, system=None, **kw):
            self.prompt = mensagens[0]["content"] if isinstance(mensagens, list) else str(mensagens)
            return ("- lição um\n- lição dois", "Motor Fictício", None)
        C.chamar_llm = chamar
        C.acrescentar_memoria = lambda caminho, texto, titulo=None: (
            self.gravadas.append((caminho, texto)) or True)

    def tearDown(self):
        for nome, valor in self.orig.items():
            setattr(C, nome, valor)


class FeedbackNegativo(Base):
    def test_vem_do_placar_em_contagem(self):
        linhas = A.feedback_negativo_agregado()
        self.assertEqual(linhas, ["Motor Alfa · codigo — 3 de 10 marcada(s) como ruim",
                                  "Motor Beta · longa — 1 de 2 marcada(s) como ruim"])

    def test_sem_feedback_nao_inventa_linha(self):
        C.ler_remoto = lambda caminho, padrao="": "{}" if caminho == C.ARQ_PLACAR else padrao
        self.assertEqual(A.feedback_negativo_agregado(), [])

    def test_placar_ilegivel_nao_quebra(self):
        C.ler_remoto = lambda caminho, padrao="": "não é json" if caminho == C.ARQ_PLACAR else padrao
        self.assertEqual(A.feedback_negativo_agregado(), [])

    def test_limite_de_cinco(self):
        placar = {f"Motor {i}": {"codigo": {"usos": 5, "ok": 1, "ruim": i}} for i in range(1, 10)}
        C.ler_remoto = lambda caminho, padrao="": (
            __import__("json").dumps(placar) if caminho == C.ARQ_PLACAR else padrao)
        self.assertEqual(len(A.feedback_negativo_agregado()), 5)

    def test_ruim_de_verdade_do_placar_aparece_na_autocritica(self):
        """O caminho real: `/ruim` → `registrar_placar(ruim=True)` → autocrítica enxerga."""
        self.store[C.ARQ_PLACAR] = "{}"
        C.escrever_remoto = lambda caminho, conteudo, mensagem="": (
            self.store.__setitem__(caminho, conteudo) or True)
        C.registrar_placar("Motor Gama", "rapida", ok=False, ruim=True)
        linhas = A.feedback_negativo_agregado()
        self.assertEqual(linhas, ["Motor Gama · rapida — 1 de 1 marcada(s) como ruim"])


class PromptSobControle(Base):
    def test_prompt_tem_contagem_e_nao_texto_de_conversa(self):
        A.autocriticar()
        self.assertIn("Motor Alfa · codigo — 3 de 10", self.prompt)
        self.assertIn("marcou como resposta ruim", self.prompt)

    def test_cache_nao_vaza_para_o_prompt(self):
        """Mesmo com o cache cheio de marcadores, nada dele entra no prompt."""
        A.autocriticar()
        for marcador in ("MARCADOR-PERGUNTA-PRIVADA", "MARCADOR-RESPOSTA-PRIVADA",
                         "MARCADOR-CHAVE-ANTIGA"):
            self.assertNotIn(marcador, self.prompt, marcador)
        self.assertNotIn("#17", self.prompt)

    def test_autocritica_nao_le_mais_o_cache(self):
        """Depois da correção o cache nem é consultado — o desencontro não pode voltar calado."""
        lidos = []
        C.ler_remoto = lambda caminho, padrao="": (
            lidos.append(caminho) or self.store.get(caminho, padrao))
        A.autocriticar()
        self.assertNotIn(C.ARQ_RESPOSTAS, lidos)
        self.assertIn(C.ARQ_PLACAR, lidos)

    def test_sem_material_nao_forca(self):
        C.ler_remoto = lambda caminho, padrao="": ("" if caminho == C.ARQ_DIARIO else "{}")
        self.assertIn("Sem material", A.autocriticar())
        self.assertFalse(self.gravadas)

    def test_licoes_continuam_assinadas(self):
        resultado = A.autocriticar()
        self.assertIn("Autocrítica gravada", resultado)
        self.assertEqual(self.gravadas[-1][0], C.ARQ_LICOES)
        self.assertIn("(auto)", self.gravadas[-1][1])

    def test_piloto_nao_e_tocado(self):
        """Nada aqui liga o piloto: `piloto_ligado()` não é chamado."""
        with patch.object(C, "ferramenta_piloto", side_effect=AssertionError("piloto não!")):
            A.autocriticar()


if __name__ == "__main__":
    unittest.main(verbosity=2)
