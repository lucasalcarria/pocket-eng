"""Cliente da WhatsApp Cloud API: envio, status e download de mídia."""

from __future__ import annotations

import hashlib
import hmac
import logging

import httpx

from app.config import settings

log = logging.getLogger(__name__)

TIMEOUT = httpx.Timeout(30.0)


def _headers() -> dict[str, str]:
    return {
        "Authorization": f"Bearer {settings.whatsapp_token}",
        "Content-Type": "application/json",
    }


def validar_assinatura(corpo: bytes, header_assinatura: str | None) -> bool:
    """Valida o header X-Hub-Signature-256.

    Se APP_SECRET não estiver configurado, a validação é pulada — aceitável
    apenas em ambiente de teste com o número sandbox da Meta.
    """
    if not settings.whatsapp_app_secret:
        return True
    if not header_assinatura or not header_assinatura.startswith("sha256="):
        return False
    esperado = hmac.new(
        settings.whatsapp_app_secret.encode(), corpo, hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(esperado, header_assinatura.removeprefix("sha256="))


async def enviar_texto(para: str, texto: str) -> None:
    """Envia mensagem de texto. O WhatsApp corta acima de 4096 caracteres."""
    payload = {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": para,
        "type": "text",
        "text": {"preview_url": False, "body": texto[:4096]},
    }
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        resp = await client.post(
            settings.messages_url, headers=_headers(), json=payload
        )
        if resp.status_code >= 400:
            log.error("Falha ao enviar (%s): %s", resp.status_code, resp.text)
        resp.raise_for_status()


async def marcar_lida_e_digitando(message_id: str) -> None:
    """Marca como lida e mostra 'digitando...'.

    Best-effort: a resposta demora alguns segundos e o silêncio parece
    travamento. Qualquer erro aqui é ignorado de propósito.
    """
    payload = {
        "messaging_product": "whatsapp",
        "status": "read",
        "message_id": message_id,
        "typing_indicator": {"type": "text"},
    }
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            await client.post(settings.messages_url, headers=_headers(), json=payload)
    except Exception:
        log.debug("Indicador de digitação falhou", exc_info=True)


async def baixar_midia(media_id: str) -> tuple[bytes, str]:
    """Baixa mídia em dois passos: media ID -> URL temporária -> bytes.

    A URL retornada exige o mesmo header Authorization; não é pública.
    """
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        meta = await client.get(
            f"{settings.graph_url}/{media_id}", headers=_headers()
        )
        meta.raise_for_status()
        dados = meta.json()

        arquivo = await client.get(
            dados["url"],
            headers={"Authorization": f"Bearer {settings.whatsapp_token}"},
        )
        arquivo.raise_for_status()
        return arquivo.content, dados.get("mime_type", "image/jpeg")
