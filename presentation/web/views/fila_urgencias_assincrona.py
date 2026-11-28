"""Fila de alta prioridade das execuções persistidas no PostgreSQL."""
import requests
import streamlit as st

from presentation.web import api_client
from presentation.web.components.layout import estado_vazio, nome_destino


def renderizar_urgencias_assincronas():
    limite = 25
    offset = st.session_state.get("urgencias_assincronas_offset", 0)
    try:
        pagina = api_client.consultar_ingestao("urgencias", params={"offset": offset, "limite": limite})
    except (requests.RequestException, ValueError):
        st.error("Não foi possível consultar as urgências assíncronas. Verifique a API e o PostgreSQL.")
        return

    st.caption("Prioridade documental. Esta lista não confirma atendimento ou envio de alertas.")
    if offset or pagina["tem_mais"]:
        anterior, seguinte = st.columns(2)
        if anterior.button("Página anterior", disabled=offset == 0):
            st.session_state.urgencias_assincronas_offset = max(0, offset - limite)
            st.rerun()
        if seguinte.button("Próxima página", disabled=not pagina["tem_mais"]):
            st.session_state.urgencias_assincronas_offset = offset + limite
            st.rerun()

    if not pagina["casos"]:
        estado_vazio("Nenhum documento urgente", "As execuções de alta prioridade aparecerão nesta fila.", ":material/emergency:")
        return

    for caso in pagina["casos"]:
        execucao_id = caso["execucao_id"]
        with st.container(border=True):
            st.badge("Alta prioridade", color="red", icon=":material/emergency:")
            st.subheader(caso["paciente"] or caso["nome_arquivo"])
            st.caption(f"{caso['nome_arquivo']} · {caso['tipo_documento'] or 'Documento clínico'} · {execucao_id}")
            if caso["justificativa"]:
                st.write(caso["justificativa"])
            st.write("**Destino:**", nome_destino(caso["destino"]))
            if caso["estado"] == "aguardando_revisao":
                st.badge("Aguardando revisão humana", color="orange")
                if st.button("Abrir revisão humana", icon=":material/fact_check:", key=f"revisar_urgencia_{execucao_id}"):
                    st.session_state.abas_revisao = "Fila assíncrona"
                    st.session_state.revisao_execucao_direta = execucao_id
                    st.switch_page("app_pages/auditoria.py")
