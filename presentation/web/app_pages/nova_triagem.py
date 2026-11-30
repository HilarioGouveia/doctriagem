"""Ingestão e conferência de documentos para triagem."""
import base64
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from html import escape
from mimetypes import guess_type
from pathlib import Path
from uuid import uuid4

import requests
import streamlit as st

from application.perfis_triagem import CLINICO_V1, PERFIS_PUBLICADOS
from infrastructure.adapters.presentation_llm_adapter import comunicado_demo_prazo
from presentation.web.api_client import consultar, enviar, obter_original
from presentation.web.components.canais_origem import selecionar_canal_origem
from presentation.web.components.clinical_card import renderizar_classificacao, renderizar_dados_extraidos
from presentation.web.components.fiscal_card import exibir_fiscal
from presentation.web.components.indexacao import exibir_indexacao_triagem
from presentation.web.components.layout import cabecalho
from presentation.web.components.pdf_viewer import renderizar_visualizador_documento
from presentation.web.components.resultado import (
    exibir_armazenamento, exibir_campos_operacionais, exibir_campos_perfil,
    exibir_exportacao_resultado, exibir_roteamento, exibir_validacao, resumo_triagem,
)


SECOES = (
    ("ingestao", "Ingestão", ":material/upload_file:"),
    ("extracao", "Extração", ":material/text_snippet:"),
    ("classificacao", "Classificação", ":material/category:"),
    ("validacao", "Validação", ":material/fact_check:"),
    ("roteamento", "Roteamento", ":material/route:"),
    ("armazenamento", "Armazenamento", ":material/storage:"),
)
TIPOS = {"pdf": "PDF", "jpg": "IMAGEM", "jpeg": "IMAGEM", "png": "IMAGEM", "txt": "TEXTO", "json": "JSON"}


def reiniciar_triagem():
    st.session_state.resultado_triagem = None
    st.session_state.original_triagem = None
    st.session_state.pop("erro_triagem", None)
    st.session_state.rodada_triagem += 1
    st.session_state.novo_documento_id = f"DOC-{uuid4().hex[:12].upper()}"


def solicitar_triagem():
    st.session_state.enviar_triagem = True
    st.session_state.pop("erro_triagem", None)


def estados_triagem(doc, campo_erro, fase):
    estados = {chave: ("Aguardando triagem", "pendente") for chave, _, _ in SECOES}
    if fase:
        estados["ingestao"] = ("Enviando documento", "ativo")
        estados["roteamento"] = ("Aguardando decisão", "pendente")
        estados["armazenamento"] = ("Aguardando relatório", "pendente")
        if fase == "em_analise":
            estados.update(
                ingestao=("Original salvo", "sucesso"),
                extracao=("Análise em andamento", "ativo"),
                classificacao=("Análise em andamento", "ativo"),
            )
        return estados
    if doc is None:
        estados["ingestao"] = ("Aguardando documento", "pendente")
        if campo_erro == "resultado":
            estados["ingestao"] = ("Envio não confirmado", "atencao")
            estados["roteamento"] = ("Roteamento não confirmado", "atencao")
            estados["armazenamento"] = ("Armazenamento não confirmado", "atencao")
        elif campo_erro:
            estados["ingestao"] = ("Confira o envio", "erro")
        return estados

    armazenamento = doc.get("armazenamento_oci") or {}
    backup = armazenamento.get("status_backup")
    falha = bool(doc.get("erro_extracao"))
    decisao = doc.get("decisao_roteamento") or {}
    pendencias = (doc.get("resultado_perfil") or {}).get("conflitos_detectados")
    estados["ingestao"] = (("Original salvo", "sucesso") if armazenamento.get("caminho_documento_bruto")
                              else ("Original não confirmado", "atencao"))
    estados["extracao"] = ("Falha na extração", "erro") if falha else ("Dados extraídos", "sucesso")
    estados["classificacao"] = ("Não avaliada", "pendente") if falha else ("Classificação disponível", "sucesso")
    if decisao.get("requer_auditoria_humana"):
        estados["validacao"] = ("Revisão humana", "atencao")
    elif falha:
        estados["validacao"] = ("Não avaliada", "pendente")
    elif pendencias:
        estados["validacao"] = ("Confira as pendências", "atencao")
    elif "requer_auditoria_humana" in decisao:
        estados["validacao"] = ("Validação concluída", "sucesso")
    else:
        estados["validacao"] = ("Validação não confirmada", "atencao")

    if decisao.get("requer_auditoria_humana"):
        estados["roteamento"] = ("Revisão humana", "atencao")
    elif decisao.get("destino_principal"):
        estados["roteamento"] = ("Destino definido", "sucesso")
    else:
        estados["roteamento"] = ("Destino não confirmado", "atencao")

    if backup == "falha":
        estados["armazenamento"] = ("Relatório não salvo", "erro")
    elif backup == "sucesso" and armazenamento.get("caminho_documento_bruto"):
        estados["armazenamento"] = ("Original e relatório salvos", "sucesso")
    elif backup == "sucesso":
        estados["armazenamento"] = ("Relatório salvo", "atencao")
    else:
        estados["armazenamento"] = ("Relatório não confirmado", "atencao")
    return estados


