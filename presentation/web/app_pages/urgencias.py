import streamlit as st

from presentation.web.components.layout import cabecalho
from presentation.web.views.fila_urgencias import renderizar_fila_urgencias
from presentation.web.views.fila_urgencias_assincrona import renderizar_urgencias_assincronas

cabecalho("Urgências", "Acompanhe os documentos classificados como urgentes e seus encaminhamentos.")
sincrona, assincrona = st.tabs(["Triagem", "Fila assíncrona"], key="abas_urgencias", on_change="rerun")
if sincrona.open:
    with sincrona:
        renderizar_fila_urgencias(mostrar_cabecalho=False)
if assincrona.open:
    with assincrona:
        renderizar_urgencias_assincronas()
