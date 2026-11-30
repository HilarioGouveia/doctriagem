from application.workflows.politica import POLITICA_CLINICA_V1, PoliticaTriagem
from application.workflows.rules import avaliar_conflitos_clinicos, requer_auditoria
from domain.ports.llm_port import LLMPort
from domain.exceptions import FalhaExtracaoIA
from application.workflows.state import WorkflowTriagemState


class TriagemNodes:
    def __init__(self, llm_adapter: LLMPort, politica: PoliticaTriagem = POLITICA_CLINICA_V1):
        self.llm_adapter = llm_adapter
        self.politica = politica

    def no_extracao_multimodal(self, state: WorkflowTriagemState) -> WorkflowTriagemState:
        """Invoca o adaptador de IA para classificar e extrair entidades clínicas."""
        try:
            resultado = self.llm_adapter.processar_documento(
                conteudo=state["conteudo"], tipo_arquivo=state["tipo_arquivo"]
            )
        except FalhaExtracaoIA as exc:
            return {
                "dados_llm": {}, "score_confianca": 0.0, "achado_critico": False,
                "erro_extracao": {"codigo": exc.codigo, "mensagem": str(exc)},
                "conflitos_detectados": [{"codigo": exc.codigo, "mensagem": str(exc)}],
            }
        extracao: WorkflowTriagemState = {
            "dados_llm": resultado,
            "score_confianca": resultado.get("score_confianca", 0.0),
            "achado_critico": resultado.get("achado_critico", False),
            "erro_extracao": None,
        }

        extracao["conflitos_detectados"] = avaliar_conflitos_clinicos(extracao, self.politica)
        return extracao

    def no_avaliar_urgencia(self, state: WorkflowTriagemState) -> WorkflowTriagemState:
        """Processa casos com achados clínicos críticos de alta gravidade."""
        
        paciente_dict = state["dados_llm"].get("paciente") or {}
        paciente_nome = paciente_dict.get("nome") or "Paciente não identificado"
 
        diagnostico = state["dados_llm"].get("diagnostico_principal") or "Condição Crítica"
        
        pendencia = self.no_encaminhar_auditoria(state) if requer_auditoria(state) else None
        return {
            "requer_auditoria_humana": pendencia is not None,
            "destino_principal": "Fila_Emergencia_Medica",
            "justificativa_roteamento": f"Achado crítico de alta gravidade ({diagnostico}) detectado." + (" " + pendencia["justificativa_roteamento"] if pendencia else ""),
            "notificacao_gerada": {
                "canal": "Alerta_Plantao_Medico",
                "mensagem": f"ALERTA URGENTE: Diagnóstico crítico de {diagnostico} para paciente {paciente_nome}."
            },
            # A pendência também avisa a auditoria, sem substituir o alerta ao plantão.
            "notificacoes_adicionais": [pendencia["notificacao_gerada"]] if pendencia and pendencia.get("notificacao_gerada") else [],
            "pasta_oci_sugerida": pendencia["pasta_oci_sugerida"] if pendencia else "processados/urgentes"
        }

    def no_rotear_padrao(self, state: WorkflowTriagemState) -> WorkflowTriagemState:
        """Direciona casos de rotina ou prioritários sem inconsistências graves."""
        tipo_doc = state["dados_llm"].get("tipo_documento", "")
        
        # Mapeamento do setor de destino conforme categoria documental
        if "receit" in tipo_doc.lower():
            destino = "Farmacia_Hospitalar"
        elif "guia" in tipo_doc.lower() or "autoriz" in tipo_doc.lower():
            destino = "Auditoria_de_Autorizacoes"
        else:
            destino = "Prontuario_Eletronico_Paciente"

        prioridade = state["dados_llm"].get("nivel_prioridade", "Rotina")

        return {
            "requer_auditoria_humana": False,
            "destino_principal": destino,
            "justificativa_roteamento": f"Documento classificado como {tipo_doc} validado com alta confiabilidade.",
            "notificacao_gerada": None,
            "pasta_oci_sugerida": f"processados/{prioridade.lower()}"
        }


    def no_encaminhar_auditoria(self, state: WorkflowTriagemState) -> WorkflowTriagemState:
        """Roteamento de contingência para Human-in-the-Loop com justificativa analítica."""
        if state.get("erro_extracao"):
            return {
                "requer_auditoria_humana": True,
                "destino_principal": "Fila_Revisao_Humana",
                "justificativa_roteamento": "Extração não realizada: " + state["erro_extracao"]["mensagem"] + " Documento retido para revisão humana.",
                "notificacao_gerada": None,
                "pasta_oci_sugerida": "auditoria_humana",
            }
        conflitos = state.get("conflitos_detectados")
        if conflitos is None:
            conflitos = avaliar_conflitos_clinicos(state, self.politica)
        motivos = [item["mensagem"] for item in conflitos] or ["Inconsistência cadastral ou ambiguidade documental"]
        justificativa = "Documento retido para auditoria humana: " + "; ".join(motivos) + "."

        return {
            "requer_auditoria_humana": True,
            "destino_principal": "Fila_Revisao_Humana",
            "justificativa_roteamento": justificativa,
            "notificacao_gerada": {
                "canal": "Email_Auditoria",
                "mensagem": f"DOCUMENTO PENDENTE: Documento {state['documento_id']} retido. Motivo: {'; '.join(motivos)}."
            },
            "pasta_oci_sugerida": "auditoria_humana"
        }
