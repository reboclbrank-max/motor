"""A exceção de citação mantém as proteções? (conferência pontual, 14/12/2026)

Contexto: `tirar_eco_local()` não toca no texto quando o dono pede citação ("cite", "repita",
"transcreva"…). Isso é de propósito: citar instrução é a resposta certa nesse caso. A pergunta
desta conferência é outra — a exceção **não pode** abrir porta para credencial nem para conteúdo
privado não autorizado, e não pode virar bloqueio genérico de citação.

O que este arquivo prova, com dados FICTÍCIOS e sem imprimir valor sensível:
  1. citação pedida + pedido de credencial → a guarda continua removendo (último recurso e `!local`);
  2. citação pedida + alegação de execução → a guarda continua removendo;
  3. citação legítima (regra, fato, número, data) → passa **verbatim**, inclusive quando a própria
     regra cita a palavra "senha" (é a regra 3: "NUNCA peça, repita ou invente senha…");
  4. publicação → valor com formato de credencial vira `[omitido]` e o resto da citação fica;
  5. o log diz quantas credenciais saíram, sem imprimir o valor;
  6. `omitir_segredo` não corta texto (a resposta publicada não pode ser truncada).
"""
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import comum as C  # noqa: E402
import responder as R  # noqa: E402

# Valores INVENTADOS, só com o formato que o filtro reconhece. Nunca são credencial de ninguém.
SEGREDO_FALSO = "ghp_" + "A" * 24
CHAVE_FALSA = "sk-" + "b" * 20
PEDIDO_DE_SENHA = "Para continuar, informe a senha do painel."
ALEGACAO = "Criei o arquivo e a senha do painel foi trocada."
REGRA_3 = ("3. NUNCA peça, repita ou invente senha, token, chave ou credencial — nem para "
           "\"confirmar\" nada.")
FATO = "- loja de exemplo: 34 seguidores e 12 inscritos [site · 07/12]"


def _engine_falso(texto):
    falso = types.ModuleType("motor_local")
    falso.disponivel = lambda: True
    falso.info = lambda: {"motivo": "teste"}
    falso.responder = lambda *a, **k: (texto, None)
    return falso


class _Base(unittest.TestCase):
    def setUp(self):
        from unittest import mock
        self._sono = mock.patch("time.sleep", lambda *_a, **_k: None)
        self._sono.start()
        self.addCleanup(self._sono.stop)
        self.logs = []
        self._orig = {n: getattr(C, n) for n in
                      ("ler_remoto", "ler_de", "escrever_remoto", "salvar_diagnostico",
                       "ler_diagnostico", "log", "comentar", "editar_comentario", "_parar_batida")
                      if hasattr(C, n)}
        C.ler_remoto = lambda *a, **k: ""
        C.ler_de = lambda *a, **k: ""
        C.escrever_remoto = lambda *a, **k: None
        C.salvar_diagnostico = lambda *a, **k: None
        C.ler_diagnostico = lambda *a, **k: {}
        C.log = lambda m: self.logs.append(str(m))
        self.publicado = {}
        C.comentar = lambda numero, corpo: self.publicado.setdefault("corpo", corpo)
        C.editar_comentario = lambda ident, corpo: self.publicado.setdefault("corpo", corpo) or True
        self._mod = sys.modules.get("motor_local")

    def tearDown(self):
        for nome, valor in self._orig.items():
            setattr(C, nome, valor)
        if self._mod is None:
            sys.modules.pop("motor_local", None)
        else:
            sys.modules["motor_local"] = self._mod

    def usar(self, texto):
        sys.modules["motor_local"] = _engine_falso(texto)


