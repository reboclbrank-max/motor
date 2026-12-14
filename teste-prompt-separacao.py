"""Separação de conversas no prompt — conversas FICTÍCIAS, sem rede, sem motor.

O defeito que este teste tranca (14/12/2026): o prompt do chat trazia as 15 últimas linhas do
DIÁRIO, que são `dono: <fala> → eu: <resposta> (motor)` de QUALQUER conversa. Responder na #17
levava junto o assunto da #42. Além disso, manual/estado/registro da conversa eram lidos do disco,
que no runner está vazio — o prompt dizia que a casa não tinha manual nem estado.

O que se prova aqui:
  1. a conversa ATUAL recebe o próprio registro (e só ele);
  2. falas de outra conversa (diário ou registro alheio) NÃO entram no prompt;
  3. a memória geral autorizada continua disponível, com procedência declarada;
  4. fonte ausente é declarada como ausente (não se finge que não existe);
  5. nada disso chama provedor de modelo.
"""
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import comum as C  # noqa: E402
import autocritica as A  # noqa: E402

MANUAL = "# Manual\n\n- MANUAL-MARCADOR: nunca publicar sem ordem."
ESTADO = "# Estado\n\n- ESTADO-MARCADOR: devlog em revisão."
LONGA = "# Memória longa\n\n- LONGA-MARCADOR: o dono prefere resposta curta."
LICOES = "# Lições\n\n- LICAO-MARCADOR: nunca inventar números."
IMPERIO = "IMPERIO-MARCADOR: estúdio com seis canais."
PANORAMA = "PANORAMA-MARCADOR: resumo da semana."
CONV_17 = "\n".join(
    ["# Conversa #17 — registro", "",
     "- **02/12 09:00** — dono: CONV17-MARCADOR: prazo do devlog é 7 dias → eu: anotado"]
    + [f"- **05/12 {9 + i % 12:02d}:00** — interação antiga {i:02d} desta conversa"
       for i in range(1, 12)]
    + ["- **13/12 09:00** — dono: CONV17-RECENTE-MARCADOR → eu: resposta da própria 17"])
CONV_42 = ("# Conversa #42 — registro\n\n"
           "- **13/12 10:00** — dono: CONV42-MARCADOR → eu: resposta da outra 42")
DIARIO = ("# Diário do assistente\n\n"
          "- **13/12 09:00** — dono: DIARIO17-MARCADOR → eu: RESPOSTA-DIARIO-17 (Motor Alfa)\n"
          "- **13/12 10:00** — dono: DIARIO42-MARCADOR → eu: RESPOSTA-DIARIO-42 (Motor Beta)")

MEMORIA = {
    "MEMORIA/manual.md": MANUAL,
    "MEMORIA/estado.md": ESTADO,
    "MEMORIA/memoria-longa.md": LONGA,
    "MEMORIA/licoes.md": LICOES,
    "MEMORIA/ESTADO-GERAL.md": IMPERIO,
    "MEMORIA/resumo-geral.md": PANORAMA,
    "MEMORIA/diario.md": DIARIO,
    "MEMORIA/conversas/issue-17.md": CONV_17,
    "MEMORIA/conversas/issue-42.md": CONV_42,
}


class Base(unittest.TestCase):
    def setUp(self):
        self.memoria = dict(MEMORIA)
        self.orig = {n: getattr(C, n) for n in
                     ("_ler_memoria", "ler", "ler_remoto", "banco_resumo", "chamar_llm",
                      "montar_provedores", "escrever_remoto")}
        C._ler_memoria = lambda caminho, padrao="": self.memoria.get(str(caminho), padrao)
        C.ler = lambda caminho, padrao="": padrao            # disco vazio: caso real do runner
        C.ler_remoto = lambda caminho, padrao="": self.memoria.get(str(caminho), padrao)
        C.banco_resumo = lambda *a, **k: "BANCO-MARCADOR: clima e cotações"
        # proibido chamar provedor ao montar prompt
        C.chamar_llm = lambda *a, **k: (_ for _ in ()).throw(AssertionError("chamou provedor!"))
        C.montar_provedores = lambda: (_ for _ in ()).throw(AssertionError("montou provedores!"))
        C.escrever_remoto = lambda *a, **k: True
        import casa as _casa
        import trabalhos as _trabalhos
        self.casa, self.trabalhos = _casa, _trabalhos
        self.orig["casa_cache"] = _casa.ler_cache
        self.orig["trabalho"] = _trabalhos.instrucoes_da_origem
        _casa.ler_cache = lambda: (None, None)
        _trabalhos.instrucoes_da_origem = lambda *a, **k: "TRABALHO-MARCADOR"

    def tearDown(self):
        for nome in ("_ler_memoria", "ler", "ler_remoto", "banco_resumo", "chamar_llm",
                     "montar_provedores", "escrever_remoto"):
            setattr(C, nome, self.orig[nome])
        self.casa.ler_cache = self.orig["casa_cache"]
        self.trabalhos.instrucoes_da_origem = self.orig["trabalho"]

    def prompt(self, numero=17):
        return C._montar_system_base(numero)


