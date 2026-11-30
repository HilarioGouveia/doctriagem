import os
from typing import Literal
from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    APP_ENV: Literal["local", "cloud"] = "local"
    APP_MODE: Literal["operational", "presentation"] = "operational"
    PRESENTATION_USE_LLM: bool = False
    AUTH_ENABLED: bool = False
    MEDIFLOW_API_TOKEN: SecretStr = SecretStr("")
    AUTH_ALLOWED_EMAILS: str = ""
    AUTH_PROVIDER: str = "google"
    GEMINI_API_KEY: str = os.getenv("GEMINI_API_KEY", "")
    GEMINI_MODEL_NAME: str = Field(default="gemini-3.5-flash", min_length=1)
    GEMINI_TIMEOUT_MS: int = Field(default=20000, ge=1000, le=60000)
    GEMINI_MAX_ATTEMPTS: int = Field(default=3, ge=1, le=3)
    OCI_CONFIG_FILE: str = os.getenv("OCI_CONFIG_FILE", "~/.oci/config")
    OCI_CONFIG_PROFILE: str = os.getenv("OCI_CONFIG_PROFILE", "DEFAULT")
    # Aceita no .env os caminhos usados apenas pelo Compose; o SDK usa OCI_CONFIG_FILE.
    OCI_CONFIG_HOST_FILE: str = ""
    OCI_KEY_HOST_FILE: str = ""
    STORAGE_MODE: Literal["memory", "emulator", "oci"] = "memory"
    OCI_SERVICE_ENDPOINT: str = "http://localhost:4599"
    MEDIFLOW_RESERVAS_DB: str = ""
    DOCTRIAGEM_PERFIS_DB: str = ".doctriagem-perfis.sqlite3"
    DOCTRIAGEM_DATABASE_URL: SecretStr = SecretStr("")
    DOCTRIAGEM_CANAIS_ORIGEM: dict[str, str] = {
        "Pronto_Socorro": "Pronto-socorro",
        "Ambulatorio": "Ambulatório",
        "Recepcao": "Recepção",
        "Portal": "Portal",
        "Integracao": "Integração",
    }
    DOCTRIAGEM_WORKER_LLM: Literal["simulado", "ollama"] = "simulado"
    DOCTRIAGEM_OLLAMA_URL: str = "http://127.0.0.1:11434"
    DOCTRIAGEM_OLLAMA_MODELO: str = Field(default="qwen2.5:1.5b", min_length=1)
    DOCTRIAGEM_OLLAMA_TIMEOUT: int = Field(default=150, ge=1, le=180)
    DOCTRIAGEM_RAG_MODELO: str = "embeddinggemma"
    DOCTRIAGEM_OCR_ATIVO: bool = False
    DOCTRIAGEM_OCR_EXECUTAVEL: str = "tesseract"
    DOCTRIAGEM_OCR_IDIOMA: str = "por"
    DOCTRIAGEM_OCR_TIMEOUT: int = Field(default=45, ge=1, le=120)
    DOCTRIAGEM_ESCALONAR_GEMINI: bool = False
    DOCTRIAGEM_CONFIANCA_LOCAL: float = Field(default=0.85, ge=0, le=1)
    OCI_NAMESPACE: str = os.getenv("OCI_NAMESPACE", "mi-tenancy-namespace")
    OCI_BUCKET_NAME: str = os.getenv("OCI_BUCKET_NAME", "mediflow-documentos-clinicos")

    WEBHOOK_URL: str = os.getenv("WEBHOOK_URL", "")
    WEBHOOK_TOKEN: SecretStr = SecretStr("")

    model_config = SettingsConfigDict(env_file=".env")

    @model_validator(mode="after")
    def validar_apresentacao(self):
        if self.APP_MODE == "presentation" and self.STORAGE_MODE != "memory":
            raise ValueError("Modo apresentação exige STORAGE_MODE=memory.")
        return self

    @model_validator(mode="after")
    def validar_canais_origem(self):
        if not self.DOCTRIAGEM_CANAIS_ORIGEM or any(
            not codigo.strip() or codigo != codigo.strip() or len(codigo) > 100
            or not rotulo.strip() for codigo, rotulo in self.DOCTRIAGEM_CANAIS_ORIGEM.items()
        ):
            raise ValueError("Configure canais de origem com códigos de até 100 caracteres e rótulos preenchidos.")
        return self


settings = Settings()


