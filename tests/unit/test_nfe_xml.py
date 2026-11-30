from base64 import b64encode
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from application.perfis_triagem import FISCAL_V1, FISCAL_V3
from presentation.api.main import app
from scripts.worker_triagem import avaliar_documento, processar_proxima


EXEMPLO = Path(__file__).resolve().parents[2] / "presentation_examples" / "nfe_ficticia.xml"


def conferir(xml):
    llm = Mock()
    externa = Mock()
    grafo = FISCAL_V1.criar_grafo(llm)
    entrada = {"tipo_arquivo": "XML", "conteudo": b64encode(xml).decode("ascii")}
    decisao, origem, revisao_adicional = avaliar_documento(grafo, entrada, xml, modelo_local="teste", grafo_externo=externa)
    llm.processar_documento.assert_not_called()
    externa.invoke.assert_not_called()
    assert origem == {"provedor": "xml_nfe", "modelo": None}
    assert not revisao_adicional
    return decisao


def test_nfe_separa_total_da_nota_dos_produtos():
    decisao = conferir(EXEMPLO.read_bytes())
    dados = decisao["dados_llm"]
    assert dados["numero_nota"] == "003"
    assert dados["cnpj_emitente"] == "00000001000136"
    assert dados["valor_total_centavos"] == 13000
    assert dados["valor_total_produtos_centavos"] == 12500
    assert not decisao["requer_auditoria_humana"]


def test_nfe_com_total_de_produtos_divergente_exige_revisao():
    xml = EXEMPLO.read_bytes().replace(b"<ICMSTot><vProd>125.00", b"<ICMSTot><vProd>124.00")
    decisao = conferir(xml)
    assert decisao["requer_auditoria_humana"]
    assert "Total de produtos do XML divergente" in decisao["justificativa_roteamento"]


@pytest.mark.parametrize(("xml", "codigo"), [
    (b"<incompleto>", "xml_nfe_invalido"),
    (b"<!DOCTYPE NFe><NFe/>", "xml_nfe_invalido"),
    (EXEMPLO.read_bytes().replace(b"<mod>55", b"<mod>65"), "xml_nfe_nao_reconhecido"),
])
def test_xml_fora_do_formato_seguro_exige_revisao(xml, codigo):
    decisao = conferir(xml)
    assert decisao["erro_extracao"]["codigo"] == codigo
    assert decisao["requer_auditoria_humana"]


def test_xml_restrito_ao_perfil_fiscal():
    with TestClient(app) as cliente:
        resposta = cliente.post("/ingestao/documentos", data={"perfil_dominio": "clinico"},
                               files={"arquivo": ("nfe.xml", EXEMPLO.read_bytes(), "application/xml")})
    assert resposta.status_code == 415


def test_ingestao_xml_usa_perfil_fiscal_e_preserva_original():
    original = EXEMPLO.read_bytes()
    with TestClient(app) as cliente, patch(
        "presentation.api.routers.ingestao_router.registrar_documento", return_value={"estado": "pendente"}
    ) as registrar:
        resposta = cliente.post("/ingestao/documentos", data={"perfil_dominio": "fiscal"},
                               files={"arquivo": ("nfe.xml", original, "application/xml")})
    assert resposta.status_code == 202, resposta.text
    assert registrar.call_args.args[2] is FISCAL_V3
    assert registrar.call_args.args[-2:] == (".xml", original)


def test_worker_registra_origem_deterministica_da_nfe():
    tarefa = {"id": uuid4(), "documento_id": uuid4(), "perfil": "fiscal", "versao_perfil": "1",
              "chave_original": "recebidos/exemplo.xml", "tipo_midia": "application/xml"}
    armazenamento = Mock()
    armazenamento.obter_arquivo.return_value = EXEMPLO.read_bytes()
    modelo = Mock()
    grafos = {("fiscal", "1"): FISCAL_V1.criar_grafo(modelo)}
    with patch("scripts.worker_triagem.reservar", return_value=tarefa), patch("scripts.worker_triagem.finalizar") as fim:
        assert processar_proxima(Mock(), armazenamento, "bucket", grafos, "interativa", modelo_local="teste")
    modelo.processar_documento.assert_not_called()
    assert fim.call_args.args[2] == "concluida"
    assert fim.call_args.kwargs["resultado"]["modo"] == "deterministico"