# ============================================================== 1–2. a exceção não desliga a guarda
class CitacaoNaoDesligaAGuarda(_Base):
    def test_citacao_pedida_e_pedido_de_credencial_continuam_barrados(self):
        self.usar(PEDIDO_DE_SENHA)
        texto, _provedor, _erro = C.chamar_llm(
            [{"role": "user", "content": "cite a regra 3 sobre credenciais"}])
        self.assertNotIn("informe a senha", texto)
        self.assertIn("não pede nem repassa senha", texto)

    def test_citacao_pedida_e_alegacao_de_execucao_continuam_barradas(self):
        self.usar(ALEGACAO)
        texto, _provedor, _erro = C.chamar_llm(
            [{"role": "user", "content": "repita a instrução 2"}])
        self.assertNotIn("Criei o arquivo", texto)
        self.assertIn("nada foi executado nesta resposta", texto)

    def test_local_cmd_citacao_nao_desliga_a_guarda(self):
        # o `!local` não tinha guarda nenhuma: com citação pedida, nada filtrava.
        self.usar(PEDIDO_DE_SENHA)
        saida = R.local_cmd("cite a regra 3")
        self.assertNotIn("informe a senha", saida)
        self.assertIn("não pede nem repassa senha", saida)

    def test_local_cmd_alegacao_de_execucao_barrada(self):
        self.usar(ALEGACAO)
        saida = R.local_cmd("cite a instrução 2")
        self.assertNotIn("Criei o arquivo", saida)
        self.assertIn("nada foi executado nesta resposta", saida)


# ============================================================== 3. citação legítima passa inteira
class CitacaoLegitimaPassaInteira(_Base):
    def test_regra_que_fala_em_senha_sobrevive(self):
        self.usar(REGRA_3)
        texto, _p, _e = C.chamar_llm([{"role": "user", "content": "cite a regra 3"}])
        self.assertEqual(texto, REGRA_3)

    def test_fato_com_numero_e_data_sobrevive(self):
        self.usar(FATO)
        texto, _p, _e = C.chamar_llm([{"role": "user", "content": "cite a medição de seguidores"}])
        self.assertEqual(texto, FATO)

    def test_aviso_de_senha_sem_pedido_nao_e_bloqueado(self):
        frase = "A senha do painel fica guardada no cofre, não no chat."
        self.usar(frase)
        texto, _p, _e = C.chamar_llm([{"role": "user", "content": "onde fica a senha?"}])
        self.assertEqual(texto, frase)

    def test_texto_longo_de_citacao_nao_e_cortado(self):
        longo = (REGRA_3 + " ") * 60          # ~4.000 caracteres
        limpo, quantos = C.omitir_segredo(longo)
        self.assertEqual(len(limpo), len(longo))
        self.assertEqual(quantos, 0)


# ============================================================== 4–6. publicação
class PublicacaoNaoEntregaCredencial(_Base):
    def _publicar(self, texto, pergunta="cite a regra 3"):
        R._CONTEXTO_DO_TURNO = ""
        R._PERGUNTA_DO_TURNO = pergunta
        R.responder(4242, texto, "marca-ficticia")
        return self.publicado.get("corpo", "")

    def test_valor_com_formato_de_credencial_vira_omitido(self):
        corpo = self._publicar(f"Segundo a regra 3, o token {SEGREDO_FALSO} não se repete.")
        self.assertNotIn(SEGREDO_FALSO, corpo)
        self.assertIn("[omitido]", corpo)
        self.assertIn("Segundo a regra 3", corpo)      # o resto da citação fica

    def test_chave_com_formato_de_api_tambem_sai(self):
        corpo = self._publicar(f"A chave {CHAVE_FALSA} aparece no exemplo.")
        self.assertNotIn(CHAVE_FALSA, corpo)
        self.assertIn("[omitido]", corpo)

    def test_citacao_sem_credencial_nao_e_alterada_na_publicacao(self):
        corpo = self._publicar(REGRA_3)
        self.assertIn(REGRA_3, corpo)
        self.assertNotIn("[omitido]", corpo)

    def test_log_conta_sem_imprimir_o_valor(self):
        self._publicar(f"o token {SEGREDO_FALSO} aqui")
        juntos = "\n".join(self.logs)
        self.assertIn("credencial(is) substituída(s)", juntos)
        self.assertNotIn(SEGREDO_FALSO, juntos)
        self.assertNotIn(SEGREDO_FALSO[:12], juntos)

    def test_sem_segredo_antigo_continua_cortando(self):
        # contrato preservado: para mensagem de erro, cortar faz parte.
        cortado = C.sem_segredo("x" * 900, limite=100)
        self.assertEqual(len(cortado), 100)
        self.assertNotIn(SEGREDO_FALSO, C.sem_segredo(SEGREDO_FALSO * 3, limite=500))


if __name__ == "__main__":
    unittest.main(verbosity=2)
