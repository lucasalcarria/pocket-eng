"""Webhook da WhatsApp Cloud API.

Versão de teste: memória e deduplicação ficam em RAM, e o processamento roda
em BackgroundTasks em vez de fila. Some tudo ao reiniciar — proposital, para
rodar sem Postgres e sem Redis. Ver CLAUDE.md §11 para a versão de produção.
"""

from __future__ import annotations

import asyncio
import logging
from collections import defaultdict, deque

from fastapi import BackgroundTasks, FastAPI, Request, Response

from app import whatsapp
from app.agent import bloco_audio_transcrito, bloco_imagem, responder
from app.config import settings
from app.transcription import transcrever

logging.basicConfig(
    level=logging.INFO,
    format='{"ts":"%(asctime)s","level":"%(levelname)s","msg":"%(message)s"}',
)
log = logging.getLogger("engenheiro-bolso")

app = FastAPI(title="Engenheiro de Bolso")

# Estado em memória — trocar por Redis/Postgres em produção.
HISTORICO: dict[str, deque] = defaultdict(lambda: deque(maxlen=settings.max_historico))
JA_PROCESSADAS: deque[str] = deque(maxlen=1000)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/webhook")
async def verificar(request: Request) -> Response:
    """Handshake inicial: a Meta chama isto ao salvar a URL do webhook."""
    params = request.query_params
    if (
        params.get("hub.mode") == "subscribe"
        and params.get("hub.verify_token") == settings.whatsapp_verify_token
    ):
        log.info("Webhook verificado pela Meta")
        return Response(content=params.get("hub.challenge", ""), media_type="text/plain")
    log.warning("Verificação recusada: verify_token não confere")
    return Response(status_code=403)


@app.post("/webhook")
async def receber(request: Request, background: BackgroundTasks) -> Response:
    """Recebe mensagens.

    Devolve 200 imediatamente: acima de ~5 s a Meta considera falha e reenvia
    o evento, o que faz o usuário receber a resposta duplicada.
    """
    corpo = await request.body()

    if not whatsapp.validar_assinatura(corpo, request.headers.get("X-Hub-Signature-256")):
        log.warning("Assinatura inválida — payload descartado")
        return Response(status_code=403)

    payload = await request.json()

    for entrada in payload.get("entry", []):
        for mudanca in entrada.get("changes", []):
            valor = mudanca.get("value", {})
            # Ignora eventos de status (enviada, entregue, lida).
            for mensagem in valor.get("messages", []):
                background.add_task(processar, mensagem)

    return Response(status_code=200)


async def processar(mensagem: dict) -> None:
    """Roteia por tipo de mídia, chama o agente e responde."""
    message_id = mensagem.get("id", "")
    telefone = mensagem.get("from", "")

    if message_id in JA_PROCESSADAS:
        log.info("Duplicata ignorada: %s", message_id)
        return
    JA_PROCESSADAS.append(message_id)

    tipo = mensagem.get("type")
    log.info("Mensagem %s tipo=%s de=%s", message_id, tipo, telefone)

    try:
        await whatsapp.marcar_lida_e_digitando(message_id)

        if tipo == "text":
            conteudo = [{"type": "text", "text": mensagem["text"]["body"]}]

        elif tipo == "image":
            dados, mime = await whatsapp.baixar_midia(mensagem["image"]["id"])
            legenda = mensagem["image"].get("caption") or (
                "Analise esta foto de instalação elétrica: o que você identifica "
                "e quais pontos merecem atenção?"
            )
            conteudo = [bloco_imagem(dados, mime), {"type": "text", "text": legenda}]

        elif tipo == "audio":
            dados, _ = await whatsapp.baixar_midia(mensagem["audio"]["id"])
            # Transcrever é CPU-bound e bloqueante: sai do event loop, senão
            # trava o webhook enquanto processa.
            texto = await asyncio.to_thread(transcrever, dados)
            if not texto:
                await whatsapp.enviar_texto(
                    telefone,
                    "Não consegui entender o áudio. Pode repetir mais perto do "
                    "microfone, ou escrever?",
                )
                return
            conteudo = [bloco_audio_transcrito(texto)]

        else:
            await whatsapp.enviar_texto(
                telefone,
                f"Ainda não trabalho com mensagens do tipo _{tipo}_. "
                "Mande texto ou foto.",
            )
            return

        historico = HISTORICO[telefone]
        historico.append({"role": "user", "content": conteudo})

        resposta = await responder(list(historico))
        historico.append({"role": "assistant", "content": resposta})

        await whatsapp.enviar_texto(telefone, resposta)
        log.info("Respondido %s", message_id)

    except Exception:
        log.exception("Falha ao processar %s", message_id)
        try:
            await whatsapp.enviar_texto(
                telefone, "Tive um problema para processar. Pode tentar de novo?"
            )
        except Exception:
            log.exception("Falha também ao avisar o usuário")
