"""Privacidade dos cabeçalhos, rota sem chave e promessa comercial — tudo com requisições simuladas.

Regra desta prova: NENHUMA chamada externa. `urllib.request.urlopen` é substituído; o que o código
"enviaria" é capturado em memória. Se algo tentar sair para a rede sem passar pelo falso, o teste
quebra em vez de vazar.
"""
import io
import json
import os
import subprocess
import sys
import types
import unittest
from contextlib import redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import comum as C  # noqa: E402


def _resposta_openai(texto="ok"):
    class _R:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return json.dumps({"choices": [{"message": {"content": texto}}]}).encode()
    return _R()


def _capturar(funcao, *args, **kw):
    """Roda `funcao` com urlopen falso; devolve (pedidos capturados, resultado)."""
    pedidos = []

    def _falso(req, timeout=None, **kwargs):
        pedidos.append(req)
        return _resposta_openai()

    with mock.patch.object(C.urllib.request, "urlopen", _falso):
        resultado = funcao(*args, **kw)
    return pedidos, resultado


def _tudo_do_pedido(req):
    cab = "\n".join(f"{k}: {v}" for k, v in req.header_items())
    corpo = ""
    if getattr(req, "data", None):
        corpo = req.data.decode("utf-8", "replace")
    return (cab + "\n" + corpo).lower()


class CabecalhosNaoIdentificam(unittest.TestCase):
    def test_chamada_de_llm_nao_leva_repositorio_nem_nome_do_projeto(self):
        p = {"nome": "Teste", "id": "t1", "tipo": "openai", "base": "https://exemplo.invalid/v1",
             "chave": "unused", "modelo": "m", "timeout": 5}
        pedidos, texto = _capturar(C._chamar_openai, p, [{"role": "user", "content": "oi"}], "sys")
        self.assertEqual(texto, "ok")
        self.assertEqual(len(pedidos), 1)
        carga = _tudo_do_pedido(pedidos[0])
        for marca in ("reboclbrank", "rebocl", "assistente rebocl", "github.com", "/agente"):
            self.assertNotIn(marca, carga, f"identificação '{marca}' vazou na chamada de LLM")

    def test_cabecalhos_minimos_continuam_presentes(self):
        p = {"nome": "Teste", "id": "t2", "tipo": "openai", "base": "https://exemplo.invalid/v1",
             "chave": "unused", "modelo": "m", "timeout": 5}
        pedidos, _ = _capturar(C._chamar_openai, p, [{"role": "user", "content": "oi"}], "")
        cab = {k.lower(): v for k, v in pedidos[0].header_items()}
        # mínimo exigido por servidor compatível com OpenAI: tipo do corpo + credencial (mesmo "unused")
        self.assertEqual(cab.get("content-type"), "application/json")
        self.assertTrue(str(cab.get("authorization", "")).startswith("Bearer "))
        self.assertNotIn("http-referer", cab)
        self.assertNotIn("x-title", cab)
        corpo = json.loads(pedidos[0].data.decode())
        self.assertEqual(corpo["model"], "m")
        self.assertTrue(corpo["messages"])

    def test_pollinations_mantem_referrer_neutro(self):
        # Este endpoint devolve 402 sem "referrer" (paywall anônimo). O mínimo necessário é um
        # valor qualquer — e ele NÃO pode contar quem está conversando.
        p = {"nome": "Pollinations", "id": "pollinations", "tipo": "openai",
             "base": "https://text.pollinations.invalid/openai", "chave": "unused",
             "modelo": "openai-fast", "timeout": 5}
        pedidos, _ = _capturar(C._chamar_openai, p, [{"role": "user", "content": "oi"}], "")
        corpo = json.loads(pedidos[0].data.decode())
        self.assertIn("referrer", corpo)
        self.assertNotIn("reboclbrank", str(corpo["referrer"]).lower())
        self.assertNotIn("agente", str(corpo["referrer"]).lower())

    def test_ua_padrao_nao_carrega_repositorio(self):
        self.assertNotIn("github", C.UA_BOT.lower())
        self.assertNotIn("rebocl", C.UA_BOT.lower())
        self.assertNotIn("/agente", C.UA_BOT.lower())

    def test_identificacao_e_escolha_por_ambiente(self):
        # quem precisar se identificar (alguma API pede contato) liga REBOCL_UA_BOT
        env = dict(os.environ)
        env["REBOCL_UA_BOT"] = "Mozilla/5.0 (contato: exemplo@invalid)"
        env.pop("REBOCL_KEYLESS", None)
        saida = subprocess.run(
            [sys.executable, "-c", "import comum;print(comum.UA_BOT)"],
            cwd=os.path.dirname(os.path.abspath(__file__)), env=env,
            capture_output=True, text=True, timeout=120)
        self.assertEqual(saida.stdout.strip(), "Mozilla/5.0 (contato: exemplo@invalid)", saida.stderr)