class ConversaAtual(Base):
    """O contexto da conversa vem como MENSAGENS (`historico_da_conversa`), não repetido no system.

    Antes o system repetia as últimas 25 linhas do registro da conversa — ~9 KB duplicados por
    resposta, porque o mesmo conteúdo já ia nas mensagens. Agora o system só aponta o arquivo.
    """

    def _comentarios(self, numero):
        base = {"user": {"login": "reboclbrank-max"}, "id": 0}
        if numero == 17:
            return [dict(base, id=1, body="CONV17-MARCADOR: pergunta desta conversa"),
                    dict(base, id=2, body="resposta da própria 17")]
        return [dict(base, id=3, body="CONV42-MARCADOR: pergunta da outra"),
                dict(base, id=4, body="resposta da outra 42")]

    def test_a_conversa_atual_recebe_o_proprio_historico(self):
        with patch.object(C, "gh", lambda metodo, caminho, corpo=None: self._comentarios(
                17 if "/issues/17/" in caminho else 42)):
            historico = C.historico_da_conversa(17)
        juntos = " ".join(m.get("content", "") for m in historico)
        self.assertIn("CONV17-MARCADOR", juntos)
        self.assertNotIn("CONV42-MARCADOR", juntos)

    def test_system_aponta_o_registro_da_propria_conversa(self):
        """O system traz o COMEÇO da conversa (decisão antiga) e aponta o registro; o recente
        continua vindo pelas mensagens, sem duplicar."""
        p = self.prompt(17)
        self.assertIn("MEMORIA/conversas/issue-17.md", p)
        self.assertEqual(p.count("CONV17-MARCADOR"), 1)      # decisão antiga: uma vez, no começo
        self.assertNotIn("CONV17-RECENTE-MARCADOR", p)       # o recente vem nas mensagens
        self.assertIn("o registro tem 13 interação", p)      # o corte está declarado

    def test_registro_da_outra_conversa_nao_entra(self):
        p = self.prompt(17)
        self.assertNotIn("CONV42-MARCADOR", p)
        self.assertNotIn("issue-42", p)
        self.assertNotIn("resposta da outra 42", p)

    def test_sem_conversa_informada_nao_aponta_registro_nenhum(self):
        p = self.prompt(None)
        self.assertNotIn("CONV17-MARCADOR", p)
        self.assertNotIn("CONV42-MARCADOR", p)
        self.assertNotIn("conversas/issue-", p)


class FalasDoDiario(Base):
    def test_nenhuma_fala_do_diario_entra_no_prompt(self):
        p = self.prompt(17)
        for marcador in ("DIARIO17-MARCADOR", "DIARIO42-MARCADOR",
                         "RESPOSTA-DIARIO-17", "RESPOSTA-DIARIO-42"):
            self.assertNotIn(marcador, p, marcador)

    def test_agregado_do_diario_entra(self):
        p = self.prompt(17)
        self.assertIn("interações registradas (as 2 mais recentes): 2", p)
        self.assertIn("Motor Alfa (1)", p)
        self.assertIn("Motor Beta (1)", p)
        self.assertIn("só contagem do diário", p)

    def test_resumo_do_diario_nao_devolve_fala(self):
        resumo = C.resumo_do_diario(DIARIO, 15)
        for marcador in ("DIARIO17", "DIARIO42", "RESPOSTA-DIARIO"):
            self.assertNotIn(marcador, resumo)

    def test_diario_vazio_nao_inventa(self):
        self.assertEqual(C.resumo_do_diario("", 15), "")
        self.memoria.pop("MEMORIA/diario.md", None)
        self.assertIn("sem registro recente", self.prompt(17))


class MemoriaAutorizada(Base):
    def test_memoria_geral_continua_disponivel(self):
        p = self.prompt(17)
        for marcador in ("MANUAL-MARCADOR", "ESTADO-MARCADOR", "LONGA-MARCADOR",
                         "LICAO-MARCADOR", "IMPERIO-MARCADOR", "PANORAMA-MARCADOR",
                         "BANCO-MARCADOR", "TRABALHO-MARCADOR"):
            self.assertIn(marcador, p, marcador)

    def test_cada_secao_diz_de_onde_vem(self):
        p = self.prompt(17)
        for fonte in ("fonte: MEMORIA/manual.md", "fonte: MEMORIA/estado.md",
                      "fonte: MEMORIA/memoria-longa.md", "fonte: MEMORIA/licoes.md",
                      "MEMORIA/conversas/issue-17.md", "só desta conversa"):
            self.assertIn(fonte, p, fonte)


class FonteAusente(Base):
    def test_manual_ausente_e_declarado(self):
        self.memoria.pop("MEMORIA/manual.md")
        p = self.prompt(17)
        self.assertIn("manual indisponível nesta execução", p)
        self.assertIn("não invente regra da casa", p)

    def test_estado_ausente_e_declarado(self):
        self.memoria.pop("MEMORIA/estado.md")
        self.assertIn("estado indisponível nesta execução", self.prompt(17))

    def test_nada_de_provedor_ao_montar_prompt(self):
        with patch.object(C, "chamar_llm", side_effect=AssertionError("chamou provedor!")):
            self.prompt(17)          # se chamasse, o teste estouraria


class AutocriticaSemFalas(Base):
    def test_prompt_da_autocritica_nao_tem_fala_bruta(self):
        enviados = {}
        C.chamar_llm = lambda mensagens, *a, **k: (
            enviados.__setitem__("p", mensagens[0]["content"]) or ("- lição", "Motor Fictício", None))
        C.acrescentar_memoria = lambda *a, **k: True
        A.autocriticar()
        for marcador in ("DIARIO17-MARCADOR", "DIARIO42-MARCADOR",
                         "RESPOSTA-DIARIO-17", "RESPOSTA-DIARIO-42"):
            self.assertNotIn(marcador, enviados["p"], marcador)
        self.assertIn("em contagem", enviados["p"])
        self.assertIn("Motor Alfa (1)", enviados["p"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
