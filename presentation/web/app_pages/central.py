"""Visão operacional baseada exclusivamente nos registros persistidos."""
import requests
import streamlit as st
from application.use_cases.identidade_documento import tem_alta_prioridade
from presentation.web.api_client import consultar
from presentation.web.components.documentos import linhas_documentos
from presentation.web.components.layout import cabecalho

from presentation.web.views.central_assincrona import renderizar_central_assincrona

cabecalho("Central de triagem", "Documentos, prioridades e revisões em um só lugar.")
integracoes = st.session_state.get("integracoes") or {}
padrao = "Fila assíncrona" if integracoes.get("ingestao_assincrona_configurada") else "Triagem"
triagem, assincrona = st.tabs(["Triagem", "Fila assíncrona"], default=padrao, key="abas_central", on_change="rerun")
if assincrona.open:
    with assincrona:
        renderizar_central_assincrona()
if triagem.open:
    with triagem:
        with st.container(horizontal=True):
            st.page_link("app_pages/nova_triagem.py", label="Nova triagem", icon=":material/add_circle:")
            st.page_link("app_pages/documentos.py", label="Consultar documentos", icon=":material/description:")

        try:
            documentos = consultar("historico")
        except (requests.RequestException, ValueError):
            st.error("Não foi possível carregar os documentos. Confira a API e tente atualizar os dados.")
            st.stop()

        revisoes = sum(bool(d.get("decisao_roteamento", {}).get("requer_auditoria_humana")) for d in documentos)
        prioritarios = sum(tem_alta_prioridade(doc) for doc in documentos)
        falhas = sum(bool(d.get("erro_extracao")) for d in documentos)
        for coluna, (rotulo, valor) in zip(st.columns(4), [("Documentos armazenados", len(documentos)), ("Aguardando revisão", revisoes), ("Alta prioridade", prioritarios), ("Falhas de extração", falhas)]):
            coluna.metric(rotulo, valor, border=True, height="stretch")
        st.caption("Documentos de alta prioridade também podem exigir revisão humana.")

        if not documentos:
            with st.container(border=True):
                st.subheader("Tudo pronto para a primeira triagem", icon=":material/upload_file:")
                st.write("Envie um documento para começar a organizar o fluxo. Os registros salvos aparecerão aqui.")
                st.page_link("app_pages/nova_triagem.py", label="Enviar primeiro documento", icon=":material/arrow_forward:")
        else:
            with st.container(border=True):
                st.subheader("Documentos", icon=":material/description:")
                busca = st.text_input("Buscar por ID ou referência", placeholder="Digite o ID, nome ou título")
                linhas = linhas_documentos(documentos)
                linhas = [linha for linha in linhas if busca.casefold() in (linha["Documento"] + " " + linha["Referência"]).casefold()]
                if linhas:
                    st.dataframe(linhas, hide_index=True, alt="Documentos armazenados com prioridade, estado e destino")
                else:
                    st.info("Nenhum documento corresponde à busca.")
            with st.container(border=True):
                st.subheader("Atenção e acompanhamento", icon=":material/fact_check:")
                st.write(f"{revisoes} documento(s) exigem revisão humana. {falhas} registro(s) apresentam falha de extração.")
                st.page_link("app_pages/auditoria.py", label="Abrir revisão humana", icon=":material/arrow_forward:")

        with st.expander("Como funciona o fluxo", icon=":material/route:"):
            st.write("Ingestão → Extração → Classificação → Validação → Roteamento → Armazenamento. A validação pode solicitar revisão humana.")
            st.caption("O resultado apresenta a justificativa do encaminhamento. A confirmação de armazenamento e os alertas são informados separadamente.")
