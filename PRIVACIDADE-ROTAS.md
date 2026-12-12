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
- **Falha honesta:** sem rota aprovada e sem motor local, a resposta é
  `Sem rota aprovada: não respondi e NÃO enviei…`, exibida inteira (sem o conselho de
  "reprocesse em minutos", que seria mentira sobre o motivo).

## Cabeçalho mínimo necessário (por serviço)

| serviço | mínimo que ele exige | por quê |
|---|---|---|
| qualquer `/chat/completions` compatível | `Content-Type: application/json`, `Authorization: Bearer <chave>` | sem isto não há protocolo; `unused` já basta nos keyless |
| Pollinations (texto) | campo `referrer` no corpo, valor qualquer | sem ele o endpoint responde 402 (paywall anônimo) |
| Quillbot | `origin`, `referer` do próprio quillbot, `platform-type`, `qb-product`, `webapp-version` | são da página dele; não identificam o dono |
| GitHub API | `User-Agent` qualquer + `Authorization` | exige UA, não exige nome de projeto |
| Wikipédia/clima/câmbio/busca | nada além de UA comum | UA com link era cortesia, não requisito |

## Impacto na disponibilidade (medido por leitura de código + testes offline)

| situação | antes | agora |
|---|---|---|
| motores com chave respondendo | normal | normal (sem chave fora da fila) |
| todos os com chave falham | descia para endpoint anônimo em silêncio | motor local; se não houver, **recusa explicada** |
| máquina sem nenhuma chave | respondia por anônimo | recusa, salvo `REBOCL_KEYLESS=1` |
| rota vinda de memória/plantio | entrava como qualquer outra | **nunca** aprova (nem com chave) |
| comitê (`comite_total`) | 39 motores, anônimos incluídos | só aprovados; sem aprovado, recusa |
| geração de imagem | Pollinations (sem chave) | **recusa** por padrão (é rota sem chave) |
| desafio de exatidão / teste de motores | — | continua usando os anônimos, mas só com **pergunta fictícia de prova**, nunca texto do dono |

## O que continua exposto (limites, não promessas)

- Quando **não existe motor com chave** (esta máquina), o texto real **vai** para intermediário
  anônimo — é o único jeito de responder. Ordenar não resolve isso; `REBOCL_KEYLESS=0` resolve ao
  custo de não responder.
- Motor **com chave** também recebe o texto: contrato com o dono reduz o risco, não o elimina.
- A escolha de qual motor responde ainda depende de saúde/nota: um motor com chave fora do ar faz a
  conversa descer para o anônimo depois de N falhas.
- Não há filtro de conteúdo por rota: segredo que entrar no prompt vai junto. Regra continua sendo
  não colocar segredo em conversa.
