"""Testes do webhook, sem chamar a Meta nem a Anthropic."""

from collections import deque

import pytest
from fastapi.testclient import TestClient

from app import main
from app.agent import MARCADOR_AUDIO
from app.config import settings

client = TestClient(main.app)


def payload_texto(message_id: str = "wamid.TESTE1", texto: str = "oi") -> dict:
    return {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "WABA_ID",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {"phone_number_id": "123"},
                            "messages": [
                                {
                                    "from": "5511999999999",
                                    "id": message_id,
                                    "type": "text",
                                    "text": {"body": texto},
                                }
                            ],
                        },
                    }
                ],
            }
        ],
    }


def payload_audio(message_id: str = "wamid.AUDIO") -> dict:
    corpo = payload_texto(message_id)
    msg = corpo["entry"][0]["changes"][0]["value"]["messages"][0]
    msg["type"] = "audio"
    msg["audio"] = {"id": "media123"}
    del msg["text"]
    return corpo


@pytest.fixture
def audio_falso(monkeypatch):
    """Evita baixar mídia da Meta e rodar o whisper de verdade."""

    def instalar(transcricao: str):
        async def fake_baixar(media_id: str):
            return b"bytes-de-audio", "audio/ogg"

        monkeypatch.setattr(main.whatsapp, "baixar_midia", fake_baixar)
        monkeypatch.setattr(main, "transcrever", lambda dados: transcricao)

    return instalar


@pytest.fixture(autouse=True)
def limpar_estado():
    main.JA_PROCESSADAS.clear()
    main.HISTORICO.clear()
    yield


@pytest.fixture
def sem_rede(monkeypatch):
    """Substitui as chamadas externas e registra o que seria enviado."""
    enviadas: list[tuple[str, str]] = []

    async def fake_enviar(para: str, texto: str) -> None:
        enviadas.append((para, texto))

    async def fake_typing(message_id: str) -> None:
        return None

    async def fake_responder(historico: list[dict]) -> str:
        return "resposta do agente"

    monkeypatch.setattr(main.whatsapp, "enviar_texto", fake_enviar)
    monkeypatch.setattr(main.whatsapp, "marcar_lida_e_digitando", fake_typing)
    monkeypatch.setattr(main, "responder", fake_responder)
    return enviadas


class TestVerificacao:
    def test_handshake_valido_devolve_challenge(self):
        r = client.get(
            "/webhook",
            params={
                "hub.mode": "subscribe",
                "hub.verify_token": settings.whatsapp_verify_token,
                "hub.challenge": "1234567890",
            },
        )
        assert r.status_code == 200
        assert r.text == "1234567890"

    def test_token_errado_recusa(self):
        r = client.get(
            "/webhook",
            params={
                "hub.mode": "subscribe",
                "hub.verify_token": "errado",
                "hub.challenge": "1234567890",
            },
        )
        assert r.status_code == 403


class TestRecebimento:
    def test_texto_gera_resposta(self, sem_rede):
        r = client.post("/webhook", json=payload_texto())
        assert r.status_code == 200
        assert sem_rede == [("5511999999999", "resposta do agente")]

    def test_duplicata_nao_responde_duas_vezes(self, sem_rede):
        """A Meta reenvia o evento se o 200 demorar — não pode duplicar."""
        client.post("/webhook", json=payload_texto("wamid.MESMO"))
        client.post("/webhook", json=payload_texto("wamid.MESMO"))
        assert len(sem_rede) == 1

    def test_evento_de_status_e_ignorado(self, sem_rede):
        corpo = {
            "object": "whatsapp_business_account",
            "entry": [
                {
                    "changes": [
                        {
                            "field": "messages",
                            "value": {"statuses": [{"id": "wamid.X", "status": "delivered"}]},
                        }
                    ]
                }
            ],
        }
        r = client.post("/webhook", json=corpo)
        assert r.status_code == 200
        assert sem_rede == []

    def test_audio_e_transcrito_e_chega_ao_agente(self, sem_rede, audio_falso):
        audio_falso("qual a bitola pra um chuveiro de 5500 watts")

        client.post("/webhook", json=payload_audio("wamid.AUDIO"))

        assert sem_rede == [("5511999999999", "resposta do agente")]
        # O texto transcrito precisa chegar ao agente marcado como áudio, para
        # ele confirmar os números antes de calcular.
        pergunta = main.HISTORICO["5511999999999"][0]["content"][0]["text"]
        assert "5500 watts" in pergunta
        assert MARCADOR_AUDIO in pergunta

    def test_audio_sem_fala_pede_repeticao(self, sem_rede, audio_falso):
        """Só ruído de obra: não dá para inventar pergunta a partir do nada."""
        audio_falso("")

        client.post("/webhook", json=payload_audio("wamid.MUDO"))

        assert len(sem_rede) == 1
        assert "não consegui entender" in sem_rede[0][1].lower()
        assert main.HISTORICO["5511999999999"] == deque()

    def test_historico_acumula_por_telefone(self, sem_rede):
        client.post("/webhook", json=payload_texto("wamid.A", "primeira"))
        client.post("/webhook", json=payload_texto("wamid.B", "segunda"))
        historico = main.HISTORICO["5511999999999"]
        assert len(historico) == 4  # 2 perguntas + 2 respostas


class TestAssinatura:
    def test_assinatura_invalida_e_recusada(self, monkeypatch, sem_rede):
        monkeypatch.setattr(settings, "whatsapp_app_secret", "segredo")
        r = client.post(
            "/webhook",
            json=payload_texto(),
            headers={"X-Hub-Signature-256": "sha256=deadbeef"},
        )
        assert r.status_code == 403
        assert sem_rede == []

    def test_sem_segredo_configurado_aceita(self, sem_rede):
        """Modo de teste: sem APP_SECRET, a validação é pulada."""
        r = client.post("/webhook", json=payload_texto())
        assert r.status_code == 200
