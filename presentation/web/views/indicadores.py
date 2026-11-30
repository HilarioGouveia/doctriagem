"""Dashboard de resultados e tempos observados na triagem."""
from datetime import datetime, timedelta

import pandas as pd
import requests
import streamlit as st

from application.perfis_triagem import PERFIS_PUBLICADOS
from application.use_cases.indicadores import FUSO_PAINEL
from presentation.web.api_client import consultar

ROTULOS_CONFLITOS = {
    "baixa_confianca": "Confiança abaixo do limiar",
    "cnpj_invalido": "CNPJ ausente ou inválido",
    "chave_nfe_inconsistente": "Chave de NF-e inconsistente",
    "chave_nfe_repetida": "Chave de NF-e repetida",
    "crm_invalido": "CRM ausente ou inválido",
    "reenvio_fiscal": "Arquivo fiscal idêntico",
    "total_nota_divergente": "Total da nota divergente",
    "total_produtos_divergente": "Total dos produtos divergente",
}


def duracao(segundos):
    if segundos is None:
        return "Sem medição"
    if segundos < 60:
        return f"{segundos:.1f} s".replace(".", ",")
    if segundos < 3600:
        minutos, segundos = divmod(round(segundos), 60)
        return f"{minutos} min {segundos} s"
    horas, resto = divmod(round(segundos), 3600)
    return f"{horas} h {resto // 60} min"


def exibir_indicadores():
    hoje = datetime.now(FUSO_PAINEL).date()
    perfis = {None: "Todos", **{perfil.id: perfil.nome for perfil in PERFIS_PUBLICADOS.values()}}
    fluxos = {"todos": "Todos", "sincrono": "Síncrono"}
    integracoes = st.session_state.get("integracoes") or {}
    if integracoes.get("ingestao_assincrona_configurada"):
        fluxos["assincrono"] = "Assíncrono"

    periodo_col, perfil_col, fluxo_col = st.columns((2, 1, 1))
    with periodo_col:
        periodo = st.date_input("Período", (hoje - timedelta(days=29), hoje), format="DD/MM/YYYY",
                                key="indicadores_periodo")
    with perfil_col:
        perfil = st.selectbox("Perfil de triagem", list(perfis), format_func=perfis.get, key="indicadores_perfil")
    with fluxo_col:
        fluxo = st.selectbox("Fluxo", list(fluxos), format_func=fluxos.get, key="indicadores_fluxo")

    if len(periodo) != 2:
        st.info("Selecione as datas inicial e final.")
        return
    fim = periodo[1]
    params = {"inicio": periodo[0].isoformat(), "fim": fim.isoformat(), "fluxo": fluxo}
    if perfil:
        params["perfil"] = perfil
    try:
        resposta = consultar("indicadores", params=params)
        resumo = resposta["indicadores"]
        indisponiveis = resposta["fontes_indisponiveis"]
    except (requests.RequestException, ValueError, KeyError, TypeError):
        st.error("Não foi possível carregar os indicadores.")
        return

    fontes = {"sincrono": "Fluxo síncrono", "assincrono": "Fluxo assíncrono", "estimativa": "Economia de horas"}
    for fonte, mensagem in indisponiveis.items():
        st.warning(f"{fontes[fonte]} · {mensagem}")
    if fluxo in indisponiveis or (
        fluxo == "todos" and "sincrono" in indisponiveis
        and ("assincrono" in indisponiveis or not integracoes.get("ingestao_assincrona_configurada"))
    ):
        return
    if {"sincrono", "assincrono"} & indisponiveis.keys():
        st.caption("Totais parciais, com os fluxos disponíveis.")

    a, b, c, d = st.columns(4)
    a.metric("Documentos processados", resumo["documentos_processados"], border=True,
             help="Documentos únicos com triagem ou revisão concluída no período.")
    b.metric("Encaminhamentos automáticos", resumo["automaticos"], border=True,
             help="Execuções com resultado que não exigiu revisão humana.")
    c.metric("Falhas", resumo["falhas"], border=True, help="Execuções com falha técnica ou de extração.")
    economia = resumo["horas_economizadas"]
    d.metric("Economia de horas", "Sem estimativa" if economia is None else f"{economia:.1f} h".replace(".", ","),
             border=True, help="Tempo manual de referência menos o tempo de revisão informado. Cobertura limitada aos documentos com dados suficientes.")
    taxa = resumo["percentual_automaticos"]
    st.caption(f"{resumo['reprocessamentos']} reprocessamento(s) · {resumo['execucoes_com_conflitos']} execução(ões) com conflitos"
               + (f" · Automação em {taxa:.1f}% dos resultados sem falha".replace(".", ",") if taxa is not None else ""))
    if economia is not None:
        st.caption(f"Estimativa baseada em {resumo['documentos_com_estimativa']} de {resumo['documentos_processados']} documento(s) processado(s).")

    tempos, pendencias = st.columns((2, 1))
    with tempos, st.container(border=True):
        st.subheader("Tempos")
        analise, espera = resumo["tempo_analise"], resumo["tempo_espera"]
        st.write("**Análise**", f"Média {duracao(analise['media'])} · P95 {duracao(analise['p95'])} · {analise['amostras']} medição(ões)")
        if fluxo != "sincrono" and integracoes.get("ingestao_assincrona_configurada"):
            st.write("**Espera assíncrona**", f"Média {duracao(espera['media'])} · P95 {duracao(espera['p95'])} · {espera['amostras']} medição(ões)")
        st.caption("A análise vai do primeiro início ao resultado, incluindo tentativas. Os horários ausentes ficam fora dos cálculos.")

    with pendencias, st.container(border=True):
        st.metric("Pendências de revisão agora", resumo["pendencias"],
                  help="Total atual no perfil e fluxo escolhidos, independentemente do período.")
        if resumo["pendencias"]:
            st.caption(f"Mais antiga · {duracao(resumo['pendencia_mais_antiga_segundos'])}")
        st.page_link("app_pages/auditoria.py", label="Abrir revisão humana", icon=":material/fact_check:")

    st.subheader("Resultados por dia")
    if serie := resumo["serie_diaria"]:
        dados = pd.DataFrame(serie).rename(columns={
            "dia": "Dia", "automaticos": "Automáticos", "revisoes": "Revisões", "falhas": "Falhas",
        })
        st.bar_chart(dados, x="Dia", y=["Automáticos", "Revisões", "Falhas"],
                     color=["#168276", "#e19438", "#bc4d57"], x_label="Dia", y_label="Execuções")
    else:
        st.info("Nenhum resultado com data confirmada no período.")
    if conflitos := resumo["conflitos"]:
        st.subheader("Conflitos mais frequentes")
        st.dataframe([
            {"Conflito": ROTULOS_CONFLITOS.get(item["codigo"], item["codigo"].replace("_", " ").capitalize()),
             "Execuções": item["quantidade"]}
            for item in conflitos
        ], hide_index=True)