def exibir_etapas(espaco, doc=None, campo=None, fase=None):
    estados = estados_triagem(doc, campo, fase)
    botoes = []
    for chave, rotulo, _ in SECOES:
        mensagem, tom = estados[chave]
        botoes.append(
            f'<div class="triagem-atalho triagem-atalho--{tom}">'
            f'<a href="#triagem-{chave}" target="_self" aria-describedby="estado-triagem-{chave}">{escape(rotulo)}</a>'
            f'<small id="estado-triagem-{chave}">{escape(mensagem)}</small></div>'
        )
    espaco.html('<nav class="triagem-atalhos" aria-label="Etapas da triagem">' + "".join(botoes) + "</nav>")


def enviar_com_progresso(payload, observar):
    with ThreadPoolExecutor(max_workers=1) as executor:
        envio = executor.submit(enviar, "", payload)
        while True:
            try:
                return envio.result(timeout=2)
            except TimeoutError:
                if envio.done():
                    return envio.result()
            try:
                progresso = consultar(
                    "progresso", timeout=(0.5, 1.5),
                    params={"documento_id": payload["documento_id"], "acompanhamento_id": payload["acompanhamento_id"]},
                )
            except requests.HTTPError as exc:
                if exc.response is not None and exc.response.status_code in {401, 403, 405}:
                    return envio.result()
                continue
            except (requests.RequestException, ValueError):
                return envio.result()
            if isinstance(progresso, dict) and progresso.get("etapa") in {
                "em_analise", "revisao_humana", "processados", "encaminhados",
            }:
                observar()
                return envio.result()


def mostrar_resultado_incerto(mensagem):
    st.warning(mensagem)
    st.page_link("app_pages/filas.py", label="Consultar filas de processamento", icon=":material/view_kanban:")
    st.page_link("app_pages/documentos.py", label="Consultar documentos clínicos", icon=":material/description:")


def tratar_erro_envio(status, tipo, doc_id):
    if status == 409:
        return "duplicado", "Este ID já está cadastrado. Consulte o original em Documentos para reprocessar, ou use um novo ID para outro documento."
    if status in (401, 403):
        return "integracoes", "O serviço recusou o acesso. Confira a autorização em Armazenamento e integrações antes de tentar novamente."
    if status == 413:
        return "arquivo", "O arquivo excede o limite de envio. Reduza o tamanho e tente novamente."
    if status == 415:
        return "arquivo", "Formato não suportado. Envie PDF, JPG, JPEG, PNG, TXT ou JSON."
    if status in (400, 422):
        if tipo == "XML":
            return "arquivo", "Confira se o arquivo é um XML de NF-e válido e se o perfil Nota fiscal está selecionado."
        if tipo == "JSON":
            return "arquivo", "O arquivo não contém um JSON válido. Corrija o conteúdo, salve em UTF-8 e envie novamente."
        if tipo == "TEXTO":
            return "arquivo", "O TXT está vazio ou não pôde ser lido. Confira o conteúdo e salve o arquivo em UTF-8."
        return "arquivo", "A API recusou os dados do envio. Confira o ID, a origem e o arquivo."
    return "resultado", (
        f"Não foi possível confirmar o resultado da triagem do documento {doc_id}. "
        "Consulte Filas de processamento ou Documentos pelo ID antes de reenviar."
    )


