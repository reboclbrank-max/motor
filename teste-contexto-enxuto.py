"""Contexto enxuto sem cortar o essencial — dados FICTÍCIOS, sem rede, sem motor.

Medido em 14/12/2026 no arquivo real de lições: **275 linhas, 274 delas `(auto)`** (a autocrítica
grava até 3 por dia), **57 ocorrências de linha repetida exata**, 8 grupos de quase-duplicata,
34.225 caracteres = **52% do prompt**. Além disso, o system repetia as últimas 25 linhas do registro
da conversa — ~9 KB que já iam nas mensagens.

A redução NÃO é corte por tamanho:
  * lição ensinada pelo dono entra SEMPRE (inclusive a antiga e a comprida — é regra);
  * lição automática entra a mais recente, uma vez cada, até um teto declarado;
  * o que fica de fora é contado na última linha, e o arquivo continua inteiro no disco;
  * lição repetida não é gravada de novo (o arquivo parava de inchar).

Aqui também se prova que oficina e rotina deixaram de mandar fala crua de conversa ao motor.
"""
import json
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import comum as C  # noqa: E402
import autocritica as A  # noqa: E402

REGRA_DO_DONO = ("- Nunca publique nada sem a minha ordem, mesmo que pareça pronto "
                 "_(ensinado em 02/09/2026)_")
REGRA_COMPRIDA = ("- " + "Quando eu pedir número de seguidores, use sempre a medição da casa e "
                  "diga a data da medição; se estiver velha, escreva [[CASA:]] e pare. " * 2
                  + "_(ensinado em 10/10/2026)_")
AUTO = [f"- (auto) lição automática número {i:02d} sobre respostas curtas _(12/12/2026)_"
        for i in range(1, 31)]
AUTO_REPETIDA = ["- (auto) lição automática número 01 sobre respostas curtas _(12/12/2026)_"] * 5
LICOES_FALSAS = "\n".join(["# Lições que o dono ensinou", ""] + [REGRA_DO_DONO, ""] +
                          [REGRA_COMPRIDA, ""] + AUTO + [""] + AUTO_REPETIDA)

DIARIO = ("# Diário\n\n"
          "- **13/12 09:00** — dono: FALA-17-MARCADOR → eu: RESPOSTA-17 (Motor Alfa)\n"
          "- **13/12 10:00** — dono: FALA-42-MARCADOR → eu: RESPOSTA-42 (Motor Beta)")
FILA = json.dumps([{"numero": 5, "texto": "PERGUNTA-CRUA-MARCADOR como faço backup?",
                    "marca": "m1", "em": "2026-12-12T09:00:00"},
                   {"numero": 6, "texto": "PERGUNTA-CRUA-MARCADOR 2 qual o clima?",
                    "marca": "m2", "em": "2026-12-13T09:00:00"}])


class Base(unittest.TestCase):
    def setUp(self):
        self.orig = {n: getattr(C, n) for n in
                     ("_ler_memoria", "ler", "ler_remoto", "acrescentar_memoria", "log")}
        self.gravado = []
        self.logs = []
        C.log = lambda *a, **k: self.logs.append(" ".join(str(x) for x in a))
        C._ler_memoria = lambda caminho, padrao="": (
            LICOES_FALSAS if caminho == C.ARQ_LICOES else padrao)
        C.ler_remoto = lambda caminho, padrao="": {
            C.ARQ_DIARIO: DIARIO, C.ARQ_FILA_RESPOSTAS: FILA,
            C.ARQ_PLACAR: "{}"}.get(caminho, padrao)
        C.acrescentar_memoria = lambda caminho, texto, titulo=None: (
            self.gravado.append((caminho, texto)) or True)

    def tearDown(self):
        for nome, valor in self.orig.items():
            setattr(C, nome, valor)


