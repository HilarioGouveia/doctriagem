"""Visualização nativa do documento original."""
import base64
import importlib.util

import streamlit as st


def renderizar_visualizador_documento(conteudo, tipo_arquivo, altura=580, *, nome_arquivo=None, oferecer_download=True):
    if not conteudo:
        st.info("Documento original não disponível.")
        return
    tipo = tipo_arquivo.upper()
    if tipo in ("PDF", "IMAGEM", "IMAGE", "JPG", "JPEG", "PNG"):
        bruto = base64.b64decode(conteudo) if isinstance(conteudo, str) else bytes(conteudo)
        if tipo == "PDF":
            if importlib.util.find_spec("streamlit_pdf"):
                st.pdf(bruto, height=altura, alt="Documento original para conferência")
            else:
                st.info("Visualização PDF indisponível neste ambiente. Baixe o original para conferir.")
            if oferecer_download:
                st.download_button("Baixar documento original", bruto, nome_arquivo or "documento.pdf", "application/pdf")
        else:
            st.image(bruto, caption="Documento original", alt="Documento enviado", width="stretch")
    else:
        texto = conteudo if isinstance(conteudo, str) else conteudo.decode("utf-8-sig", errors="replace")
        linguagem = {"XML": "xml", "JSON": "json"}.get(tipo)
        st.code(texto, language=linguagem, wrap_lines=True)
