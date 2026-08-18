"""Transcrição de áudio local, via faster-whisper.

Os modelos Claude aceitam texto e imagem, não áudio. Mensagem de voz do
WhatsApp precisa virar texto antes de chegar ao agente.

Roda na máquina, sem chave de API e sem custo por minuto. A contrapartida é
CPU: um áudio de 30 s leva alguns segundos. A função é BLOQUEANTE — chame via
`asyncio.to_thread` para não travar o event loop do FastAPI.

O decoder vem do pacote `av`, que traz as libs do ffmpeg embutidas; não é
preciso instalar o binário do ffmpeg à parte.
"""

from __future__ import annotations

import io
import logging
from functools import lru_cache

from faster_whisper import WhisperModel

from app.config import settings

log = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _modelo() -> WhisperModel:
    """Carrega o modelo uma única vez, no primeiro áudio recebido.

    O download acontece aqui, então a primeira transcrição da vida da aplicação
    demora bem mais que as seguintes.
    """
    log.info("Carregando modelo whisper '%s'", settings.whisper_model)
    return WhisperModel(
        settings.whisper_model,
        device="cpu",
        compute_type="int8",  # ~4x mais rápido que float32 em CPU
    )


def transcrever(dados: bytes) -> str:
    """Converte bytes de áudio em texto. BLOQUEANTE.

    Retorna string vazia quando não há fala reconhecível — o chamador decide
    o que dizer ao usuário nesse caso.
    """
    segmentos, info = _modelo().transcribe(
        io.BytesIO(dados),
        language="pt",  # fixo: detecção automática erra em áudio curto e ruidoso
        vad_filter=True,  # descarta silêncio e ruído de fundo de obra
        beam_size=5,
    )

    texto = " ".join(s.text.strip() for s in segmentos).strip()
    log.info(
        "Transcrição concluída: %.1f s de áudio, %d caracteres",
        info.duration,
        len(texto),
    )
    return texto
