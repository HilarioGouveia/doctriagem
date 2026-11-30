"""Perfis publicados e versões reconhecidas pelo DocTriagem."""
from dataclasses import dataclass, replace
from typing import Annotated, Callable

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationInfo, field_validator

from application.workflows.fiscal import (
    DESTINO_FISCAL, INSTRUCAO_FISCAL, INSTRUCAO_FISCAL_CHAVE, ExtracaoFiscalChaveSchema,
    ExtracaoFiscalSchema, cnpj_valido, criar_grafo_fiscal,
)
from application.workflows.geral import (
    DESTINO_GERAL, INSTRUCAO_GERAL, INSTRUCAO_GERAL_INTERRUPCAO, INSTRUCAO_GERAL_PRAZO,
    ExtracaoGeralInterrupcaoSchema, ExtracaoGeralSchema, ExtracaoGeralPrazoSchema, criar_grafo_geral,
)
from application.workflows.graph import criar_grafo_triagem
from application.workflows.politica import POLITICA_CLINICA_V1, POLITICA_FISCAL_V1, POLITICA_FISCAL_V2, POLITICA_FISCAL_V3, POLITICA_GERAL_V1, POLITICA_GERAL_V2, POLITICA_GERAL_V3, CamposObrigatorios, PoliticaTriagem
from domain.ports.llm_port import LLMPort


class CamposRevisao(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CamposRevisaoClinica(CamposRevisao):
    paciente_nome: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    crm: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    diagnostico: str = ""
    cid: str = ""


@dataclass(frozen=True)
class CampoRevisao:
    id: str
    rotulo: str
    caminho: tuple[str, ...] = ()
    tipo: str = "texto"
    placeholder: str = ""


class CamposRevisaoFiscal(CamposRevisao):
    numero_nota: str
    cnpj_emitente: str
    valor_total_centavos: int = Field(ge=0)

    @field_validator("numero_nota", "cnpj_emitente")
    @classmethod
    def validar_campo(cls, valor: str, info: ValidationInfo) -> str:
        if not valor.strip() or (info.field_name == "cnpj_emitente" and not cnpj_valido(valor)):
            raise ValueError("Identificador fiscal ausente ou inválido.")
        return valor.strip()


class CamposRevisaoGeral(CamposRevisao):
    titulo: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
    referencia: Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)] = ""
    resumo: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


@dataclass(frozen=True)
class PerfilTriagem:
    id: str
    versao: str
    nome: str
    compilar_grafo: Callable[[LLMPort, PoliticaTriagem], object]
    politica: PoliticaTriagem
    esquema_extracao: type[BaseModel] | None = None
    instrucao_extracao: str | None = None
    destinos: tuple[tuple[str, str], ...] = ()
    campos_revisao: tuple[CampoRevisao, ...] = ()
    esquema_revisao: type[BaseModel] | None = None
    exemplos: tuple[tuple[str, str], ...] = ()
    verificacoes: tuple[CamposObrigatorios, ...] = ()
    verificacoes_fixas: tuple[str, ...] = ()
    destinos_fixos: tuple[str, ...] = ()
    destinos_disponiveis: tuple[tuple[str, str], ...] = ()
    tempo_manual_minutos: int | None = None

    @property
    def versao_base(self):
        return self.versao.split(".", 1)[0]

    @property
    def suporta_interrupcao(self):
        return self.esquema_extracao is ExtracaoGeralInterrupcaoSchema

    @property
    def suporta_reenvio_fiscal(self):
        return self.id == "fiscal" and self.versao_base in {"2", "3"}

    def criar_grafo(self, adaptador: LLMPort):
        return self.compilar_grafo(adaptador, self.politica)

    def metadados(self):
        return {
            "id": self.id, "versao": self.versao, "nome": self.nome,
            "destinos": dict(self.destinos),
            "destinos_disponiveis": dict(self.destinos_disponiveis or self.destinos),
            "destinos_fixos": list(self.destinos_fixos),
            "verificacoes": [
                {"id": regra.codigo, "rotulo": regra.rotulo, "fixa": regra.codigo in self.verificacoes_fixas}
                for regra in self.verificacoes
            ],
            "verificacoes_ativas": [regra.codigo for regra in self.politica.campos_obrigatorios],
            "limiar_confianca": self.politica.limiar_confianca,
            "tempo_manual_minutos": self.tempo_manual_minutos,
            "janela_prazo_dias": self.politica.janela_prazo_dias,
            "priorizar_interrupcao": self.politica.priorizar_interrupcao if self.suporta_interrupcao else None,
            "identificar_nfe_pela_chave": self.politica.identificar_nfe_pela_chave,
            "detectar_reenvio_fiscal": self.politica.detectar_reenvio_fiscal if self.suporta_reenvio_fiscal else None,
            "campos_revisao": [
                {
                    "id": campo.id, "rotulo": campo.rotulo, "tipo": campo.tipo,
                    "caminho": campo.caminho or (campo.id,), "placeholder": campo.placeholder,
                    "obrigatorio": self.esquema_revisao.model_fields[campo.id].is_required(),
                }
                for campo in self.campos_revisao
            ],
            "exemplos": dict(self.exemplos),
        }


