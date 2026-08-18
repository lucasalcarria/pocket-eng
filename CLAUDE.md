# CLAUDE.md — Engenheiro de Bolso (WhatsApp)

Contexto de projeto para o Claude Code. Leia este arquivo inteiro antes de escrever qualquer código.

---

## 1. O que é

Assistente de engenharia **elétrica** que atende via WhatsApp. O usuário (eletricista, técnico ou engenheiro em campo) manda uma pergunta em texto ou uma foto de instalação, e o assistente responde com base em normas técnicas, citando o item normativo.

**Escopo desta versão (MVP-1) — não expandir sem pedido explícito:**

| Entra | Fica de fora |
|---|---|
| Mensagem de texto | Vídeo (Fase 3) |
| Foto (uma por vez) | Acervo ABNT integral |
| Áudio (transcrito localmente, faster-whisper) | Multi-tenant, billing, painel web |
| RAG sobre base pública | Perfil persistente de obra |
| 3 calculadoras da NBR 5410 | |
| Memória curta de conversa | |

Se uma tarefa parecer exigir algo da coluna direita, pare e pergunte antes de implementar.

---

## 2. Regras inegociáveis

Estas regras existem porque a saída errada aqui pode causar incêndio, choque ou morte. Nenhuma otimização justifica quebrá-las.

1. **O LLM nunca faz aritmética de dimensionamento.** Todo cálculo passa por função Python determinística exposta como tool. O modelo interpreta a pergunta, extrai parâmetros, chama a função e explica o resultado. Se o modelo escrever um número de bitola, corrente ou queda de tensão que não veio de uma tool, é bug.
2. **Sem fonte, sem resposta normativa.** Se o RAG não retornar trecho relevante acima do limiar, o bot responde que não encontrou base e sugere consultar a norma. Nunca inventar item ("conforme NBR 5410 item 9.3.2" alucinado é o pior modo de falha do sistema).
3. **Texto de NBR nunca entra no banco nem na resposta.** O acesso do time via convênio Mútua/Confea é licença de *visualização pessoal* — não cobre reprodução num produto para terceiros. A resposta explica com palavras próprias e aponta *onde ler*: "NBR 5410, item 6.2.5.1 — abra pelo seu acesso Mútua". Ver §5, que detalha as três camadas da base.
4. **Disclaimer obrigatório** em toda resposta que envolva dimensionamento, laudo ou conformidade: orientação técnica, não substitui projeto assinado com ART por profissional habilitado no CREA.
5. **Escalonamento automático** para: alta tensão, risco iminente descrito pelo usuário, pedido de laudo pericial. Resposta = orientação de segurança imediata + "procure um engenheiro presencialmente".
6. **Toda interação é logada** (mensagem, mídia, chunks recuperados, tools chamadas, resposta final) para auditoria.

---

## 3. Stack

- **Python 3.12**, `uv` para dependências
- **FastAPI** — webhook
- **Redis + RQ** — fila de processamento assíncrono
- **PostgreSQL 16 + pgvector** — dados relacionais, tabelas normativas e embeddings no mesmo banco
- **Anthropic SDK** — raciocínio, visão e tool calling
- **Cloudflare R2** (S3-compatible, via `boto3`) — mídia
- **WhatsApp Cloud API** (Meta) — canal
- **pytest** — testes
- **ruff** + **mypy** — lint e tipos

Não introduzir LangChain, LlamaIndex ou framework de agente. A orquestração é escrita à mão — o loop de tool calling do SDK da Anthropic basta e mantém o controle sobre os guardrails.

---

## 4. Arquitetura

```
WhatsApp ──▶ POST /webhook  (valida assinatura, enfileira, retorna 200 em <5s)
                  │
                  ▼
             RQ worker
                  │
        ┌─────────┴─────────┐
      texto               imagem
        │                 baixa mídia (media ID → URL → bytes) → R2
        └─────────┬─────────┘
                  ▼
            Orquestrador  (loop de tool calling)
              ├─ buscar_norma(query)          → RAG híbrido (camadas A e C)
              ├─ localizar_item_norma(assunto)→ índice NBR, devolve item + link
              ├─ dimensionar_condutor(...)    → determinístico
              ├─ queda_de_tensao(...)         → determinístico
              └─ dimensionar_disjuntor(...)   → determinístico
                  ▼
            Pós-processamento (disclaimer, citações, limite de tamanho)
                  ▼
            Envia resposta ──▶ WhatsApp
```

