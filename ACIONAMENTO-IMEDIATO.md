# Acionamento imediato do chat — o evento que existe no papel e não tem emissor

Medido em 12/12/2026, só por leitura de código, workflows e runs. **Nenhum run de verdade foi
pedido nesta investigação.**

## O caminho completo, como está desenhado

```
dono escreve mensagem  →  (evento que deveria existir)  →  repository_dispatch  →  motor/chat.yml
                                                                  event_type: mensagem
```

| peça | onde está | estado |
|---|---|---|
| **origem esperada** | mensagem do dono numa conversa do repositório privado (`agente`) | existe, mas não emite evento nenhum |
| **evento esperado** | `repository_dispatch` com `types: [mensagem]` | declarado em `motor/.github/workflows/chat.yml` |
| **workflow que deveria recebê-lo** | `motor/.github/workflows/chat.yml`, job `responder` | pronto: gate aceita `github.actor == 'reboclbrank-max'` |
| **emissor** | — | **não existe** |

## As três provas de que o emissor não existe

1. **Nos workflows do repositório privado não há gatilho de mensagem.** Varredura dos 45 arquivos de
   `.github/workflows/` do `agente` (12/12): nenhum tem `issue_comment`; nenhum manda
   `repository_dispatch` para lugar nenhum; o `chat.yml` local está `disabled_manually`. E os
   agendamentos de lá estão desligados por cobrança (comentário no topo de `rotinas.yml` e
   `sonho.yml`, medido em 31/10/2026) — ou seja, **um emissor dentro do repositório privado não
   rodaria mesmo se fosse escrito**.
2. **No código do `motor`, o único `event_type: 'mensagem'` não é do chat.** É o de
   `ci_projeto_autonomo.py`, que avisa o projeto autônomo isolado com
   `pedido='autonomia-retomada-…'`. Mensagem do dono não passa por ali.
3. **Nos runs, zero eventos desse tipo.** 100 runs de `chat.yml` entre 08/11 e 12/12: 96 `schedule` e
   4 `workflow_dispatch`. **Nenhum `repository_dispatch`.** As 6 respostas reais observadas no
   período saíram todas de runs acionados pelo relógio.

## O que responde hoje (e continua intacto)

- **relógio**: `schedule` de `*/10` no `chat.yml` — na prática entrega ~1 run/dia;
- **cadeia**: `varrer.acordar_de_novo()` e `sentinela.disparar_reprocessamento()` pedem
  `workflow_dispatch` de `chat.yml` quando acham pendência;
- **manual**: `workflow_dispatch` pelo botão do GitHub.

Nenhum desses caminhos foi alterado, removido ou contornado.

## O que esta rodada entrega

`avisar_chat.py` — emissor pequeno, **seco por padrão**, para que qualquer acionador futuro (máquina
do dono, webhook, cron externo) mande exatamente o evento que o `chat.yml` já sabe receber:

```
python3 avisar_chat.py              # mostra destino e corpo; NÃO envia
python3 avisar_chat.py --enviar     # POST /repos/reboclbrank-max/motor/dispatches
```

Regras que os testes cobram (`teste-gatilho-imediato.py`, 15 casos):

- `event_type` é `mensagem` e o destino é o repositório **do código** (`REPO_ROBO`), nunca o das
  conversas (`REPO`);
- o payload **não** leva texto de mensagem: `pedido` é validado como rótulo
  (`[a-z0-9-]{1,40}`); frase, URL, token ou e-mail caem no padrão `mensagem` — o `run-name` do
  `chat.yml` fica público;
- sem `--enviar` nada toca a API (testado com transporte falso);
- falha de transporte devolve o **tipo** do erro, não levanta e **não reenvia** (escrita não se
  repete);
- o fallback por relógio e por `workflow_dispatch` continua no lugar, e `avisar_chat.py` **não** está
  plugado no laço de varredura (é ferramenta, não atalho).

## O que continua faltando (e por quê)

Falta **quem chame** o emissor no instante da mensagem. GitHub não entrega evento de repositório
cuja Actions está bloqueada por cobrança, então o `issue_comment` do lado privado não é caminho. As
opções reais são: webhook externo, cron externo com o PAT, ou a máquina do dono rodando
`avisar_chat.py --enviar`. **Nenhuma delas foi criada nesta rodada** — criar automação que dispara em
mensagem real sem poder testá-la com mensagem real seria trocar um defeito por outro.
