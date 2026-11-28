"""OCR local com Tesseract e renderização de páginas PDF via PDFium."""
from io import BytesIO
import os
import subprocess
from time import monotonic

import pypdfium2

from domain.exceptions import FalhaExtracaoIA


class TesseractOCR:
    def __init__(self, executavel: str, idioma: str, timeout: int):
        self.executavel = executavel
        self.idioma = idioma
        self.timeout = timeout

    def ler_imagem(self, imagem: bytes, timeout: float | None = None) -> str:
        try:
            processo = subprocess.run(
                [self.executavel, "stdin", "stdout", "-l", self.idioma], input=imagem,
                capture_output=True, check=True, timeout=self.timeout if timeout is None else timeout,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
        except subprocess.TimeoutExpired as exc:
            raise FalhaExtracaoIA("ocr_timeout", "O OCR local atingiu o limite de tempo.") from exc
        except (OSError, subprocess.CalledProcessError) as exc:
            raise FalhaExtracaoIA("ocr_indisponivel", "O Tesseract não conseguiu ler o documento.") from exc
        texto = processo.stdout.decode("utf-8", errors="replace").strip()
        if not texto:
            raise FalhaExtracaoIA("ocr_sem_texto", "O OCR local não encontrou texto legível.")
        return texto

    def ler_paginas_pdf(self, conteudo: bytes, indices: list[int]):
        limite = monotonic() + self.timeout
        try:
            with pypdfium2.PdfDocument(conteudo) as pdf:
                for indice in indices:
                    if monotonic() >= limite:
                        raise FalhaExtracaoIA("ocr_timeout", "O OCR local atingiu o limite de tempo.")
                    pagina = pdf[indice]
                    try:
                        escala = min(200 / 72, 2400 / max(pagina.get_size()))
                        bitmap = pagina.render(scale=escala)
                        try:
                            saida = BytesIO()
                            bitmap.to_pil().save(saida, format="PNG")
                        finally:
                            bitmap.close()
                    finally:
                        pagina.close()
                    restante = limite - monotonic()
                    if restante <= 0:
                        raise FalhaExtracaoIA("ocr_timeout", "O OCR local atingiu o limite de tempo.")
                    yield indice, self.ler_imagem(saida.getvalue(), timeout=restante)
        except (pypdfium2.PdfiumError, ValueError, IndexError) as exc:
            raise FalhaExtracaoIA("pdf_ocr_invalido", "Não foi possível renderizar o PDF para OCR.") from exc
