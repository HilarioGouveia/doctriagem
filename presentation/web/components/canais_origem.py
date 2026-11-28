"""Seleção de canal de origem conforme a configuração da instalação."""
import streamlit as st

from config.settings import settings


def selecionar_canal_origem(rotulo="Canal de origem", *, index=0):
    canais = settings.DOCTRIAGEM_CANAIS_ORIGEM
    return st.selectbox(rotulo, list(canais), format_func=canais.get, index=index)


def nome_canal_origem(canal):
    return settings.DOCTRIAGEM_CANAIS_ORIGEM.get(canal, canal) if canal else "Não registrado"