# ============================================================ 1. lições: procedência, não tamanho
class ResumoDasLicoes(Base):
    def test_toda_licao_do_dono_entra_mesmo_antiga_e_comprida(self):
        resumo = C.resumo_das_licoes(LICOES_FALSAS, recentes=5)
        self.assertIn("Nunca publique nada sem a minha ordem", resumo)
        self.assertIn("use sempre a medição da casa", resumo)   # a comprida também

    def test_automaticas_entram_as_mais_recentes_e_sem_repetir(self):
        resumo = C.resumo_das_licoes(LICOES_FALSAS, recentes=4)
        self.assertIn("número 30", resumo)          # a mais recente entra
        self.assertNotIn("número 26", resumo)       # antiga: caiu do teto de 4
        self.assertIn("fora deste prompt", resumo)  # e o corte está declarado

    def test_repeticao_no_arquivo_conta_uma_vez_so(self):
        resumo = C.resumo_das_licoes(LICOES_FALSAS, recentes=30)
        ocorrencias = [l for l in resumo.splitlines() if "número 01" in l]
        self.assertEqual(len(ocorrencias), 1, ocorrencias)

    def test_o_que_ficou_de_fora_esta_declarado(self):
        resumo = C.resumo_das_licoes(LICOES_FALSAS, recentes=5)
        self.assertIn("fora deste prompt", resumo)
        self.assertIn("arquivo completo", resumo)

    def test_corte_nao_e_por_tamanho(self):
        """Uma automática curta e antiga sai; uma regra do dono comprida fica."""
        curta_antiga = "- (auto) ok _(01/01/2026)_"
        texto = "\n".join([curta_antiga] + AUTO + [REGRA_COMPRIDA])
        resumo = C.resumo_das_licoes(texto, recentes=3)
        self.assertIn("use sempre a medição da casa", resumo)
        self.assertNotIn("ok _(01/01/2026)_", resumo)

    def test_sem_licoes_devolve_vazio(self):
        self.assertEqual(C.resumo_das_licoes("", 20), "")
        self.assertEqual(C.resumo_das_licoes("# Lições\n\n", 20), "")


# ============================================================ 2. gravar sem repetir
class GravarSemRepetir(Base):
    def test_licao_repetida_nao_e_gravada_de_novo(self):
        gravadas = C.acrescentar_licoes(
            ["- (auto) lição automática número 01 sobre respostas curtas _(12/12/2026)_"])
        self.assertEqual(gravadas, 0)
        self.assertEqual(self.gravado, [])

    def test_quase_repetida_tambem_e_barrada(self):
        # mesma frase, outra data e outra pontuação
        gravadas = C.acrescentar_licoes(["- (auto) Lição automática número 01, sobre respostas curtas"])
        self.assertEqual(gravadas, 0)

    def test_licao_nova_e_gravada(self):
        gravadas = C.acrescentar_licoes(["- (auto) lição realmente nova _(13/12/2026)_"])
        self.assertEqual(gravadas, 1)
        self.assertIn("realmente nova", self.gravado[-1][1])

    def test_duplicada_dentro_do_mesmo_lote_entra_uma_vez(self):
        gravadas = C.acrescentar_licoes(["- (auto) novidade do dia", "- (auto) novidade do dia"])
        self.assertEqual(gravadas, 1)

    def test_regra_do_dono_gravada_uma_vez_so(self):
        self.assertTrue(C.acrescentar_licoes([REGRA_DO_DONO]) == 0)   # já está no arquivo
        self.assertEqual(self.gravado, [])

    def test_autocritica_avisa_quando_nada_e_novo(self):
        C.chamar_llm = lambda *a, **k: ("- (auto) lição automática número 30 sobre respostas "
                                        "curtas _(12/12/2026)_", "Motor Fictício", None)
        resultado = A.autocriticar()
        self.assertIn("já estavam na memória", resultado)
        self.assertEqual(self.gravado, [])

    def test_autocritica_grava_o_que_e_novo(self):
        C.chamar_llm = lambda *a, **k: ("- (auto) lição fresca de hoje\n- (auto) outra lição fresca",
                                        "Motor Fictício", None)
        resultado = A.autocriticar()
        self.assertIn("2 lição/ões novas", resultado)
        self.assertEqual(len(self.gravado), 1)

    def test_nada_e_apagado_do_arquivo(self):
        """Sem novidade não há escrita: o arquivo não é reescrito nem truncado."""
        with patch.object(C, "acrescentar_memoria") as escreveu:
            C.acrescentar_licoes(["- (auto) lição automática número 05 sobre respostas curtas"])
            escreveu.assert_not_called()


