"""Estado e ações do índice documental."""
import requests
import streamlit as st

from presentation.web import api_client


def exibir_indexacao_triagem(doc):
    armazenamento = doc.get("armazenamento_oci") or {}
    with st.container(border=True):
        st.markdown(":material/manage_search: **Indexação para RAG**")
        if armazenamento.get("status_backup") != "sucesso":
            st.caption("Aguardando confirmação do armazenamento.")
            return
        if not doc.get("execucao_id"):
            st.caption("Indexação indisponível para esta execução.")
            return
        parametros = {"documento_id": doc["documento_id"], "execucao_id": doc["execucao_id"]}
        try:
            dados = api_client.consultar("rag/indice", params=parametros, timeout=(0.5, 1.5))
            estado = dados.get("estado") if isinstance(dados, dict) else None
        except requests.RequestException:
            estado = None
        if estado == "indexado":
            st.success(f'{dados["quantidade_trechos"]} trecho(s) disponível(is) para busca.')
            fonte = "Campos extraídos" if dados["fonte"] == "campos_extraidos" else "Texto do original"
            horario = dados["indexado_em"][:19].replace("T", " ")
            st.caption(f'{fonte} · {dados["versao_indice"]} · {horario} UTC')
            if dados.get("modelo_semantico"):
                st.caption(f'Busca semântica disponível com {dados["modelo_semantico"]}.')
            else:
                st.caption("Busca por termos disponível. Reindexe com o modelo local ativo para incluir a busca semântica.")
        elif estado in {"na_fila", "indexando"}:
            st.info("Na fila para indexação." if estado == "na_fila" else "Indexando documento.")
            st.button("Atualizar estado da indexação")
        elif estado in {"falha", "interrompido"}:
            st.warning("A indexação falhou ou foi interrompida.")
        elif estado == "nao_indexado":
            st.caption("Documento ainda sem índice.")
        else:
            st.warning("Não foi possível consultar a indexação.")
            st.button("Atualizar estado da indexação")

        caminho = armazenamento.get("caminho_objeto")
        acoes = {
            "indexado": "Reindexar documento", "nao_indexado": "Indexar documento",
            "falha": "Tentar indexar novamente", "interrompido": "Tentar indexar novamente",
        }
        if caminho and estado in acoes and st.button(acoes[estado]):
            try:
                api_client.enviar("rag/indice", {**parametros, "caminho_relatorio": caminho})
            except requests.RequestException:
                st.warning("Não foi possível agendar a indexação. Atualize o estado antes de tentar novamente.")
            else:
                st.rerun()
