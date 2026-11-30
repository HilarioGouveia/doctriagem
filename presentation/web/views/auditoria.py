"""Conferência lado a lado e homologação de pendências."""
from copy import deepcopy
import requests
import streamlit as st

from presentation.web import api_client
from presentation.web.components.pdf_viewer import renderizar_visualizador_documento
from presentation.web.components.layout import cabecalho, indicadores, estado_vazio
from presentation.web.components.documentos import chave_documento, rotulo_documento

from application.perfis_triagem import CLINICO_V1
from presentation.web.components.revisao import (
    campos_obrigatorios_preenchidos, editar_campos_perfil, formatar_valor_revisao, metadados_revisao, valores_originais,
)


def renderizar_painel_auditoria(*, mostrar_cabecalho=True):
    if mostrar_cabecalho:
        cabecalho("Revisão humana", "Compare o documento original com os dados extraídos e registre sua decisão.")
    if "aviso_auditoria" in st.session_state:
        st.success(st.session_state.pop("aviso_auditoria"))
    try:
        fila = api_client.consultar("filas/auditoria")
    except (requests.RequestException, ValueError):
        st.error("Não foi possível consultar as pendências. Tente atualizar os dados.")
        return
    indicadores([("Documentos pendentes", len(fila)), ("Falhas de extração", sum(bool(d.get("erro_extracao")) for d in fila))])
    st.caption("Revisão solicitada por dados incompletos, ambiguidade, falha de extração ou confiança abaixo do limiar do perfil.")
    if not fila:
        st.session_state.pop("confirmacao_auditoria", None)
        estado_vazio("Nenhum documento pendente", "As triagens que exigirem conferência aparecerão aqui.", ":material/fact_check:")
        return
    with st.container(border=True):
        st.subheader("Selecionar pendência", icon=":material/fact_check:")
        preferido = st.session_state.pop("documento_em_revisao", None)
        registros = {chave_documento(doc): doc for doc in fila}
        rotulos = {chave: rotulo_documento(doc) for chave, doc in registros.items()}
        ids = list(registros)
        preferido = next((chave_documento(d) for d in fila if chave_documento(d) == preferido or d["documento_id"] == preferido), preferido)
        if preferido in ids:
            st.session_state.auditoria_documento_id = preferido
        elif preferido:
            st.info("O documento selecionado já não está pendente. Consulte os registros documentais.")
        if st.session_state.get("auditoria_documento_id") not in ids:
            st.session_state.auditoria_documento_id = ids[0]
        selecionado = st.selectbox("Documento para revisão", ids, key="auditoria_documento_id", format_func=rotulos.get)
    doc = registros[selecionado]
    pendente = st.session_state.get("confirmacao_auditoria")
    if pendente and (pendente["original"] != doc or "campos_revisados" not in pendente["payload"]):
        del st.session_state.confirmacao_auditoria
        st.info("A pendência selecionada ou seus dados mudaram. Prepare a decisão novamente antes de confirmar.")
    resultado = doc.get("resultado_perfil") or {}
    try:
        metadados = metadados_revisao(
            resultado.get("perfil", CLINICO_V1.id), resultado.get("versao_perfil", CLINICO_V1.versao),
        )
    except (requests.RequestException, ValueError):
        st.error("Versão do perfil indisponível para revisão.")
        return
    destinos = metadados["destinos"]
    dados = resultado.get("campos_extraidos") or doc.get("dados_extraidos") or {}
    campos_originais = valores_originais(metadados, dados)
    origem = doc.get("armazenamento_oci", {}).get("caminho_objeto")
    esquerda, direita = st.columns(2, gap="large")
    with esquerda, st.container(border=True):
        st.subheader("Documento original", icon=":material/description:")
        st.warning(doc.get("decisao_roteamento", {}).get("justificativa_roteamento") or "Revisão necessária.")
        score = doc.get("classificacao", {}).get("score_confianca_classificacao", 0)
        if doc.get("erro_extracao"):
            st.error("Extração não realizada: " + doc["erro_extracao"]["mensagem"])
        else:
            st.write(f"Confiança da classificação: {score:.1%}")
        bruto = doc.get("armazenamento_oci", {}).get("caminho_documento_bruto")
        if bruto:
            try:
                resp = api_client.obter_original(bruto)
                mime = resp.headers.get("content-type", "")
                tipo = "PDF" if "pdf" in mime else "IMAGEM" if "image/" in mime else "TEXTO"
                renderizar_visualizador_documento(resp.content, tipo)
            except requests.RequestException:
                st.warning("Não foi possível carregar o original. Confira o documento antes de aprovar.")
        else:
            st.info("Este registro não possui referência ao original.")
        with st.expander("Extração completa"):
            st.json(doc)
    with direita, st.container(border=True):
        st.subheader("Validação profissional", icon=":material/edit_note:")
        st.caption("Preencha os campos e escolha a decisão. Você revisará um resumo antes de confirmar o envio.")
        with st.form(f"auditoria_{selecionado}"):
            campos_revisados = editar_campos_perfil(metadados, campos_originais)
            destino = st.selectbox("Destino após aprovação", list(destinos), format_func=destinos.get)
            parecer = st.text_area("Parecer do auditor", placeholder="Descreva a conferência e as correções.")
            tempo_revisao = st.number_input("Tempo gasto em revisão (minutos, opcional)", min_value=0, value=None, step=1)
            aprovar = st.form_submit_button("Aprovar e encaminhar", type="primary", icon=":material/check_circle:", width="stretch")
            rejeitar = st.form_submit_button("Rejeitar documento", icon=":material/block:", width="stretch")
        if aprovar or rejeitar:
            st.session_state.pop("confirmacao_auditoria", None)
            if not parecer.strip() or (aprovar and not campos_obrigatorios_preenchidos(metadados, campos_revisados)):
                st.error("Registre o parecer e preencha os campos exigidos para aprovar.")
                return
            if not origem:
                st.error("Registro sem caminho de origem. Não é possível homologar.")
                return
            payload = dict(documento_id=doc["documento_id"], origem_oci_path=origem, destino_aprovado=destino,
                           parecer_auditor=parecer.strip(), decisao="aprovar" if aprovar else "rejeitar")
            if tempo_revisao is not None:
                payload["tempo_revisao_minutos"] = tempo_revisao
            payload["campos_revisados"] = campos_revisados if aprovar else {}
            st.session_state.confirmacao_auditoria = {"payload": payload, "original": deepcopy(doc)}
        pendente = st.session_state.get("confirmacao_auditoria")
        if pendente:
            payload = pendente["payload"]
            st.subheader("Conferir decisão antes de salvar", icon=":material/rate_review:")
            st.write("**Documento:**", payload["documento_id"])
            st.write("**Decisão:**", "Aprovar e registrar destino" if payload["decisao"] == "aprovar" else "Rejeitar documento")
            alteracoes = []
            for campo in metadados["campos_revisao"]:
                chave = campo["id"]
                if chave not in payload["campos_revisados"]:
                    continue
                antes = formatar_valor_revisao(campo, campos_originais[chave])
                depois = formatar_valor_revisao(campo, payload["campos_revisados"][chave])
                if antes != depois:
                    alteracoes.append({"Campo": campo["rotulo"], "Registrado": antes, "Proposto": depois})
            if alteracoes:
                st.dataframe(alteracoes, hide_index=True, alt="Alterações propostas pelo auditor antes de salvar")
            else:
                st.caption("Nenhuma alteração nos campos editáveis.")
            if payload["decisao"] == "aprovar":
                st.write("**Destino proposto:**", destinos[payload["destino_aprovado"]])
                st.caption("Registrar destino não comprova entrega a um sistema externo.")
            st.write("**Parecer:**", payload["parecer_auditor"])
            st.caption("Este resumo contém os valores preparados. Se editar o formulário, escolha novamente a decisão para atualizar o resumo.")
            if st.button("Cancelar confirmação", key="cancelar_auditoria", width="stretch"):
                del st.session_state.confirmacao_auditoria
                st.rerun()
            if not st.button("Confirmar e salvar decisão", key="confirmar_auditoria", type="primary", width="stretch"):
                return
            try:
                with st.spinner("Salvando a decisão…"):
                    resposta = api_client.enviar("homologar", payload)
            except requests.HTTPError as exc:
                del st.session_state.confirmacao_auditoria
                if exc.response is not None and exc.response.status_code == 422:
                    st.error("Confira os campos e o destino informados antes de confirmar novamente.")
                else:
                    st.error("Não foi possível confirmar a decisão. Atualize a fila antes de tentar novamente.")
                return
            except (requests.RequestException, ValueError):
                del st.session_state.confirmacao_auditoria
                st.error("Não foi possível confirmar a decisão. Atualize a fila antes de tentar novamente.")
                return
            mensagem = f"Decisão salva em {resposta['caminho_novo_oci']}."
            if resposta.get("acompanhamento_fluxo_confirmado") is False:
                mensagem += " A atualização do quadro não foi confirmada; consulte as filas antes de reenviar."
            if resposta.get("notificacao_enviada") is False:
                mensagem += " O envio do alerta falhou."
            elif resposta.get("notificacao_enviada"):
                mensagem += " Notificador executado; consulte Integrações para verificar o modo de envio."
            st.session_state.aviso_auditoria = mensagem
            del st.session_state.confirmacao_auditoria
            st.rerun()
