"""Entrada do painel operacional MediFlow."""
from uuid import uuid4
from pathlib import Path
import requests
import streamlit as st
from dotenv import load_dotenv

load_dotenv(override=False)

from presentation.web.api_client import consultar
from presentation.web.auth import exigir_login
from presentation.web.components.busca_inteligente import abrir_busca_inteligente
from presentation.web.components.diagnostico import carregar_diagnostico

assets = Path(__file__).parent / "assets"
favicon = str(assets / "doctriagem-favicon.png")
st.set_page_config(
    page_title="DocTriagem | Central de triagem",
    page_icon=favicon,
    layout="wide",
)
st.html(Path(__file__).resolve().parents[2] / "assets" / "estilos.css")
st.session_state.autenticacao_ativa = exigir_login()
if "diagnostico" not in st.session_state:
    carregar_diagnostico()
for chave, valor in {"resultado_triagem": None, "original_triagem": None, "rodada_triagem": 0, "novo_documento_id": f"DOC-{uuid4().hex[:12].upper()}"}.items():
    st.session_state.setdefault(chave, valor)

st.logo(str(assets / "doctriagem-logo.png"), icon_image=favicon, size="large")

paginas_operacionais = [
    st.Page("app_pages/central.py", title="Central de triagem", icon=":material/dashboard:", default=True),
    st.Page("app_pages/nova_triagem.py", title="Nova triagem", icon=":material/upload_file:"),
    st.Page("app_pages/ingestao.py", title="Ingestão assíncrona", icon=":material/playlist_add:"),
    st.Page("app_pages/urgencias.py", title="Alta prioridade", icon=":material/emergency:"),
    st.Page("app_pages/auditoria.py", title="Revisão humana", icon=":material/fact_check:"),
    st.Page("app_pages/documentos.py", title="Documento", icon=":material/description:"),
    st.Page("app_pages/filas.py", title="Filas de processamento", icon=":material/view_kanban:"),
]
dashboard = st.Page("app_pages/dashboard.py", title="Dashboard", icon=":material/monitoring:")
configuracoes = st.Page("app_pages/integracoes.py", title="Configurações", icon=":material/settings:")
pagina = st.navigation([*paginas_operacionais, dashboard, configuracoes], position="hidden")

with st.sidebar:
    with st.container(key="dock-navegacao", gap="small"):
        busca_sidebar = st.button("Busca inteligente", icon=":material/search:", key="busca-sidebar", width="stretch")
        for titulo, destinos in (
            ("Módulo Operacional", paginas_operacionais),
            ("Módulo Gerencial", [dashboard]),
        ):
            with st.container(gap="xxsmall"):
                st.html(f'<h2 class="titulo-modulo-sidebar">{titulo}</h2>')
                for destino in destinos:
                    with st.container(key="dock-ativo" if pagina is destino else None):
                        st.page_link(destino)

with st.container(key="configuracoes-mobile"):
    st.page_link(configuracoes)

with st.container(key="dock-rapido", gap="xxsmall"):
    busca_dock = st.button("Busca inteligente", icon=":material/search:", key="busca-dock", help="Busca inteligente")
    for destino in [*paginas_operacionais, dashboard, configuracoes]:
        with st.container(key=f"atalho-{destino.url_path or 'central'}"):
            destaque = "atalho-atual" if pagina is destino else None
            with st.container(key=destaque):
                st.page_link(destino, help=destino.title, width="stretch")

if busca_sidebar or busca_dock:
    abrir_busca_inteligente()

try:
    integracoes = consultar("integracoes")
except (requests.RequestException, ValueError):
    integracoes = None
st.session_state.integracoes = integracoes
apresentacao = (integracoes or {}).get("apresentacao", st.session_state.get("diagnostico", {}).get("apresentacao", {}))
if apresentacao.get("ativa"):
    analise = "análise real com Gemini" if apresentacao.get("llm_real") else "análise simulada · sem chamadas à LLM"
    st.warning(f"🟡 MODO APRESENTAÇÃO · {analise}. Use somente documentos fictícios. Dados em memória, perdidos ao reiniciar a API. Alertas externos desabilitados.")
problemas = [item for item in st.session_state.get("diagnostico", {}).get("itens", []) if item["estado"] == "erro"]
if problemas:
    st.warning("Configuração requer atenção. Consulte Configurações para orientações.")
    with st.expander("Ver problemas identificados"):
        for item in problemas:
            st.write(f"**{item['recurso']}:** {item['mensagem']}")
            st.caption(item.get("orientacao", ""))
pagina.run()
