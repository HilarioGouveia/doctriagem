"""Validações administrativas independentes da criticidade clínica."""
import re
from application.workflows.politica import POLITICA_CLINICA_V1, PoliticaTriagem
from application.workflows.state import WorkflowTriagemState


def validar_formato_crm(crm: str) -> bool:
    """
    Valida se o CRM possui dígitos seguidos de hífen e UF (ex: '145892-SP' ou '145892/SP').
    Permite tolerância a variações sem hífen se contiver números e estado válido.
    """
    if not crm or not isinstance(crm, str):
        return False

    crm_limpo = crm.strip().upper()
    # Padrão: 4 a 8 dígitos numéricos, separador opcional (- ou /) e sigla da UF (2 letras)
    padrao = re.compile(r"^\d{4,8}[-/]?[A-Z]{2}$")
    return bool(padrao.match(crm_limpo))


def avaliar_conflitos_clinicos(
    state: WorkflowTriagemState, politica: PoliticaTriagem = POLITICA_CLINICA_V1,
) -> list[dict[str, str]]:
    if erro := state.get("erro_extracao"):
        return [{"codigo": erro["codigo"], "mensagem": erro["mensagem"]}]

    dados = state.get("dados_llm") or {}
    score = state.get("score_confianca", 0.0)
    crm = (dados.get("medico_solicitante") or {}).get("crm")
    tipo = str(dados.get("tipo_documento", "")).lower()
    conflitos = politica.conflito_confianca(score, f"Score de confiança insuficiente ({score:.2f})")
    conflitos.extend(politica.conflitos_campos(dados))
    if not validar_formato_crm(crm):
        conflitos.append({"codigo": "crm_invalido", "mensagem": "Registro CRM ausente, ilegível ou com formato inconsistente"})
    if "receit" in tipo and not dados.get("medicamentos"):
        conflitos.append({"codigo": "medicamentos_ausentes", "mensagem": "Receituário sem posologias/fármacos detectados"})
    if "laudo" in tipo and not (dados.get("exame_realizado") or dados.get("diagnostico_principal")):
        conflitos.append({"codigo": "laudo_incompleto", "mensagem": "Laudo sem exame ou diagnóstico identificado"})
    return conflitos


def requer_auditoria(state: WorkflowTriagemState) -> bool:
    conflitos = state.get("conflitos_detectados")
    return bool(avaliar_conflitos_clinicos(state) if conflitos is None else conflitos)
