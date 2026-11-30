"""Envio e acompanhamento de documentos na fila PostgreSQL."""
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from uuid import UUID, uuid4

import requests
import streamlit as st

from infrastructure.adapters.presentation_llm_adapter import comunicado_demo_prazo
from presentation.web import api_client
from presentation.web.components.canais_origem import nome_canal_origem, selecionar_canal_origem
from presentation.web.components.documentos import ESTADOS_INGESTAO as ESTADOS
from presentation.web.components.layout import cabecalho
from presentation.web.components.original_assincrono import exibir_original_assincrono
from presentation.web.components.resultado_assincrono import exibir_resultado_assincrono

FORMATOS = ["pdf", "jpg", "jpeg", "png", "txt", "json"]
AMOSTRAS = {
    "clinico": {"rotina.txt": "Rotina", "urgencia.txt": "Urgência", "revisao.txt": "Revisão humana"},
    "geral": {"comunicado.txt": "Comunicado interno", "comunicado_prazo.txt": "Comunicado com prazo",
              "comunicado_interrupcao.txt": "Comunicado de interrupção"},
    "fiscal": {"nota_fiscal.txt": "Total consistente", "nota_fiscal_divergente.txt": "Total divergente",
               "nfe_ficticia.xml": "NF-e em XML", "nfe_ficticia_chave.xml": "NF-e com chave em XML",
               "nota_fiscal_chave.txt": "A mesma NF-e em TXT"},
}


def enviar_arquivos(arquivos, em_lote, perfil, canal_origem):
    assinatura = (em_lote, perfil, canal_origem, tuple(
        (arquivo.name, sha256(arquivo.getbuffer()).digest()) for arquivo in arquivos
    ))
    envio = st.session_state.get("ingestao_envio")
    if not envio or envio["assinatura"] != assinatura:
        envio = {
            "assinatura": assinatura,
            "lote_id": None,
            "documentos": [
                {"nome": arquivo.name, "documento_id": str(uuid4()), "execucao_id": None}
                for arquivo in arquivos
            ],
        }
        st.session_state.ingestao_envio = envio

    if em_lote and not envio["lote_id"]:
        try:
            envio["lote_id"] = api_client.enviar_ingestao("lotes")["lote_id"]
        except (requests.RequestException, ValueError, KeyError):
            st.error("Não foi possível abrir o lote. Verifique a API e a configuração do PostgreSQL.")
            return

    for arquivo, documento in zip(arquivos, envio["documentos"]):
        if documento["execucao_id"]:
            continue
        dados = {"perfil_dominio": perfil, "documento_id": documento["documento_id"], "canal_origem": canal_origem}
        if envio["lote_id"]:
            dados["lote_id"] = envio["lote_id"]
        try:
            resposta = api_client.enviar_ingestao(
                "documentos", data=dados,
                files={"arquivo": (arquivo.name, arquivo.getvalue(), arquivo.type)},
            )
            documento["execucao_id"] = resposta["execucao_id"]
        except (requests.RequestException, ValueError, KeyError):
            # O mesmo UUID permite confirmar o envio mesmo se a API aceitou antes do timeout.
            continue

    if any(not doc["execucao_id"] for doc in envio["documentos"]):
        st.warning("Há arquivos sem confirmação. Reenvie a mesma seleção para retomar.")
    else:
        st.success("Envio registrado na fila.")


def exibir_recibos(envio):
    if not envio:
        return
    if envio["lote_id"]:
        st.text(f"Lote: {envio['lote_id']}")
    st.dataframe(
        [
            {"Arquivo": doc["nome"], "Execução": doc["execucao_id"] or "Aguardando confirmação"}
            for doc in envio["documentos"]
        ],
        hide_index=True,
    )


def consultar(tipo, identificador):
    try:
        identificador = UUID(identificador.strip())
    except ValueError:
        st.error("Informe um ID válido de execução ou lote.")
        return None
    try:
        caminho = "lotes" if tipo == "Lote" else "execucoes"
        return api_client.consultar_ingestao(f"{caminho}/{identificador}")
    except requests.HTTPError as exc:
        if exc.response is not None and exc.response.status_code == 404:
            st.error("Registro não encontrado.")
        else:
            st.error("Não foi possível consultar o registro. Verifique a API e tente novamente.")
    except (requests.RequestException, ValueError):
        st.error("Não foi possível consultar o registro. Verifique a API e tente novamente.")
    return None


def escolher_perfil():
    try:
        perfis = api_client.consultar_ingestao("perfis")
    except (requests.RequestException, ValueError):
        st.error("Não foi possível consultar os perfis de triagem.")
        return None
    if not perfis:
        st.info("Nenhum perfil de triagem está disponível.")
        return None
    nomes = {perfil["id"]: f"{perfil['nome']} · versão {perfil['versao']}" for perfil in perfis}
    return st.selectbox("Perfil de triagem", list(nomes), format_func=nomes.get)


