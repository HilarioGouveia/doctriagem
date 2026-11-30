"""Apresentação dos campos extraídos de notas fiscais."""
import streamlit as st


def moeda(centavos):
    if centavos is None:
        return "Não informado"
    reais, fracao = divmod(centavos, 100)
    return f"R$ {reais:,}".replace(",", ".") + f",{fracao:02d}"


def exibir_fiscal(campos, *, mostrar_confianca=True):
    st.write("**Número da nota:**", campos.get("numero_nota") or "Não informado")
    st.write("**CNPJ do emitente:**", campos.get("cnpj_emitente") or "Não informado")
    if chave := campos.get("chave_acesso_nfe"):
        st.write("**Chave de acesso da NF-e**", chave)
    st.write("**Total da nota:**", moeda(campos.get("valor_total_centavos")))
    if "valor_total_produtos_centavos" in campos:
        st.write("**Total de produtos no XML:**", moeda(campos["valor_total_produtos_centavos"]))
    if mostrar_confianca and (score := campos.get("score_confianca")) is not None:
        st.caption(f"Confiança da extração: {score:.1%}")
    if itens := campos.get("itens"):
        st.dataframe([
            {"Descrição": item.get("descricao"), "Total": moeda(item.get("valor_total_centavos"))}
            for item in itens
        ], hide_index=True)
