from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from application.use_cases.acompanhar_fluxo import chave_fluxo, consultar_fluxo
from application.use_cases import indexar_documento as rag
from application.use_cases.processar_triagem import ProcessarTriagemUseCase
from application.dtos.input_request import TriagemRequestDTO
from domain.exceptions import FalhaExtracaoIA
from infrastructure.adapters.memory_storage_adapter import MemoryStorageAdapter
from infrastructure.oci_client.client_factory import get_triagem_use_case
from presentation.api.main import app


def dados(score=.96):
    return {"tipo_documento": "Receituário", "especialidade": "Clínica Geral", "nivel_prioridade": "Rotina", "score_confianca": score, "paciente": {"nome": "Paciente sintético", "idade": 34}, "medico_solicitante": {"nome": "Profissional fictício", "crm": "123456-SP"}, "medicamentos": ["Medicação fictícia"], "achado_critico": False}


def caso(llm=None, storage=None):
    adapter = llm or Mock()
    if llm is None:
        adapter.processar_documento.return_value = dados()
    return ProcessarTriagemUseCase(adapter, storage or MemoryStorageAdapter(), Mock(), "teste")


def request(doc_id="FLUXO"):
    return TriagemRequestDTO(documento_id=doc_id, tipo_arquivo="TEXTO", documento_texto="Documento sintético", canal_origem="Teste")


def test_api_indexa_documento_salvo_e_permite_repetir_apos_falha(monkeypatch):
    monkeypatch.setattr("config.settings.settings.DOCTRIAGEM_RAG_MODELO", "")
    use_case = caso()
    monkeypatch.setitem(app.dependency_overrides, get_triagem_use_case, lambda: use_case)
    gerar_texto = rag._texto

    def falhar(*args):
        raise ValueError("Falha simulada")

    monkeypatch.setattr(rag, "_texto", falhar)
    with TestClient(app) as client:
        resposta = client.post("/triagem", json=request().model_dump(mode="json"))
        assert resposta.status_code == 200
        doc = resposta.json()
        assert doc["armazenamento_oci"]["status_backup"] == "sucesso"
        ids = {"documento_id": doc["documento_id"], "execucao_id": doc["execucao_id"]}
        assert client.get("/triagem/rag/indice", params=ids).json()["estado"] == "falha"

        monkeypatch.setattr(rag, "_texto", gerar_texto)
        reagendar = client.post("/triagem/rag/indice", json={
            **ids, "caminho_relatorio": doc["armazenamento_oci"]["caminho_objeto"],
        })
        assert reagendar.status_code == 202
        assert reagendar.json()["estado"] == "na_fila"
        indice = client.get("/triagem/rag/indice", params=ids).json()
        assert indice["estado"] == "indexado"
        assert indice["quantidade_trechos"] == 1
        assert "trechos" not in indice

        consulta = {**ids, "consulta": "sintetico", "perfil": "clinico"}
        busca = client.post("/triagem/rag/buscar", json=consulta)
        assert busca.status_code == 200
        assert busca.json()["trechos"][0]["texto"] == "Documento sintético"
        assert client.post("/triagem/rag/buscar", json={**consulta, "perfil": "fiscal"}).status_code == 404


def test_busca_hibrida_recupera_parafrase_e_preserva_busca_por_id(monkeypatch):
    use_case = caso()
    monkeypatch.setitem(app.dependency_overrides, get_triagem_use_case, lambda: use_case)
    embeddings = Mock(modelo="teste")
    embeddings.gerar.side_effect = lambda textos: [[1.0, 0.0] if "vencimento" in texto or "pagamento" in texto else [0.0, 1.0] for texto in textos]
    monkeypatch.setattr("presentation.api.routers.triagem_router.embeddings_da_busca", lambda: embeddings)
    with TestClient(app) as client:
        for documento_id, texto in [("DOC-BOLETO", "Data de vencimento do boleto."), ("DOC-ATA", "Ata da reunião de moradores.")]:
            payload = {**request(documento_id).model_dump(mode="json"), "documento_texto": texto}
            assert client.post("/triagem", json=payload).status_code == 200
        rota = "/triagem/rag/buscar-documentos"
        resposta = client.post(rota, json={"consulta": "prazo para pagamento"}).json()
        assert resposta["semantica"] == "ativa"
        assert resposta["cobertura_semantica"] == 2
        assert [(r["documento_id"], r["por_termos"], r["por_semantica"]) for r in resposta["resultados"]] == [
            ("DOC-BOLETO", False, True),
        ]
        assert not client.post(rota, json={"consulta": "prazo para pagamento", "perfil": "fiscal"}).json()["resultados"]
        assert not client.post(rota, json={"consulta": "prazo para pagamento", "fim": "2000-01-01"}).json()["resultados"]

        embeddings.gerar.side_effect = OSError()
        resposta = client.post(rota, json={"consulta": "DOC-BOLETO"}).json()
        assert resposta["semantica"] == "indisponivel"
        assert resposta["resultados"][0]["documento_id"] == "DOC-BOLETO"
        assert resposta["resultados"][0]["por_termos"]