def exibir_amostras(perfil):
    amostras = AMOSTRAS.get(perfil)
    if not amostras:
        return
    pasta = Path(__file__).resolve().parents[3] / "presentation_examples"
    with st.expander("Amostras fictícias do perfil"):
        with st.container(horizontal=True):
            for arquivo, rotulo in amostras.items():
                conteudo = (comunicado_demo_prazo().encode("utf-8") if arquivo == "comunicado_prazo.txt"
                            else (pasta / arquivo).read_bytes())
                st.download_button(
                    rotulo, conteudo, file_name=arquivo,
                    mime="application/xml" if arquivo.endswith(".xml") else "text/plain",
                    on_click="ignore", icon=":material/download:",
                )


def abrir_consulta(tipo, identificador):
    status = consultar(tipo, identificador)
    if status is not None:
        st.session_state.ingestao_consultar_por = tipo
        st.session_state.ingestao_consulta = (tipo, status)


def selecionar_lote():
    limite = 25
    offset = st.session_state.get("ingestao_historico_lotes_offset", 0)
    try:
        pagina = api_client.consultar_ingestao("lotes", params={"offset": offset, "limite": limite})
    except (requests.RequestException, ValueError):
        st.warning("Não foi possível carregar o histórico de lotes. Você pode consultar pelo ID.")
        return None

    lotes = {lote["lote_id"]: lote for lote in pagina["lotes"]}

    def rotulo(lote_id):
        lote = lotes[lote_id]
        horario = datetime.fromisoformat(lote["criado_em"]).astimezone(timezone.utc)
        return f"{horario:%d/%m/%Y %H:%M} UTC · {lote['documentos']} doc. · {lote_id[:8]}"

    if not lotes:
        st.info("Nenhum lote nesta página." if offset else "Nenhum lote registrado.")
    if offset or pagina["tem_mais"]:
        anterior, seguinte = st.columns(2)
        if anterior.button("Lotes mais novos", disabled=offset == 0):
            st.session_state.ingestao_historico_lotes_offset = max(0, offset - limite)
            st.rerun()
        if seguinte.button("Lotes mais antigos", disabled=not pagina["tem_mais"]):
            st.session_state.ingestao_historico_lotes_offset = offset + limite
            st.rerun()
    if lotes:
        return st.selectbox("Histórico de lotes", list(lotes), index=None, format_func=rotulo)
    return None


def exibir_lote(status):
    lote_id = status["lote_id"]
    st.text(f"Lote: {lote_id}")
    contagens = status["por_estado"]
    total = sum(contagens.values())
    finalizados = contagens.get("concluida", 0) + contagens.get("falhou", 0)
    st.metric("Documentos registrados", total)
    if total:
        st.progress(finalizados / total, text=f"{finalizados} de {total} execuções finalizadas")
        st.table([
            {"Estado": ESTADOS[estado], "Documentos": contagens[estado]}
            for estado in ESTADOS if estado in contagens
        ])
    st.button("Atualizar este lote", on_click=abrir_consulta, args=("Lote", lote_id))

    busca = st.text_input("Buscar no lote", max_chars=200, placeholder="Nome do arquivo ou ID").strip()
    estado = st.selectbox("Estado do documento", [None, *ESTADOS], format_func=lambda item: ESTADOS.get(item, "Todos"))
    chave = (lote_id, estado, busca)
    pagina_salva, offset = st.session_state.get("ingestao_pagina_lote", (None, 0))
    if pagina_salva != chave:
        offset = 0
        st.session_state.ingestao_pagina_lote = (chave, offset)
    limite = 25
    parametros = {"offset": offset, "limite": limite}
    if estado:
        parametros["estado"] = estado
    if busca:
        parametros["busca"] = busca
    try:
        pagina = api_client.consultar_ingestao(f"lotes/{lote_id}/documentos", params=parametros)
    except (requests.RequestException, ValueError):
        st.error("Não foi possível carregar os documentos do lote.")
        return

    if offset or pagina["tem_mais"]:
        anterior, seguinte = st.columns(2)
        if anterior.button("Página anterior", disabled=offset == 0):
            st.session_state.ingestao_pagina_lote = (chave, max(0, offset - limite))
            st.rerun()
        if seguinte.button("Próxima página", disabled=not pagina["tem_mais"]):
            st.session_state.ingestao_pagina_lote = (chave, offset + limite)
            st.rerun()

    documentos = {doc["execucao_id"]: doc for doc in pagina["documentos"]}
    if not documentos:
        st.info("Nenhum documento encontrado para este filtro.")
        return
    st.dataframe([
        {"Arquivo": doc["nome_arquivo"], "Canal de origem": nome_canal_origem(doc.get("canal_origem")),
         "Estado": ESTADOS[doc["estado"]], "Tentativas": doc["tentativas"]}
        for doc in documentos.values()
    ], hide_index=True)
    selecionada = st.selectbox(
        "Execução do lote", list(documentos),
        format_func=lambda item: f"{documentos[item]['nome_arquivo']} · {item[:8]}",
    )
    st.button("Abrir execução", on_click=abrir_consulta, args=("Execução", selecionada))