**Pontos de atenção da Cloud API:**

- O webhook precisa responder **200 em menos de 5 segundos** ou a Meta reenvia. Por isso enfileira e processa fora do request.
- `GET /webhook` com `hub.challenge` é a verificação inicial — implementar junto.
- Validar o header `X-Hub-Signature-256` (HMAC SHA-256 com o app secret). Rejeitar payload inválido.
- Mídia vem como **media ID**, não URL. São dois passos: `GET /{media_id}` devolve uma URL temporária, e o download dessa URL exige o header `Authorization: Bearer`.
- **Webhooks são reentregues.** Deduplicar por `message.id` antes de processar, senão o usuário recebe resposta dobrada.
- **Janela de 24h:** só é possível responder livremente dentro de 24h da última mensagem do usuário. Fora disso exige template aprovado. Para este bot é suficiente, mas não construir nada que dependa de iniciar conversa.
- Enviar indicador de "digitando" ao começar o processamento — a resposta leva alguns segundos e o silêncio parece travamento.

---

## 5. Base de conhecimento

A base tem **três camadas com regras diferentes**. Nunca misturar.

### Camada A — Fontes públicas: indexar integralmente

- NR-10 — Segurança em Instalações e Serviços em Eletricidade (gov.br)
- NR-35 (trabalho em altura), NR-12 quando tocar em elétrica
- Instruções Técnicas do Corpo de Bombeiros (começar por SP)
- PRODIST / resoluções ANEEL aplicáveis
- Normas técnicas de concessionárias (Enel SP como primeira)

Texto completo vai para o índice, com link para a fonte oficial.

### Camada B — NBR: índice de localização, sem texto

O acesso do time às NBR é pelo convênio **Confea/Crea/Mútua com a ABNT**, que é de **visualização apenas** (sem download de PDF) e **vinculado ao registro individual** do profissional. Isso é licença de leitura pessoal — **não** autoriza extrair, indexar ou reproduzir o conteúdo num produto que atende terceiros.

Consequência prática: **nenhum texto de NBR entra no banco.** O que entra é um **índice normativo** construído a partir do sumário público da norma:

```
{numero_item, titulo_item, norma, ano, palavras_chave, url_abnt_catalogo}
```

Sem corpo do texto. Esse índice é o que permite o bot responder *"isso está na NBR 5410, item 6.2.5.1 — abra pelo seu acesso Mútua"*. A tool correspondente é `localizar_item_norma(assunto)`.

Isso não é uma limitação disfarçada: o público-alvo é registrado no Crea e **já tem o mesmo acesso gratuito**. O valor do produto não é entregar o texto da norma — é dizer, em dois segundos e a partir de uma foto ou pergunta mal formulada, **qual item abrir**.

### Camada C — Conhecimento derivado autoral

Material escrito pelo próprio time, com a norma na frente (uso legítimo do acesso Mútua): resumos com palavras próprias, árvores de decisão, checklists de campo, notas de aplicação. É obra autoral do time, indexada integralmente, com o item da NBR como referência.

Regra de escrita: se um trecho puder ser reconhecido como transcrição da norma, reescrever. Parafrasear de perto, em volume, ainda é reprodução.

> **Aberto com o jurídico:** valores numéricos de tabela (capacidade de condução, fatores de correção) são fatos, e fato não tem direito autoral — mas a seleção e o arranjo de uma tabela podem ser protegidos como compilação, e a ABNT é litigante ativa nesse tema. Enquanto não houver parecer, as tabelas do §6 são construídas a partir de fontes técnicas alternativas (catálogos de fabricante, IEC 60364, literatura) e a resposta cita a NBR apenas como referência de conformidade. Ver §5.1.

### 5.1 Se o produto for comercial, resolver a licença antes de escalar

Caminhos, em ordem de preferência:

