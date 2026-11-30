"""Políticas de validação reutilizadas pelos grafos de triagem."""
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field


@dataclass(frozen=True)
class CamposObrigatorios:
    caminhos: tuple[tuple[str, ...], ...]
    codigo: str
    mensagem: str
    rotulo: str = ""
    valor_minimo: int | None = None


class PoliticaTriagem(BaseModel):
    model_config = ConfigDict(frozen=True)

    limiar_confianca: float = Field(ge=0, le=1)
    janela_prazo_dias: int | None = Field(default=None, ge=0, le=365)
    priorizar_interrupcao: bool = False
    detectar_reenvio_fiscal: bool = False
    identificar_nfe_pela_chave: bool = False
    campos_obrigatorios: tuple[CamposObrigatorios, ...] = ()

    def conflito_confianca(self, score: float, mensagem: str) -> list[dict[str, str]]:
        if score < self.limiar_confianca:
            return [{"codigo": "baixa_confianca", "mensagem": mensagem}]
        return []

    def conflitos_campos(self, dados: dict) -> list[dict[str, str]]:
        def campo_valido(caminho: tuple[str, ...], minimo: int | None) -> bool:
            valor = dados
            for chave in caminho:
                valor = valor.get(chave) if isinstance(valor, dict) else None
            if minimo is not None:
                return type(valor) is int and valor >= minimo
            return valor is not None and (not isinstance(valor, str) or bool(valor.strip()))

        return [
            {"codigo": regra.codigo, "mensagem": regra.mensagem}
            for regra in self.campos_obrigatorios
            if not all(campo_valido(caminho, regra.valor_minimo) for caminho in regra.caminhos)
        ]


POLITICA_CLINICA_V1 = PoliticaTriagem(limiar_confianca=0.85, campos_obrigatorios=(
    CamposObrigatorios((("paciente", "nome"),), "paciente_ausente", "Ausência de identificação do paciente", rotulo="Identificação do paciente"),
))
POLITICA_FISCAL_V1 = PoliticaTriagem(limiar_confianca=0.85, campos_obrigatorios=(
    CamposObrigatorios((("numero_nota",),), "numero_ausente", "Número da nota ausente.", rotulo="Número da nota"),
))
POLITICA_GERAL_V1 = PoliticaTriagem(limiar_confianca=0.85, campos_obrigatorios=(
    CamposObrigatorios((("titulo",), ("resumo",)), "campos_ausentes", "Título ou resumo ausente.", rotulo="Título e resumo"),
))

POLITICA_GERAL_V2 = POLITICA_GERAL_V1.model_copy(update={"janela_prazo_dias": 3})

POLITICA_GERAL_V3 = POLITICA_GERAL_V2.model_copy(update={"priorizar_interrupcao": True})

POLITICA_FISCAL_V2 = POLITICA_FISCAL_V1.model_copy(update={"detectar_reenvio_fiscal": True})

POLITICA_FISCAL_V3 = POLITICA_FISCAL_V2.model_copy(update={"identificar_nfe_pela_chave": True})
