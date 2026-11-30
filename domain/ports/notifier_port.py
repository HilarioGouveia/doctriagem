from abc import ABC, abstractmethod
from typing import TypedDict


class ContextoAlerta(TypedDict):
    documento_id: str
    perfil_dominio: str
    prioridade_documento: str | None
    resumo: str


class NotifierPort(ABC):
    """Porta para emissão de alertas em tempo real."""

    @abstractmethod
    def enviar_alerta_urgencia(self, canal: str, mensagem: str, *, contexto: ContextoAlerta | None = None) -> bool:
        """Dispara mensagem para canal de plantão médico ou sistema de mensageria."""
        pass