1. **Licença corporativa ABNT / Target GEDWeb** com termos explícitos de uso em software — é o caminho limpo
2. **Acervo do próprio cliente** (modelo B2B): a empresa que já licenciou sobe a coleção no seu tenant, isolado por cliente
3. Manter Camadas A+B+C indefinidamente — funciona, e é onde o MVP fica

Existe argumento jurídico de que norma técnica não teria a criatividade exigida para proteção autoral, e há decisões do STJ/STF no caso Target. Mas aquele litígio era sobre **marca** e sobre um distribuidor autorizado — não é autorização para copiar texto de norma. A questão segue em aberto. Não apostar o produto nela.

### Pipeline de ingestão (`scripts/ingest.py`)

1. Parse do PDF preservando hierarquia de seções
2. Chunk **por item normativo**, não por janela fixa de tokens. Item normativo é a unidade de citação — cortar no meio quebra a rastreabilidade
3. Metadados por chunk: `{fonte, versao, secao, titulo_secao, tipo: texto|tabela, url_publica}`
4. Embeddings → `pgvector`
5. Busca **híbrida**: BM25 (`tsvector` do Postgres) + similaridade vetorial, fundidos por Reciprocal Rank Fusion, depois reranker. Busca só vetorial erra quando a pergunta cita número ("tabela 36") — o BM25 cobre isso.

**Tabelas normativas não vão para embedding.** Capacidade de condução de corrente, fatores de correção de temperatura e de agrupamento viram **tabelas relacionais** consultadas por função. Recuperar valor de tabela por similaridade semântica produz número errado com aparência de certeza.

---

## 6. Calculadoras (`app/engineering/`)

Cada função é pura, tipada, testada, e retorna um objeto com o resultado **e as premissas usadas**.

### `dimensionar_condutor(...)`

Aplica os critérios em paralelo e retorna **a maior seção** entre eles:

1. **Capacidade de condução** — tabela da NBR 5410 conforme método de instalação (A1, A2, B1, B2, C, D...), corrigida por temperatura ambiente e agrupamento de circuitos
2. **Queda de tensão** — limite de 4% para instalação alimentada por rede da concessionária, do ponto de entrega ao ponto mais distante
3. **Proteção contra sobrecarga** — coordenação `I_projeto ≤ I_nominal_disjuntor ≤ I_z_condutor`
4. **Seção mínima da norma** — 1,5 mm² para circuitos de iluminação, 2,5 mm² para tomadas de uso geral

O retorno **deve** explicitar qual critério foi determinante e quais premissas foram assumidas, para o usuário poder auditar.

**Fator de potência não é parâmetro livre.** O modelo classifica a carga (`tipo_carga`) e o valor sai de tabela determinística em `engineering.py`:

| `tipo_carga` | FP | Exemplos |
|---|---|---|
| `resistiva` | 1,00 | chuveiro, torneira, forno, aquecedor, inversor solar, tomadas de uso geral, ar-condicionado |
| `motor` | 1,00 até 2200 W; 0,92 acima | motor de indução, bomba, compressor |
| `indutiva` | 0,92 | transformador, reator |

O limiar de ~3 CV existe porque abaixo dele o motor entrega pouca potência reativa — insuficiente para ser faturada como excedente numa unidade do Grupo B. Expor o FP diretamente ao modelo fazia a mesma pergunta render 4 mm² ou 6 mm² conforme o que ele decidisse na hora; é a mesma falha da regra §2.1, por outra porta.

### `queda_de_tensao(secao, corrente, comprimento, sistema, material)`

Monofásico, bifásico e trifásico. Retorna queda em V e em %.

### `dimensionar_disjuntor(corrente_projeto, secao_condutor, curva)`

Curvas B, C e D. Valida a coordenação com o condutor e recusa combinação inválida.

**Regra de teste:** toda calculadora tem casos de teste com valores conferidos manualmente contra a norma, incluindo os casos de borda (limite entre faixas de bitola, agrupamento máximo, temperatura fora da tabela). Cálculo sem teste não entra.

---

## 7. Estrutura de pastas