def processar_envio(doc_id, arquivo, formato, canal, perfil, observar):
    if not doc_id.strip():
        return "id", "Informe o ID do documento para continuar."
    if arquivo is None:
        if formato == "Fotografar documento":
            return "arquivo", "Use a câmera e capture uma foto, ou escolha Enviar arquivo."
        return "arquivo", "Selecione um arquivo para iniciar a triagem."
    bruto = arquivo.getvalue()
    if not bruto:
        return "arquivo", "O arquivo está vazio. Selecione um arquivo com conteúdo ou refaça a captura."
    extensao = arquivo.name.rsplit(".", 1)[-1].lower()
    tipo = "IMAGEM" if formato == "Fotografar documento" else ("XML" if extensao == "xml" and perfil["id"] == "fiscal" else TIPOS.get(extensao))
    if tipo is None:
        return "arquivo", "Formato não suportado. Envie PDF, JPG, JPEG, PNG, TXT ou JSON."
    payload = {
        "documento_id": doc_id.strip(),
        "canal_origem": canal,
        "perfil_dominio": perfil["id"],
        "acompanhamento_id": str(uuid4()),
        "tipo_arquivo": tipo,
        "documento_texto": None,
        "arquivo_base64": base64.b64encode(bruto).decode("ascii"),
    }
    try:
        doc = enviar_com_progresso(payload, observar)
    except requests.RequestException as exc:
        status = exc.response.status_code if exc.response is not None else None
        return tratar_erro_envio(status, tipo, doc_id.strip())
    except ValueError:
        return tratar_erro_envio(None, tipo, doc_id.strip())
    if not isinstance(doc, dict) or not doc.get("documento_id"):
        return tratar_erro_envio(None, tipo, doc_id.strip())
    st.session_state.resultado_triagem = doc
    st.session_state.original_triagem = (bruto, tipo, arquivo.name)
    st.session_state.ultimo_documento_id = doc_id.strip()
    return None


def exibir_formulario(enviando, campo, mensagem, perfil, observar):
    entrada, captura = st.columns([1, 3], gap="small", border=True)
    with entrada:
        opcoes = {"Enviar arquivo": "Upload", "Fotografar documento": "Câmera"}
        formato = st.radio("Entrada", list(opcoes), format_func=opcoes.get,
                           key="entrada_triagem", disabled=enviando)
        doc_id = st.text_input("ID do documento", key="novo_documento_id", disabled=enviando)
        if campo in {"id", "duplicado"}:
            st.error(mensagem)
        canal = selecionar_canal_origem()
    with captura, st.container(key="triagem-painel-captura"):
        st.markdown(f"**{opcoes[formato]}**")
        if formato == "Enviar arquivo":
            tipos = [*TIPOS, "xml"] if perfil["id"] == "fiscal" else list(TIPOS)
            arquivo = st.file_uploader("Documento", type=tipos, key=f"arquivo_{perfil['id']}_{st.session_state.rodada_triagem}",
                                       disabled=enviando)
            st.caption("Formatos aceitos " + ", ".join(tipo.upper() for tipo in tipos) + ".")
        else:
            apresentacao = (st.session_state.get("integracoes") or {}).get("apresentacao", {})
            simulacao = apresentacao.get("ativa") and not apresentacao.get("llm_real")
            st.caption("Enquadre uma página inteira, com boa iluminação e texto legível.")
            if simulacao:
                st.info("A câmera exige análise real com Gemini. Use Upload para enviar um exemplo fictício.")
            arquivo = st.camera_input("Fotografar documento", resolution="1080p", key=f"camera_{st.session_state.rodada_triagem}",
                                      disabled=enviando or bool(simulacao))
        if campo == "arquivo":
            st.error(mensagem)
    falha_configuracao = any(
        item["estado"] == "erro" and item["recurso"] in {"Gemini", "Armazenamento"}
        for item in st.session_state.get("diagnostico", {}).get("itens", [])
    )
    st.button(
        "Executar triagem", type="primary", icon=":material/scan:", width="stretch",
        disabled=falha_configuracao or enviando, on_click=solicitar_triagem,
    )
    if enviando:
        st.info("Triagem em andamento. Aguarde a confirmação do resultado.")
    if falha_configuracao:
        st.caption("Corrija a configuração indicada em Armazenamento e integrações e atualize o diagnóstico para liberar novas análises.")
    if campo == "duplicado":
        st.page_link("app_pages/documentos.py", label="Consultar documentos clínicos", icon=":material/description:")
    if campo == "integracoes":
        st.error(mensagem)
        st.page_link("app_pages/integracoes.py", label="Abrir armazenamento e integrações", icon=":material/cloud:")
    if enviando:
        erro = processar_envio(doc_id, arquivo, formato, canal, perfil, observar)
        if erro:
            st.session_state.erro_triagem = erro
        st.rerun()


