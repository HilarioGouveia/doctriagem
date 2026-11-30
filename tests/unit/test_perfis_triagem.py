from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4
from dataclasses import replace

import pytest

from fastapi.testclient import TestClient

from application.perfis_triagem import CLINICO_V1, PERFIS_PUBLICADOS
from config.settings import Settings
from infrastructure.adapters.memory_storage_adapter import MemoryStorageAdapter
from infrastructure.adapters.presentation_llm_adapter import EXEMPLOS, adaptadores_simulados
from infrastructure.oci_client import client_factory
from presentation.api.main import app
from scripts.worker_triagem import processar_proxima


def test_ingestao_publica_perfil_e_recusa_id_desconhecido():
    with TestClient(app) as client:
        assert client.get("/ingestao/perfis").json() == [
            {"id": "clinico", "nome": "Clínico", "versao": "1"},
            {"id": "fiscal", "nome": "Nota fiscal", "versao": "3"},
            {"id": "geral", "nome": "Geral", "versao": "3"},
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



def test_triagem_sincrona_compartilha_perfis_e_homologa_resultado_fiscal():
    exemplos = Path(__file__).resolve().parents[2] / "presentation_examples"
    cfg = Settings(_env_file=None, APP_MODE="presentation", STORAGE_MODE="memory", AUTH_ENABLED=False)
    client_factory.get_triagem_use_case.cache_clear()
    try:
        with patch.object(client_factory, "settings", cfg), patch.object(
            client_factory, "get_storage_adapter", return_value=MemoryStorageAdapter()
        ), TestClient(app) as client:
            def enviar(documento, exemplo, perfil=None):
                dados = {"documento_id": documento, "canal_origem": "Ambulatorio"}
                if perfil:
                    dados["perfil_dominio"] = perfil
                resposta = client.post(
                    "/triagem/upload", data=dados,
                    files={"arquivo": (exemplo, (exemplos / exemplo).read_bytes(), "text/plain")},
                )
                assert resposta.status_code == 200, resposta.text
                return resposta.json()

            clinico = enviar("DOC-CRITICO", "urgencia_sem_crm.txt")
            assert clinico["dados_extraidos"]["paciente"]["nome"]
            assert clinico["resultado_perfil"]["alta_prioridade"]
            assert clinico["resultado_perfil"]["requer_revisao"]
            assert any(doc["documento_id"] == "DOC-CRITICO" for doc in client.get("/triagem/filas/urgencias").json())

            homologacao_clinica = client.post("/triagem/homologar", json={
                "documento_id": clinico["documento_id"],
                "origem_oci_path": clinico["armazenamento_oci"]["caminho_objeto"],
                "decisao": "aprovar",
                "parecer_auditor": "Registro conferido.",
                "destino_aprovado": "Fila_Emergencia_Medica",
                "campos_revisados": {"paciente_nome": "Pessoa fictícia", "crm": "123456-SP"},
            })
            assert homologacao_clinica.status_code == 200, homologacao_clinica.text
            salvo_clinico = next(doc for doc in client.get("/triagem/historico").json()
                                 if doc["documento_id"] == clinico["documento_id"])
            assert salvo_clinico["dados_extraidos"]["medico_solicitante"]["crm"] == "123456-SP"
            assert salvo_clinico["resultado_perfil"]["alta_prioridade"]
            assert not salvo_clinico["resultado_perfil"]["requer_revisao"]

            geral = enviar("DOC-GERAL", "comunicado.txt", "geral")
            assert geral["resultado_perfil"]["rota_destino"] == "Conferencia_Documental"
            assert not geral["resultado_perfil"]["requer_revisao"]

            fiscal = enviar("DOC-FISCAL", "nota_fiscal_divergente.txt", "fiscal")
            assert fiscal["resultado_perfil"]["conflitos_detectados"][0]["codigo"] == "total_nota_divergente"
            caminho = fiscal["armazenamento_oci"]["caminho_objeto"]
            reprocessado = client.post("/triagem/reprocessar", json={
                "documento_id": "DOC-FISCAL", "canal_origem": "Ambulatorio", "origem_oci_path": caminho,
            })
            assert reprocessado.status_code == 200, reprocessado.text
            resultado = reprocessado.json()["resultado_perfil"]
            assert (resultado["perfil"], resultado["versao_perfil"]) == ("fiscal", "3")

            revisao = {
                "documento_id": "DOC-FISCAL", "origem_oci_path": caminho, "decisao": "aprovar",
                "parecer_auditor": "Total conferido no original.",
                "campos_revisados": {"numero_nota": "002", "cnpj_emitente": "00000001000136", "valor_total_centavos": 12500},
            }
            assert client.post("/triagem/homologar", json={
                **revisao, "destino_aprovado": "Farmacia_Hospitalar",
            }).status_code == 422
            confirmado = client.post("/triagem/homologar", json={**revisao, "destino_aprovado": "Conferencia_Fiscal"})
            assert confirmado.status_code == 200, confirmado.text
            historico = client.get("/triagem/historico").json()
            salvo = next(r for r in historico if r["armazenamento_oci"]["caminho_objeto"] == confirmado.json()["caminho_novo_oci"])
            assert salvo["resultado_perfil"]["campos_extraidos"]["valor_total_centavos"] == 12500
            assert not salvo["resultado_perfil"]["requer_revisao"]
    finally:
        client_factory.get_triagem_use_case.cache_clear()



@pytest.mark.parametrize(("perfil_id", "exemplo"), [
    ("clinico", "rotina.txt"),
    ("fiscal", "nota_fiscal.txt"),
    ("geral", "comunicado.txt"),
])
def test_grafo_usa_limiar_da_versao_do_perfil(perfil_id, exemplo):
    original = PERFIS_PUBLICADOS[perfil_id]
    politica = replace(original, versao="teste", politica=original.politica.model_copy(update={"limiar_confianca": 0.97}))
    adaptador = adaptadores_simulados()[perfil_id]
    entrada = {
        "documento_id": "EXEMPLO", "tipo_arquivo": "TEXTO",
        "conteudo": (EXEMPLOS / exemplo).read_text(encoding="utf-8"),
    }
    assert not original.criar_grafo(adaptador).invoke(entrada)["requer_auditoria_humana"]
    resultado = politica.criar_grafo(adaptador).invoke(entrada)
    assert resultado["requer_auditoria_humana"]
    assert [item["codigo"] for item in resultado["conflitos_detectados"]] == ["baixa_confianca"]
    assert politica.metadados()["limiar_confianca"] == 0.97



def test_fila_de_alta_prioridade_usa_sinalizador_independente_do_perfil_e_da_revisao():
    storage = MemoryStorageAdapter()
    caminho_revisao = "auditoria_humana/para-revisao.json"
    caminho_rotina = "processados/rotina/alta-prioridade.json"
    caminho_rejeitado = "processados/rejeitados/rejeitado.json"
    for caminho, documento, prioridade, revisao in (
        (caminho_revisao, "REVISAR", True, True),
        (caminho_rotina, "PRIORITARIO", True, False),
        (caminho_rejeitado, "REJEITADO", True, False),
        ("processados/rotina/normal.json", "ROTINA", False, False),
    ):
        storage.salvar_json("teste", caminho, {
            "documento_id": documento,
            "resultado_perfil": {"perfil": "fiscal", "alta_prioridade": prioridade},
            "decisao_roteamento": {"destino_principal": "Conferencia_Fiscal", "requer_auditoria_humana": revisao},
        })

    caso_de_uso = Mock(storage=storage, bucket_name="teste")
    with patch.dict(app.dependency_overrides, {client_factory.get_triagem_use_case: lambda: caso_de_uso}), TestClient(app) as client:
        fila = client.get("/triagem/filas/alta-prioridade")
        assert fila.status_code == 200, fila.text
        assert {doc["documento_id"] for doc in fila.json()} == {"REVISAR", "PRIORITARIO"}
        assert client.get("/triagem/filas/urgencias").json() == fila.json()
        assert client.get("/ingestao/alta-prioridade", params={"perfil": "inexistente"}).status_code == 422
