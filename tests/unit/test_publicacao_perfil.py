from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from config.settings import Settings
from infrastructure.adapters.memory_storage_adapter import MemoryStorageAdapter
from infrastructure.adapters.presentation_llm_adapter import adaptadores_simulados, comunicado_demo_prazo
from infrastructure.oci_client import catalogo_factory, client_factory
from presentation.api.main import app
from scripts.worker_triagem import processar_proxima


def test_publicacao_persiste_e_e_aplicada_pela_api_e_pelo_worker(tmp_path):
    cfg = Settings(
        _env_file=None, APP_MODE="presentation", STORAGE_MODE="memory",
        AUTH_ENABLED=False, DOCTRIAGEM_PERFIS_DB=str(tmp_path / "perfis.sqlite3"),
    )
    documentos = MemoryStorageAdapter()
    nota = (Path(__file__).resolve().parents[2] / "presentation_examples" / "nota_fiscal.txt").read_bytes()
    client_factory.get_triagem_use_case.cache_clear()
    try:
        with patch.object(catalogo_factory, "settings", cfg), patch.object(client_factory, "settings", cfg), patch.object(
            client_factory, "get_storage_adapter", return_value=documentos
        ), TestClient(app) as client:
            def triagem(doc):
                resposta = client.post(
                    "/triagem/upload", data={"documento_id": doc, "canal_origem": "Ambulatorio", "perfil_dominio": "fiscal"},
                    files={"arquivo": ("nota.txt", nota, "text/plain")},
                )
                assert resposta.status_code == 200, resposta.text
                return resposta.json()["resultado_perfil"]

            assert not triagem("ANTES")["requer_revisao"]
            publicacao = {"versao_esperada": "3", "limiar_confianca": 0.97}
            resposta = client.post("/triagem/perfis/fiscal/versoes", json=publicacao)
            assert resposta.status_code == 201, resposta.text
            assert resposta.json()["versao"] == "3.1"
            assert client.post("/triagem/perfis/fiscal/versoes", json=publicacao).status_code == 409
            assert client.post("/triagem/perfis/fiscal/versoes", json={**publicacao, "limiar_confianca": 1.01}).status_code == 422
            novo = triagem("DEPOIS")
            assert novo["versao_perfil"] == "3.1" and novo["requer_revisao"]

            assert client.get("/triagem/perfis/fiscal/1").json()["limiar_confianca"] == 0.85
            assert client.get("/ingestao/perfis").json()[1]["versao"] == "3.1"
            reaberto = catalogo_factory.get_catalogo_perfis()
            perfil = reaberto.obter("fiscal", "3.1")
            assert perfil.politica.limiar_confianca == 0.97

            tarefa = {
                "id": uuid4(), "documento_id": uuid4(), "perfil": "fiscal", "versao_perfil": "3.1",
                "chave_original": "recebidos/teste", "tipo_midia": "text/plain", "tentativas": 1,
            }
            documentos.salvar_arquivo("bucket", tarefa["chave_original"], nota)

            def resolver(perfil_id, versao):
                publicado = reaberto.obter(perfil_id, versao)
                return publicado.criar_grafo(adaptadores_simulados()[perfil_id]), None

            with patch("scripts.worker_triagem.reservar", return_value=tarefa), patch(
                "scripts.worker_triagem.finalizar"
            ) as finalizar:
                assert processar_proxima(Mock(), documentos, "bucket", {}, "lote", resolver_grafos=resolver)
                assert finalizar.call_args.args[2] == "aguardando_revisao"
                assert finalizar.call_args.kwargs["resultado"]["versao_perfil"] == "3.1"
    finally:
        client_factory.get_triagem_use_case.cache_clear()


def test_formulario_publica_limiar_convertido_para_proporcao():
    from application.perfis_triagem import FISCAL_V1

    versoes = [FISCAL_V1.metadados()]
    def publicar(caminho, dados):
        assert caminho == "perfis/fiscal/versoes"
        assert dados == {"versao_esperada": "1", "limiar_confianca": 0.9}
        versoes[0] = {**versoes[0], "versao": "1.1", "limiar_confianca": 0.9}
        return versoes[0]

    with patch("presentation.web.components.configurar_perfis.consultar", return_value=versoes), patch(
        "presentation.web.components.configurar_perfis.enviar", side_effect=publicar
    ) as enviar:
        painel = AppTest.from_string("""
from presentation.web.components.configurar_perfis import configurar_perfis
configurar_perfis()
""", default_timeout=30).run()
        painel.number_input[0].set_value(90.0)
        painel.button[0].click().run()
        assert not painel.exception
        assert painel.number_input[0].value == 90.0
        assert "versão 1.1 publicada" in painel.success[0].value
        enviar.assert_called_once()



