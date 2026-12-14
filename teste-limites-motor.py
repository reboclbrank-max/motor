"""Contrato dos LIMITES de custo do motor — com provedores SIMULADOS, sem rede.

O que este arquivo cobra (pedido de 15/12/2026):
  A. sem limite configurado, o comportamento é o de hoje (e o teste CONTA quantas chamadas uma
     mensagem consegue fazer: duas passadas sobre a fila);
  B. `MOTOR_MAX_TENTATIVAS` para a fila exatamente no número configurado;
  C. um provedor que estoura tempo (`TimeoutError`) não impede o seguinte de responder;
  D. falhas sucessivas param no teto e os provedores de trás NUNCA são chamados;
  E. `MOTOR_TEMPO_TOTAL` corta pelo relógio — inclusive a espera de 15 s da segunda passada;
  F. `MOTOR_MAX_TOKENS` vai no corpo do pedido (teto de saída por resposta);
  G. quando o teto estoura, o chat INFORMA a falha (`mensagem_de_falha`) e **não** inventa resposta;
  H. recusa de motor + teto: o teto vence e a recusa é descartada, sem virar resposta;
  I. com pouco tempo restante, o motor local nem é iniciado (e nada é inventado no lugar dele).

Nada aqui chama provedor, abre socket ou toca credencial: `_chamar_provedor` é substituído.
"""
import importlib.util
import os
import sys
import time
import unittest
import urllib.request

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AQUI)

import comum as C          # noqa: E402


def _provedor(ident, nome=None, modelo="m"):
    """Provedor fictício com chave de código — aprovado pela política, sem rede."""
    return {"id": ident, "nome": nome or f"Fictício {ident}", "tipo": "openai",
            "base": "https://exemplo.invalido/v1", "chave": "chave-ficticia",
            "modelos": [modelo], "modelo": modelo, "origem": "codigo", "timeout": 5}


class Ambiente:
    """Troca o mundo externo do `chamar_llm` por um mundo de mentira, e restaura depois."""

    def __init__(self, provedores, limite_provedor, sem_dormir=True):
        self.provedores = provedores
        self.limite_provedor = limite_provedor
        self.sem_dormir_flag = sem_dormir
        self.chamadas = []
        self.esperas = []
        self._original = {}

    def __enter__(self):
        C_montar = lambda: [dict(p) for p in self.provedores]
        def _falso_chamar(p, mensagens, system):
            self.chamadas.append(p.get("id"))
            return self.limite_provedor(p, mensagens, system)
        def _sem_dormir(segundos, *a, **k):
            self.esperas.append(segundos)

        trocas = {
            "montar_provedores": C_montar,
            "_chamar_provedor": _falso_chamar,
            "ler_diagnostico": lambda: {},
            "salvar_diagnostico": lambda d: True,
            "marcar_uso": lambda d, p: None,
            "_ranking_exatidao": lambda: {},
            "ordenar_por_exatidao": lambda ps: list(ps),
            "ordenar_rota_segura": lambda ps, onde="": list(ps),
            "LLM7_AUTORIZADO": False,
        }
        for nome, valor in trocas.items():
            self._original[nome] = getattr(C, nome)
            setattr(C, nome, valor)

        # rodízio e confiança, se existirem, viram identidade
        for modulo, funcao, valor in (("rodizio", "ordenar", lambda ps: list(ps)),
                                      ("confianca", "motores_de_confianca",
                                       lambda ps: (list(ps), []))):
            try:
                mod = importlib.import_module(modulo)
                self._original[f"{modulo}.{funcao}"] = getattr(mod, funcao)
                setattr(mod, funcao, valor)
            except Exception:
                pass

        if self.sem_dormir_flag:
            self._original["time.sleep"] = time.sleep
            time.sleep = _sem_dormir
        return self

    def __exit__(self, *exc):
        for nome, valor in self._original.items():
            if nome == "time.sleep":
                time.sleep = valor
            elif "." in nome:
                modulo, funcao = nome.split(".", 1)
                try:
                    setattr(importlib.import_module(modulo), funcao, valor)
                except Exception:
                    pass
            else:
                setattr(C, nome, valor)
        return False


