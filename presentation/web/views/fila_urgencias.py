"""Fila de documentos de alta prioridade."""
import requests
import streamlit as st
from presentation.web import api_client
from presentation.web.components.clinical_card import renderizar_resumo_clinico
from presentation.web.components.documentos import chave_documento, nome_perfil, referencia_documento
from presentation.web.components.resultado import exibir_campos_perfil
from presentation.web.components.layout import indicadores, estado_vazio, nome_destino


def renderizar_fila_alta_prioridade():
    try:
        casos = api_client.consultar("filas/alta-prioridade")
    except (requests.RequestException, ValueError):
        st.error("Não foi possível consultar a fila de alta prioridade. Tente atualizar os dados.")
        return
    indicadores([("Documentos de alta prioridade", len(casos)), ("Exigem revisão", sum(bool(d.get("decisao_roteamento", {}).get("requer_auditoria_humana")) for d in casos))])
    if not casos:
        estado_vazio("Nenhum documento de alta prioridade", "Os documentos marcados com alta prioridade aparecem nesta fila.", ":material/emergency:")
        return
    with st.container(border=True):
        st.subheader("Pesquisar na fila", icon=":material/search:")
        esquerda, direita = st.columns(2)
        with esquerda:
            busca = st.text_input("Buscar por ID ou referência", placeholder="ID, nome ou título")
        with direita:
            perfil = st.selectbox("Perfil", ["Todos"] + sorted({nome_perfil(caso) for caso in casos}))
            revisao = st.selectbox("Revisão humana", ["Todos", "Exige revisão", "Sem revisão pendente"])
    encontrados = 0
    for caso in casos:
        if perfil != "Todos" and perfil != nome_perfil(caso):
            continue
        referencia = referencia_documento(caso)
        clinico = (caso.get("resultado_perfil") or {}).get("perfil", "clinico") == "clinico"
        decisao = caso.get("decisao_roteamento", {})
        exige_revisao = bool(decisao.get("requer_auditoria_humana"))
        if busca.casefold() not in (caso["documento_id"] + " " + referencia).casefold():
            continue
        if revisao == "Exige revisão" and not exige_revisao or revisao == "Sem revisão pendente" and exige_revisao:
            continue
        encontrados += 1
        with st.container(border=True):
            st.badge("Alta prioridade", color="red", icon=":material/emergency:")
            st.subheader(referencia or caso["documento_id"])
            st.caption(caso["documento_id"] + " · " + (caso.get("classificacao", {}).get("tipo_documento") or "Tipo não identificado"))
            st.error(decisao.get("justificativa_roteamento") or "Documento marcado com alta prioridade.")
            st.write("**Destino:**", nome_destino(decisao.get("destino_principal")))
            st.caption("Alerta gerado; entrega externa não comprovada." if decisao.get("notificacao_gerada") else "Sem alerta registrado.")
            if exige_revisao:
                st.badge("Revisão humana necessária", color="orange")
                registro = chave_documento(caso)
                if st.button("Abrir revisão humana", key=f"revisar_prioridade_{registro}", icon=":material/fact_check:"):
                    st.session_state.abas_revisao = "Triagem"
                    st.session_state.documento_em_revisao = registro
                    st.switch_page("app_pages/auditoria.py")
            with st.expander("Conferir dados extraídos", icon=":material/visibility:"):
                if caso.get("erro_extracao"):
                    st.error("Extração não realizada: " + caso["erro_extracao"]["mensagem"])
                elif not clinico:
                    exibir_campos_perfil(caso)
                else:
                    renderizar_resumo_clinico(caso.get("dados_extraidos", {}), caso.get("classificacao", {}))
            with st.expander("Dados estruturados", icon=":material/data_object:"):
                st.json(caso)
    if not encontrados:
        estado_vazio("Nenhum documento encontrado", "Ajuste os filtros para consultar a fila.", ":material/search_off:")
