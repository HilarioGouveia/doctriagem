"""Extração e conferência documental de notas fiscais."""
from base64 import b64decode
import re
from typing import Literal

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field, ValidationError

from application.workflows.politica import POLITICA_FISCAL_V1, PoliticaTriagem
from application.workflows.state import WorkflowTriagemState
from application.workflows.chave_nfe import chave_consta_no_texto, chave_nfe_consistente
from application.workflows.nfe_xml import ler_nfe_xml
from domain.exceptions import FalhaExtracaoIA
from domain.ports.llm_port import LLMPort

DESTINO_FISCAL = "Conferencia_Fiscal"
INSTRUCAO_FISCAL = (
    "Classifique como Nota fiscal ou Outro e extraia número da nota, CNPJ do emitente, itens e total. "
    "Preencha valor_total_centavos com o valor explicitamente rotulado como total da nota, total informado "
    "ou valor total do documento, mesmo que ele seja igual ao total de um item. Em itens, use o total de "
    "cada linha, não o valor unitário. Converta valores em reais para centavos inteiros: R$ 125,00 é 12500. "
    "Use nulo quando faltar evidência. Não complete números ou valores por inferência."
)


class ItemFiscal(BaseModel):
    descricao: str = Field(min_length=1)
    valor_total_centavos: int | None = Field(default=None, ge=0)


class ExtracaoFiscalSchema(BaseModel):
    tipo_documento: Literal["Nota fiscal", "Outro"]
    numero_nota: str | None = Field(description="Número da nota com os zeros iniciais quando constarem no original.")
    cnpj_emitente: str | None = Field(description="CNPJ do emitente informado no próprio documento.")
    valor_total_centavos: int | None = Field(ge=0, description="Total explícito da nota inteira, em centavos inteiros.")
    itens: list[ItemFiscal] = Field(description="Itens da nota e respectivos totais de linha; lista vazia se não identificados.")
    score_confianca: float = Field(ge=0, le=1)


INSTRUCAO_FISCAL_CHAVE = INSTRUCAO_FISCAL + (
    " Extraia chave_acesso_nfe somente quando a chave completa estiver identificada como chave de acesso "
    "da própria NF-e. Preserve os caracteres alfanuméricos e nunca monte, complete ou corrija a chave."
)


class ExtracaoFiscalChaveSchema(ExtracaoFiscalSchema):
    chave_acesso_nfe: str | None = None


def cnpj_valido(cnpj: str | None) -> bool:
    if not cnpj:
        return False
    numero = re.sub(r"[./\s-]", "", cnpj).upper()
    if not re.fullmatch(r"[0-9A-Z]{12}[0-9]{2}", numero) or len(set(numero)) == 1:
        return False
    valores = [ord(caractere) - ord("0") for caractere in numero]
    for posicao, pesos in (
        (12, (5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2)),
        (13, (6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2)),
    ):
        resto = sum(valor * peso for valor, peso in zip(valores, pesos)) % 11
        if valores[posicao] != (0 if resto < 2 else 11 - resto):
            return False
    return True