def exibir_execucao(status):
    execucao_id = status["execucao_id"]
    if nome_arquivo := status.get("nome_arquivo"):
        st.text(f"Arquivo: {nome_arquivo}")
    st.text(f"Canal de origem: {nome_canal_origem(status.get('canal_origem'))}")
    st.text(f"Execução: {execucao_id}")
    if anterior := status.get("reprocessamento_de"):
        st.text(f"Reprocessamento de: {anterior}")
    if lote_id := status.get("lote_id"):
        st.button("Voltar ao lote", on_click=abrir_consulta, args=("Lote", lote_id))
    st.write("**Estado:**", ESTADOS.get(status["estado"], status["estado"]))
    st.write("**Tentativas:**", status["tentativas"])
    if erro := status.get("erro"):
        st.warning(erro.get("mensagem") or erro.get("codigo", "Falha no processamento."))
    if resultado := status.get("resultado"):
        exibir_resultado_assincrono(resultado)
    original = st.expander("Documento original", key=f"original_{execucao_id}", on_change="rerun")
    if original.open:
        with original:
            exibir_original_assincrono(execucao_id, nome_arquivo)
    if status["estado"] == "aguardando_revisao" and st.button("Abrir revisão", icon=":material/fact_check:"):
        st.session_state.abas_revisao = "Fila assíncrona"
        st.session_state.revisao_execucao_direta = execucao_id
        st.switch_page("app_pages/auditoria.py")
    if st.button("Atualizar esta execução"):
        atualizada = consultar("Execução", execucao_id)
        if atualizada is not None:
            st.session_state.ingestao_consulta = ("Execução", atualizada)
            st.rerun()
    if status["estado"] != "falhou":
        return
    reprocessamento = status.get("reprocessamento_id")
    rotulo = "Abrir reprocessamento" if reprocessamento else "Reprocessar documento"
    if st.button(rotulo, type="primary", icon=":material/replay:"):
        try:
            if not reprocessamento:
                resposta = api_client.enviar_ingestao(f"execucoes/{execucao_id}/reprocessar")
                reprocessamento = resposta["execucao_id"]
        except (requests.RequestException, ValueError, KeyError):
            st.error("Não foi possível confirmar o reprocessamento. Tente novamente.")
            return
        nova = consultar("Execução", reprocessamento)
        if nova is not None:
            st.session_state.ingestao_consulta = ("Execução", nova)
            st.rerun()


cabecalho("Ingestão assíncrona", "Envie documentos para a fila e acompanhe a execução.", "Documentos")
if consulta_direta := st.session_state.pop("ingestao_consulta_direta", None):
    st.session_state.ingestao_aba = "Acompanhar"
    abrir_consulta(*consulta_direta)
aba_envio, aba_status = st.tabs(["Enviar documentos", "Acompanhar"], key="ingestao_aba", on_change="rerun")
if aba_envio.open:
    with aba_envio:
        st.caption("Para testar com o worker em modo simulado, use os documentos fictícios de apresentação.")
        modo = st.radio("Tipo de envio", ["Individual", "Lote"], horizontal=True)
        perfil = escolher_perfil()
        canal_origem = selecionar_canal_origem(index=None)
        exibir_amostras(perfil)
        em_lote = modo == "Lote"
        st.session_state.setdefault("ingestao_selecao", 0)
        uploader_key = f"ingestao_arquivos_{modo}_{st.session_state.ingestao_selecao}"
        selecionados = st.file_uploader(
            "Documentos", type=[*FORMATOS, "xml"] if perfil == "fiscal" else FORMATOS,
            accept_multiple_files=em_lote, key=uploader_key
        )
        if st.button("Enviar para a fila", type="primary", disabled=perfil is None or canal_origem is None):
            if selecionados:
                with st.spinner("Registrando documentos…"):
                    enviar_arquivos(selecionados if em_lote else [selecionados], em_lote, perfil, canal_origem)
            else:
                st.warning("Selecione pelo menos um arquivo.")
        envio = st.session_state.get("ingestao_envio")
        exibir_recibos(envio)
        if envio and st.button("Novo envio"):
            del st.session_state.ingestao_envio
            st.session_state.ingestao_selecao += 1
            st.rerun()

if aba_status.open:
    with aba_status:
        envio = st.session_state.get("ingestao_envio") or {}
        tipo = st.radio("Consultar por", ["Execução", "Lote"], horizontal=True, key="ingestao_consultar_por")
        if tipo == "Lote":
            atalho = selecionar_lote()
        else:
            recentes = [doc["execucao_id"] for doc in envio.get("documentos", []) if doc["execucao_id"]]
            atalho = st.selectbox("Recebimentos recentes", recentes, index=None)
        identificador = st.text_input(f"ID {'do lote' if tipo == 'Lote' else 'da execução'}",
                                      help="Preencha para consultar outro recebimento.")
        if st.button("Consultar status"):
            st.session_state.ingestao_consulta = (tipo, consultar(tipo, identificador or atalho or ""))
        tipo_consultado, status = st.session_state.get("ingestao_consulta", (None, None))
        if status is not None and tipo_consultado == tipo:
            if tipo == "Lote":
                exibir_lote(status)
            else:
                exibir_execucao(status)
