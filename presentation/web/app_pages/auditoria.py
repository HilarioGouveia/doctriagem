import streamlit as st

from presentation.web.components.layout import cabecalho
from presentation.web.views.auditoria import renderizar_painel_auditoria
from presentation.web.views.auditoria_assincrona import renderizar_revisoes_assincronas

cabecalho("Revisão humana", "Compare o documento original com os dados extraídos e registre sua decisão.")
sincrona, assincrona = st.tabs(["Triagem", "Fila assíncrona"], key="abas_revisao", on_change="rerun")
if sincrona.open:
    with sincrona:
        renderizar_painel_auditoria(mostrar_cabecalho=False)
if assincrona.open:
    with assincrona:
        renderizar_revisoes_assincronas()
