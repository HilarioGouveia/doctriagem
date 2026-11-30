from base64 import b64encode
from pathlib import Path
from unittest.mock import patch
import json

import pytest

from application.perfis_triagem import FISCAL_V1
from application.workflows.fiscal import cnpj_valido
from infrastructure.adapters.ollama_llm_adapter import OllamaLLMAdapter
from infrastructure.adapters.presentation_llm_adapter import FiscalSimuladoAdapter


def test_cnpj_numerico_e_alfanumerico():
    assert cnpj_valido("00.000.001/0001-36")
    assert cnpj_valido("12.ABC.345/01DE-35")
    assert not cnpj_valido("12.ABC.345/01DE-36")
    assert not cnpj_valido("00.000.000/0000-00")


@pytest.mark.parametrize(("arquivo", "revisao"), [
    ("nota_fiscal.txt", False), ("nota_fiscal_divergente.txt", True),
])
def test_perfil_fiscal_simulado_confere_totais(arquivo, revisao):
    exemplo = Path(__file__).resolve().parents[2] / "presentation_examples" / arquivo
    grafo = FISCAL_V1.criar_grafo(FiscalSimuladoAdapter())
    resultado = grafo.invoke({"conteudo": b64encode(exemplo.read_bytes()).decode("ascii"), "tipo_arquivo": "TEXTO"})
    assert resultado["requer_auditoria_humana"] is revisao
    assert resultado["destino_principal"] == "Conferencia_Fiscal"
    assert not resultado["achado_critico"]
    if revisao:
        assert "divergente" in resultado["justificativa_roteamento"]


def test_ollama_recebe_esquema_fiscal():
    adaptador = OllamaLLMAdapter("http://127.0.0.1:11434", "modelo", 1,
                                esquema=FISCAL_V1.esquema_extracao, instrucao=FISCAL_V1.instrucao_extracao)
    with patch("requests.post") as post:
        post.return_value.json.return_value = {"message": {"content": json.dumps({
            "tipo_documento": "Nota fiscal", "numero_nota": "123", "score_confianca": 0.9,
            "cnpj_emitente": None, "valor_total_centavos": None, "itens": [],
        })}}
        resultado = adaptador.processar_documento(b64encode(b"Nota 123").decode(), "TEXTO")
    assert resultado["numero_nota"] == "123"
    assert "cnpj_emitente" in post.call_args.kwargs["json"]["format"]["properties"]