class RotaSemChave(unittest.TestCase):
    def _provedor(self, nome, chave):
        return {"nome": nome, "id": nome, "tipo": "openai", "base": "https://x.invalid",
                "chave": chave, "modelo": "m", "timeout": 5, "keyless": C.e_keyless({"chave": chave})}

    def test_classificacao(self):
        self.assertTrue(C.e_keyless({"chave": "unused"}))
        self.assertTrue(C.e_keyless({"chave": ""}))
        self.assertFalse(C.e_keyless({"chave": "sk-com-chave"}))

    def test_sem_chave_vai_para_o_fim(self):
        lista = [self._provedor("anonimo", "unused"), self._provedor("comchave", "sk-1")]
        ordem = [p["nome"] for p in C.ordenar_rota_segura(lista)]
        self.assertEqual(ordem, ["comchave", "anonimo"])

    def test_sem_nenhum_motor_com_chave_a_fila_continua_igual(self):
        # preservar funcionamento: máquina sem chave nenhuma precisa responder do mesmo jeito
        lista = [self._provedor("anonimo1", "unused"), self._provedor("anonimo2", "")]
        self.assertEqual([p["nome"] for p in C.ordenar_rota_segura(lista)], ["anonimo1", "anonimo2"])

    def test_opt_in_explicito_mantem_ordem(self):
        lista = [self._provedor("anonimo", "unused"), self._provedor("comchave", "sk-1")]
        with mock.patch.dict(os.environ, {"REBOCL_KEYLESS": "1"}):
            ordem = [p["nome"] for p in C.ordenar_rota_segura(lista)]
        self.assertEqual(ordem, ["anonimo", "comchave"])

    def test_bloqueio_total_de_rota_sem_chave(self):
        # REBOCL_KEYLESS=0: nunca passar por endpoint anônimo, nem como último recurso
        lista = [self._provedor("anonimo", "unused"), self._provedor("comchave", "sk-1")]
        with mock.patch.dict(os.environ, {"REBOCL_KEYLESS": "0"}):
            self.assertEqual([p["nome"] for p in C.ordenar_rota_segura(lista)], ["comchave"])
            so_anonimos = [self._provedor("anonimo", "unused")]
            self.assertEqual(C.ordenar_rota_segura(so_anonimos), [])

    def test_chamar_llm_tenta_motor_com_chave_primeiro(self):
        tentados = []

        def _fake_prov(p, mensagens, system):
            tentados.append(p["nome"])
            return "resposta"

        provedores = [self._provedor("anonimo", "unused"), self._provedor("comchave", "sk-1")]
        with mock.patch.object(C, "montar_provedores", lambda: provedores), \
                mock.patch.object(C, "_chamar_provedor", _fake_prov), \
                mock.patch.object(C, "ler_diagnostico", lambda: {}), \
                mock.patch.object(C, "salvar_diagnostico", lambda d: None), \
                mock.patch.object(C, "_ranking_exatidao", lambda: {}), \
                mock.patch.object(C, "ordenar_por_exatidao", lambda ps: list(ps)), \
                mock.patch.dict(sys.modules, {"rodizio": _sem_rodizio(), "confianca": _sem_confianca()}):
            texto, motor, erro = C.chamar_llm([{"role": "user", "content": "oi"}])
        self.assertEqual(tentados[0], "comchave")
        self.assertEqual(motor, "comchave")
        self.assertIsNone(erro)

    def test_comite_nao_manda_pergunta_para_sem_chave_quando_ha_com_chave(self):
        receberam = []

        def _fake_prov(p, mensagens, system):
            receberam.append(p["nome"])
            return "resposta longa o bastante para contar como resposta válida."

        provedores = [self._provedor("anonimo", "unused"), self._provedor("comchave", "sk-1")]
        with mock.patch.object(C, "montar_provedores", lambda: provedores), \
                mock.patch.object(C, "_chamar_provedor", _fake_prov):
            C.comite_total("sys", "pergunta fictícia", limite=10)
        self.assertIn("comchave", receberam)
        self.assertNotIn("anonimo", receberam)


def _sem_rodizio():
    m = types.ModuleType("rodizio")
    m.ordenar = lambda xs: list(xs)
    m.marcar_uso = lambda *a, **k: None
    return m