def _resposta(texto="resposta válida do motor fictício"):
    return lambda p, m, s: texto


def _recusa(p, m, s):
    return "Não posso ajudar com isso."


def _falha(p, m, s):
    raise RuntimeError("HTTP 503 do provedor fictício")


def _estoura_tempo(p, m, s):
    raise TimeoutError("tempo esgotado (fictício)")


def _lenta(p, m, s):
    time.sleep(0.05)
    raise RuntimeError("HTTP 429 do provedor fictício")


class Limites(unittest.TestCase):
    def setUp(self):
        for chave in ("MOTOR_MAX_TENTATIVAS", "MOTOR_TEMPO_TOTAL", "MOTOR_MAX_TOKENS"):
            os.environ.pop(chave, None)

    def tearDown(self):
        self.setUp()

    # ---------------------------------------------------------------- A
    def test_sem_limite_faz_duas_passadas_e_o_teste_conta(self):
        """Documenta o tamanho do problema: sem teto, cada motor é tentado DUAS vezes."""
        provedores = [_provedor(f"p{i}") for i in range(4)]
        with Ambiente(provedores, _falha) as amb:
            texto, motor, erro = C.chamar_llm([{"role": "user", "content": "oi"}])
        self.assertIsNone(texto)
        self.assertEqual(len(amb.chamadas), 8, amb.chamadas)          # 4 + 4 (duas passadas)
        self.assertIn(15, amb.esperas)                                 # a espera da 2ª passada
        self.assertFalse(str(erro or "").startswith(C.MARCA_LIMITE))

    def test_sem_limite_nao_muda_o_comportamento_no_sucesso(self):
        provedores = [_provedor("p1"), _provedor("p2")]
        with Ambiente(provedores, _resposta("certo")) as amb:
            texto, motor, erro = C.chamar_llm([{"role": "user", "content": "oi"}])
        self.assertEqual(texto, "certo")
        self.assertIsNone(erro)
        self.assertEqual(len(amb.chamadas), 1)                         # para no primeiro que responde

    # ---------------------------------------------------------------- B
    def test_teto_de_tentativas_para_no_numero(self):
        os.environ["MOTOR_MAX_TENTATIVAS"] = "3"
        provedores = [_provedor(f"p{i}") for i in range(8)]
        with Ambiente(provedores, _falha) as amb:
            texto, motor, erro = C.chamar_llm([{"role": "user", "content": "oi"}])
        self.assertIsNone(texto)
        self.assertEqual(len(amb.chamadas), 3, amb.chamadas)
        self.assertTrue(str(erro).startswith(C.MARCA_LIMITE), erro)
        self.assertIn("tentativas 3/3", erro)

    # ---------------------------------------------------------------- C
    def test_timeout_nao_derruba_a_fila(self):
        os.environ["MOTOR_MAX_TENTATIVAS"] = "4"
        provedores = [_provedor("p1"), _provedor("p2")]
        alternativas = {"p1": _estoura_tempo, "p2": _resposta("segundo respondeu")}
        with Ambiente(provedores, lambda p, m, s: alternativas[p["id"]](p, m, s)) as amb:
            texto, motor, erro = C.chamar_llm([{"role": "user", "content": "oi"}])
        self.assertEqual(texto, "segundo respondeu")
        self.assertIsNone(erro)
        self.assertEqual(amb.chamadas, ["p1", "p2"])

    # ---------------------------------------------------------------- D
    def test_falhas_sucessivas_nao_chegam_nos_de_tras(self):
        os.environ["MOTOR_MAX_TENTATIVAS"] = "2"
        provedores = [_provedor(f"p{i}") for i in range(6)]
        with Ambiente(provedores, _falha) as amb:
            texto, _, erro = C.chamar_llm([{"role": "user", "content": "oi"}])
        self.assertIsNone(texto)
        self.assertEqual(amb.chamadas, ["p0", "p1"])                   # p2..p5 nunca chamados
        self.assertTrue(str(erro).startswith(C.MARCA_LIMITE))

    # ---------------------------------------------------------------- E
    def test_teto_de_tempo_corta_e_pula_a_espera_de_15s(self):
        os.environ["MOTOR_TEMPO_TOTAL"] = "0.12"
        provedores = [_provedor(f"p{i}") for i in range(5)]
        inicio = time.monotonic()
        with Ambiente(provedores, _lenta, sem_dormir=False) as amb:
            texto, _, erro = C.chamar_llm([{"role": "user", "content": "oi"}])
        gasto = time.monotonic() - inicio
        self.assertIsNone(texto)
        self.assertLess(len(amb.chamadas), 5, amb.chamadas)
        self.assertNotIn(15, amb.esperas)                              # não dormiu 15 s
        self.assertTrue(str(erro).startswith(C.MARCA_LIMITE))
        self.assertIn("tempo", erro)
        self.assertLess(gasto, 2.0, "o teto de tempo tem de valer de verdade")

    # ---------------------------------------------------------------- F
    def test_teto_de_tokens_vai_no_corpo_do_pedido(self):
        original = urllib.request.urlopen
        corpos = []
        class Resposta:
            def __enter__(self_inner):
                return self_inner
            def __exit__(self_inner, *a):
                return False
            def read(self_inner):
                return b'{"choices":[{"message":{"content":"ok"}}]}'

        def urlopen_falso(req, *a, **k):
            try:
                corpos.append(json_do_corpo(req.data))
            except Exception:
                corpos.append(None)
            return Resposta()

        def json_do_corpo(dados):
            import json as _j
            return _j.loads(dados.decode("utf-8"))

        urllib.request.urlopen = urlopen_falso
        try:
            p = _provedor("p1")
            os.environ["MOTOR_MAX_TOKENS"] = "123"
            C._chamar_openai(p, [{"role": "user", "content": "oi"}], "sistema")
            os.environ.pop("MOTOR_MAX_TOKENS")
            C._chamar_openai(p, [{"role": "user", "content": "oi"}], "sistema")
        finally:
            urllib.request.urlopen = original
        self.assertEqual(corpos[0]["max_tokens"], 123)
        self.assertEqual(corpos[1]["max_tokens"], C.MAX_SAIDA)         # sem env, o padrão de sempre

    def test_teto_de_tokens_le_do_ambiente_e_recusa_lixo(self):
        """Ausente = padrão de hoje; valor válido = o valor; lixo = erro claro (não vira padrão)."""
        self.assertEqual(C.teto_de_saida(), C.MAX_SAIDA)
        os.environ["MOTOR_MAX_TOKENS"] = "250"
        self.assertEqual(C.teto_de_saida(), 250)
        os.environ["MOTOR_MAX_TOKENS"] = "muito"
        with self.assertRaises(C.LimiteInvalido):
            C.teto_de_saida()

    # ---------------------------------------------------------------- G
    def test_teto_estourado_informa_a_falha_sem_inventar(self):
        os.environ["MOTOR_MAX_TENTATIVAS"] = "1"
        provedores = [_provedor("p1"), _provedor("p2")]
        with Ambiente(provedores, _falha):
            texto, motor, erro = C.chamar_llm([{"role": "user", "content": "oi"}])
        self.assertIsNone(texto)                 # nada inventado
        self.assertIsNone(motor)                 # nenhum motor creditado
        mensagem = C.mensagem_de_falha(erro)
        self.assertIn("limite operacional de tentativas ou tempo", mensagem)
        self.assertIn("não é orçamento", mensagem)
        self.assertNotIn("teto de custo", mensagem)
        self.assertIn("Nada foi inventado", mensagem)
        self.assertTrue(mensagem.startswith("🚦"))

    # ---------------------------------------------------------------- H
    def test_recusa_nao_vira_resposta_quando_o_teto_vem_primeiro(self):
        os.environ["MOTOR_MAX_TENTATIVAS"] = "1"
        provedores = [_provedor("p1"), _provedor("p2")]
        with Ambiente(provedores, _recusa) as amb:
            texto, motor, erro = C.chamar_llm([{"role": "user", "content": "oi"}])
        self.assertIsNone(texto)                 # a recusa NÃO é devolvida como resposta
        self.assertEqual(len(amb.chamadas), 1)
        self.assertTrue(str(erro).startswith(C.MARCA_LIMITE))

    # ---------------------------------------------------------------- I
    def test_pouco_tempo_restante_nao_inicia_o_motor_local(self):
        os.environ["MOTOR_TEMPO_TOTAL"] = "20"      # teto curto: sobram < 30 s após a fila
        provedores = [_provedor("p1")]
        chamou_local = {"vezes": 0}
        try:
            import motor_local
            original_disp, original_resp = motor_local.disponivel, motor_local.responder
            motor_local.disponivel = lambda: True
            def responder_falso(*a, **k):
                chamou_local["vezes"] += 1
                return "texto do local", ""
            motor_local.responder = responder_falso
        except Exception:
            self.skipTest("motor_local não importável neste ambiente")
        try:
            with Ambiente(provedores, _falha):
                texto, _, erro = C.chamar_llm([{"role": "user", "content": "oi"}])
        finally:
            motor_local.disponivel, motor_local.responder = original_disp, original_resp
        self.assertEqual(chamou_local["vezes"], 0)     # não iniciou
        self.assertIsNone(texto)
        self.assertFalse(str(erro or "").startswith(C.MARCA_LIMITE))   # não foi teto, foi recusa

    # ---------------------------------------------------------------- J
    def test_relogio_falso_sem_monotonic_nao_quebra(self):
        """`teste-orquestrador.py` troca `comum.time` por um relógio falso — o limite não pode cair."""
        import types as _types
        os.environ["MOTOR_MAX_TENTATIVAS"] = "2"
        provedores = [_provedor(f"p{i}") for i in range(4)]
        original = C.time
        C.time = _types.SimpleNamespace(sleep=lambda s: None, time=lambda: __import__("time").time())
        try:
            with Ambiente(provedores, _falha) as amb:
                texto, _, erro = C.chamar_llm([{"role": "user", "content": "oi"}])
        finally:
            C.time = original
        self.assertIsNone(texto)
        self.assertEqual(len(amb.chamadas), 2, amb.chamadas)
        self.assertTrue(str(erro).startswith(C.MARCA_LIMITE), erro)

    # ---------------------------------------------------------------- K — revisão de 15/12
    def test_configuracao_invalida_recusa_em_vez_de_virar_ilimitada(self):
        """`MOTOR_MAX_TENTATIVAS=dez` não pode virar "sem limite" calado."""
        os.environ["MOTOR_MAX_TENTATIVAS"] = "dez"
        provedores = [_provedor(f"p{i}") for i in range(4)]
        with Ambiente(provedores, _resposta()) as amb:
            texto, motor, erro = C.chamar_llm([{"role": "user", "content": "oi"}])
        self.assertIsNone(texto)                    # nada inventado
        self.assertIsNone(motor)
        self.assertEqual(amb.chamadas, [])          # NENHUM provedor foi chamado
        self.assertTrue(str(erro).startswith(C.MARCA_CONFIG), erro)
        self.assertIn("MOTOR_MAX_TENTATIVAS", erro)
        mensagem = C.mensagem_de_falha(erro)
        self.assertIn("configuração dos limites está inválida", mensagem)
        self.assertIn("Não segui sem limite", mensagem)

    def test_valores_invalidos_sao_recusados_um_a_um(self):
        for ambiente, esperado in [
            ({"MOTOR_MAX_TENTATIVAS": "dez"}, "não é número"),
            ({"MOTOR_MAX_TENTATIVAS": "-1"}, "negativo"),
            ({"MOTOR_MAX_TENTATIVAS": "2.5"}, "inteiro"),
            ({"MOTOR_MAX_TOKENS": ""}, None),                      # vazio = ausente = sem limite
            ({"MOTOR_TEMPO_TOTAL": "nan"}, "finito"),
            ({"MOTOR_TEMPO_TOTAL": "inf"}, "finito"),
        ]:
            with self.subTest(ambiente=ambiente):
                if esperado is None:
                    self.assertEqual(C.limites_do_motor(ambiente)["tokens"], 0)
                else:
                    with self.assertRaises(C.LimiteInvalido) as ctx:
                        C.limites_do_motor(ambiente)
                    self.assertIn(esperado, str(ctx.exception))

    def test_ausente_continua_sem_limite_e_zero_explicito_avisa(self):
        """Sem variável, tudo igual a hoje. Zero explícito é "sem limite", mas dito no log."""
        self.assertEqual(C.limites_do_motor({}), {"tentativas": 0, "segundos": 0.0, "tokens": 0})
        self.assertEqual(C.limites_do_motor({"MOTOR_MAX_TENTATIVAS": "0"})["tentativas"], 0)
        self.assertEqual(C.limites_do_motor({"MOTOR_TEMPO_TOTAL": "90.5"})["segundos"], 90.5)
        self.assertEqual(C.limites_do_motor({"MOTOR_MAX_TOKENS": " 300 "})["tokens"], 300)

    def test_limite_de_tempo_nao_interrompe_requisicao_em_andamento(self):
        """O tempo impede NOVAS tentativas; não aborta a requisição que já saiu."""
        os.environ["MOTOR_TEMPO_TOTAL"] = "0.05"
        provedores = [_provedor("p1")]

        def lenta_que_responde(p, m, s):
            time.sleep(0.25)                     # já está em andamento
            return "resposta que chegou depois do limite"

        inicio = time.monotonic()
        with Ambiente(provedores, lenta_que_responde, sem_dormir=False):
            texto, motor, erro = C.chamar_llm([{"role": "user", "content": "oi"}])
        gasto = time.monotonic() - inicio
        self.assertGreater(gasto, 0.20, "a requisição em andamento não foi cortada")
        self.assertEqual(texto, "resposta que chegou depois do limite")
        self.assertIsNone(erro)                  # a resposta que chegou é usada: não se descarta

    def test_contadores_contam_http_e_chamar_llm_por_pergunta(self):
        """Contadores de diagnóstico: contam requisição e chamada repetida — não limitam nada."""
        import json as _json
        original = urllib.request.urlopen
        class Resposta:
            def __enter__(self_inner):
                return self_inner
            def __exit__(self_inner, *a):
                return False
            def read(self_inner):
                return b'{"choices":[{"message":{"content":"ok"}}]}'
        C.zerar_conta()
        urllib.request.urlopen = lambda req, *a, **k: Resposta()
        try:
            C._chamar_openai(_provedor("p1"), [{"role": "user", "content": "oi"}], "s")
            C._chamar_openai(_provedor("p1"), [{"role": "user", "content": "oi"}], "s")
        finally:
            urllib.request.urlopen = original
        self.assertEqual(C.conta_de_chamadas()["http"], 2)
        with Ambiente([_provedor("p1")], _falha):
            C.chamar_llm([{"role": "user", "content": "oi"}], pergunta="qual a capital?")
            C.chamar_llm([{"role": "user", "content": "oi"}], pergunta="qual a capital?")
        conta = C.conta_de_chamadas()
        self.assertEqual(conta["chamar_llm"], 2)
        self.assertEqual(conta["por_pergunta"]["qual a capital?"], 2)
        self.assertEqual(set(conta), {"http", "chamar_llm", "por_pergunta"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
