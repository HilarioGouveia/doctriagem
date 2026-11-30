"""Configuração e publicação de políticas de triagem."""
import requests
import streamlit as st

from presentation.web.api_client import consultar, enviar


def configurar_perfis():
    if mensagem := st.session_state.pop("perfil_publicado", None):
        st.success(mensagem)
    try:
        perfis = {perfil["id"]: perfil for perfil in consultar("perfis")
                  if "limiar_confianca" in perfil}
    except (requests.RequestException, ValueError, TypeError, KeyError):
        perfis = {}
    if not perfis:
        st.error("Não foi possível consultar os perfis de triagem.")
        return

    escolhido = st.selectbox("Perfil de triagem", list(perfis), format_func=lambda chave: perfis[chave]["nome"],
                             key="configurar_perfil")
    perfil = perfis[escolhido]
    versao = perfil["versao"]
    limiar_atual = perfil["limiar_confianca"] * 100
    st.write("**Versão ativa**", versao)
    st.write("**Limiar ativo**", f"{limiar_atual:.2f}".replace(".", ",") + "%")
    obrigatorios = [campo["rotulo"] for campo in perfil["campos_revisao"] if campo["obrigatorio"]]
    st.write("**Campos obrigatórios para homologação**", ", ".join(obrigatorios))
    st.caption("Documentos com confiança abaixo do limiar seguem para revisão. A nova versão vale para novos envios.")

    tempo_manual_atual = perfil.get("tempo_manual_minutos")
    janela_atual = perfil.get("janela_prazo_dias")
    interrupcao_atual = perfil.get("priorizar_interrupcao")
    reenvio_atual = perfil.get("detectar_reenvio_fiscal")
    regras = perfil.get("verificacoes", [])
    rotulos = {regra["id"]: regra["rotulo"] for regra in regras}
    regras_fixas = [regra["id"] for regra in regras if regra["fixa"]]
    regras_editaveis = [regra["id"] for regra in regras if not regra["fixa"]]
    regras_ativas = perfil.get("verificacoes_ativas", [])
    destinos = perfil.get("destinos_disponiveis", perfil["destinos"])
    destinos_fixos = perfil.get("destinos_fixos", [])
    destinos_editaveis = [chave for chave in destinos if chave not in destinos_fixos]
    destinos_ativos = list(perfil["destinos"])
    with st.form(f"publicar_perfil_{escolhido}_{versao}"):
        limiar = st.number_input("Limiar de confiança (%)", min_value=0.0, max_value=100.0,
                                 value=limiar_atual, step=1.0, format="%.2f")
        janela = None
        if janela_atual is not None:
            janela = st.number_input("Janela de alta prioridade (dias corridos)", min_value=0, max_value=365,
                                     value=janela_atual, step=1,
                                     help="Zero inclui apenas prazos que vencem hoje.")
        interrupcao = None
        if interrupcao_atual is not None:
            interrupcao = st.checkbox("Priorizar interrupções de serviço em andamento", value=interrupcao_atual)
        st.markdown("**Conferências na triagem automática**")
        reenviar_para_revisao = None
        if reenvio_atual is not None:
            rotulo_reenvio = ("Revisar reenvios com arquivo idêntico ou mesma chave de NF-e"
                              if perfil.get("identificar_nfe_pela_chave") else "Revisar arquivos fiscais idênticos")
            reenviar_para_revisao = st.checkbox(rotulo_reenvio, value=reenvio_atual)
        if regras_fixas:
            st.caption("Conferências obrigatórias · " + ", ".join(rotulos[chave] for chave in regras_fixas))
        selecionadas = st.multiselect(
            "Conferências adicionais que podem enviar o documento para revisão", regras_editaveis,
            default=[chave for chave in regras_editaveis if chave in regras_ativas], format_func=rotulos.get,
        )
        st.markdown("**Destinos da homologação**")
        if destinos_fixos:
            st.caption("Destinos obrigatórios · " + ", ".join(destinos[chave] for chave in destinos_fixos))
        destinos_selecionados = st.multiselect(
            "Destinos disponíveis ao aprovar", destinos_editaveis,
            default=[chave for chave in destinos_editaveis if chave in destinos_ativos],
            format_func=destinos.get, disabled=len(destinos) == 1,
            help="Controla as opções da revisão humana. O roteamento automático segue as regras do perfil.",
        )
        tempo_manual = st.number_input("Tempo manual de referência (minutos por documento)",
                                        min_value=1, value=tempo_manual_atual, step=1,
                                        help="Deixe vazio se ainda não houver uma referência medida para este perfil.")
        publicar = st.form_submit_button("Publicar nova versão", type="primary")
    if not publicar:
        return
    verificacoes = [*regras_fixas, *selecionadas]
    novos_destinos = [*destinos_fixos, *destinos_selecionados]
    alterou_verificacoes = set(verificacoes) != set(regras_ativas)
    alterou_destinos = set(novos_destinos) != set(destinos_ativos)
    if not destinos_selecionados:
        st.error("Selecione ao menos um destino para a homologação.")
        return
    if (round(limiar / 100, 4) == perfil["limiar_confianca"] and janela == janela_atual
            and interrupcao == interrupcao_atual and reenviar_para_revisao == reenvio_atual
            and tempo_manual == tempo_manual_atual and not alterou_verificacoes and not alterou_destinos):
        st.info("Altere a política antes de publicar uma nova versão.")
        return
    politica = {"versao_esperada": versao, "limiar_confianca": round(limiar / 100, 4)}
    if janela is not None:
        politica["janela_prazo_dias"] = janela
    if interrupcao != interrupcao_atual:
        politica["priorizar_interrupcao"] = interrupcao
    if reenviar_para_revisao != reenvio_atual:
        politica["detectar_reenvio_fiscal"] = reenviar_para_revisao
    if tempo_manual != tempo_manual_atual:
        politica["tempo_manual_minutos"] = tempo_manual
    if alterou_verificacoes:
        politica["verificacoes_ativas"] = verificacoes
    if alterou_destinos:
        politica["destinos_permitidos"] = novos_destinos
    try:
        publicado = enviar(f"perfis/{escolhido}/versoes", politica)
    except requests.HTTPError as exc:
        if exc.response is not None and exc.response.status_code == 409:
            st.warning("Outra versão foi publicada. Atualize os dados antes de tentar novamente.")
        elif exc.response is not None and exc.response.status_code == 422:
            try:
                detalhe = exc.response.json().get("detail")
            except ValueError:
                detalhe = None
            st.error(detalhe if isinstance(detalhe, str) else "Confira os valores da política.")
        else:
            st.error("Não foi possível publicar a versão do perfil.")
        return
    except (requests.RequestException, ValueError):
        st.error("Não foi possível confirmar a publicação. Confira a versão ativa antes de tentar novamente.")
        return
    st.session_state.perfil_publicado = f"{publicado['nome']} · versão {publicado['versao']} publicada."
    st.rerun()
