# Rotas sem chave: quem pode receber texto real (e o que foi feito)

Documento de fluxo. Vale para o caminho do chat (`comum.chamar_llm`) e para os atalhos que falam com
motor. Escrito depois de medir, não de supor.

## Fluxo normal

```
mensagem do dono (issue)
   └─ responder.py → comum.responder_com_ferramentas
        ├─ sistema = montar_system()  ← MEMORIA/manual.md, estado.md, memória longa, lições,
        │                               diário, panorama, conversa do issue, ESTADO-GERAL
        ├─ comum.chamar_llm(conversa, system)
        │     ├─ montar_provedores() → 39 motores nesta máquina (0 com chave)
        │     ├─ ordenar_rota_segura(): COM CHAVE primeiro, SEM CHAVE no fim
        │     └─ _chamar_provedor() → POST /chat/completions (texto + system inteiro)
        └─ _finalizar_resposta(): marcador de ferramenta + guarda de promessa comercial
```

## Quem são os intermediários sem chave

| grupo | endpoint | observação |
|---|---|---|
| Pollinations | `text.pollinations.ai/openai` | exige campo `referrer` (402 sem ele); agora neutro |
| g4f (nvidia) | `nvidia.g4f.dev/v1` (auto, glm, kimi, ultra, nano-omni, lightning, gpt-oss-20b) | vários 404/429/402 observados |
| g4f (api) | `api.g4f.dev/v1` | idem |
| Mundiais | Kilo, OVH/Kepler, Gaia, TypeGPT, HackClub, Quillbot | janela por IP; 402 apareceu no OVH |
| Plantados | `MEMORIA/motores-openai.json` (ex.: Pollinations `openai`) | só entram os verificados pela caça |
| Imagem | `image.pollinations.ai` | recebe o **prompt do dono** para gerar imagem |

Nenhum deles tem contrato com o dono: o operador vê o texto integral, pode registrar, e a janela
fecha quando quiser. "Sem chave" **não** quer dizer privado, confiável nem grátis — quer dizer sem
contrato e sem fatura conhecida.

## O que era exposto (antes desta rodada)

1. **`HTTP-Referer: https://github.com/reboclbrank-max/agente` e `X-Title: Assistente Rebocl` em
   TODA chamada de LLM**, inclusive nas sem chave. Não são exigidos por servidor compatível com
   OpenAI: era identificação de graça.
2. **`User-Agent` com link do repositório** em toda leitura pública (Wikipédia, clima, câmbio, busca,
   download de arquivo) — ligava cada leitura ao dono sem necessidade técnica.
3. **`referrer=reboclbrank-max/agente`** no corpo da chamada ao Pollinations e `referrer=reboclbrank`
   na geração de imagem.
4. **Ranking podia colocar intermediário anônimo em primeiro**: o "Mundial g4f" tem nota 8 no desafio
   de exatidão, igual ao Gemini. Nota mede acerto, não confiança — e por endpoint anônimo passa o
   `system` inteiro, com memória da empresa.
5. **`comite_total` disparava a mesma pergunta para todos os 39**, anônimos incluídos: era a maior
   exposição de todas, e é a rota usada quando se quer "inteligência máxima".

## O que foi corrigido

- Cabeçalhos: `HTTP-Referer` e `X-Title` removidos; `User-Agent` neutro (`assistente/3.0`), sem nome
  de projeto nem repositório; `referrer` do Pollinations e da imagem agora é valor neutro genérico.
- Identificação passou a ser **escolha**: `REBOCL_UA_BOT="..."` (e `REBOCL_REFERER="..."`) restauram
  um valor próprio quando algum serviço exigir contato.
- `montar_provedores()` marca cada motor (`keyless`) e `ordenar_rota_segura()` põe os com chave na
  frente — vale no chat e no comitê.
- **Política atual (11/12/2026, rodada de memória e autorizações):** motor sem chave é **NÃO
  APROVADO por padrão**. Sem `REBOCL_KEYLESS=1`, ele não recebe nada — nem na fila, nem no fallback,
  nem na segunda passada, nem no comitê. Aprovar é decisão explícita do dono.
- Quando não há rota aprovada, a ordem é: **motor local** (roda no disco, sem rede) e, se ele não
  estiver disponível, **recusa explicada** — nunca envio por outra rota às escondidas.
- `REBOCL_KEYLESS=1` aprova os sem chave (continuam **depois** dos com chave, nunca na frente).
- **Aprovação depende de ORIGEM, não de ter chave.** Cada motor carrega `origem`:
  `codigo` (nasceu em `montar_provedores`), `config` (`OPENAI_COMPAT_*` do dono) ou `memoria`
  (arquivo de memória, plantio, catálogo). Só `codigo`/`config` aprovam. Rota que apareceu por
  conteúdo de memória **não se aprova sozinha** — nem com chave, nem com `REBOCL_KEYLESS=1`.
  Para acrescentar rota legítima o caminho é código ou `OPENAI_COMPAT_BASE`, não memória.
- **Falha honesta, em três estados** (nunca a mesma frase):
  1. `Sem rota aprovada: nenhuma rota aprovada chegou a ser chamada, então nada foi enviado…`
     — com quantas rotas ficaram bloqueadas e por quê;
  2. `Rotas aprovadas chamadas: chamei N rota(s) aprovada(s) (…)` — **não** diz "nada foi enviado"
     e **não** afirma entrega: entrega só se prova onde houve resposta;
  3. sem motor nenhum configurado: `nenhum motor configurado`.
  A frase de recusa por política aparece inteira, sem o conselho de "reprocesse em minutos".
