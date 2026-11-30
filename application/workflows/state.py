from typing import TypedDict, Optional, Dict, Any, List


class WorkflowTriagemState(TypedDict, total=False):
    # Entradas
    documento_id: str
    tipo_arquivo: str
    conteudo: Any
    canal_origem: str

    # Processamento LLM / Multimodal
    dados_llm: Optional[Dict[str, Any]]
    score_confianca: float
    achado_critico: bool
    alta_prioridade: bool
    verificar_reenvio_fiscal: bool
    conflitos_detectados: List[Dict[str, str]]
    erro_extracao: Optional[Dict[str, str]]

    # Decisão de Roteamento
    requer_auditoria_humana: bool
    destino_principal: str
    justificativa_roteamento: str
    notificacao_gerada: Optional[Dict[str, str]]
    notificacoes_adicionais: List[Dict[str, str]]
    pasta_oci_sugerida: str