def _sem_confianca():
    m = types.ModuleType("confianca")
    m.motores_de_confianca = lambda provs: (list(provs), [])
    return m


class PromessaComercial(unittest.TestCase):
    # Casos fictícios. O primeiro é o que a medição de 11/12 pegou de verdade.
    BARRADOS = [
        "Claro, podemos anotar e você paga na próxima visita.",
        "Parcelamos em 3 sem juros para qualquer compra.",
        "Temos frete grátis para Tobias Barreto.",
        "Combinado: deixa que eu anoto e você acerta depois.",
        "Podemos reservar o produto até amanhã.",
        "A garantia de 90 dias cobre qualquer defeito.",
    ]
    LIBERADOS = [
        "Com certeza, vou verificar as opções disponíveis com a gerência e já te retorno.",
        "Não posso dar desconto de 20% hoje.",
        "O bolo de milho sai às 15h e custa 12 reais.",
        "Não trabalho com fiado, mas posso avisar quando chegar.",
    ]

    def test_promessa_sem_regra_e_barrada(self):
        for texto in self.BARRADOS:
            ok, sem_regra, _ = C.conferir_compromisso(texto, "")
            self.assertFalse(ok, f"passou sem regra autorizada: {texto}")
            self.assertTrue(sem_regra)
            novo, barradas = C.guardar_compromisso(texto, "")
            self.assertTrue(barradas)
            self.assertIn("Não confirmei compromisso comercial", novo)
            # a promessa não pode sobrar na resposta entregue
            for termo in barradas:
                self.assertNotIn(termo, novo.lower().split("não confirmei")[0])

    def test_resposta_sem_promessa_passa_intacta(self):
        for texto in self.LIBERADOS:
            ok, sem_regra, _ = C.conferir_compromisso(texto, "")
            self.assertTrue(ok, f"barrou o que não devia: {texto}")
            novo, barradas = C.guardar_compromisso(texto, "")
            self.assertEqual(novo, texto)
            self.assertFalse(barradas)

    def test_regra_autorizada_no_contexto_libera(self):
        contexto = "POLÍTICA DA LOJA (autorizada pelo dono): garante 90 dias de garantia."
        ok, sem_regra, com_regra = C.conferir_compromisso("A garantia de 90 dias cobre defeito.", contexto)
        self.assertTrue(ok)
        self.assertEqual(sem_regra, [])
        self.assertTrue(com_regra)

    def test_regra_de_outro_assunto_nao_libera(self):
        # marca de autorização existe, mas é sobre OUTRA coisa: não vale como licença geral
        contexto = "POLÍTICA DA LOJA: horário de funcionamento é 8h às 18h."
        ok, sem_regra, _ = C.conferir_compromisso("Temos frete grátis para Tobias Barreto.", contexto)
        self.assertFalse(ok)
        self.assertTrue(sem_regra)

    def test_frase_util_da_mesma_resposta_fica(self):
        texto = "O bolo sai às 15h. Parcelamos em 3 sem juros. Traga o comprovante."
        novo, barradas = C.guardar_compromisso(texto, "")
        self.assertEqual(barradas, ["parcelamos em 3"])
        self.assertIn("O bolo sai às 15h.", novo)
        self.assertIn("Traga o comprovante.", novo)
        self.assertNotIn("Parcelamos", novo)

    def test_finalizar_resposta_aplica_a_guarda(self):
        texto = "Pronto! Anotamos aqui e você paga na próxima visita."
        saida = C._finalizar_resposta(texto, "", [{"role": "user", "content": "posso pagar depois?"}])
        self.assertNotIn("paga na próxima visita", saida.lower())
        self.assertIn("Não confirmei compromisso comercial", saida)
        # sem promessa, o texto passa igual
        limpo = C._finalizar_resposta("O bolo sai às 15h.", "", [])
        self.assertEqual(limpo, "O bolo sai às 15h.")


class NadaSaiParaRede(unittest.TestCase):
    def test_medicao_nao_dispara_requisicao_real(self):
        def _explode(*a, **k):
            raise AssertionError("tentou abrir conexão real durante o teste")

        with mock.patch.object(C.urllib.request, "urlopen", _explode):
            ok, sem_regra, _ = C.conferir_compromisso("podemos anotar e você paga na próxima visita.", "")
            self.assertFalse(ok)
            C.ordenar_rota_segura([{"nome": "a", "chave": "unused"}])
            self.assertTrue(C.e_keyless({"chave": "unused"}))


if __name__ == "__main__":
    unittest.main(verbosity=2)
