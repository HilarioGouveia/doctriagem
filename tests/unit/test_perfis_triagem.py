from unittest.mock import Mock, patch
from uuid import uuid4

from fastapi.testclient import TestClient

from application.perfis_triagem import CLINICO_V1
from presentation.api.main import app
from scripts.worker_triagem import processar_proxima


def test_ingestao_publica_perfil_e_recusa_id_desconhecido():
    with TestClient(app) as client:
        assert client.get("/ingestao/perfis").json() == [
            {"id": "clinico", "nome": "Clínico", "versao": "1"},
            {"id": "fiscal", "nome": "Nota fiscal", "versao": "1"},
        ]
        resposta = client.post(
            "/ingestao/documentos", data={"perfil_dominio": "outro"},
            files={"arquivo": ("teste.txt", b"exemplo", "text/plain")},
        )
        assert resposta.status_code == 422
        assert resposta.json()["detail"] == "Perfil de triagem desconhecido."


def test_ingestao_resolve_versao_do_perfil_publicado():
    with TestClient(app) as client, patch(
        "presentation.api.routers.ingestao_router.registrar_documento", return_value={"estado": "pendente"}
    ) as registrar:
        resposta = client.post(
            "/ingestao/documentos", data={"perfil_dominio": "clinico"},
            files={"arquivo": ("teste.txt", b"exemplo", "text/plain")},
        )
    assert resposta.status_code == 202
    assert registrar.call_args.args[2] is CLINICO_V1


def test_worker_usa_grafo_da_versao_persistida():
    tarefa = {
        "id": uuid4(), "documento_id": uuid4(), "perfil": "clinico", "versao_perfil": "1",
        "chave_original": "recebidos/teste", "tipo_midia": "text/plain",
    }
    storage = Mock()
    storage.obter_arquivo.return_value = b"conteudo ficticio"
    grafo_v1 = Mock()
    grafo_v1.invoke.return_value = {"dados_llm": {}, "requer_auditoria_humana": True}
    grafo_v2 = Mock()

    with patch("scripts.worker_triagem.reservar", return_value=tarefa), patch(
        "scripts.worker_triagem.finalizar"
    ) as finalizar:
        assert processar_proxima(
            Mock(), storage, "bucket", {("clinico", "1"): grafo_v1, ("clinico", "2"): grafo_v2}, "lote"
        )

    grafo_v1.invoke.assert_called_once()
    grafo_v2.invoke.assert_not_called()
    assert finalizar.call_args.args[2] == "aguardando_revisao"
    assert finalizar.call_args.kwargs["resultado"]["versao_perfil"] == "1"


def test_worker_nao_processa_versao_desconhecida():
    tarefa = {"id": uuid4(), "perfil": "clinico", "versao_perfil": "desconhecida"}
    storage = Mock()
    with patch("scripts.worker_triagem.reservar", return_value=tarefa), patch(
        "scripts.worker_triagem.finalizar"
    ) as finalizar:
        assert processar_proxima(Mock(), storage, "bucket", {}, "interativa")
    storage.obter_arquivo.assert_not_called()
    assert finalizar.call_args.args[2] == "falhou"
    assert finalizar.call_args.kwargs["erro"]["codigo"] == "perfil_indisponivel"
