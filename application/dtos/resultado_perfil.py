"""Resultado de decisão compartilhado pela triagem síncrona e pelo worker."""
from typing import Any

from pydantic import BaseModel, Field

from application.workflows.state import WorkflowTriagemState


class ConflitoTriagemDTO(BaseModel):
    codigo: str
    mensagem: str


class ResultadoPerfilDTO(BaseModel):
    perfil: str
    versao_perfil: str
    tipo_documento: str | None
    prioridade: str | None
    score_confianca: float = Field(ge=0, le=1)
    campos_extraidos: dict[str, Any]
    conflitos_detectados: list[ConflitoTriagemDTO]
    alta_prioridade: bool
    requer_revisao: bool
    rota_destino: str | None
    justificativa: str | None

    @classmethod
    def da_decisao(
        cls, perfil: str, versao: str, decisao: WorkflowTriagemState, *, revisao_adicional: bool = False,
    ):
        campos = decisao.get("dados_llm") or {}
        criticidade = bool(decisao.get("achado_critico"))
        alta_prioridade = criticidade or bool(decisao.get("alta_prioridade"))
        return cls(
            perfil=perfil,
            versao_perfil=versao,
            tipo_documento=campos.get("tipo_documento"),
            prioridade=None if decisao.get("erro_extracao") else campos.get(
                "nivel_prioridade", "Urgente" if criticidade else "Prioritário" if alta_prioridade else "Rotina",
            ),
            score_confianca=decisao.get("score_confianca", 0.0),
            campos_extraidos=campos,
            conflitos_detectados=decisao.get("conflitos_detectados", []),
            alta_prioridade=alta_prioridade,
            requer_revisao=bool(decisao.get("requer_auditoria_humana")) or revisao_adicional,
            rota_destino=decisao.get("destino_principal"),
            justificativa=decisao.get("justificativa_roteamento"),
        )
