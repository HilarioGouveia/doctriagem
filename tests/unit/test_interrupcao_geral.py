from unittest.mock import Mock, patch

import pytest
from fastapi.testclient import TestClient

from application.dtos.resultado_perfil import ResultadoPerfilDTO
from application.perfis_triagem import GERAL_V2, GERAL_V3
from application.workflows.geral import avaliar_interrupcao
from config.settings import Settings
from infrastructure.adapters.memory_storage_adapter import MemoryStorageAdapter
from infrastructure.adapters.presentation_llm_adapter import EXEMPLOS
from infrastructure.oci_client import catalogo_factory, client_factory
from presentation.api.main import app


@pytest.mark.parametrize(("situacao", "trecho", "presente", "prioridade", "revisao"), [
    ("em_andamento", "O portal está indisponível.", True, True, False),
    ("programada", "O portal ficará indisponível amanhã.", True, False, False),
    ("resolvida", "O portal foi restabelecido.", True, False, False),
    ("em_andamento", "O portal ficará indisponível amanhã.", True, False, True),
    ("em_andamento", "O portal não está indisponível.", True, False, True),
    ("em_andamento", "O portal está indisponível.", False, False, True),
])
def test_interrupcao_exige_indisponibilidade_atual_com_evidencia(situacao, trecho, presente, prioridade, revisao):
    dados = {
        "servico_afetado": "Portal", "situacao_interrupcao": situacao, "trecho_interrupcao": trecho,
    }
    motivo, conflitos = avaliar_interrupcao(dados, trecho if presente else "Comunicado diferente.")
    assert bool(motivo) is prioridade
    assert bool(conflitos) is revisao


def test_revisao_por_confianca_e_prioridade_por_interrupcao_sao_independentes():
    trecho = "O portal está indisponível."
    adapter = Mock()
    adapter.processar_documento.return_value = {
        "tipo_documento": "Comunicado", "titulo": "Incidente", "referencia": None,
        "resumo": trecho, "score_confianca": 0.49, "servico_afetado": "Portal",
        "situacao_interrupcao": "em_andamento", "trecho_interrupcao": trecho,
    }
    dados = {"documento_id": "INCIDENTE", "tipo_arquivo": "TEXTO", "conteudo": trecho}
    resultados = {
        perfil.versao: ResultadoPerfilDTO.da_decisao(perfil.id, perfil.versao, perfil.criar_grafo(adapter).invoke(dados))
        for perfil in (GERAL_V2, GERAL_V3)
    }
    assert resultados["2"].requer_revisao and not resultados["2"].alta_prioridade
    assert resultados["3"].requer_revisao and resultados["3"].alta_prioridade


def test_comunicado_simulado_de_interrupcao_aparece_na_fila(tmp_path):
    cfg = Settings(
        _env_file=None, APP_MODE="presentation", STORAGE_MODE="memory", AUTH_ENABLED=False,
        DOCTRIAGEM_PERFIS_DB=str(tmp_path / "perfis.sqlite3"),
    )
    client_factory.get_triagem_use_case.cache_clear()
    try:
        with patch.object(catalogo_factory, "settings", cfg), patch.object(client_factory, "settings", cfg), patch.object(
            client_factory, "get_storage_adapter", return_value=MemoryStorageAdapter(),
        ), TestClient(app) as cliente:
            nome = "comunicado_interrupcao.txt"
            envio = cliente.post(
                "/triagem/upload",
                data={"documento_id": "DOC-INCIDENTE", "canal_origem": "Ambulatorio", "perfil_dominio": "geral"},
                files={"arquivo": (nome, (EXEMPLOS / nome).read_bytes(), "text/plain")},
            )
            assert envio.status_code == 200, envio.text
            resultado = envio.json()["resultado_perfil"]
            assert resultado["versao_perfil"] == "3"
            assert resultado["alta_prioridade"]
            assert not resultado["requer_revisao"]
            assert resultado["campos_extraidos"]["servico_afetado"] == "Portal de atendimento"
            assert [doc["documento_id"] for doc in cliente.get("/triagem/filas/alta-prioridade").json()] == ["DOC-INCIDENTE"]
            publicacao = cliente.post("/triagem/perfis/geral/versoes", json={
                "versao_esperada": "3", "limiar_confianca": 0.85, "priorizar_interrupcao": False,
            })
            assert publicacao.status_code == 201, publicacao.text
            assert publicacao.json()["priorizar_interrupcao"] is False
            segundo_envio = cliente.post(
                "/triagem/upload",
                data={"documento_id": "DOC-INCIDENTE-2", "canal_origem": "Ambulatorio", "perfil_dominio": "geral"},
                files={"arquivo": (nome, (EXEMPLOS / nome).read_bytes(), "text/plain")},
            )
            assert segundo_envio.status_code == 200, segundo_envio.text
            assert not segundo_envio.json()["resultado_perfil"]["alta_prioridade"]
    finally:
        client_factory.get_triagem_use_case.cache_clear()
