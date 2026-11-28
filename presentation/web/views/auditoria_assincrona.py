"""Revisão das execuções assíncronas persistidas no PostgreSQL."""
from decimal import Decimal, ROUND_HALF_UP

import requests
import streamlit as st

from presentation.web import api_client
from presentation.web.components.layout import estado_vazio
from presentation.web.components.original_assincrono import exibir_original_assincrono
from presentation.web.views.auditoria import DESTINOS
from application.workflows.fiscal import DESTINO_FISCAL, cnpj_valido


def escolher_pendencia():
    limite = 25
    offset = st.session_state.get("revisao_assincrona_offset", 0)
    try:
        pagina = api_client.consultar_ingestao("revisoes", params={"offset": offset, "limite": limite})
    except (requests.RequestException, ValueError):
        st.error("Não foi possível consultar a fila assíncrona. Verifique a API e o PostgreSQL.")
        return None

    if offset or pagina["tem_mais"]:
        anterior, seguinte = st.columns(2)
        if anterior.button("Página anterior", disabled=offset == 0):
            st.session_state.revisao_assincrona_offset = max(0, offset - limite)
            st.rerun()
        if seguinte.button("Próxima página", disabled=not pagina["tem_mais"]):
            st.session_state.revisao_assincrona_offset = offset + limite
            st.rerun()

    pendencias = {item["execucao_id"]: item for item in pagina["pendencias"]}
    if not pendencias:
        estado_vazio("Nenhum documento pendente", "As execuções assíncronas que exigirem revisão aparecerão aqui.")
        return None

    def rotulo(execucao_id):
        item = pendencias[execucao_id]
        prioridade = "Alta prioridade · " if item["alta_prioridade"] else ""
        return f"{prioridade}{item['nome_arquivo']} · {execucao_id[:8]}"

    escolhido = st.selectbox(
        "Execução para revisão", list(pendencias), format_func=rotulo, key="execucao_revisao_assincrona",
    )
    return escolhido


def campos_revisao(campos, fiscal):
    if fiscal:
        centavos = campos.get("valor_total_centavos")
        numero = st.text_input("Número da nota", value=campos.get("numero_nota") or "")
        cnpj = st.text_input("CNPJ do emitente", value=campos.get("cnpj_emitente") or "")
        valor = st.number_input("Total da nota (R$)", min_value=0.0, step=0.01, format="%.2f",
                                value=centavos / 100 if centavos is not None else None)
        return {
            "numero_nota": numero,
            "cnpj_emitente": cnpj,
            "valor_total_centavos": int((Decimal(str(valor)) * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))
            if valor is not None else None,
        }
    return {
        "paciente_nome": st.text_input("Nome do paciente", value=(campos.get("paciente") or {}).get("nome") or ""),
        "crm": st.text_input("CRM / UF", value=(campos.get("medico_solicitante") or {}).get("crm") or ""),
        "diagnostico": st.text_input("Diagnóstico principal", value=campos.get("diagnostico_principal") or ""),
        "cid": st.text_input("CID-10", value=campos.get("cid_sugerido") or ""),
    }


def registrar_decisao(execucao_id, resultado, original_disponivel, perfil="clinico"):
    st.subheader("Validação profissional", icon=":material/edit_note:")
    if resultado.get("justificativa"):
        st.info(resultado["justificativa"])
    campos = resultado.get("campos_extraidos") or {}
    destino_sugerido = resultado.get("rota_destino")
    fiscal = perfil == "fiscal"
    destinos = {DESTINO_FISCAL: "Conferência fiscal"} if fiscal else DESTINOS
    opcoes = list(destinos)
    if fiscal and campos.get("itens"):
        with st.expander("Itens extraídos"):
            st.dataframe([
                {"Descrição": item["descricao"], "Total": item["valor_total_centavos"] / 100
                 if item["valor_total_centavos"] is not None else None}
                for item in campos["itens"]
            ], column_config={"Total": st.column_config.NumberColumn(format="R$ %.2f")}, hide_index=True)
    with st.form(f"revisao_assincrona_{execucao_id}"):
        revisao = campos_revisao(campos, fiscal)
        destino = st.selectbox(
            "Destino após aprovação", opcoes, format_func=destinos.get,
            index=opcoes.index(destino_sugerido) if destino_sugerido in destinos else 0 if len(opcoes) == 1 else None,
        )
        parecer = st.text_area("Parecer do auditor")
        confirmado = st.checkbox("Conferi as informações e confirmo a decisão.")
        aprovar = st.form_submit_button("Registrar aprovação", type="primary", disabled=not original_disponivel)
        rejeitar = st.form_submit_button("Registrar rejeição")

    if not (aprovar or rejeitar):
        return
    if not confirmado or not parecer.strip():
        st.error("Escreva o parecer e marque a confirmação para registrar a decisão.")
        return
    payload = {"decisao": "aprovar" if aprovar else "rejeitar", "parecer": parecer}
    if aprovar:
        if fiscal and not (revisao["numero_nota"].strip() and cnpj_valido(revisao["cnpj_emitente"])
                           and revisao["valor_total_centavos"] is not None and destino):
            st.error("Informe número, CNPJ válido, total e destino fiscal.")
            return
        if not fiscal and not (revisao["paciente_nome"].strip() and revisao["crm"].strip() and destino):
            st.error("Para aprovar, informe paciente, CRM e destino.")
            return
        payload.update(revisao, destino=destino)
    try:
        api_client.enviar_ingestao(f"execucoes/{execucao_id}/revisao", json=payload)
    except requests.HTTPError as exc:
        codigo = exc.response.status_code if exc.response is not None else None
        if codigo == 409:
            st.warning("Essa execução já saiu da fila. Atualize a página para consultar as pendências.")
        else:
            st.error("Não foi possível confirmar o registro da decisão.")
        return
    except (requests.RequestException, ValueError):
        st.error("Não foi possível confirmar o registro da decisão.")
        return
    st.session_state.aviso_revisao_assincrona = "Decisão registrada na execução."
    st.session_state.pop("revisao_execucao_direta", None)
    st.rerun()


def renderizar_revisoes_assincronas():
    if aviso := st.session_state.pop("aviso_revisao_assincrona", None):
        st.success(aviso)
    execucao_id = st.session_state.get("revisao_execucao_direta")
    if execucao_id:
        if st.button("Voltar às pendências", icon=":material/arrow_back:"):
            del st.session_state.revisao_execucao_direta
            st.rerun()
    else:
        execucao_id = escolher_pendencia()
    if not execucao_id:
        return
    try:
        execucao = api_client.consultar_ingestao(f"execucoes/{execucao_id}")
    except (requests.RequestException, ValueError):
        st.error("Não foi possível consultar a execução.")
        return
    if execucao["estado"] != "aguardando_revisao":
        st.info("Essa execução já saiu da fila de revisão.")
        return

    original, validacao = st.columns(2, gap="large")
    with original:
        st.subheader("Documento original", icon=":material/description:")
        original_disponivel = exibir_original_assincrono(execucao_id, execucao.get("nome_arquivo"))
    with validacao:
        registrar_decisao(execucao_id, execucao.get("resultado") or {}, original_disponivel, execucao.get("perfil", "clinico"))
