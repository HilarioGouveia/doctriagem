"""Apresentação consistente da decisão e da extração clínica."""
import json
from datetime import date
import streamlit as st
from application.use_cases.identidade_documento import tem_alta_prioridade
from presentation.web.components.clinical_card import renderizar_resumo_clinico
from presentation.web.components.documentos import estado_documento
from presentation.web.components.layout import nome_destino


def campos_nao_identificados(dados):
    """Ausência de informação registrada, sem inferir ilegibilidade ou obrigação."""
    campos = []
    for grupo, chave, rotulo in [
        ("paciente", "nome", "Nome do paciente"),
        ("paciente", "idade", "Idade do paciente"),
        ("medico_solicitante", "nome", "Nome do profissional solicitante"),
        ("medico_solicitante", "crm", "CRM do profissional solicitante"),
    ]:
        valor = (dados.get(grupo) or {}).get(chave)
        if valor is None or isinstance(valor, str) and not valor.strip():
            campos.append(rotulo)
    return campos


def resumo_triagem(doc):
    classificacao = doc.get("classificacao") or {}
    perfil = doc.get("resultado_perfil") or {}
    clinico = perfil.get("perfil", "clinico") == "clinico"
    falha = bool(doc.get("erro_extracao"))
    score = classificacao.get("score_confianca_classificacao")
    with st.container(border=True):
        st.subheader("Resumo da triagem", icon=":material/summarize:")
        st.caption("Documento: " + str(doc.get("documento_id", "Não informado")))
        with st.container(horizontal=True):
            valores = [
                ("Categoria", "Não avaliada" if falha else classificacao.get("tipo_documento") or "Não identificada"),
                ("Confiança da classificação", "Não avaliada" if falha else f"{score:.1%}" if isinstance(score, (int, float)) and 0 <= score <= 1 else "Não informada"),
                ("Origem", str(doc.get("canal_origem") or "Não registrada").replace("_", " ")),
            ]
            if clinico:
                valores.insert(1, ("Especialidade", "Não avaliada" if falha else classificacao.get("especialidade") or "Não identificada"))
            for rotulo, valor in valores:
                with st.container(border=True, width=220):
                    st.caption(rotulo)
                    st.text(valor)
        st.caption("A confiança é uma estimativa do modelo para a classificação.")
        if not falha and clinico:
            exibir_validacao(doc)


def exibir_validacao(doc):
    pendentes = campos_nao_identificados(doc.get("dados_extraidos") or {})
    revisao = bool((doc.get("decisao_roteamento") or {}).get("requer_auditoria_humana"))
    if pendentes:
        st.markdown("**Campos não identificados no resultado**")
        for campo in pendentes:
            st.text("• " + campo)
        st.caption("Ausência no resultado não comprova ausência no original ou ilegibilidade. A necessidade desses campos depende do documento.")
    if revisao:
        st.warning("Revisão humana necessária. Confira os dados e o motivo indicado na decisão.")
    elif not pendentes:
        st.caption("Identificação do paciente e do profissional preenchida no resultado; conteúdo ainda sujeito à conferência.")


def exibir_campos_operacionais(campos):
    if prazo := campos.get("data_prazo"):
        try:
            prazo = date.fromisoformat(prazo).strftime("%d/%m/%Y")
        except ValueError:
            pass
        st.write("**Prazo extraído**", prazo)
    if acao := campos.get("acao_pendente"):
        st.write("**Ação pendente**", acao)
    if trecho := campos.get("trecho_prazo"):
        st.caption(trecho)

    if servico := campos.get("servico_afetado"):
        st.write("**Serviço afetado**", servico)
    situacoes = {
        "em_andamento": "Em andamento", "programada": "Programada",
        "resolvida": "Resolvida", "incerta": "Incerta",
    }
    if situacao := situacoes.get(campos.get("situacao_interrupcao")):
        st.write("**Situação da interrupção**", situacao)
    if trecho := campos.get("trecho_interrupcao"):
        st.caption(trecho)


