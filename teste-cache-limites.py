"""Limites do cache — decisão que muda FORA da conversa e reserva entre conversas.

Tudo fictício: nenhuma conversa, regra ou anotação real. Sem rede, sem motor, sem credencial.

Itens do dono:
  1. decisão alterada por **comando direto** e por **fonte autorizada fora da conversa** → o atalho
     não pode apresentar a resposta antiga como atual; e o atalho cuja validade está comprovada
     (nada mudou) continua valendo.
  2. **reserva entre conversas**: o cérebro de reserva não pode mostrar (nem mandar para o modelo)
     resposta de outra conversa.
  3. o que o cache guarda: campos e arquivos — conferido por leitura do código, sem imprimir valor.
"""
import json
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import comum as C  # noqa: E402
import responder as R  # noqa: E402

PERGUNTA = "qual é o prazo combinado para o devlog #7?"
OUTRA_PERGUNTA = "e o prazo do orçamento da feira?"
RESP_17 = "O prazo combinado é 5 dias, contando da revisão do texto."
LOG_17 = "# Conversa #17 — registro\n\n- **10/12 09:00** — dono: o prazo? → eu: 5 dias."
LOG_3 = "# Conversa #3 — registro\n\n- **11/12 14:00** — dono: e a feira? → eu: 10 dias."

# memória FICTÍCIA: caminho -> conteúdo. Nada real é lido.
MEMORIA_FALSA = {
    "MEMORIA/conversas/issue-17.md": LOG_17,
    "MEMORIA/conversas/issue-3.md": LOG_3,
    "MEMORIA/regras-da-loja.md": "# Regras\n\n- prazo padrão: 5 dias.",
    "MEMORIA/anotacoes.md": "# Anotações\n\n- 10/12: prazo do devlog = 5 dias.",
    "MEMORIA/memoria-longa.md": "# Memória longa\n\n- preferência: respostas curtas.",
}


def _em(dias=0):
    return (datetime.now(timezone.utc) - timedelta(days=dias)).strftime("%Y-%m-%d %H:%M")


class Base(unittest.TestCase):
    def setUp(self):
        self.memoria = dict(MEMORIA_FALSA)
        self.logs = []
        self._orig = {n: getattr(C, n) for n in
                      ("log", "ler", "_ler_remoto_sem_log", "ler_remoto", "escrever_remoto",
                       "_gravar_local_memoria", "sha_arquivo", "gh", "_ler_memoria")}
        C.log = lambda m: self.logs.append(str(m))
        C.ler = lambda caminho, padrao="": self.memoria.get(str(caminho), padrao)
        C._ler_memoria = lambda caminho, padrao="": self.memoria.get(str(caminho), padrao)
        C._ler_remoto_sem_log = lambda caminho, padrao="": padrao
        C.esquecer_fontes_de_decisao()

    def tearDown(self):
        for nome, valor in self._orig.items():
            setattr(C, nome, valor)
        C.esquecer_fontes_de_decisao()

    def entrada(self, conversa=17, em=None, carimbo=None):
        return {"p": PERGUNTA, "r": RESP_17, "em": em or _em(0), "h": C.hash_pergunta(PERGUNTA),
                "n": conversa, "l": C._impressao_da_conversa(conversa),
                "d": carimbo if carimbo is not None else C._hash_das_fontes_de_decisao()}

    def cache(self, entradas):
        C.ler_remoto = lambda caminho, padrao="[]": json.dumps(entradas)
        return C.cache_exato(PERGUNTA, 17)