def exibir_ingestao(doc):
    st.write("**Documento:**", doc.get("documento_id", "Não informado"))
    st.write("**Origem:**", (doc.get("canal_origem") or "Não registrada").replace("_", " "))
    if (doc.get("armazenamento_oci") or {}).get("caminho_documento_bruto"):
        st.success("Original salvo.")
    else:
        st.info("Armazenamento do original não confirmado.")


def carregar_original_triagem(doc):
    original = st.session_state.original_triagem
    caminho = (doc.get("armazenamento_oci") or {}).get("caminho_documento_bruto")
    if original:
        bruto, tipo, *nomes = original
        extensao = {"TEXTO": "txt", "IMAGEM": "jpg"}.get(tipo, tipo.lower())
        nome = nomes[0] if nomes else Path(caminho).name if caminho else f"documento.{extensao}"
        return bruto, tipo, nome
    if not caminho:
        return None
    try:
        resposta = obter_original(caminho)
    except requests.RequestException:
        return None
    nome = Path(caminho).name
    tipo = doc.get("tipo_arquivo") or {**TIPOS, "xml": "XML"}.get(Path(nome).suffix.lstrip(".").lower(), "TEXTO")
    return (resposta.content, tipo, nome) if resposta.content else None


def exibir_extracao(doc, original):
    arquivo, detalhes = st.columns([3, 2], gap="medium")
    with arquivo.container(border=True):
        st.markdown("**Documento original**")
        if original:
            bruto, tipo, nome = original
            renderizar_visualizador_documento(bruto, tipo, nome_arquivo=nome, oferecer_download=False)
        else:
            st.info("Original indisponível para conferência nesta execução.")
    with detalhes.container(border=True):
        st.markdown("**Dados extraídos**")
        falha = doc.get("erro_extracao")
        if falha:
            st.error("Extração não realizada. " + falha.get("mensagem", "A análise automática falhou."))
            return
        resultado = doc.get("resultado_perfil") or {}
        perfil = resultado.get("perfil", "clinico")
        campos = resultado.get("campos_extraidos") or {}
        if perfil == "clinico":
            renderizar_dados_extraidos(doc.get("dados_extraidos") or {}, lado_a_lado=False)
        elif perfil == "fiscal":
            exibir_fiscal(campos, mostrar_confianca=False)
        elif perfil == "geral":
            for rotulo, chave in (("Título", "titulo"), ("Referência", "referencia"), ("Resumo", "resumo")):
                if valor := campos.get(chave):
                    st.write(f"**{rotulo}**", valor)
            exibir_campos_operacionais(campos)
        else:
            exibir_campos_perfil(doc, mostrar_conflitos=False)


def exibir_configuracao_envio(enviando, campo, mensagem, observar):
    try:
        perfis = {p["id"]: p for p in consultar("perfis")}
    except (requests.RequestException, ValueError):
        perfis = {}
    perfis.setdefault(CLINICO_V1.id, CLINICO_V1.metadados())
    perfil_id = st.selectbox("Perfil de triagem", list(perfis), format_func=lambda chave: perfis[chave]["nome"],
                             disabled=enviando)
    perfil = perfis[perfil_id]
    apresentacao = (st.session_state.get("integracoes") or {}).get("apresentacao", {})
    if apresentacao.get("ativa"):
        with st.expander("Exemplos fictícios para envio"):
            with st.container(horizontal=True):
                for nome, rotulo in perfil["exemplos"].items():
                    arquivo = nome if nome.endswith(".xml") else f"{nome}.txt"
                    exemplo = Path(__file__).resolve().parents[3] / "presentation_examples" / arquivo
                    conteudo = comunicado_demo_prazo().encode("utf-8") if nome == "comunicado_prazo" else exemplo.read_bytes()
                    mime = "application/xml" if arquivo.endswith(".xml") else "text/plain"
                    st.download_button(f"Exemplo: {rotulo}", conteudo, file_name=arquivo, mime=mime, on_click="ignore")
    exibir_formulario(enviando, campo, mensagem, perfil, observar)