def test_api_consultavel_enquanto_llm_esta_processando():
    entrou, liberar = Event(), Event()
    llm = Mock()

    def extrair(**kwargs):
        entrou.set()
        assert liberar.wait(10)
        return dados()

    llm.processar_documento.side_effect = extrair
    use_case = caso(llm)
    app.dependency_overrides[get_triagem_use_case] = lambda: use_case
    try:
        with TestClient(app) as client, ThreadPoolExecutor(max_workers=2) as pool:
            acompanhamento = uuid4()
            parametros = {"documento_id": "FLUXO", "acompanhamento_id": str(acompanhamento)}
            payload = {**request().model_dump(mode="json"), "acompanhamento_id": str(acompanhamento)}
            assert client.get("/triagem/progresso", params=parametros).status_code == 404
            post = pool.submit(client.post, "/triagem", json=payload)
            try:
                assert entrou.wait(5)
                consulta = pool.submit(client.get, "/triagem/filas/processamento")
                resposta = consulta.result(timeout=3)
                assert resposta.status_code == 200
                assert resposta.json()[0]["etapa"] == "em_analise"
                assert client.get("/triagem/progresso", params=parametros).json() == {"etapa": "em_analise"}
                assert client.get("/triagem/progresso", params={**parametros, "documento_id": "OUTRO"}).status_code == 404
            finally:
                liberar.set()
            concluido = post.result(timeout=5)
            assert concluido.status_code == 200
            assert concluido.json()["execucao_id"] == acompanhamento.hex
            assert client.get("/triagem/progresso", params=parametros).json() == {"etapa": "encaminhados"}
            registro = client.get("/triagem/filas/processamento").json()[0]
            assert registro["etapa"] == "encaminhados"
            assert [e["etapa"] for e in registro["eventos"]] == ["recebidos", "em_analise", "processados", "encaminhados"]
            # Um novo caso de uso sobre o mesmo armazenamento recupera o quadro.
            assert consultar_fluxo(caso(storage=use_case.storage).storage, "teste")[0] == registro
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize("decisao,etapa", [("aprovar", "encaminhados"), ("rejeitar", "rejeitados")])
def test_revisao_atualiza_fluxo_sem_duplicar_cartao(decisao, etapa):
    llm = Mock()
    llm.processar_documento.return_value = dados(.4)
    use_case = caso(llm)
    doc = use_case.executar(request())
    assert consultar_fluxo(use_case.storage, "teste")[0]["etapa"] == "revisao_humana"
    app.dependency_overrides[get_triagem_use_case] = lambda: use_case
    try:
        resposta = TestClient(app).post("/triagem/homologar", json={"documento_id": "FLUXO", "origem_oci_path": doc.armazenamento_oci.caminho_objeto, "paciente_nome": "Paciente sintético", "crm_retificado": "123456-SP", "diagnostico": "Teste", "cid_homologado": "Z00", "destino_aprovado": "Farmacia_Hospitalar", "parecer_auditor": "Conferência sintética", "decisao": decisao})
        assert resposta.status_code == 200
        itens = consultar_fluxo(use_case.storage, "teste")
        assert len(itens) == 1
        assert itens[0]["etapa"] == etapa
        assert itens[0]["eventos"][-1]["etapa"] == etapa
    finally:
        app.dependency_overrides.clear()


def test_falha_ia_retida_e_interrupcao_inesperada_visivel():
    llm = Mock()
    llm.processar_documento.side_effect = FalhaExtracaoIA("teste", "Indisponibilidade sintética")
    use_case = caso(llm)
    use_case.executar(request("RETIDO"))
    item = consultar_fluxo(use_case.storage, "teste")[0]
    assert item["etapa"] == "revisao_humana"
    assert item["documento"]["erro_extracao"]
    llm.processar_documento.side_effect = RuntimeError("Interrupção sintética")
    with pytest.raises(RuntimeError):
        use_case.executar(request("INTERROMPIDO"))
    assert next(i for i in consultar_fluxo(use_case.storage, "teste") if i["documento_id"] == "INTERROMPIDO")["etapa"] == "falha"


def test_legacy_sem_timestamp_inventado_e_reexecucao_sem_resultado_antigo():
    use_case = caso()
    storage = use_case.storage
    storage.salvar_json("teste", "processados/rotina/LEGADO.json", {"documento_id": "LEGADO", "status": "processado", "decisao_roteamento": {"destino_principal": "Farmacia_Hospitalar"}})
    registro = consultar_fluxo(storage, "teste")[0]
    assert registro["registro_anterior"]
    assert registro["eventos"] == [] and registro["atualizado_em"] is None
    use_case.executar(request("REPETIDO"))
    from application.use_cases.acompanhar_fluxo import novo_registro, registrar_etapa
    novo = novo_registro("REPETIDO")
    registrar_etapa(storage, "teste", novo, "em_analise")
    atual = next(r for r in consultar_fluxo(storage, "teste") if r["execucao_id"] == novo["execucao_id"])
    assert atual["etapa"] == "em_analise" and "documento" not in atual


def test_falha_de_gravacao_nao_inicia_ia_nem_afirma_encaminhamento():
    storage = MemoryStorageAdapter()
    llm = Mock()
    use_case = caso(llm, storage)
    storage.salvar_json = Mock(return_value=False)
    with pytest.raises(RuntimeError):
        use_case.executar(request())
    llm.processar_documento.assert_not_called()


def test_reconcilia_resultado_quando_ultima_etapa_nao_foi_gravada():
    storage = MemoryStorageAdapter()
    original = storage.salvar_json

    def salvar(bucket_name, object_name, json_data):
        if object_name.startswith("fluxo/") and json_data["etapa"] == "encaminhados":
            return False
        return original(bucket_name, object_name, json_data)

    storage.salvar_json = salvar
    resposta = caso(storage=storage).executar(request())
    assert resposta.acompanhamento_fluxo_confirmado is False
    assert storage.obter_json("teste", chave_fluxo("FLUXO", resposta.execucao_id))["etapa"] == "processados"
    reconciliado = consultar_fluxo(storage, "teste")[0]
    assert reconciliado["etapa"] == "encaminhados"
    assert reconciliado["registro_reconciliado"] and reconciliado["atualizado_em"] is None
