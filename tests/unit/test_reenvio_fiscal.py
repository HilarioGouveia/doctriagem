from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock, patch

import pytest

from fastapi.testclient import TestClient

from application.perfis_triagem import FISCAL_V3
from application.use_cases.reenvio_fiscal import conferir_reenvio_fiscal
from application.workflows.chave_nfe import chave_nfe_consistente
from application.workflows.nfe_xml import ler_nfe_xml
from config.settings import Settings
from infrastructure.adapters.memory_storage_adapter import MemoryStorageAdapter
from infrastructure.adapters.presentation_llm_adapter import EXEMPLOS
from infrastructure.oci_client import catalogo_factory, client_factory
from presentation.api.main import app


def test_cadastro_atomico_distingue_reenvio_de_reprocessamento_e_fluxo():
    storage = MemoryStorageAdapter()
    decisao = {"verificar_reenvio_fiscal": True}

    def enviar(numero):
        return conferir_reenvio_fiscal(storage, "bucket", b"nota", str(numero), decisao, fluxo="sincrono")

    with ThreadPoolExecutor(max_workers=2) as clientes:
        primeiro, segundo = clientes.map(enviar, (1, 2))
    assert sum(bool(item.get("requer_auditoria_humana")) for item in (primeiro, segundo)) == 1
    id_primeiro = "1" if primeiro == decisao else "2"
    assert enviar(id_primeiro) == decisao
    outro_fluxo = conferir_reenvio_fiscal(storage, "bucket", b"nota", id_primeiro, decisao, fluxo="assincrono")
    assert outro_fluxo["conflitos_detectados"][0]["codigo"] == "reenvio_fiscal"


def test_reenvio_fiscal_vai_para_revisao_sem_marcar_alta_prioridade(tmp_path):
    cfg = Settings(
        _env_file=None, APP_MODE="presentation", STORAGE_MODE="memory", AUTH_ENABLED=False,
        DOCTRIAGEM_PERFIS_DB=str(tmp_path / "perfis.sqlite3"),
    )
    client_factory.get_triagem_use_case.cache_clear()
    try:
        with patch.object(catalogo_factory, "settings", cfg), patch.object(client_factory, "settings", cfg), patch.object(
            client_factory, "get_storage_adapter", return_value=MemoryStorageAdapter(),
        ), TestClient(app) as cliente:
            nota = (EXEMPLOS / "nota_fiscal.txt").read_bytes()

            def enviar(doc_id, original=nota):
                resposta = cliente.post(
                    "/triagem/upload",
                    data={"perfil_dominio": "fiscal", "documento_id": doc_id, "canal_origem": "Ambulatorio"},
                    files={"arquivo": (doc_id + ".txt", original, "text/plain")},
                )
                assert resposta.status_code == 200, resposta.text
                return resposta.json()

            primeira = enviar("FISCAL-1")
            assert not primeira["resultado_perfil"]["requer_revisao"]
            reprocessado = cliente.post("/triagem/reprocessar", json={
                "documento_id": "FISCAL-1", "canal_origem": "Ambulatorio",
                "origem_oci_path": primeira["armazenamento_oci"]["caminho_objeto"],
            })
            assert reprocessado.status_code == 200, reprocessado.text
            assert not reprocessado.json()["resultado_perfil"]["requer_revisao"]
            reenvio = enviar("FISCAL-2")
            assert reenvio["resultado_perfil"]["requer_revisao"]
            assert not reenvio["resultado_perfil"]["alta_prioridade"]
            assert [item["codigo"] for item in reenvio["resultado_perfil"]["conflitos_detectados"]] == ["reenvio_fiscal"]
            assert reenvio["armazenamento_oci"]["caminho_objeto"].startswith("auditoria_humana/")
            outro = enviar("FISCAL-3", (EXEMPLOS / "nota_fiscal_divergente.txt").read_bytes())
            assert "reenvio_fiscal" not in [item["codigo"] for item in outro["resultado_perfil"]["conflitos_detectados"]]

            versao = cliente.post("/triagem/perfis/fiscal/versoes", json={
                "versao_esperada": "3", "limiar_confianca": 0.85, "detectar_reenvio_fiscal": False,
            })
            assert versao.status_code == 201, versao.text
            assert enviar("FISCAL-4")["resultado_perfil"]["conflitos_detectados"] == []
    finally:
        client_factory.get_triagem_use_case.cache_clear()



