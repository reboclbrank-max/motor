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

---

# 13/12/2026 — a ligação foi feita, e o que ela garante (e não garante)

O que faltava ("quem chame o emissor") está ligado: `.github/workflows/aviso.yml` (workflow
`451799886`) roda `avisar_novo.py`. Nada do `agente` foi religado.

## Cadência — medida, não presumida

| relógio | pedido | entregue de fato |
|---|---|---|
| `aviso.yml` | `*/5` | **zero** execuções agendadas entre `02:45Z` e `03:12Z` de 13/12 (27 min, arquivo em `main` e `active`) |
| `chat.yml` | `*/10` | ~1 run/dia (medido 08/11–12/12: 96 `schedule` em 100 runs, concentrados) |
| `sentinela`/`batente`/`checkup` | `*/10` | ~1 run/dia entre 29/11 e 12/12 |

**Conclusão honesta:** o caminho existe e funciona quando acionado (runs `49058306035` e
`49060080699`, ambos `success`, ambos sem nada a avisar), mas **o "na hora" não está comprovado**:
o agendador do GitHub, nesta conta, não entrega nem `*/10`. Quem prometer resposta em minutos está
prometendo o que não foi medido.

## O que o desenho garante

- **Sem perda por tempo:** a decisão é por `id > ultimo_id`. Mensagem de 30 h — ou de dias — continua
  elegível; a janela de 24 h existe só no primeiro run (para não acordar o chat pelo acervo antigo).
- **Sem perda na borda da leitura:** leitura com margem de 15 min no `since`, para a mensagem escrita
  durante a verificação não ficar fora para sempre.
- **Sem disparo duplo por concorrência:** reserva gravada com `PUT` condicional (`sha`) antes do
  dispatch; a segunda verificação recebe 409 e não dispara.
- **Sem disparo duplo por queda:** se o processo morrer entre o dispatch e a gravação da marca, o
  tique seguinte **reconcilia** pelos runs `repository_dispatch` do chat e confirma em vez de repetir.
- **Repetição não vira resposta dupla:** `varrer.pendentes()` só considera pendente a mensagem cuja
  marca `<!--resp:...-->` ainda não foi publicada.
- **404 ≠ sem acesso:** arquivo ausente é marca zero (primeiro run); 403/estado corrompido é "não sei"
  e o script **não decide** — tratar falta de acesso como marca zero é o que repetiria avisos antigos.
- **Escopo:** todas as conversas (169 abertas em 13/12), não só `#17` — as falas recentes estavam em
  `#3`, `#17`, `#116`, `#265` e `#276`.

## Limite conhecido

Se o dispatch sair, o run do chat nascer e depois for **apagado**, a reconciliação não acha o run e o
pedido se repete: um run a mais, nunca uma resposta dupla.

## O que continua fora do alcance deste caminho

- **Telegram** e **e-mail**: entram pelo próprio chat (`tools/telegram-chat.js`, `email-poll.js`), não
  viram comentário no GitHub antes do run. Para acordar o motor por eles seria preciso o token do
  Telegram num segundo repositório e um `getUpdates` que disputa com o do chat (409) — **não feito**.
- **Latência garantida**: exigiria evento de verdade. Só existe em repositório com Actions ativa; o
  `agente` está bloqueado por cobrança desde 31/10/2026.

---

# 13/12/2026 (2ª rodada) — 404, concorrência do consumidor e gatilhos a mais

## Cadência: o problema é o `*/5`, não o repositório

Até `03:36Z`, `aviso.yml` com `*/5`: **zero** execuções agendadas em ~50 min. No mesmo período, os
relógios diários da casa **rodaram normalmente** — `bom-dia` 02:30, `boletim` 01:49, `oficina`
01:37, `inspire` 01:23, `banco` 01:19, `caca-motores` 00:14, `vitrine` 00:00, `estudo` 22:48,
`sentinela` 22:01. O agendador do GitHub está vivo; ele é que não entrega `*/5` nesta conta.

**Consequência adotada:** `aviso.yml` também acorda por `workflow_run` quando um desses 14
workflows da casa termina (~10-20 oportunidades/dia, custo zero, sem agendamento nem credencial
nova). `chat.yml` **não** está na lista — chat → aviso → chat seria ciclo.

Ainda assim: **não é "na hora"**. É mais chance de ser cedo.

## 404 só é ausência com acesso provado

`GET` de conteúdo devolve 404 tanto para "arquivo não existe" quanto para "este token não vê o
repositório". Antes de aceitar ausência, `avisar_novo.py` prova: (1) `/repos/<conversas>` responde
com o `full_name` esperado; (2) a listagem de `MEMORIA` abre com o mesmo token e `?ref=<branch
padrão>`; (3) o arquivo **não** está nessa listagem. Se a listagem traz o arquivo e o `GET` falha,
é leitura quebrada. Qualquer "não sei" ⇒ **para sem reiniciar a marca**.

## Duplicação: onde está a trava (e onde não está)

- **Não está no código do chat.** `responder.ja_respondida()` é ler-e-depois-agir: duas execuções
  que leiam antes de qualquer marca publicada respondem as duas. Teste incluído para não deixar
  dúvida.
- **Está no workflow:** `concurrency: group: motor-chat` com `cancel-in-progress: false` — o GitHub
  serializa; a segunda espera e, quando roda, a marca já existe.
- **Poderia estar na outbox** (`identidade(tipo, destino, origem)` + escrita condicional), mas ela é
  opt-in (`REBOCL_OUTBOX_COMENTARIOS=1`) e **nenhum workflow liga**.
- **No aviso**, a trava é a reserva com `sha` antes do dispatch + reconciliação pelos runs.

## "Pedido aceito" ≠ "mensagem respondida"

O log do aviso diz, com essas palavras: **PEDIDO ACEITO PELA API NÃO É MENSAGEM RESPONDIDA**. E a
confirmação da reserva diz que run existente não prova resposta. Nada neste repositório observa o
que o run do chat fez.

## A janela inicial de 24 h continua podendo deixar mensagem de fora

Só no **primeiro** run (sem marca d'água) e só para não acordar o chat pelo acervo antigo. O log da
semente passa a **contar** quantas mensagens do dono ficaram de fora; elas continuam pendentes para
o cron do chat, que não tem janela (`JANELA_HORAS=0`).

Conferência feita em 13/12, por leitura (sem transcrever texto): **17** mensagens do dono sem
resposta em conversa aberta — **16** na fila de revisão histórica (o chat não as executa de
propósito) e **1** fala da casa num formato antigo (`🌅 **Turno autônomo …`, login do dono, sem
marca invisível). Nenhuma mensagem real ficou escondida pela marca d'água.