def test_publica_verificacoes_e_destinos_sem_perder_politica_das_outras_versoes(tmp_path):
    cfg = Settings(
        _env_file=None, APP_MODE="presentation", STORAGE_MODE="memory",
        AUTH_ENABLED=False, DOCTRIAGEM_PERFIS_DB=str(tmp_path / "perfis.sqlite3"),
    )
    client_factory.get_triagem_use_case.cache_clear()
    try:
        with patch.object(catalogo_factory, "settings", cfg), patch.object(client_factory, "settings", cfg), patch.object(
            client_factory, "get_storage_adapter", return_value=MemoryStorageAdapter(),
        ), TestClient(app) as client:
            def publicar(perfil, **politica):
                return client.post(f"/triagem/perfis/{perfil}/versoes", json={
                    "limiar_confianca": 0.85, **politica,
                })

            assert publicar("clinico", versao_esperada="1", verificacoes_ativas=[]).status_code == 422
            assert publicar("clinico", versao_esperada="1", destinos_permitidos=["Farmacia_Hospitalar"]).status_code == 422
            assert publicar("clinico", versao_esperada="1", destinos_permitidos=["Fila_Emergencia_Medica"]).status_code == 422
            assert publicar("geral", versao_esperada="3", verificacoes_ativas=["desconhecida"]).status_code == 422

            comunicado = comunicado_demo_prazo().encode("utf-8")
            def enviar(documento_id, perfil, original):
                resposta = client.post(
                    "/triagem/upload",
                    data={"documento_id": documento_id, "canal_origem": "Ambulatorio", "perfil_dominio": perfil},
                    files={"arquivo": ("exemplo.txt", original, "text/plain")},
                )
                assert resposta.status_code == 200, resposta.text
                return resposta.json()

            assert not enviar("GERAL-ANTES", "geral", comunicado)["resultado_perfil"]["requer_revisao"]
            geral = publicar("geral", versao_esperada="3", verificacoes_ativas=["campos_ausentes", "referencia_ausente"])
            assert geral.status_code == 201, geral.text
            geral_novo = enviar("GERAL-DEPOIS", "geral", comunicado)["resultado_perfil"]
            assert geral_novo["requer_revisao"]
            assert [item["codigo"] for item in geral_novo["conflitos_detectados"]] == ["referencia_ausente"]
            assert client.get("/triagem/perfis/geral/2").json()["verificacoes_ativas"] == ["campos_ausentes"]

            destinos = ["Prontuario_Eletronico_Paciente", "Fila_Emergencia_Medica"]
            clinico = publicar("clinico", versao_esperada="1", destinos_permitidos=destinos)
            assert clinico.status_code == 201, clinico.text
            seguinte = publicar("clinico", versao_esperada=clinico.json()["versao"], limiar_confianca=0.86)
            assert seguinte.status_code == 201, seguinte.text
            assert list(seguinte.json()["destinos"]) == destinos
            assert "Farmacia_Hospitalar" in seguinte.json()["destinos_disponiveis"]

            original = Path("presentation_examples/urgencia_sem_crm.txt").read_bytes()
            doc = enviar("CLINICO", "clinico", original)
            dados = {
                "documento_id": "CLINICO", "origem_oci_path": doc["armazenamento_oci"]["caminho_objeto"],
                "decisao": "aprovar", "parecer_auditor": "Conferido.",
                "campos_revisados": {"paciente_nome": "Pessoa fictícia", "crm": "123456-SP"},
            }
            bloqueado = client.post("/triagem/homologar", json={**dados, "destino_aprovado": "Farmacia_Hospitalar"})
            assert bloqueado.status_code == 422
            aceito = client.post("/triagem/homologar", json={**dados, "destino_aprovado": destinos[0]})
            assert aceito.status_code == 200, aceito.text
    finally:
        client_factory.get_triagem_use_case.cache_clear()
