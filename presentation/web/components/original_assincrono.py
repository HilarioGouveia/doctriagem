"""Conferência do original associado a uma execução assíncrona."""
import requests
import streamlit as st

from presentation.web import api_client
from presentation.web.components.pdf_viewer import renderizar_visualizador_documento


def exibir_original_assincrono(execucao_id, nome_arquivo=None):
    try:
        resposta = api_client.obter_original_ingestao(execucao_id)
    except requests.RequestException:
        st.warning("Não foi possível carregar o documento original.")
        return False

    mime = resposta.headers.get("content-type", "").split(";", 1)[0]
    tipo = "PDF" if mime == "application/pdf" else "IMAGEM" if mime.startswith("image/") else "TEXTO"
    try:
        renderizar_visualizador_documento(resposta.content, tipo, nome_arquivo=nome_arquivo)
    except (ValueError, st.errors.StreamlitAPIException):
        st.warning("A prévia deste arquivo está indisponível. Você pode baixar o original.")
        tipo = "ARQUIVO"
    if resposta.content and tipo != "PDF":
        st.download_button("Baixar documento original", resposta.content, nome_arquivo or "documento-original",
                           mime or "application/octet-stream", on_click="ignore")
    return bool(resposta.content)
