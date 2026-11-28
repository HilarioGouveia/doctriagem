"""Lista operacional das execuções assíncronas."""
from datetime import datetime, timezone

import requests
import streamlit as st

from presentation.web import api_client
from presentation.web.components.documentos import ESTADOS_INGESTAO
from presentation.web.components.layout import estado_vazio, indicadores

ESTADOS_FILA = ("pendente", "processando", "aguardando_revisao", "falhou")


def horario_utc(valor):
    if not valor:
        return "—"
    return datetime.fromisoformat(valor).astimezone(timezone.utc).strftime("%d/%m/%Y %H:%M:%S")


def renderizar_filas_assincronas():
    st.button("Atualizar fila", icon=":material/refresh:")
    estado = st.radio("Estado da fila", ESTADOS_FILA, format_func=ESTADOS_INGESTAO.get, horizontal=True)
    busca = st.text_input("Buscar arquivo, paciente ou ID", max_chars=200)
    filtro = (estado, busca.strip())
    anterior, offset = st.session_state.get("pagina_fila_assincrona", (None, 0))
    if anterior != filtro:
        offset = 0
    limite = 25

    try:
        resumo = api_client.consultar_ingestao("resumo")
        pagina = api_client.consultar_ingestao("documentos", params={
            "estado": estado, "busca": filtro[1], "offset": offset, "limite": limite,
        })
    except (requests.RequestException, ValueError):
        st.error("Não foi possível consultar as filas assíncronas. Verifique a API e o PostgreSQL.")
        return

    indicadores([(ESTADOS_INGESTAO[chave], resumo["por_estado"].get(chave, 0)) for chave in ESTADOS_FILA])

    if offset or pagina["tem_mais"]:
        voltar, avancar = st.columns(2)
        if voltar.button("Página anterior", disabled=offset == 0):
            st.session_state.pagina_fila_assincrona = (filtro, max(0, offset - limite))
            st.rerun()
        if avancar.button("Próxima página", disabled=not pagina["tem_mais"]):
            st.session_state.pagina_fila_assincrona = (filtro, offset + limite)
            st.rerun()

    execucoes = {doc["execucao_id"]: doc for doc in pagina["documentos"]}
    if not execucoes:
        estado_vazio("Nenhuma execução encontrada", "Selecione outro estado ou ajuste a busca.")
        return

    linhas = []
    for doc in execucoes.values():
        linha = {
            "Arquivo": doc["nome_arquivo"],
            "Classe": "Em lote" if doc["classe_atendimento"] == "lote" else "Interativa",
            "Tentativas": doc["tentativas"],
        }
        if estado == "pendente":
            linha["Disponível a partir de (UTC)"] = horario_utc(doc["disponivel_em"])
        if estado == "processando":
            linha["Reserva até (UTC)"] = horario_utc(doc["reserva_expira_em"])
        linhas.append(linha)
    st.dataframe(linhas, hide_index=True)
    selecionada = st.selectbox(
        "Execução para abrir", list(execucoes),
        format_func=lambda item: f"{execucoes[item]['nome_arquivo']} · {item[:8]}",
    )
    if estado == "aguardando_revisao":
        if st.button("Abrir revisão", icon=":material/fact_check:"):
            st.session_state.abas_revisao = "Fila assíncrona"
            st.session_state.revisao_execucao_direta = selecionada
            st.switch_page("app_pages/auditoria.py")
    elif st.button("Abrir execução", icon=":material/visibility:"):
        st.session_state.ingestao_consulta_direta = ("Execução", selecionada)
        st.switch_page("app_pages/ingestao.py")
