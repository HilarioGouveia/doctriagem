"""Busca global de trechos com acesso à conferência do documento."""
import requests
import streamlit as st

from application.perfis_triagem import PERFIS_PUBLICADOS
from presentation.web import api_client


@st.dialog("Busca inteligente", width="large")
def abrir_busca_inteligente():
    with st.form("consulta_busca_inteligente", border=False):
        consulta = st.text_input(
            "O que você quer encontrar?", placeholder="Ex.: notas fiscais com valores divergentes",
            max_chars=1000,
        )
        coluna_perfil, coluna_periodo = st.columns(2)
        perfil = coluna_perfil.selectbox(
            "Perfil de triagem", [None, *PERFIS_PUBLICADOS],
            format_func=lambda chave: PERFIS_PUBLICADOS[chave].nome if chave else "Todos os perfis",
        )
        periodo = coluna_periodo.date_input("Período da triagem", value=(), format="DD/MM/YYYY")
        enviado = st.form_submit_button("Buscar", icon=":material/search:", type="primary")
    if enviado:
        st.session_state.pop("resultado_busca_inteligente", None)
        if not consulta.strip():
            st.warning("Digite o que deseja encontrar.")
            return
        if len(periodo) == 1:
            st.warning("Selecione o início e o fim do período.")
            return
        carga = {"consulta": consulta.strip(), "perfil": perfil}
        if periodo:
            carga.update(inicio=periodo[0].isoformat(), fim=periodo[1].isoformat())
        try:
            with st.spinner("Consultando os documentos indexados…"):
                st.session_state.resultado_busca_inteligente = api_client.enviar("rag/buscar-documentos", carga)
        except (requests.RequestException, ValueError):
            st.error("Não foi possível concluir a busca. Tente novamente.")
            return

    dados = st.session_state.get("resultado_busca_inteligente")
    if not dados:
        return
    total = dados["documentos_indexados"]
    if not total:
        st.info("Nenhum documento indexado corresponde aos filtros.")
        return
    if dados["semantica"] == "ativa":
        st.caption(f'Busca por termos em {total} execução(ões) · Busca semântica em {dados["cobertura_semantica"]}')
    elif dados["semantica"] == "indisponivel":
        st.info("O modelo semântico está indisponível. Exibindo a busca por termos.")
    elif dados["semantica"] == "sem_vetores":
        st.caption("Busca por termos. Abra um documento e reindexe para habilitar a busca semântica.")
    else:
        st.caption("Busca por termos.")
    if not dados["resultados"]:
        st.info("Nenhum trecho correspondente. Tente outros termos ou filtros.")
    for resultado in dados["resultados"]:
        with st.container(border=True):
            st.text(resultado["documento_id"])
            perfil = PERFIS_PUBLICADOS.get(resultado.get("perfil"))
            fonte = "Campos extraídos" if resultado["fonte"] == "campos_extraidos" else "Texto do original"
            detalhes = [perfil.nome if perfil else "Perfil não registrado", fonte, f'Trecho {resultado["numero_trecho"]}']
            st.caption(" · ".join(detalhes))
            st.text(resultado["trecho"], width="stretch")
            if st.button("Abrir documento", icon=":material/open_in_new:", key=f'busca-{resultado["execucao_id"]}'):
                st.session_state.documento_em_consulta = resultado["registro_id"]
                st.session_state.limpar_filtros_documentos = True
                st.session_state.abas_documentos = "Triagem"
                st.switch_page("app_pages/documentos.py")
