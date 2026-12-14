"""Continuidade do contexto — conversas FICTÍCIAS, sem rede, sem motor.

Três conferências pedidas pelo dono (14/12/2026):

1. **Oficina** com uma pendência fictícia: só contagem não basta para propor a ferramenta certa;
   o contexto entra pela conversa da pendência MAIS ANTIGA, uma só, sem misturar e sem cópia.
   (coberto em `teste-contexto-enxuto.py`; aqui se repete o essencial da regra)

2. **Resumo da conversa**: conversa longa com a decisão no COMEÇO, fora do histórico recente.
   A decisão não pode desaparecer por o registro ter virado ponteiro.

3. **Lições**: uma lição antiga, fora das 20 mais recentes, continua ENCONTRÁVEL (busca na memória);
   e lição automática `(auto)` não é tratada como autorização do dono.
"""
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import comum as C  # noqa: E402

DECISAO = "- **02/12 09:00** — dono: DECISAO-INICIAL-MARCADOR: o prazo do devlog é 7 dias → eu: anotado"
RECENTES = [f"- **13/12 {10 + i % 12:02d}:00** — dono: RECENTE{i:02d}-MARCADOR → eu: ok" for i in range(38)]
REGISTRO_17 = "\n".join(["# Conversa #17 — registro", ""] + [DECISAO] + RECENTES)
REGISTRO_42 = ("# Conversa #42 — registro\n\n"
               "- **13/12 09:00** — dono: CONV42-MARCADOR: prazo da feira é 10 dias → eu: ok")

LICOES = "\n".join(
    ["# Lições", "", "- Nunca publique sem a minha ordem _(ensinado em 02/09/2026)_", "",
     "- (auto) LIÇÃO-ANTIGA-MARCADOR revisar saves com backup rotativo _(01/10/2026)_"]
    + [f"- (auto) lição automática recente {i:02d} _(12/12/2026)_" for i in range(1, 31)])

MEMORIA = {"MEMORIA/conversas/issue-17.md": REGISTRO_17,
           "MEMORIA/conversas/issue-42.md": REGISTRO_42,
           C.ARQ_LICOES: LICOES,
           "MEMORIA/manual.md": "# Manual\n\n- MANUAL-MARCADOR: nada sem ordem.",
           "MEMORIA/estado.md": "# Estado\n\n- ESTADO-MARCADOR: devlog em revisão.",
           "MEMORIA/memoria-longa.md": "# Fatos\n\n- LONGA-MARCADOR: respostas curtas.",
           "MEMORIA/diario.md": "# Diário\n\n- 13/12 — dono: FALA-ALHEIA → eu: RESPOSTA-ALHEIA (Motor X)"}


class Base(unittest.TestCase):
    def setUp(self):
        self.orig = {n: getattr(C, n) for n in
                     ("_ler_memoria", "ler", "ler_remoto", "banco_resumo", "chamar_llm",
                      "montar_provedores", "_ler_remoto_sem_log", "gh")}
        self.memoria = dict(MEMORIA)
        C._ler_memoria = lambda caminho, padrao="": self.memoria.get(str(caminho), padrao)
        C.ler = lambda caminho, padrao="": padrao                 # disco vazio (runner)
        C.ler_remoto = lambda caminho, padrao="": self.memoria.get(str(caminho), padrao)
        C._ler_remoto_sem_log = lambda caminho, padrao="": padrao
        C.banco_resumo = lambda *a, **k: ""
        C.chamar_llm = lambda *a, **k: (_ for _ in ()).throw(AssertionError("provedor!"))
        C.montar_provedores = lambda: (_ for _ in ()).throw(AssertionError("provedor!"))
        import casa
        import trabalhos
        self.casa, self.trabalhos = casa, trabalhos
        self.orig["casa"] = casa.ler_cache
        self.orig["trab"] = trabalhos.instrucoes_da_origem
        casa.ler_cache = lambda: (None, None)
        trabalhos.instrucoes_da_origem = lambda *a, **k: ""

    def tearDown(self):
        for nome in ("_ler_memoria", "ler", "ler_remoto", "banco_resumo", "chamar_llm",
                     "montar_provedores", "_ler_remoto_sem_log", "gh"):
            setattr(C, nome, self.orig[nome])
        self.casa.ler_cache = self.orig["casa"]
        self.trabalhos.instrucoes_da_origem = self.orig["trab"]


