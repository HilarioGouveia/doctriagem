"""Resumo das execuções assíncronas na Central de triagem."""
import requests
import streamlit as st

from presentation.web import api_client
from presentation.web.components.documentos import ESTADOS_INGESTAO
from presentation.web.components.layout import indicadores


def renderizar_central_assincrona():
    with st.container(horizontal=True):
        st.page_link("app_pages/ingestao.py", label="Enviar documentos", icon=":material/add_circle:")
        if st.button("Consultar documentos", icon=":material/description:"):
            st.session_state.abas_documentos = "Envios assíncronos"
            st.switch_page("app_pages/documentos.py")
        if st.button("Acompanhar filas", icon=":material/view_kanban:"):
            st.session_state.abas_filas = "Fila assíncrona"
            st.switch_page("app_pages/filas.py")
        if st.button("Abrir revisão humana", icon=":material/fact_check:"):
            st.session_state.abas_revisao = "Fila assíncrona"
            st.switch_page("app_pages/auditoria.py")
        if st.button("Abrir alta prioridade", icon=":material/emergency:"):
            st.session_state.abas_urgencias = "Fila assíncrona"
            st.switch_page("app_pages/urgencias.py")

    try:
        resumo = api_client.consultar_ingestao("resumo")
    except (requests.RequestException, ValueError):
        st.error("Não foi possível consultar a Central assíncrona. Verifique a API e o PostgreSQL.")
        return

    contagens = resumo["por_estado"]
    indicadores([
        ("Documentos recebidos", sum(contagens.values())),
        *[(ESTADOS_INGESTAO[estado], contagens.get(estado, 0))
          for estado in ("pendente", "processando", "aguardando_revisao")],
    ])
    st.caption(
        f"Concluídos: {contagens.get('concluida', 0)} · Falhas de processamento: {contagens.get('falhou', 0)}"
    )

    lotes = {lote["lote_id"]: lote for lote in resumo["lotes_recentes"]}
    if not lotes:
        return
    with st.container(border=True):
        st.subheader("Lotes recentes", icon=":material/folder_open:")
        st.dataframe([
            {"Lote": lote_id, "Recebido em": lote["criado_em"], "Documentos": lote["documentos"]}
            for lote_id, lote in lotes.items()
        ], hide_index=True)
        selecionado = st.selectbox("Lote para acompanhar", list(lotes))
        if st.button("Abrir lote", icon=":material/visibility:"):
            st.session_state.ingestao_consulta_direta = ("Lote", selecionado)
            st.switch_page("app_pages/ingestao.py")