# ============================================================ 1. decisão mudou fora da conversa
class DecisaoMudouForaDaConversa(Base):
    def test_comando_direto_invalida_o_atalho(self):
        """`anotar: ...` grava em MEMORIA/anotacoes.md — e o atalho antigo cai sozinho."""
        e = self.entrada()
        self.assertEqual(self.cache([e]), RESP_17)          # antes do comando: serve

        # comando direto de verdade: escreve na memória pela função que o chat usa
        def fake_gh(metodo, caminho, corpo=None):
            alvo = "MEMORIA/anotacoes.md"
            if metodo == "GET":
                bruto = self.memoria[alvo].encode()
                import base64
                return {"sha": "sha-cache-falso", "content": base64.b64encode(bruto).decode()}
            if metodo == "PUT":
                import base64
                self.memoria[alvo] = base64.b64decode(corpo["content"]).decode()
                return {"content": {"sha": "sha-cache-falso-novo"}}
            raise AssertionError(metodo)
        C.gh = fake_gh
        C._gravar_local_memoria = lambda caminho, texto, estrito=False: self.memoria.__setitem__(
            str(caminho), texto)
        R.executar_comandos_soltos("anotar: o prazo do devlog agora é 7 dias")

        self.assertIn("7 dias", self.memoria["MEMORIA/anotacoes.md"])
        self.assertIsNone(self.cache([e]))
        self.assertTrue(any("decisão mudou fora da conversa" in d for d in self.logs), self.logs)

    def test_fonte_autorizada_fora_da_conversa_invalida_o_atalho(self):
        """A regra mudou em outra execução (regras-da-loja.md): o carimbo antigo não vale mais."""
        e = self.entrada()
        self.assertEqual(self.cache([e]), RESP_17)

        self.memoria["MEMORIA/regras-da-loja.md"] = "# Regras\n\n- prazo padrão: 7 dias."
        C.esquecer_fontes_de_decisao()                       # como faria uma execução nova

        self.assertIsNone(self.cache([e]))
        self.assertTrue(any("decisão mudou fora da conversa" in d for d in self.logs), self.logs)

    def test_mudanca_sem_toque_na_conversa_nao_salva_o_atalho(self):
        """O caso perigoso: a conversa NÃO andou (impressão igual); só a decisão mudou."""
        e = self.entrada()
        self.memoria["MEMORIA/anotacoes.md"] = "# Anotações\n\n- 12/12: prazo do devlog = 7 dias."
        C.esquecer_fontes_de_decisao()
        self.assertEqual(C._impressao_da_conversa(17), e["l"])   # conversa parada, mesmo assim:
        self.assertIsNone(self.cache([e]))

    def test_atalho_com_validade_comprovada_continua_servindo(self):
        """Nada mudou, conversa parada, mesmo dia → o atalho vale (o cache não morreu)."""
        for _ in range(3):
            self.assertEqual(self.cache([self.entrada()]), RESP_17)

    def test_resposta_nova_ja_nasce_com_o_carimbo_novo(self):
        """Revalidação: depois de responder de novo, o atalho volta com a decisão atual."""
        C.sha_arquivo = lambda caminho: None
        C.gh = lambda metodo, caminho, corpo=None: {}
        C._gravar_local_memoria = lambda caminho, texto, estrito=False: self.memoria.__setitem__(
            str(caminho), texto)
        self.memoria["MEMORIA/anotacoes.md"] = "# Anotações\n\n- 12/12: prazo = 7 dias."
        C.esquecer_fontes_de_decisao()

        guardado = {}

        def escrever(caminho, conteudo, mensagem):
            guardado["json"] = conteudo
            return True
        C.escrever_remoto = escrever
        C.ler_remoto = lambda caminho, padrao="[]": "[]"
        C.registrar_resposta_cache(PERGUNTA, "O prazo agora é 7 dias.", 17)
        nova = json.loads(guardado["json"])[-1]
        self.assertEqual(nova["d"], C._hash_das_fontes_de_decisao())
        self.assertEqual(self.cache([nova]), "O prazo agora é 7 dias.")

    def test_entrada_sem_carimbo_e_recusada(self):
        """Entrada antiga (antes do carimbo) não prova que a decisão continua a mesma."""
        e = self.entrada()
        e.pop("d")
        self.assertIsNone(self.cache([e]))
        self.assertTrue(any("decisão mudou fora da conversa" in d for d in self.logs), self.logs)