```
app/
  main.py                 # FastAPI, rotas do webhook
  config.py               # settings via pydantic-settings
  whatsapp/
    client.py             # envio de mensagem, typing indicator
    media.py              # media ID → bytes → R2
    signature.py          # validação HMAC
    schemas.py            # payloads do webhook
  worker/
    queue.py              # setup do RQ
    handlers.py           # roteamento por tipo de mensagem
  agent/
    orchestrator.py       # loop de tool calling
    prompts.py            # system prompt, prompt de visão
    tools.py              # definição das tools expostas ao modelo
    guardrails.py         # disclaimer, escalonamento, checagem de citação
  rag/
    search.py             # busca híbrida + RRF
    embeddings.py
    tables.py             # consulta às tabelas normativas
  engineering/
    conductor.py
    voltage_drop.py
    breaker.py
    types.py              # dataclasses de entrada/saída
  db/
    models.py
    migrations/
scripts/
  ingest.py
tests/
  test_engineering/       # prioridade máxima de cobertura
  test_rag/
  test_whatsapp/
```

---

## 8. Convenções

- Type hints em tudo; `mypy --strict` em `app/engineering/`
- Dataclasses ou modelos Pydantic para entrada/saída das calculadoras — nunca dicionários soltos
- Unidades **explícitas** no nome: `comprimento_m`, `corrente_a`, `secao_mm2`, `tensao_v`. Erro de unidade em cálculo elétrico é silencioso e perigoso
- Português nos nomes de domínio (`dimensionar_condutor`, `queda_de_tensao`), inglês na infraestrutura (`handlers`, `client`)
- Segredos só via env; nunca commitar `.env`
- Log estruturado (JSON) com `message_id` como chave de correlação

---

## 9. Comandos

```bash
uv sync                          # dependências
uv run uvicorn app.main:app --reload
uv run rq worker                 # worker de processamento
uv run pytest
uv run ruff check --fix . && uv run mypy app/
uv run python scripts/ingest.py --source nr10
docker compose up -d             # postgres + redis locais
```

---

## 10. Variáveis de ambiente

```
WHATSAPP_TOKEN=
WHATSAPP_PHONE_NUMBER_ID=
WHATSAPP_VERIFY_TOKEN=
WHATSAPP_APP_SECRET=
ANTHROPIC_API_KEY=
DATABASE_URL=
REDIS_URL=
R2_ACCOUNT_ID=
R2_ACCESS_KEY_ID=
R2_SECRET_ACCESS_KEY=
R2_BUCKET=
```

---

## 11. Ordem de implementação

Construir nesta sequência. Cada etapa deve rodar e ser testável antes da seguinte.

1. **Esqueleto** — FastAPI, config, docker-compose (Postgres + Redis), health check
2. **Webhook** — `GET` de verificação, `POST` com validação de assinatura, deduplicação por `message_id`, enfileiramento. Testar com ngrok
3. **Envio** — cliente do WhatsApp, eco de texto de volta. *Neste ponto o ciclo completo já funciona.*
4. **Calculadoras** — as três funções + testes. Independente de tudo acima, pode ser feito em paralelo
5. **Orquestrador** — loop de tool calling com as calculadoras, sem RAG ainda
6. **RAG** — schema, ingestão da NR-10 (camada A), busca híbrida, tool `buscar_norma`
6b. **Índice normativo** — tabela de itens da NBR 5410 a partir do sumário, tool `localizar_item_norma`
7. **Imagem** — download de mídia, R2, prompt de visão
8. **Guardrails** — disclaimer, escalonamento, checagem de citação, logging de auditoria
9. **Memória** — últimas N mensagens por número de telefone

---

## 12. Como o assistente deve responder

- **Curto.** É WhatsApp lido no celular em obra. Resposta direta primeiro, detalhe depois. Evitar blocos longos
- Sem markdown pesado — o WhatsApp só entende `*negrito*`, `_itálico_` e `` `mono` ``
- Quando faltar dado para calcular, **perguntar** em vez de assumir. Uma pergunta por vez
- Ao usar premissa padrão, declarar: "assumi método B1, 30 °C, 3 circuitos agrupados — confirme"
- Citar sempre a fonte no fim. Para fonte pública, o trecho e o link. Para NBR, só a localização: "Base: NBR 5410, item 6.2.5.1 — consulte pelo seu acesso Crea/Mútua"
- Nunca afirmar conformidade de uma instalação a partir de foto. Apontar indícios e recomendar verificação presencial