def conferir_nota(
    adapter: LLMPort, state: WorkflowTriagemState, politica: PoliticaTriagem = POLITICA_FISCAL_V1,
) -> WorkflowTriagemState:
    leitura_xml = None
    esquema = ExtracaoFiscalChaveSchema if politica.identificar_nfe_pela_chave else ExtracaoFiscalSchema
    try:
        if state["tipo_arquivo"] == "XML":
            leitura_xml = ler_nfe_xml(b64decode(state["conteudo"], validate=True))
            dados = dict(leitura_xml.campos)
            if politica.identificar_nfe_pela_chave:
                dados["chave_acesso_nfe"] = leitura_xml.chave_acesso
        else:
            dados = adapter.processar_documento(conteudo=state["conteudo"], tipo_arquivo=state["tipo_arquivo"])
        extraido = esquema.model_validate(dados, strict=True)
    except (FalhaExtracaoIA, ValidationError, ValueError) as exc:
        erro = ({"codigo": exc.codigo, "mensagem": str(exc)} if isinstance(exc, FalhaExtracaoIA)
                else {"codigo": "extracao_fiscal_invalida", "mensagem": "Resultado fiscal inválido."})
        return {
            "dados_llm": {}, "score_confianca": 0.0, "achado_critico": False,
            "erro_extracao": erro, "requer_auditoria_humana": True,
            "destino_principal": DESTINO_FISCAL, "justificativa_roteamento": erro["mensagem"],
            "conflitos_detectados": [erro],
        }

    motivos = []
    if extraido.tipo_documento != "Nota fiscal":
        motivos.append({"codigo": "tipo_fora_do_perfil", "mensagem": "Tipo documental fora do perfil de nota fiscal."})
    campos = extraido.model_dump()
    if chave_extraida := campos.get("chave_acesso_nfe"):
        chave = None
        if cnpj_valido(extraido.cnpj_emitente):
            chave = chave_nfe_consistente(chave_extraida, extraido.cnpj_emitente, extraido.numero_nota)
        if chave and state["tipo_arquivo"] in {"TEXTO", "JSON"} and not chave_consta_no_texto(chave, state["conteudo"]):
            chave = None
        campos["chave_acesso_nfe"] = chave
        if chave is None:
            motivos.append({"codigo": "chave_nfe_inconsistente", "mensagem": "Confira a chave de acesso da NF-e no documento original."})
    motivos.extend(politica.conflitos_campos(campos))
    if not cnpj_valido(extraido.cnpj_emitente):
        motivos.append({"codigo": "cnpj_invalido", "mensagem": "CNPJ do emitente ausente ou inválido."})
    motivos.extend(politica.conflito_confianca(extraido.score_confianca, "Confiança abaixo do limiar fiscal."))
    if leitura_xml is not None:
        total_produtos = leitura_xml.total_produtos_centavos
        campos["valor_total_produtos_centavos"] = total_produtos
        indicadores = leitura_xml.itens_compoem_total
        produtos = [item.valor_total_centavos for item, incluir in zip(extraido.itens, indicadores) if incluir]
        if extraido.valor_total_centavos is None or total_produtos is None or not extraido.itens:
            motivos.append({"codigo": "xml_incompleto", "mensagem": "Total da nota, total dos produtos ou itens ausentes no XML."})
        elif None in indicadores or any(item.valor_total_centavos is None for item in extraido.itens):
            motivos.append({"codigo": "item_xml_invalido", "mensagem": "Valor ou indicador de totalização de um item inválido."})
        elif sum(produtos) != total_produtos:
            motivos.append({"codigo": "total_produtos_divergente", "mensagem": "Total de produtos do XML divergente da soma dos itens que compõem o total."})
    else:
        totais = [item.valor_total_centavos for item in extraido.itens]
        if extraido.valor_total_centavos is None or not totais or any(valor is None for valor in totais):
            motivos.append({"codigo": "total_ou_itens_ausentes", "mensagem": "Total ou valores dos itens ausentes."})
        elif sum(totais) != extraido.valor_total_centavos:
            motivos.append({"codigo": "total_nota_divergente", "mensagem": "Total da nota divergente da soma dos itens extraídos."})
    return {
        "dados_llm": campos, "score_confianca": extraido.score_confianca,
        "achado_critico": False, "requer_auditoria_humana": bool(motivos),
        "verificar_reenvio_fiscal": politica.detectar_reenvio_fiscal and extraido.tipo_documento == "Nota fiscal",
        "destino_principal": DESTINO_FISCAL,
        "conflitos_detectados": motivos,
        "justificativa_roteamento": " ".join(item["mensagem"] for item in motivos) or "Campos obrigatórios e total conferidos.",
    }


def criar_grafo_fiscal(adapter: LLMPort, politica: PoliticaTriagem = POLITICA_FISCAL_V1):
    grafo = StateGraph(WorkflowTriagemState)
    grafo.add_node("conferir_nota", lambda state: conferir_nota(adapter, state, politica))
    grafo.add_edge(START, "conferir_nota")
    grafo.add_edge("conferir_nota", END)
    return grafo.compile()
