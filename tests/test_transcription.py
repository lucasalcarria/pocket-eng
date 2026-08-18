"""Testes da transcrição de áudio.

O modelo whisper é substituído por dublê: os testes rodam offline e sem baixar
peso nenhum, como o resto da suíte.
"""

from types import SimpleNamespace

import pytest

from app import transcription
from app.agent import MARCADOR_AUDIO, bloco_audio_transcrito


def _dubles(*falas: str):
    """Constrói o par (segmentos, info) que o faster-whisper devolve."""
    segmentos = [SimpleNamespace(text=f) for f in falas]
    return segmentos, SimpleNamespace(duration=12.5)


@pytest.fixture
def modelo_falso(monkeypatch):
    """Troca o modelo real por um que devolve falas controladas."""

    def instalar(*falas: str):
        modelo = SimpleNamespace(transcribe=lambda *a, **k: _dubles(*falas))
        monkeypatch.setattr(transcription, "_modelo", lambda: modelo)

    return instalar


class TestTranscrever:
    def test_junta_segmentos(self, modelo_falso):
        modelo_falso("Qual a bitola", "para um chuveiro de 5500 watts")
        assert (
            transcription.transcrever(b"audio")
            == "Qual a bitola para um chuveiro de 5500 watts"
        )

    def test_remove_espacos_das_bordas(self, modelo_falso):
        # O whisper devolve os segmentos com espaço à esquerda.
        modelo_falso("  Bom dia  ", "  tudo certo  ")
        assert transcription.transcrever(b"audio") == "Bom dia tudo certo"

    def test_audio_sem_fala_devolve_vazio(self, modelo_falso):
        # Só ruído: o VAD descarta tudo e não sobra segmento.
        modelo_falso()
        assert transcription.transcrever(b"audio") == ""

    def test_segmentos_em_branco_devolvem_vazio(self, modelo_falso):
        modelo_falso("   ", "")
        assert transcription.transcrever(b"audio") == ""


class TestBlocoAudio:
    def test_marca_a_origem_do_texto(self):
        bloco = bloco_audio_transcrito("chuveiro de 5500 W")

        assert bloco["type"] == "text"
        assert bloco["text"].endswith("chuveiro de 5500 W")
        # O marcador é o que faz o modelo confirmar antes de calcular; sem ele,
        # erro de transcrição em número vira dimensionamento errado.
        assert MARCADOR_AUDIO in bloco["text"]
