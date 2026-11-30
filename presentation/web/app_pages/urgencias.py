import streamlit as st

from presentation.web.components.layout import cabecalho
from presentation.web.views.fila_urgencias import renderizar_fila_alta_prioridade
from presentation.web.views.fila_urgencias_assincrona import renderizar_alta_prioridade_assincrona

cabecalho("Alta prioridade", "Acompanhe os documentos de alta prioridade e seus encaminhamentos.")
sincrona, assincrona = st.tabs(["Triagem", "Fila assíncrona"], key="abas_urgencias", on_change="rerun")
if sincrona.open:
    with sincrona:
        renderizar_fila_alta_prioridade()
if assincrona.open:
    with assincrona:
        renderizar_alta_prioridade_assincrona()
