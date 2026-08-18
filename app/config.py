"""Configuração via variáveis de ambiente."""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # --- WhatsApp Cloud API ---
    whatsapp_token: str = ""
    whatsapp_phone_number_id: str = ""
    whatsapp_verify_token: str = "engenheiro-de-bolso"
    # Deixe vazio para pular a validação de assinatura durante os testes.
    whatsapp_app_secret: str = ""
    # Confira no painel da Meta qual versão sua app usa e ajuste aqui.
    graph_api_version: str = "v22.0"

    # --- Anthropic ---
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-sonnet-4-5"

    # --- App ---
    max_historico: int = 10

    # --- Transcricao de audio (faster-whisper, local) ---
    # tiny | base | small | medium. 'small' equilibra qualidade e CPU em pt-BR.
    whisper_model: str = "small"

    @property
    def graph_url(self) -> str:
        return f"https://graph.facebook.com/{self.graph_api_version}"

    @property
    def messages_url(self) -> str:
        return f"{self.graph_url}/{self.whatsapp_phone_number_id}/messages"


settings = Settings()