# ============================================================ 2. reserva entre conversas
class ReservaEntreConversas(Base):
    def cenario_reserva(self, entradas):
        C.ler_remoto = lambda caminho, padrao="[]": json.dumps(entradas)
        return C.resposta_de_reserva(PERGUNTA, 17)

    def test_reserva_nao_mostra_resposta_de_outra_conversa(self):
        e = self.entrada(conversa=3)
        e["l"] = C._impressao_da_conversa(3)
        self.assertIsNone(self.cenario_reserva([e]))

    def test_reserva_mostra_resposta_da_mesma_conversa(self):
        self.assertEqual(self.cenario_reserva([self.entrada()]), RESP_17)

    def test_reserva_sem_conversa_informada_nao_arrisca(self):
        C.ler_remoto = lambda caminho, padrao="[]": json.dumps([self.entrada()])
        self.assertIsNone(C.resposta_de_reserva(PERGUNTA))
        self.assertIsNone(C.procedencia_da_reserva(PERGUNTA))

    def test_reserva_recusa_decisao_vencida(self):
        e = self.entrada()
        self.memoria["MEMORIA/regras-da-loja.md"] = "# Regras\n\n- prazo padrão: 7 dias."
        C.esquecer_fontes_de_decisao()
        self.assertIsNone(self.cenario_reserva([e]))

    def test_reserva_parecida_mas_de_outra_conversa_nao_sequestra_a_vez(self):
        """Uma parecida de outra conversa + a certa desta: escolhe a desta."""
        de_fora = self.entrada(conversa=3)
        de_fora["l"] = C._impressao_da_conversa(3)
        de_fora["p"] = PERGUNTA + " (na conversa 3)"
        de_fora["h"] = C.hash_pergunta(de_fora["p"])
        self.assertEqual(self.cenario_reserva([de_fora, self.entrada()]), RESP_17)

    def test_responder_passa_a_conversa_para_a_reserva(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "responder.py")) as f:
            fonte = f.read()
        self.assertIn("C.resposta_de_reserva(texto, numero)", fonte)
        self.assertIn("C.procedencia_da_reserva(texto, numero)", fonte)

    def test_autocritica_nao_manda_o_cache_para_o_modelo(self):
        """`autocritica.py` não lê mais o cache: o feedback negativo saiu do PLACAR (agregado).

        (Antes ele lia o cache procurando `pergunta`/`ruim`, duas chaves que nunca existiram — ver
        `teste-autocritica-contexto.py`. Aqui fica a garantia de que nenhum texto de conversa
        entra no prompt da autocrítica.)
        """
        import autocritica as A
        marcador_pergunta = "MARCADOR-PERGUNTA-PRIVADA"
        marcador_resposta = "MARCADOR-RESPOSTA-PRIVADA"
        entradas = [{"p": marcador_pergunta, "r": marcador_resposta, "em": _em(0), "n": 17,
                     "ruim": True, "pergunta": marcador_pergunta}]
        placar = json.dumps({"Motor Fictício": {"codigo": {"usos": 3, "ok": 1, "ruim": 2}}})
        C.ler_remoto = lambda caminho, padrao="": (
            json.dumps(entradas) if caminho == C.ARQ_RESPOSTAS else
            placar if caminho == C.ARQ_PLACAR else
            "# Diário\n\n- **12/12 09:00** — aconteceu algo (Motor Fictício)")
        enviados = {}

        def chamar(mensagens, *a, **k):
            enviados["prompt"] = json.dumps(mensagens, ensure_ascii=False)
            return ("- manter o rumo", "ficticio", None)
        with patch.object(C, "chamar_llm", chamar), \
                patch.object(C, "acrescentar_memoria", lambda *a, **k: True):
            A.autocriticar()
        self.assertIn("prompt", enviados)
        self.assertNotIn(marcador_pergunta, enviados["prompt"])
        self.assertNotIn(marcador_resposta, enviados["prompt"])
        self.assertIn("Motor Fictício · codigo — 2 de 3", enviados["prompt"])


# ============================================================ 3. o que o cache guarda
class OQueOCacheGuarda(Base):
    def test_campos_gravados_na_entrada(self):
        """Confere os NOMES dos campos gravados — sem imprimir nenhum valor."""
        C.sha_arquivo = lambda caminho: None
        C.gh = lambda metodo, caminho, corpo=None: {}
        C.ler_remoto = lambda caminho, padrao="[]": "[]"
        guardado = {}

        def escrever(caminho, conteudo, mensagem):
            guardado["json"] = conteudo
            return True
        C.escrever_remoto = escrever
        C.registrar_resposta_cache(PERGUNTA, RESP_17, 17)
        entrada = json.loads(guardado["json"])[-1]
        self.assertEqual(sorted(entrada), ["d", "em", "h", "l", "n", "p", "r"])
        self.assertLessEqual(len(entrada["p"]), 300)
        self.assertLessEqual(len(entrada["r"]), 900)
        self.assertEqual(len(entrada["h"]), 16)
        self.assertEqual(len(entrada["l"]), 16)
        self.assertEqual(len(entrada["d"]), 16)

    def test_cache_guarda_texto_nao_so_hash(self):
        """Corrige a descrição antiga: 'apenas número e hash' valia só para os campos NOVOS."""
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "comum.py")) as f:
            fonte = f.read()
        self.assertIn('"p": pergunta[:300], "r": resposta[:900]', fonte)
        self.assertIn('nova["n"] = int(conversa)', fonte)
        self.assertIn('nova["l"] = _impressao_da_conversa(conversa)', fonte)
        self.assertIn('nova["d"] = _hash_das_fontes_de_decisao()', fonte)

    def test_retencao_nao_mudou(self):
        self.assertEqual(C.MAX_RESPOSTAS_CACHE, 400)

    def test_carimbo_das_fontes_nao_e_conteudo(self):
        """O carimbo é hash de 16 hex — não devolve texto nenhum."""
        valor = C._hash_das_fontes_de_decisao()
        self.assertRegex(valor, r"^[0-9a-f]{16}$")

    def test_log_publico_dos_motivos_novos_sem_identificacao(self):
        e = self.entrada()
        e.pop("d")
        self.cache([e])
        self.memoria["MEMORIA/regras-da-loja.md"] = "# Regras\n\n- prazo: 7 dias."
        C.esquecer_fontes_de_decisao()
        self.cache([self.entrada()])
        self.assertTrue(self.logs)
        for linha in self.logs:
            self.assertNotIn("#", linha, linha)
            self.assertNotRegex(linha, r"\d", linha)


if __name__ == "__main__":
    unittest.main(verbosity=2)
