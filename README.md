# Engenheiro de Bolso — versão de teste

Assistente de engenharia elétrica no WhatsApp. Responde perguntas em texto e analisa fotos de instalação, com os cálculos de dimensionamento feitos em código determinístico (nunca pelo modelo de linguagem).

Esta versão roda no **número de teste gratuito da Meta**: sem CNPJ, sem verificação de negócio, sem custo de mensageria.

---

## O que custa

| Item | Custo |
|---|---|
| Número de teste da Meta | Grátis |
| Mensagens no sandbox | Grátis |
| ngrok (plano free) | Grátis |
| API da Anthropic | **Pago por uso** — centavos por mensagem |

O único gasto real é a API da Anthropic. Uma conversa de teste custa alguns centavos; foto custa mais que texto.

## Limites do sandbox

- Só envia para **até 5 números** que você cadastrar no painel
- Token temporário expira em **24 horas** (o permanente resolve, veja o passo 7)
- O número de origem é da Meta, não seu

---

## Passo a passo

### 1. Criar o app na Meta

[developers.facebook.com/apps](https://developers.facebook.com/apps) → **Criar app** → caso de uso **WhatsApp**.

Isso cria uma WhatsApp Business Account de teste automaticamente. Em *WhatsApp → Configuração da API*, anote:

- **Token de acesso temporário** → `WHATSAPP_TOKEN`
- **ID do número de telefone** → `WHATSAPP_PHONE_NUMBER_ID`

### 2. Cadastrar seu celular como destinatário

Na mesma tela, em *Para*, adicione o número que vai receber as respostas. A Meta manda um código de confirmação por WhatsApp.

### 3. Testar antes de escrever código

Use o botão **Enviar mensagem** do painel. Se a mensagem chegar no seu celular, a conta está funcionando. Se não chegar, pare aqui — não adianta seguir.

### 4. Instalar e configurar

```bash
pip install -r requirements.txt
cp .env.example .env
```

Preencha o `.env` com os valores dos passos anteriores mais a `ANTHROPIC_API_KEY` ([console.anthropic.com](https://console.anthropic.com)).

O `WHATSAPP_VERIFY_TOKEN` você inventa — é uma senha qualquer, só precisa ser igual aqui e no painel da Meta.

### 5. Subir a aplicação e expor com ngrok

Em dois terminais:

```bash
uvicorn app.main:app --reload --port 8000
```

```bash
ngrok http 8000
```

Copie a URL `https://` que o ngrok mostrar.

### 6. Configurar o webhook

No painel da Meta, *WhatsApp → Configuração → Webhook → Editar*:

- **URL de callback:** `https://SEU-NGROK.ngrok-free.app/webhook`
- **Token de verificação:** o mesmo `WHATSAPP_VERIFY_TOKEN` do `.env`

Clique em **Verificar e salvar**. O log do uvicorn deve mostrar `Webhook verificado pela Meta`.

**Depois disso, clique em `Gerenciar` e marque o campo `messages`.** Esse clique é esquecido com frequência e faz parecer que o código está quebrado — sem ele nenhuma mensagem chega.

### 7. Conversar

Mande uma mensagem do seu celular para o número de teste. Experimente:

> Qual a bitola para um chuveiro de 5500 W em 220 V, 20 metros de eletroduto embutido?

> Preciso de cabo de quantos mm² para 3000 W a 120 metros de distância?

> _(foto de um quadro de distribuição)_

### 8. Token permanente (quando cansar de renovar a cada 24h)

Business Settings → **Usuários do sistema** → criar usuário → **Gerar token**, com as permissões `whatsapp_business_messaging` e `whatsapp_business_management`. Substitua no `.env`.

---

## Estrutura

```
app/
  main.py          webhook, roteamento por tipo de mídia, dedupe
  whatsapp.py      envio, indicador de digitação, download de mídia
  agent.py         loop de tool calling da Anthropic, prompt, visão
  engineering.py   cálculos determinísticos da NBR 5410
  transcription.py transcrição de áudio local (faster-whisper)
  config.py        variáveis de ambiente
tests/             34 testes, sem chamadas de rede
```

```bash
pytest        # roda tudo, offline
```

---

## O que esta versão NÃO tem

Simplificações deliberadas para rodar sem infraestrutura. Todas precisam ser trocadas antes de qualquer uso real — ver `CLAUDE.md`.

| Simplificação | Por quê | Substituir por |
|---|---|---|
| `BackgroundTasks` no lugar de fila | Evita Redis | Redis + RQ |
| Histórico e dedupe em RAM | Evita Postgres | Postgres |
| Sem RAG | Foco no ciclo funcionar | pgvector + fontes públicas |
| Sem vídeo | Escopo do MVP-1 | ffmpeg + amostragem de frames |
| Validação de assinatura opcional | Sandbox | Obrigatória em produção |

Reiniciar a aplicação apaga histórico e deduplicação.

---

## Avisos

**As tabelas de capacidade de condução em `engineering.py` seguem a IEC 60364-5-52** e estão ali para o teste funcionar. Confira cada linha contra a NBR 5410 vigente pelo seu acesso Crea/Mútua antes de usar para valer, e resolva o licenciamento descrito no `CLAUDE.md`.

**Isto é uma ferramenta de apoio.** Não substitui projeto elétrico assinado com ART por profissional habilitado no CREA.
