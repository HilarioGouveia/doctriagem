"""Resumo da extração e da decisão humana de uma execução."""
import streamlit as st

from presentation.web.components.clinical_card import renderizar_resumo_clinico
from presentation.web.components.layout import nome_destino


def moeda(centavos):
    if centavos is None:
        return "Não informado"
    reais, fracao = divmod(centavos, 100)
    return f"R$ {reais:,}".replace(",", ".") + f",{fracao:02d}"


def exibir_fiscal(campos):
    st.write("**Número da nota:**", campos.get("numero_nota") or "Não informado")
    st.write("**CNPJ do emitente:**", campos.get("cnpj_emitente") or "Não informado")
    st.write("**Total da nota:**", moeda(campos.get("valor_total_centavos")))
    if "valor_total_produtos_centavos" in campos:
        st.write("**Total de produtos no XML:**", moeda(campos["valor_total_produtos_centavos"]))
    if (score := campos.get("score_confianca")) is not None:
        st.caption(f"Confiança da extração: {score:.1%}")
    if itens := campos.get("itens"):
        st.dataframe([
            {"Descrição": item.get("descricao"), "Total": moeda(item.get("valor_total_centavos"))}
            for item in itens
        ], hide_index=True)


def exibir_resultado_assincrono(resultado):
    st.subheader("Resultado da triagem")
    perfil = resultado.get("perfil")
    campos = resultado.get("campos_extraidos") or {}
    modos = {"deterministico": "Leitura direta do XML", "ia": "IA", "simulado": "Simulação"}
    if modo := modos.get(resultado.get("modo")):
        st.caption(f"Processamento: {modo}")
    if resultado.get("alta_prioridade"):
        st.badge("Alta prioridade", color="red")
    if destino := resultado.get("rota_destino"):
        st.write("**Destino sugerido pela triagem:**", nome_destino(destino))
    if justificativa := resultado.get("justificativa"):
        st.text(justificativa)
    if campos and perfil == "fiscal":
        exibir_fiscal(campos)
    elif campos and perfil == "clinico":
        renderizar_resumo_clinico(campos, {
            "tipo_documento": campos.get("tipo_documento") or "Documento clínico",
            "especialidade": campos.get("especialidade") or "Especialidade não informada",
            "nivel_prioridade": campos.get("nivel_prioridade") or "Não informada",
            "score_confianca_classificacao": campos.get("score_confianca"),
        })

    if revisao := resultado.get("revisao_humana"):
        st.subheader("Decisão da revisão humana")
        aprovada = revisao["decisao"] == "aprovar"
        st.badge("Aprovado" if aprovada else "Rejeitado", color="green" if aprovada else "red")
        st.write("**Parecer:**")
        st.text(revisao["parecer"])
        if aprovada:
            st.write("**Destino aprovado:**", nome_destino(revisao["destino"]))
            if perfil == "fiscal":
                exibir_fiscal(revisao)
            else:
                for campo, rotulo in (("paciente_nome", "Paciente"), ("crm", "CRM"),
                                       ("diagnostico", "Diagnóstico"), ("cid", "CID")):
                    if valor := revisao.get(campo):
                        st.write(f"**{rotulo}:**", valor)

    with st.expander("Dados estruturados"):
        st.json(resultado)