@pytest.mark.parametrize("cnpj", ["00000001000136", "12ABC34501DE35"])
def test_chave_nfe_confere_emitente_numero_e_digito_verificador(cnpj):
    corpo = f"352611{cnpj}55001000000003112345678"
    resto = sum((ord(c) - 48) * (2 + i % 8) for i, c in enumerate(reversed(corpo))) % 11
    chave = corpo + str(0 if resto < 2 else 11 - resto)
    formatada = " ".join(chave[i:i + 4].lower() for i in range(0, len(chave), 4))
    assert chave_nfe_consistente(formatada, cnpj, "003") == chave
    assert chave_nfe_consistente(formatada, cnpj, "00004") is None
    assert chave_nfe_consistente(formatada, "00000001000217", "3") is None
    assert chave_nfe_consistente(chave[:-1] + str((int(chave[-1]) + 1) % 10), cnpj, "3") is None


def test_chave_inventada_no_txt_nao_e_usada_para_dupla_identificacao():
    chave = ler_nfe_xml((EXEMPLOS / "nfe_ficticia_chave.xml").read_bytes()).chave_acesso
    modelo = Mock()
    modelo.processar_documento.return_value = {
        "tipo_documento": "Nota fiscal", "numero_nota": "003", "cnpj_emitente": "00000001000136",
        "valor_total_centavos": 12500, "itens": [{"descricao": "Material", "valor_total_centavos": 12500}],
        "score_confianca": 0.97, "chave_acesso_nfe": chave,
    }
    resultado = FISCAL_V3.criar_grafo(modelo).invoke({
        "documento_id": "DOC", "tipo_arquivo": "TEXTO", "conteudo": "Nota 003 com total de 125,00.",
    })
    assert resultado["dados_llm"]["chave_acesso_nfe"] is None
    assert [item["codigo"] for item in resultado["conflitos_detectados"]] == ["chave_nfe_inconsistente"]


@pytest.mark.parametrize("ordem", [
    ("nfe_ficticia_chave.xml", "nota_fiscal_chave.txt"),
    ("nota_fiscal_chave.txt", "nfe_ficticia_chave.xml"),
])
def test_mesma_chave_em_xml_e_txt_vai_para_revisao(tmp_path, ordem):
    cfg = Settings(
        _env_file=None, APP_MODE="presentation", STORAGE_MODE="memory", AUTH_ENABLED=False,
        DOCTRIAGEM_PERFIS_DB=str(tmp_path / "perfis.sqlite3"),
    )
    client_factory.get_triagem_use_case.cache_clear()
    try:
        with patch.object(catalogo_factory, "settings", cfg), patch.object(client_factory, "settings", cfg), patch.object(
            client_factory, "get_storage_adapter", return_value=MemoryStorageAdapter(),
        ), TestClient(app) as cliente:
            resultados = []
            for indice, nome in enumerate(ordem, start=1):
                resposta = cliente.post("/triagem/upload", data={
                    "perfil_dominio": "fiscal", "documento_id": f"CHAVE-{indice}", "canal_origem": "Ambulatorio",
                }, files={"arquivo": (nome, (EXEMPLOS / nome).read_bytes(), "application/xml" if nome.endswith(".xml") else "text/plain")})
                assert resposta.status_code == 200, resposta.text
                resultados.append(resposta.json()["resultado_perfil"])
            primeiro, segundo = resultados
            assert not primeiro["requer_revisao"]
            assert primeiro["campos_extraidos"]["chave_acesso_nfe"] == segundo["campos_extraidos"]["chave_acesso_nfe"]
            assert [item["codigo"] for item in segundo["conflitos_detectados"]] == ["chave_nfe_repetida"]
            assert segundo["requer_revisao"] and not segundo["alta_prioridade"]
    finally:
        client_factory.get_triagem_use_case.cache_clear()
