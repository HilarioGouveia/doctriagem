from base64 import b64encode
from io import BytesIO
from json import dumps
from subprocess import CompletedProcess
from unittest.mock import patch

from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
import pytest

from application.workflows.graph import criar_grafo_triagem
from domain.exceptions import FalhaExtracaoIA
from infrastructure.adapters.ollama_llm_adapter import OllamaLLMAdapter
from infrastructure.adapters.presentation_llm_adapter import resultado_exemplo
from infrastructure.adapters.tesseract_ocr import TesseractOCR


def pdf_de_paginas(*paginas):
    pdf = PdfWriter()
    for texto in paginas:
        pagina = pdf.add_blank_page(width=200, height=200)
        fonte = DictionaryObject({
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        })
        pagina[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): fonte}),
        })
        stream = DecodedStreamObject()
        stream.set_data(
            b"0 0 m 12 12 l S" if texto is None else
            f"BT /F1 12 Tf 10 100 Td ({texto}) Tj ET".encode("ascii")
        )
        pagina.replace_contents(stream)
    saida = BytesIO()
    pdf.write(saida)
    return b64encode(saida.getvalue()).decode("ascii")


def test_pdf_com_texto_envia_paginas_em_ordem_ao_ollama():
    adaptador = OllamaLLMAdapter("http://127.0.0.1:11434", "teste", 1)
    with patch("requests.post") as post:
        post.return_value.json.return_value = {"message": {"content": dumps(resultado_exemplo("rotina"))}}
        resultado = adaptador.processar_documento(pdf_de_paginas("Receita ficticia", "Segunda pagina"), "PDF")
    assert post.call_args.kwargs["json"]["messages"][-1]["content"] == "Receita ficticia\n\nSegunda pagina"
    assert resultado["tipo_documento"] == "Receituário Médico"


@pytest.mark.parametrize("paginas", [(None,), ("Primeira pagina", None)])
def test_pdf_com_pagina_sem_texto_vai_para_revisao_sem_chamar_ollama(paginas):
    grafo = criar_grafo_triagem(OllamaLLMAdapter("http://127.0.0.1:11434", "teste", 1))
    with patch("requests.post") as post:
        estado = grafo.invoke({"documento_id": "teste", "tipo_arquivo": "PDF", "conteudo": pdf_de_paginas(*paginas)})
    post.assert_not_called()
    assert estado["erro_extracao"]["codigo"] == "pdf_sem_texto"
    assert estado["requer_auditoria_humana"]


def test_pdf_invalido_retorna_erro_de_extracao():
    adaptador = OllamaLLMAdapter("http://127.0.0.1:11434", "teste", 1)
    with patch("requests.post") as post:
        with pytest.raises(FalhaExtracaoIA) as erro:
            adaptador.processar_documento("cGRm", "PDF")
    assert erro.value.codigo == "pdf_invalido"
    post.assert_not_called()


def test_pdf_misto_renderiza_so_pagina_sem_texto_e_preserva_ordem():
    ocr = TesseractOCR("tesseract", "por", 10)
    adaptador = OllamaLLMAdapter("http://127.0.0.1:11434", "teste", 1, ocr=ocr)
    with patch("requests.post") as post, patch("subprocess.run") as tesseract:
        tesseract.return_value = CompletedProcess([], 0, stdout=b"Pagina digitalizada")
        post.return_value.json.return_value = {"message": {"content": dumps(resultado_exemplo("rotina"))}}
        adaptador.processar_documento(pdf_de_paginas("Primeira", None, "Terceira"), "PDF")
    tesseract.assert_called_once()
    assert tesseract.call_args.kwargs["input"].startswith(b"\x89PNG\r\n\x1a\n")
    assert post.call_args.kwargs["json"]["messages"][-1]["content"] == "Primeira\n\nPagina digitalizada\n\nTerceira"


def test_imagem_sem_texto_detectado_vai_para_revisao():
    ocr = TesseractOCR("tesseract", "por", 10)
    grafo = criar_grafo_triagem(OllamaLLMAdapter("http://127.0.0.1:11434", "teste", 1, ocr=ocr))
    with patch("requests.post") as post, patch("subprocess.run") as tesseract:
        tesseract.return_value = CompletedProcess([], 0, stdout=b" ")
        estado = grafo.invoke({"tipo_arquivo": "IMAGEM", "conteudo": b64encode(b"imagem").decode()})
    assert tesseract.call_args.args[0] == ["tesseract", "stdin", "stdout", "-l", "por"]
    post.assert_not_called()
    assert estado["erro_extracao"]["codigo"] == "ocr_sem_texto"
    assert estado["requer_auditoria_humana"]