- **Dentro do caso 2, o desfecho é por tentativa** (12/12/2026 — não se afirma o que não se viu):
  - `erro_http` → informa **o código HTTP recebido** ("N rota(s) deram resposta HTTP: X → HTTP 429").
    O código diz que o serviço **respondeu com aquele código**; a mensagem **não** afirma
    genericamente que a requisição "foi recusada" nem que "nenhuma operação aconteceu", porque o
    código não informa o que o serviço fez com o pedido depois de responder;
  - `desconhecida` (tempo limite / falha de conexão) → "N rota(s) foram TENTADAS e não tiveram
    resposta observável … não é possível confirmar se o provedor recebeu a mensagem — pode ter
    recebido e não respondido";
  - `vazia` / `recusa` → responderam, mas sem conteúdo utilizável.
  O fecho diz só o que o registro sustenta: "as rotas com código/estado acima responderam com o que
  está descrito; nas rotas sem resposta houve tentativa e eu não consigo confirmar se o provedor
  recebeu". A frase antiga ("eu MONTEI E ENVIEI o pedido a essas rotas, e a mais nenhuma") saiu:
  **afirmava entrega em rota que deu tempo limite**. No lugar ficou o limite do registro: "fora as
  rotas listadas, não montei pedido para nenhuma outra nesta execução — e disso não conclua entrega:
  entrega só se prova onde houve resposta".
- **Rota preenchida é rota tentável, não rota que responde.** Ter chave, `OPENAI_COMPAT_BASE` ou
  endpoint no código só garante que o pedido **vai ser tentado**; o código de retorno (429, 402,
  403, 5xx) e o tempo limite decidem o resultado. Preenchimento não é prova de disponibilidade, e
  ausência de resposta não é prova de que nada foi executado do outro lado.
- **`MEMORIA/regras-da-loja.md` é caminho protegido:** `escrever_remoto` recusa escrever nele (sem
  escape por variável de ambiente) e `sincronizar.py subir` **não envia** esse arquivo, mesmo que
  alguém o altere no disco. Mudar regra = decisão explícita do dono no repositório.

## Cabeçalho mínimo necessário (por serviço)

| serviço | mínimo que ele exige | por quê |
|---|---|---|
| qualquer `/chat/completions` compatível | `Content-Type: application/json`, `Authorization: Bearer <chave>` | sem isto não há protocolo; `unused` já basta nos keyless |
| Pollinations (texto) | campo `referrer` no corpo, valor qualquer | sem ele o endpoint responde 402 (paywall anônimo) |
| Quillbot | `origin`, `referer` do próprio quillbot, `platform-type`, `qb-product`, `webapp-version` | são da página dele; não identificam o dono |
| GitHub API | `User-Agent` qualquer + `Authorization` | exige UA, não exige nome de projeto |
| Wikipédia/clima/câmbio/busca | nada além de UA comum | UA com link era cortesia, não requisito |

## Impacto na disponibilidade (medido por leitura de código + testes offline)

Nada aqui foi medido em produção: **produção não é comprovada** por este documento. Nomes de chave
no workflow são intenção de configuração; só uma resposta recebida prova um motor respondendo.

| situação | antes | agora |
|---|---|---|
| motores com chave respondendo | normal | normal (sem chave fora da fila) |
| todos os com chave falham | descia para endpoint anônimo em silêncio | motor local; se não houver, **recusa explicada** |
| máquina sem nenhuma chave | respondia por anônimo | recusa, salvo `REBOCL_KEYLESS=1` |
| rota preenchida (chave/`OPENAI_COMPAT_*`) | — | pode ser **tentada**; resposta não é garantida |
| rota vinda de memória/plantio | entrava como qualquer outra | **nunca** aprova (nem com chave) |
| comitê (`comite_total`) | 39 motores, anônimos incluídos | só aprovados; sem aprovado, recusa |
| geração de imagem | Pollinations (sem chave) | **recusa** por padrão (é rota sem chave) |
| desafio de exatidão / teste de motores | — | continua usando os anônimos, mas só com **pergunta fictícia de prova**, nunca texto do dono |

## Regras da loja: procedência e quem pode alterar

- Fonte única: `MEMORIA/regras-da-loja.md`, lida por `regras_da_loja()` **direto do repositório**
  (com cache de 60 s). O prompt leva uma cópia apenas informativa: autorização **não** é lida do
  prompt, nem do contexto, nem de documento recuperado.
- Quem consegue alterar o arquivo: (a) o dono, pelo repositório ou por `sincronizar.py subir` (que
  envia o que estiver na pasta local de memória); (b) qualquer workflow com o `PAT_MEMORIA`; (c)
  qualquer pessoa com permissão de escrita no repo. **O chat não consegue**: nenhuma ferramenta
  escreve nesse caminho — `escrever_remoto` só recebe caminhos fixos do código, e `APRENDER` grava
  lições em outro arquivo. Lição aprendida em conversa **não** autoriza desconto.
- Prova de procedência: sha256 do conteúdo é calculado e logado a cada carga. Com
  `REBOCL_REGRAS_SHA` definido, hash diferente ⇒ **regras ignoradas** (nenhuma promessa liberada).
  Sem o pin, a confiança é a mesma do repositório de memória — não há assinatura criptográfica.

## O que continua exposto (limites, não promessas)

- Quando **não existe motor com chave** (esta máquina), o texto real **vai** para intermediário
  anônimo — é o único jeito de responder. Ordenar não resolve isso; `REBOCL_KEYLESS=0` resolve ao
  custo de não responder.
- Motor **com chave** também recebe o texto: contrato com o dono reduz o risco, não o elimina.
- A escolha de qual motor responde ainda depende de saúde/nota: um motor com chave fora do ar faz a
  conversa descer para o anônimo depois de N falhas.
- Não há filtro de conteúdo por rota: segredo que entrar no prompt vai junto. Regra continua sendo
  não colocar segredo em conversa.
