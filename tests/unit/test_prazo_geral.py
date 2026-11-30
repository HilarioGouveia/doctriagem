from datetime import date, timedelta
from unittest.mock import Mock, patch

import pytest
from fastapi.testclient import TestClient

from application.dtos.resultado_perfil import ResultadoPerfilDTO
from application.perfis_triagem import GERAL_V1, GERAL_V2
from application.workflows.geral import avaliar_prazo
from config.settings import Settings
from infrastructure.adapters.memory_storage_adapter import MemoryStorageAdapter
from infrastructure.adapters.presentation_llm_adapter import comunicado_demo_prazo
from infrastructure.oci_client import catalogo_factory, client_factory
from presentation.api.main import app


HOJE = date(2026, 11, 29)


@pytest.mark.parametrize(("delta", "janela", "prioritario"), [
    (0, 0, True), (3, 3, True), (4, 3, False), (-1, 3, False),
])
def test_regra_prazo_respeita_limites_da_janela(delta, janela, prioritario):
    prazo = HOJE + timedelta(days=delta)
    dados = {
        "data_prazo": prazo.isoformat(),
        "acao_pendente": "Confirmar participação",
        "trecho_prazo": f"Confirme até {prazo:%d/%m/%Y}.",
    }
    motivo, conflitos = avaliar_prazo(dados, janela, HOJE)
    assert bool(motivo) is prioritario
    assert not conflitos


def test_regra_prazo_exige_acao_data_e_evidencia():
    dados = {
        "data_prazo": HOJE.isoformat(),
        "acao_pendente": "Confirmar participação",
        "trecho_prazo": "Confirme até 29 de novembro de 2026.",
    }
    assert avaliar_prazo({**dados, "acao_pendente": None}, 3, HOJE) == (None, [])
    assert avaliar_prazo({**dados, "trecho_prazo": "Confirme amanhã."}, 3, HOJE)[1][0]["codigo"] == "prazo_sem_evidencia"
    assert avaliar_prazo(dados, 3, HOJE, "Outro documento.")[1][0]["codigo"] == "prazo_sem_evidencia"
    assert avaliar_prazo({**dados, "data_prazo": "2026-11-31"}, 3, HOJE)[1][0]["codigo"] == "prazo_invalido"
    assert avaliar_prazo(dados, 3, HOJE, dados["trecho_prazo"])[0]


def test_baixa_confianca_preserva_alta_prioridade_e_v1_nao_aplica_regra():
    prazo = HOJE + timedelta(days=1)
    trecho = f"Confirme até {prazo:%d/%m/%Y}."
    adapter = Mock()
    adapter.processar_documento.return_value = {
        "tipo_documento": "Comunicado", "titulo": "Comunicado", "referencia": None,
        "resumo": "Confirmação pendente.", "score_confianca": 0.5,
        "data_prazo": prazo.isoformat(), "acao_pendente": "Confirmar", "trecho_prazo": trecho,
    }
    entrada = {"documento_id": "TESTE", "tipo_arquivo": "TEXTO", "conteudo": trecho}
    with patch("application.workflows.geral.hoje_sao_paulo", return_value=HOJE):
        antiga = ResultadoPerfilDTO.da_decisao("geral", "1", GERAL_V1.criar_grafo(adapter).invoke(entrada))
        atual = ResultadoPerfilDTO.da_decisao("geral", "2", GERAL_V2.criar_grafo(adapter).invoke(entrada))
    assert antiga.requer_revisao and not antiga.alta_prioridade
    assert atual.requer_revisao and atual.alta_prioridade
    assert atual.prioridade == "Prioritário"


def test_publicar_janela_altera_novos_envios_e_mantem_prioridade_apos_revisao(tmp_path):
    cfg = Settings(
        _env_file=None, APP_MODE="presentation", STORAGE_MODE="memory",
        AUTH_ENABLED=False, DOCTRIAGEM_PERFIS_DB=str(tmp_path / "perfis.sqlite3"),
    )
    storage = MemoryStorageAdapter()
    conteudo = comunicado_demo_prazo(HOJE + timedelta(days=4)).encode("utf-8")
    client_factory.get_triagem_use_case.cache_clear()
    try:
        with patch.object(catalogo_factory, "settings", cfg), patch.object(client_factory, "settings", cfg), patch.object(
            client_factory, "get_storage_adapter", return_value=storage
        ), patch("application.workflows.geral.hoje_sao_paulo", return_value=HOJE), TestClient(app) as client:
            def enviar(doc):
                retorno = client.post(
                    "/triagem/upload", data={"documento_id": doc, "canal_origem": "Ambulatorio", "perfil_dominio": "geral"},
                    files={"arquivo": ("comunicado.txt", conteudo, "text/plain")},
                )
                assert retorno.status_code == 200, retorno.text
                return retorno.json()

            inicial = enviar("ANTES")
            assert not inicial["resultado_perfil"]["alta_prioridade"]
            assert client.post("/triagem/perfis/fiscal/versoes", json={
                "versao_esperada": "3", "limiar_confianca": 0.85, "janela_prazo_dias": 4,
            }).status_code == 422
            publicacao = client.post("/triagem/perfis/geral/versoes", json={
                "versao_esperada": "3", "limiar_confianca": 0.97, "janela_prazo_dias": 4,
            })
            assert publicacao.status_code == 201, publicacao.text
            assert publicacao.json()["janela_prazo_dias"] == 4
            doc = enviar("DEPOIS")
            assert doc["resultado_perfil"]["alta_prioridade"]
            assert doc["resultado_perfil"]["requer_revisao"]
            assert doc["classificacao"]["nivel_prioridade"] == "Prioritário"
            revisao = client.post("/triagem/homologar", json={
                "documento_id": "DEPOIS", "origem_oci_path": doc["armazenamento_oci"]["caminho_objeto"],
                "decisao": "aprovar", "parecer_auditor": "Conferido.", "destino_aprovado": "Conferencia_Documental",
                "campos_revisados": {"titulo": "Comunicado", "resumo": "Confirmação pendente."},
            })
            assert revisao.status_code == 200, revisao.text
            fila = client.get("/triagem/filas/alta-prioridade").json()
            assert [registro["documento_id"] for registro in fila] == ["DEPOIS"]
            assert not fila[0]["resultado_perfil"]["requer_revisao"]
            assert fila[0]["registro_id"].startswith("processados/prioritarios/")
    finally:
        client_factory.get_triagem_use_case.cache_clear()
