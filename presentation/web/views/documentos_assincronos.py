"""Consulta dos documentos que entraram na fila assíncrona."""
import requests
import streamlit as st

from presentation.web.components.documentos import nome_perfil

from presentation.web import api_client
from presentation.web.components.documentos import ESTADOS_INGESTAO
from presentation.web.components.layout import estado_vazio


def renderizar_documentos_assincronos():
    st.page_link("app_pages/ingestao.py", label="Enviar documentos", icon=":material/add_circle:")
    busca_col, estado_col, origem_col = st.columns([2, 1, 1])
    busca = busca_col.text_input("Buscar arquivo, paciente, número da nota ou ID", max_chars=200)
    estado = estado_col.selectbox(
        "Estado", [None, *ESTADOS_INGESTAO],
        format_func=lambda valor: ESTADOS_INGESTAO.get(valor, "Todos"),
    )
    origens = {None: "Todas", "individual": "Individual", "lote": "Em lote"}
    origem = origem_col.selectbox("Origem", list(origens), format_func=origens.get)

    filtros = (busca.strip(), estado, origem)
    anteriores, offset = st.session_state.get("pagina_catalogo_assincrono", (None, 0))
    if anteriores != filtros:
        offset = 0
    limite = 25
    parametros = {"busca": filtros[0], "offset": offset, "limite": limite}
    if estado:
        parametros["estado"] = estado
    if origem:
        parametros["origem"] = origem
    try:
        pagina = api_client.consultar_ingestao("documentos", params=parametros)
    except (requests.RequestException, ValueError):
        st.error("Não foi possível consultar o catálogo assíncrono. Verifique a API e o PostgreSQL.")
        return

    if offset or pagina["tem_mais"]:
        anterior, seguinte = st.columns(2)
        if anterior.button("Página anterior", disabled=offset == 0):
            st.session_state.pagina_catalogo_assincrono = (filtros, max(0, offset - limite))
            st.rerun()
        if seguinte.button("Próxima página", disabled=not pagina["tem_mais"]):
            st.session_state.pagina_catalogo_assincrono = (filtros, offset + limite)
            st.rerun()

    documentos = {doc["execucao_id"]: doc for doc in pagina["documentos"]}
    if not documentos:
        estado_vazio("Nenhum documento encontrado", "Ajuste os filtros ou envie um documento.")
        return

    st.dataframe([
        {
            "Arquivo": doc["nome_arquivo"],
            "Paciente / nº da nota": doc["paciente"] or doc.get("numero_nota") or "Não identificado",
            "Perfil": nome_perfil(doc),
            "Tipo": doc["tipo_documento"] or "Não identificado",
            "Estado": ESTADOS_INGESTAO[doc["estado"]],
            "Origem": "Lote" if doc["lote_id"] else "Individual",
        }
        for doc in documentos.values()
    ], hide_index=True)
    execucao = st.selectbox(
        "Execução para consulta", list(documentos),
        format_func=lambda item: f"{documentos[item]['nome_arquivo']} · {item[:8]}",
    )
    if st.button("Abrir execução", icon=":material/visibility:"):
        st.session_state.ingestao_consulta_direta = ("Execução", execucao)
        st.switch_page("app_pages/ingestao.py")