CLINICO_V1 = PerfilTriagem(
    "clinico", "1", "Clínico", criar_grafo_triagem, POLITICA_CLINICA_V1,
    destinos=(
        ("Prontuario_Eletronico_Paciente", "Prontuário eletrônico"),
        ("Farmacia_Hospitalar", "Farmácia hospitalar"),
        ("Auditoria_de_Autorizacoes", "Auditoria de autorizações"),
        ("Fila_Emergencia_Medica", "Emergência médica"),
    ),
    campos_revisao=(
        CampoRevisao("paciente_nome", "Nome do paciente", ("paciente", "nome")),
        CampoRevisao("crm", "CRM / UF", ("medico_solicitante", "crm"), placeholder="123456-SP"),
        CampoRevisao("diagnostico", "Diagnóstico principal", ("diagnostico_principal",)),
        CampoRevisao("cid", "CID-10", ("cid_sugerido",)),
    ),
    esquema_revisao=CamposRevisaoClinica,
    verificacoes=(
        *POLITICA_CLINICA_V1.campos_obrigatorios,
        CamposObrigatorios((("medico_solicitante", "nome"),), "profissional_ausente",
                           "Nome do profissional ausente.", rotulo="Nome do profissional"),
        CamposObrigatorios((("diagnostico_principal",),), "diagnostico_ausente",
                           "Diagnóstico principal ausente.", rotulo="Diagnóstico principal"),
    ),
    verificacoes_fixas=("paciente_ausente",),
    destinos_fixos=("Fila_Emergencia_Medica",),
    exemplos=(("rotina", "Rotina"), ("urgencia", "Urgência"), ("revisao", "Revisão humana")),
)
FISCAL_V1 = PerfilTriagem(
    "fiscal", "1", "Nota fiscal", criar_grafo_fiscal, POLITICA_FISCAL_V1, ExtracaoFiscalSchema, INSTRUCAO_FISCAL,
    destinos=((DESTINO_FISCAL, "Conferência fiscal"),),
    campos_revisao=(
        CampoRevisao("numero_nota", "Número da nota"),
        CampoRevisao("cnpj_emitente", "CNPJ do emitente"),
        CampoRevisao("valor_total_centavos", "Total da nota (R$)", tipo="moeda"),
    ),
    esquema_revisao=CamposRevisaoFiscal,
    verificacoes=(
        *POLITICA_FISCAL_V1.campos_obrigatorios,
        CamposObrigatorios((("valor_total_centavos",),), "total_nao_positivo",
                           "O total da nota precisa ser maior que zero.", rotulo="Total da nota acima de R$ 0,00",
                           valor_minimo=1),
    ),
    verificacoes_fixas=("numero_ausente",),
    exemplos=(("nota_fiscal", "Nota fiscal"), ("nota_fiscal_divergente", "Nota fiscal com divergência")),
)
FISCAL_V2 = replace(FISCAL_V1, versao="2", politica=POLITICA_FISCAL_V2)
FISCAL_V3 = replace(
    FISCAL_V2, versao="3", politica=POLITICA_FISCAL_V3,
    esquema_extracao=ExtracaoFiscalChaveSchema, instrucao_extracao=INSTRUCAO_FISCAL_CHAVE,
    exemplos=(*FISCAL_V2.exemplos, ("nfe_ficticia_chave.xml", "NF-e com chave em XML"),
              ("nota_fiscal_chave", "A mesma NF-e em TXT")),
)
GERAL_V1 = PerfilTriagem(
    "geral", "1", "Geral", criar_grafo_geral, POLITICA_GERAL_V1, ExtracaoGeralSchema, INSTRUCAO_GERAL,
    destinos=((DESTINO_GERAL, "Conferência documental"),),
    campos_revisao=(CampoRevisao("titulo", "Título"), CampoRevisao("referencia", "Referência"), CampoRevisao("resumo", "Resumo")),
    esquema_revisao=CamposRevisaoGeral,
    verificacoes=(
        *POLITICA_GERAL_V1.campos_obrigatorios,
        CamposObrigatorios((("referencia",),), "referencia_ausente",
                           "Referência do documento ausente.", rotulo="Referência do documento"),
    ),
    exemplos=(("comunicado", "Comunicado interno"),),
)
GERAL_V2 = replace(
    GERAL_V1, versao="2", politica=POLITICA_GERAL_V2,
    esquema_extracao=ExtracaoGeralPrazoSchema, instrucao_extracao=INSTRUCAO_GERAL_PRAZO,
    exemplos=(*GERAL_V1.exemplos, ("comunicado_prazo", "Comunicado com prazo")),
)
GERAL_V3 = replace(
    GERAL_V2, versao="3", politica=POLITICA_GERAL_V3,
    esquema_extracao=ExtracaoGeralInterrupcaoSchema, instrucao_extracao=INSTRUCAO_GERAL_INTERRUPCAO,
    exemplos=(*GERAL_V2.exemplos, ("comunicado_interrupcao", "Comunicado de interrupção")),
)
PERFIS_PUBLICADOS = {perfil.id: perfil for perfil in (CLINICO_V1, FISCAL_V3, GERAL_V3)}
PERFIS_VERSIONADOS = {(perfil.id, perfil.versao): perfil for perfil in (CLINICO_V1, FISCAL_V1, FISCAL_V2, FISCAL_V3, GERAL_V1, GERAL_V2, GERAL_V3)}