# ============================================================ 3. oficina e rotina
class OficinaSemFalaCrua(Base):
    """A oficina recebe contagem de TODAS as pendências e o contexto de UMA conversa só.

    Só contagem não deixa propor a ferramenta certa (ela precisa saber o que ficou sem resposta);
    misturar conversas está fora. Então: a pendência MAIS ANTIGA traz o contexto da própria
    conversa dela — uma só, sem cópia nova.
    """

    REG5 = "# Conversa #5\n\n- **12/12 09:00** — dono: REGISTRO-5-MARCADOR como faço backup? → eu: não sei"
    REG6 = "# Conversa #6\n\n- **13/12 09:00** — dono: REGISTRO-6-MARCADOR qual o clima? → eu: não sei"

    def _prompt(self, memoria=None, fila=None):
        import oficina as O
        if memoria is None:
            memoria = {"MEMORIA/conversas/issue-5.md": self.REG5,
                       "MEMORIA/conversas/issue-6.md": self.REG6}
        memoria = dict(memoria)
        fila = fila if fila is not None else FILA
        C._ler_memoria = lambda caminho, padrao="": memoria.get(str(caminho), padrao)
        C.ler_remoto = lambda caminho, padrao="": {
            "MEMORIA/melhorias.md": "- MELHORIA-MARCADOR: revisar backup",
            C.ARQ_DIARIO: DIARIO, C.ARQ_FILA_RESPOSTAS: fila}.get(caminho, padrao)
        enviados = {}

        def chamar(mensagens, *a, **k):
            enviados["p"] = mensagens[0]["content"]
            return ("NOME: x\nPOR QUÊ: y\nCODIGO:\n```python\n# fim\n```", "Motor Fictício", None)
        C.chamar_llm = chamar
        O.propor_ferramenta()
        return enviados["p"]

    def test_contexto_da_pendencia_mais_antiga_entra_so_ela(self):
        p = self._prompt()
        self.assertIn("REGISTRO-5-MARCADOR", p)            # a mais antiga: contexto dela
        self.assertNotIn("REGISTRO-6-MARCADOR", p)         # a outra conversa: fora
        self.assertIn("2 pergunta(s) pendente(s)", p)      # contagem de todas continua
        self.assertIn("MELHORIA-MARCADOR", p)              # memória autorizada continua

    def test_diario_continua_so_contagem(self):
        p = self._prompt()
        for marcador in ("FALA-17-MARCADOR", "FALA-42-MARCADOR", "RESPOSTA-17", "RESPOSTA-42"):
            self.assertNotIn(marcador, p, marcador)
        self.assertIn("interações registradas", p)

    def test_sem_registro_usa_so_o_texto_da_pendencia_mais_antiga(self):
        p = self._prompt(memoria={})                       # nenhum registro acessível
        self.assertIn("PERGUNTA-CRUA-MARCADOR como faço backup?", p)   # a mais antiga só
        self.assertNotIn("PERGUNTA-CRUA-MARCADOR 2", p)               # a segunda: fora
        self.assertIn("registro da conversa indisponível", p)          # limite declarado

    def test_fila_vazia_nao_inventa(self):
        p = self._prompt(fila="[]")
        self.assertIn("nenhuma pergunta pendente", p)


class RotinaSemFalaCrua(Base):
    def test_relatorio_e_prompt_da_rotina_sem_fala_bruta(self):
        import rotina as R
        C.ler_remoto = lambda caminho, padrao="": {
            C.ARQ_DIARIO: DIARIO}.get(caminho, padrao)
        enviados = {}
        R.C.chamar_llm = lambda mensagens, *a, **k: (
            enviados.__setitem__("p", mensagens[0]["content"]) or ("abertura", "Motor Fictício", None))
        R.verificar_links = lambda: ["- ✅ **site** — no ar"]
        titulo, corpo = R.montar_rotina("manha")
        for marcador in ("FALA-17-MARCADOR", "FALA-42-MARCADOR", "RESPOSTA-17", "RESPOSTA-42"):
            self.assertNotIn(marcador, corpo, marcador)
            self.assertNotIn(marcador, enviados.get("p", ""), marcador)
        self.assertIn("contagem, sem falas", corpo)
        self.assertIn("interações registradas", corpo)

    def test_ultimas_do_diario_so_devolve_contagem(self):
        import rotina as R
        C.ler_remoto = lambda caminho, padrao="": DIARIO if caminho == C.ARQ_DIARIO else padrao
        linhas = R.ultimas_do_diario()
        self.assertTrue(linhas)
        juntas = "\n".join(linhas)
        self.assertNotIn("MARCADOR", juntas)
        self.assertIn("motores usados", juntas)


if __name__ == "__main__":
    unittest.main(verbosity=2)