def exibir_classificacao(doc):
    resultado = doc.get("resultado_perfil") or {}
    perfil_id = resultado.get("perfil") or doc.get("perfil_dominio")
    perfil = PERFIS_PUBLICADOS.get(perfil_id)
    with st.container(border=True):
        st.markdown(":material/tune: **Perfil de triagem**")
        st.text(perfil.nome if perfil else perfil_id or "Não informado")
        if versao := resultado.get("versao_perfil"):
            st.caption(f"Versão aplicada {versao}")

    if doc.get("erro_extracao"):
        st.warning("Classificação indisponível. Consulte Extração para conferir a falha.")
    elif perfil_id and perfil_id != CLINICO_V1.id:
        resumo_triagem(doc)
    else:
        renderizar_classificacao(doc.get("classificacao") or {})
        st.caption("A confiança é uma estimativa do modelo para a classificação.")


def exibir_validacao_triagem(doc):
    decisao = doc.get("decisao_roteamento") or {}
    perfil = doc.get("resultado_perfil") or {}
    if doc.get("erro_extracao"):
        st.warning("Validação automática indisponível. Confira a falha em Extração.")
    else:
        for conflito in perfil.get("conflitos_detectados") or []:
            st.warning(conflito["mensagem"])
        if perfil.get("perfil", "clinico") == "clinico":
            exibir_validacao(doc)
        elif decisao.get("requer_auditoria_humana") is False and not perfil.get("conflitos_detectados"):
            st.success("Validação concluída.")
    if decisao.get("requer_auditoria_humana"):
        st.info("O documento exige revisão humana. Consulte Roteamento para abrir a pendência.")


def exibir_armazenamento_triagem(doc, original):
    exibir_armazenamento(doc)
    if original:
        bruto, _, nome = original
        st.download_button(
            "Baixar documento original", bruto, nome, guess_type(nome)[0] or "application/octet-stream",
            icon=":material/download:", on_click="ignore",
        )
    elif (doc.get("armazenamento_oci") or {}).get("caminho_documento_bruto"):
        st.warning("Não foi possível carregar o original salvo para download.")
    exibir_exportacao_resultado(doc)
    exibir_indexacao_triagem(doc)


cabecalho("Nova triagem documental", "Envie um documento e acompanhe cada etapa da triagem.", "Documentos")
doc = st.session_state.resultado_triagem
enviando = st.session_state.pop("enviar_triagem", False)
campo, mensagem = st.session_state.get("erro_triagem", (None, ""))
espaco_etapas = st.empty()
exibir_etapas(espaco_etapas, doc, campo, fase="enviando" if enviando else None)

original_triagem = carregar_original_triagem(doc) if doc is not None else None
conteudos = {
    "extracao": lambda doc: exibir_extracao(doc, original_triagem),
    "classificacao": exibir_classificacao,
    "validacao": exibir_validacao_triagem,
    "roteamento": exibir_roteamento,
    "armazenamento": lambda doc: exibir_armazenamento_triagem(doc, original_triagem),
}

for chave, rotulo, icone in SECOES:
    with st.container(border=True):
        st.subheader(rotulo, anchor=f"triagem-{chave}", icon=icone)
        if chave == "ingestao":
            if doc is not None:
                exibir_ingestao(doc)
            else:
                exibir_configuracao_envio(
                    enviando, campo, mensagem,
                    lambda: exibir_etapas(espaco_etapas, fase="em_analise"),
                )
        elif doc is not None:
            conteudos[chave](doc)
        elif chave == "roteamento" and campo == "resultado":
            mostrar_resultado_incerto(mensagem)
        else:
            st.caption("Disponível após a triagem.")

if doc is not None:
    iniciar, consultar_documentos = st.columns(2)
    with iniciar:
        st.button("Iniciar nova triagem", icon=":material/add:", width="stretch", on_click=reiniciar_triagem)
    with consultar_documentos:
        if st.button("Consultar documentos", icon=":material/description:", width="stretch"):
            st.switch_page("app_pages/documentos.py")