def exibir_campos_perfil(doc, *, mostrar_conflitos=True):
    perfil = doc.get("resultado_perfil") or {}
    campos = perfil.get("campos_extraidos") or {}
    if perfil.get("perfil") == "geral":
        exibir_campos_operacionais(campos)
    visiveis = {chave: valor for chave, valor in campos.items()
                if chave not in {
                    "score_confianca", "tipo_documento", "data_prazo", "acao_pendente", "trecho_prazo",
                    "servico_afetado", "situacao_interrupcao", "trecho_interrupcao",
                }}
    if visiveis:
        st.json(visiveis)
    if mostrar_conflitos and perfil.get("requer_revisao"):
        for conflito in perfil.get("conflitos_detectados", []):
            st.warning(conflito["mensagem"])


def exibir_resultado(doc):
    estado = estado_documento(doc)
    cores = {"Falha na extração": "red", "Erro": "red", "Aguardando revisão": "orange", "Processado": "green"}
    st.badge(estado, color=cores.get(estado, "gray"))
    resumo_triagem(doc)
    if doc.get("erro_extracao"):
        st.error("Extração não realizada: " + doc["erro_extracao"]["mensagem"])
        st.caption("A prioridade não foi avaliada.")
    elif (doc.get("resultado_perfil") or {}).get("perfil", "clinico") != "clinico":
        exibir_campos_perfil(doc)
    else:
        renderizar_resumo_clinico(doc.get("dados_extraidos", {}), doc.get("classificacao", {}))
    exibir_encaminhamento(doc)


def exibir_roteamento(doc):
    armazenamento = doc.get("armazenamento_oci") or {}
    decisao = doc.get("decisao_roteamento") or {}
    destino = decisao.get("destino_principal")
    if destino:
        st.write("**Destino definido**", nome_destino(destino))
    else:
        st.info("Destino ainda não confirmado.")
    if mensagem := decisao.get("justificativa_roteamento"):
        if decisao.get("requer_auditoria_humana") or tem_alta_prioridade(doc):
            st.warning(mensagem)
        else:
            st.info(mensagem)
    if decisao.get("requer_auditoria_humana") and armazenamento.get("status_backup") == "sucesso":
        st.page_link("app_pages/auditoria.py", label="Abrir revisão humana", icon=":material/fact_check:")
    if decisao.get("notificacao_gerada"):
        st.caption("Alerta gerado. Entrega externa sem confirmação.")


def exibir_armazenamento(doc):
    armazenamento = doc.get("armazenamento_oci") or {}
    backup = armazenamento.get("status_backup")
    if caminho_original := armazenamento.get("caminho_documento_bruto"):
        st.success("Original salvo.")
        st.caption(f"Original: {caminho_original}")
    else:
        st.info("Armazenamento do original não confirmado.")

    if backup == "falha":
        st.error("O relatório não foi salvo. Consulte Filas de processamento pelo ID antes de reenviar.")
    elif backup == "sucesso":
        st.success("Relatório salvo.")
        if caminho_relatorio := armazenamento.get("caminho_objeto"):
            st.caption(f"Relatório: {caminho_relatorio}")
    else:
        st.info("Armazenamento do relatório não confirmado.")

    acompanhamento_incerto = doc.get("acompanhamento_fluxo_confirmado") is False
    if acompanhamento_incerto:
        st.warning("O acompanhamento da execução não foi confirmado.")
    if backup != "sucesso" or acompanhamento_incerto:
        st.page_link("app_pages/filas.py", label="Consultar filas de processamento", icon=":material/view_kanban:")


def exibir_exportacao_resultado(doc):
    with st.expander("Dados estruturados do resultado", icon=":material/data_object:"):
        st.json(doc)
    st.download_button(
        "Baixar resultado JSON", json.dumps(doc, ensure_ascii=False, indent=2),
        file_name=f"{doc.get('documento_id', 'triagem')}.json", mime="application/json",
        icon=":material/download:", on_click="ignore",
    )


def exibir_encaminhamento(doc):
    with st.container(border=True):
        st.subheader("Encaminhamento", icon=":material/route:")
        exibir_roteamento(doc)
    with st.container(border=True):
        st.subheader("Armazenamento", icon=":material/storage:")
        exibir_armazenamento(doc)
        exibir_exportacao_resultado(doc)
