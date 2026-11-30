"""Fila de alta prioridade das execuções persistidas no PostgreSQL."""
import requests
import streamlit as st

from presentation.web import api_client
from application.perfis_triagem import PERFIS_PUBLICADOS
from presentation.web.components.documentos import nome_perfil
from presentation.web.components.layout import estado_vazio, nome_destino


def renderizar_alta_prioridade_assincrona():
    limite = 25
    perfis = {None: "Todos", **{perfil.id: perfil.nome for perfil in PERFIS_PUBLICADOS.values()}}
    perfil = st.selectbox("Perfil de triagem", list(perfis), format_func=perfis.get, key="perfil_prioridade_assincrona")
    anterior, offset = st.session_state.get("pagina_prioridade_assincrona", (None, 0))
    if anterior != perfil:
        offset = 0
    params = {"offset": offset, "limite": limite}
    if perfil:
        params["perfil"] = perfil
    try:
        pagina = api_client.consultar_ingestao("alta-prioridade", params=params)
    except (requests.RequestException, ValueError):
        st.error("Não foi possível consultar a fila assíncrona de alta prioridade. Verifique a API e o PostgreSQL.")
        return

    if offset or pagina["tem_mais"]:
        anterior, seguinte = st.columns(2)
        if anterior.button("Página anterior", disabled=offset == 0):
            st.session_state.pagina_prioridade_assincrona = (perfil, max(0, offset - limite))
            st.rerun()
        if seguinte.button("Próxima página", disabled=not pagina["tem_mais"]):
            st.session_state.pagina_prioridade_assincrona = (perfil, offset + limite)
            st.rerun()

    if not pagina["casos"]:
        estado_vazio("Nenhum documento de alta prioridade", "As execuções de alta prioridade aparecerão nesta fila.", ":material/emergency:")
        return

    for caso in pagina["casos"]:
        execucao_id = caso["execucao_id"]
        with st.container(border=True):
            st.badge("Alta prioridade", color="red", icon=":material/emergency:")
            st.subheader(caso["paciente"] or caso.get("referencia") or caso["nome_arquivo"])
            st.caption(f"{caso['nome_arquivo']} · {nome_perfil(caso)} · {caso['tipo_documento'] or 'Tipo não identificado'} · {execucao_id}")
            if caso["justificativa"]:
                st.write(caso["justificativa"])
            st.write("**Destino:**", nome_destino(caso["destino"]))
            if caso["estado"] == "aguardando_revisao":
                st.badge("Aguardando revisão humana", color="orange")
                if st.button("Abrir revisão humana", icon=":material/fact_check:", key=f"revisar_urgencia_{execucao_id}"):
                    st.session_state.abas_revisao = "Fila assíncrona"
                    st.session_state.revisao_execucao_direta = execucao_id
                    st.switch_page("app_pages/auditoria.py")
