"""Triagem de correspondências e outros documentos administrativos."""
from base64 import b64decode
from datetime import date, datetime
import re
from typing import Literal
from zoneinfo import ZoneInfo

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field, ValidationError

from application.workflows.politica import POLITICA_GERAL_V1, PoliticaTriagem
from application.workflows.state import WorkflowTriagemState
from domain.exceptions import FalhaExtracaoIA
from domain.ports.llm_port import LLMPort

DESTINO_GERAL = "Conferencia_Documental"
INSTRUCAO_GERAL = (
    "Classifique o documento administrativo conforme o esquema. Extraia título, referência e resumo "
    "do conteúdo visível. Deixe título ou referência nulos se não constarem no original. "
    "Não inclua dados pessoais no resumo. Diminua a confiança se houver trechos ilegíveis."
)


class ExtracaoGeralSchema(BaseModel):
    tipo_documento: Literal["Correspondência", "Comunicado", "Outro"]
    titulo: str | None
    referencia: str | None
    resumo: str = Field(max_length=1000)
    score_confianca: float = Field(ge=0, le=1)


INSTRUCAO_GERAL_PRAZO = INSTRUCAO_GERAL + (
    " Extraia data_prazo em AAAA-MM-DD somente quando o documento indicar uma data-limite completa "
    "para uma ação ainda pendente. Não converta expressões relativas como 'amanhã' nem complete datas parciais. "
    "Preencha acao_pendente com a ação solicitada e trecho_prazo com a frase literal que contém a data. "
    "Quando não houver evidência explícita, deixe esses campos nulos."
)


class ExtracaoGeralPrazoSchema(ExtracaoGeralSchema):
    data_prazo: str | None = None
    acao_pendente: str | None = None
    trecho_prazo: str | None = None


INSTRUCAO_GERAL_INTERRUPCAO = INSTRUCAO_GERAL_PRAZO + (
    " Para interrupções, classifique situacao_interrupcao como em_andamento, programada, resolvida ou incerta. "
    "Use em_andamento somente se o comunicado confirmar que um serviço está indisponível agora. "
    "Identifique o serviço afetado e copie em trecho_interrupcao a frase literal que comprova a situação. "
    "Deixe os campos da interrupção nulos quando o documento não tratar de indisponibilidade."
)


class ExtracaoGeralInterrupcaoSchema(ExtracaoGeralPrazoSchema):
    servico_afetado: str | None = None
    situacao_interrupcao: Literal["em_andamento", "programada", "resolvida", "incerta"] | None = None
    trecho_interrupcao: str | None = None


ESTADO_INTERRUPCAO_ATUAL = re.compile(
    r"\b(?:est[aá]|est[aã]o|permanece[m]?|continua[m]?)\s+(?:temporariamente\s+)?"
    r"(?:indispon[ií]ve(?:l|is)|interrompid[oa]s?|fora do ar|inoperante[s]?)\b"
    r"|\b(?:interrup[cç][aã]o|indisponibilidade)\s+em andamento\b",
    re.IGNORECASE,
)
ESTADO_INTERRUPCAO_INCOMPATIVEL = re.compile(
    r"\b(?:n[aã]o|se|ser[aá]|poder[aá]|previst[oa]s?|programad[oa]s?|"
    r"restabelecid[oa]s?|normalizad[oa]s?|resolvid[oa]s?|encerrad[oa]s?)\b",
    re.IGNORECASE,
)


def avaliar_interrupcao(dados: dict, texto_original: str | None) -> tuple[str | None, list[dict[str, str]]]:
    if dados.get("situacao_interrupcao") != "em_andamento":
        return None, []
    servico = (dados.get("servico_afetado") or "").strip()
    trecho = (dados.get("trecho_interrupcao") or "").strip()
    localizado = texto_original is None or " ".join(trecho.split()) in " ".join(texto_original.split())
    if (not servico or not ESTADO_INTERRUPCAO_ATUAL.search(trecho)
            or ESTADO_INTERRUPCAO_INCOMPATIVEL.search(trecho) or not localizado):
        return None, [{
            "codigo": "interrupcao_sem_evidencia",
            "mensagem": "Confira o serviço afetado e a evidência de interrupção em andamento.",
        }]
    return "O comunicado confirma uma interrupção de serviço em andamento.", []


def hoje_sao_paulo() -> date:
    return datetime.now(ZoneInfo("America/Sao_Paulo")).date()