class DecisaoNoComecoDaConversa(Base):
    def test_decisao_inicial_entra_no_prompt_mesmo_fora_do_historico_recente(self):
        prompt = C._montar_system_base(17)
        self.assertIn("DECISAO-INICIAL-MARCADOR", prompt)

    def test_o_corte_do_registro_esta_declarado(self):
        prompt = C._montar_system_base(17)
        self.assertIn("o registro tem 39 interação", prompt)
        self.assertIn("vêm no histórico desta conversa", prompt)

    def test_historico_recente_por_si_so_nao_tem_a_decisao(self):
        """Simula o corte por tamanho: sem o prompt, a decisão antiga se perde."""
        C.gh = lambda metodo, caminho, corpo=None: [
            {"user": {"login": "reboclbrank-max"}, "id": i,
             "body": f"RECENTE{i:02d}-MARCADOR"} for i in range(30, 38)]
        historico = C.historico_da_conversa(17)
        juntos = " ".join(m["content"] for m in historico)
        self.assertNotIn("DECISAO-INICIAL-MARCADOR", juntos)      # o corte a perderia
        prompt = C._montar_system_base(17)
        self.assertIn("DECISAO-INICIAL-MARCADOR", prompt)         # e o resumo a devolve

    def test_conversa_diferente_nao_entra_no_resumo(self):
        prompt = C._montar_system_base(17)
        self.assertNotIn("CONV42-MARCADOR", prompt)
        self.assertNotIn("issue-42", prompt)

    def test_sem_numero_nao_traz_resumo_de_conversa_nenhuma(self):
        prompt = C._montar_system_base(None)
        self.assertNotIn("DECISAO-INICIAL-MARCADOR", prompt)
        self.assertNotIn("CONV42-MARCADOR", prompt)
        self.assertIn("nenhum registro próprio a apontar", prompt)

    def test_falas_do_diario_continuam_fora(self):
        prompt = C._montar_system_base(17)
        self.assertNotIn("FALA-ALHEIA", prompt)
        self.assertNotIn("RESPOSTA-ALHEIA", prompt)


class LicaoAntigaEncontravel(Base):
    def test_licao_antiga_fora_das_20_nao_vai_no_prompt(self):
        prompt = C._montar_system_base(17)
        self.assertNotIn("LIÇÃO-ANTIGA-MARCADOR", prompt)

    def test_mas_continua_encontravel_pela_busca(self):
        """`[[MEMORIA: termo]]` agora lê o repositório — é o caminho para a lição antiga."""
        achado = C.ferramenta_memoria("lição-antiga-marcador")
        self.assertIn("LIÇÃO-ANTIGA-MARCADOR", achado)
        self.assertIn("licoes.md", achado)

    def test_busca_nao_entra_nas_conversas(self):
        achado = C.ferramenta_memoria("conv42-marcador")
        self.assertNotIn("CONV42-MARCADOR", achado)
        self.assertIn("Nada encontrado", achado)

    def test_regra_do_dono_sempre_no_prompt(self):
        self.assertIn("Nunca publique sem a minha ordem", C._montar_system_base(17))

    def test_licao_automatica_nao_e_autorizacao(self):
        prompt = C._montar_system_base(17)
        self.assertIn("NÃO são ordem do dono nem autorização para agir", prompt)

    def test_a_marca_auto_continua_na_linha(self):
        self.assertIn("(auto)", C.resumo_das_licoes(LICOES, 20))


if __name__ == "__main__":
    unittest.main(verbosity=2)
