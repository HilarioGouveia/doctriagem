"""Campos de revisão compartilhados pelos dois fluxos de triagem."""
from decimal import Decimal, ROUND_HALF_UP

import streamlit as st


from application.perfis_triagem import PERFIS_VERSIONADOS
from presentation.web.api_client import consultar


def metadados_revisao(perfil_id, versao):
    perfil = PERFIS_VERSIONADOS.get((perfil_id, versao))
    return perfil.metadados() if perfil else consultar(f"perfis/{perfil_id}/{versao}")


def valores_originais(metadados, dados):
    valores = {}
    for campo in metadados["campos_revisao"]:
        valor = dados
        for chave in campo["caminho"]:
            valor = valor.get(chave) if isinstance(valor, dict) else None
        valores[campo["id"]] = valor
    return valores


def editar_campos_perfil(metadados, originais):
    revisao = {}
    for campo in metadados["campos_revisao"]:
        chave = campo["id"]
        valor = originais[chave]
        if campo["tipo"] == "moeda":
            reais = st.number_input(
                campo["rotulo"], min_value=0.0, value=valor / 100 if valor is not None else None,
                step=0.01, format="%.2f",
            )
            valor = int((Decimal(str(reais)) * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP)) if reais is not None else None
        else:
            valor = st.text_input(campo["rotulo"], value=valor or "", placeholder=campo["placeholder"] or None)
        revisao[chave] = valor
    return revisao


def campos_obrigatorios_preenchidos(metadados, revisao):
    return all(
        valor is not None and (not isinstance(valor, str) or bool(valor.strip()))
        for campo in metadados["campos_revisao"] if campo["obrigatorio"]
        for valor in (revisao[campo["id"]],)
    )


def formatar_valor_revisao(campo, valor):
    if valor is None or valor == "":
        return "Não informado"
    if campo["tipo"] == "moeda":
        return f"R$ {Decimal(valor) / 100:.2f}".replace(".", ",")
    return str(valor)