def avaliar_prazo(dados: dict, janela_dias: int, hoje: date, texto_original: str | None = None) -> tuple[str | None, list[dict[str, str]]]:
    prazo = dados.get("data_prazo")
    acao = (dados.get("acao_pendente") or "").strip()
    trecho = (dados.get("trecho_prazo") or "").strip()
    if not (prazo and acao and trecho):
        return None, []
    try:
        data = date.fromisoformat(prazo)
        if data.isoformat() != prazo:
            raise ValueError
    except ValueError:
        return None, [{"codigo": "prazo_invalido", "mensagem": "A data-limite extraída precisa de conferência."}]

    meses = ("janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto",
             "setembro", "outubro", "novembro", "dezembro")
    datas = (
        re.escape(prazo),
        rf"0?{data.day}/0?{data.month}/{data.year}",
        rf"0?{data.day}\s+de\s+{meses[data.month - 1]}\s+de\s+{data.year}",
    )
    if not re.search(rf"(?<!\d)(?:{'|'.join(datas)})(?!\d)", trecho.casefold()):
        return None, [{"codigo": "prazo_sem_evidencia", "mensagem": "Confira se o trecho citado contém a data-limite."}]
    if texto_original is not None and " ".join(trecho.split()) not in " ".join(texto_original.split()):
        return None, [{"codigo": "prazo_sem_evidencia", "mensagem": "O trecho citado não foi localizado no texto original."}]

    if 0 <= (data - hoje).days <= janela_dias:
        return f"Ação pendente com prazo explícito em {data:%d/%m/%Y}.", []
    return None, []


def texto_original(state: WorkflowTriagemState) -> str | None:
    conteudo = state.get("conteudo")
    if state.get("tipo_arquivo") not in {"TEXTO", "JSON"} or not isinstance(conteudo, str):
        return None
    try:
        return b64decode(conteudo, validate=True).decode("utf-8-sig")
    except (ValueError, UnicodeError):
        return conteudo


def avaliar_documento_geral(
    adapter: LLMPort, state: WorkflowTriagemState, politica: PoliticaTriagem = POLITICA_GERAL_V1,
) -> WorkflowTriagemState:
    erro = None
    dados = {}
    conflitos = []
    motivos_prioridade = []
    esquema = ExtracaoGeralSchema
    if politica.priorizar_interrupcao:
        esquema = ExtracaoGeralInterrupcaoSchema
    elif politica.janela_prazo_dias is not None:
        esquema = ExtracaoGeralPrazoSchema
    try:
        dados = esquema.model_validate(
            adapter.processar_documento(conteudo=state["conteudo"], tipo_arquivo=state["tipo_arquivo"]),
            strict=True,
        ).model_dump()
    except FalhaExtracaoIA as exc:
        erro = {"codigo": exc.codigo, "mensagem": str(exc)}
    except ValidationError:
        erro = {"codigo": "extracao_invalida", "mensagem": "Campos da extração incompatíveis com o perfil Geral."}

    if erro:
        conflitos.append(erro)
    else:
        conflitos.extend(politica.conflito_confianca(dados["score_confianca"], "Confiança abaixo do limiar do perfil Geral."))
        conflitos.extend(politica.conflitos_campos(dados))
        original = texto_original(state) if politica.janela_prazo_dias is not None or politica.priorizar_interrupcao else None
        if politica.janela_prazo_dias is not None:
            motivo, conflitos_prazo = avaliar_prazo(dados, politica.janela_prazo_dias, hoje_sao_paulo(), original)
            conflitos.extend(conflitos_prazo)
            if motivo:
                motivos_prioridade.append(motivo)
        if politica.priorizar_interrupcao:
            motivo, conflitos_interrupcao = avaliar_interrupcao(dados, original)
            conflitos.extend(conflitos_interrupcao)
            if motivo:
                motivos_prioridade.append(motivo)

    motivos = [*motivos_prioridade, *(item["mensagem"] for item in conflitos)]

    return {
        "dados_llm": dados, "score_confianca": dados.get("score_confianca", 0.0),
        "achado_critico": False, "alta_prioridade": bool(motivos_prioridade), "erro_extracao": erro, "conflitos_detectados": conflitos,
        "requer_auditoria_humana": bool(conflitos), "destino_principal": DESTINO_GERAL,
        "justificativa_roteamento": " ".join(motivos) or "Título e resumo conferidos.",
    }


def criar_grafo_geral(adapter: LLMPort, politica: PoliticaTriagem = POLITICA_GERAL_V1):
    grafo = StateGraph(WorkflowTriagemState)
    grafo.add_node("avaliar_documento", lambda state: avaliar_documento_geral(adapter, state, politica))
    grafo.add_edge(START, "avaliar_documento")
    grafo.add_edge("avaliar_documento", END)
    return grafo.compile()
