"""Resumo da extração e da decisão humana de uma execução."""
import streamlit as st

from presentation.web.components.clinical_card import renderizar_resumo_clinico
from presentation.web.components.fiscal_card import exibir_fiscal
from presentation.web.components.resultado import exibir_campos_operacionais
from presentation.web.components.layout import nome_destino


def exibir_resultado_assincrono(resultado):
    st.subheader("Resultado da triagem")
    perfil = resultado.get("perfil")
    campos = resultado.get("campos_extraidos") or {}
    modos = {"deterministico": "Leitura direta do XML", "ia": "IA", "simulado": "Simulação"}
    if modo := modos.get(resultado.get("modo")):
        st.caption(f"Processamento: {modo}")
    if resultado.get("alta_prioridade"):
        st.badge("Alta prioridade", color="red")
    if destino := resultado.get("rota_destino"):
        st.write("**Destino sugerido pela triagem:**", nome_destino(destino))
    if justificativa := resultado.get("justificativa"):
        st.text(justificativa)
    if campos and perfil == "fiscal":
        exibir_fiscal(campos)
    elif campos and perfil == "clinico":
        renderizar_resumo_clinico(campos, {
            "tipo_documento": campos.get("tipo_documento") or "Documento clínico",
            "especialidade": campos.get("especialidade") or "Especialidade não informada",
            "nivel_prioridade": campos.get("nivel_prioridade") or "Não informada",
            "score_confianca_classificacao": campos.get("score_confianca"),
        })

    elif campos and perfil == "geral":
        exibir_campos_operacionais(campos)

    if revisao := resultado.get("revisao_humana"):
        st.subheader("Decisão da revisão humana")
        aprovada = revisao["decisao"] == "aprovar"
        st.badge("Aprovado" if aprovada else "Rejeitado", color="green" if aprovada else "red")
        st.write("**Parecer:**")
        st.text(revisao["parecer"])
        if aprovada:
            st.write("**Destino aprovado:**", nome_destino(revisao["destino"]))
            if perfil == "fiscal":
                exibir_fiscal(revisao)
            else:
                for campo, rotulo in (("paciente_nome", "Paciente"), ("crm", "CRM"),
                                       ("diagnostico", "Diagnóstico"), ("cid", "CID")):
                    if valor := revisao.get(campo):
                        st.write(f"**{rotulo}:**", valor)

    with st.expander("Dados estruturados"):
        st.json(resultado)
