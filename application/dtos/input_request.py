import base64
import binascii
import json
from enum import Enum
from typing import Optional
from uuid import UUID
from pydantic import BaseModel, Field


def _rejeitar_constante_json(constante: str):
    raise ValueError(f"Constante inválida em JSON: {constante}")


class TipoArquivoEnum(str, Enum):
    PDF = "PDF"
    IMAGEM = "IMAGEM"
    JSON = "JSON"
    TEXTO = "TEXTO"
    XML = "XML"


class TriagemRequestDTO(BaseModel):
    """Schema de entrada para requisição de processamento clínico."""
    perfil_dominio: str = "clinico"
    acompanhamento_id: UUID | None = None
    documento_id: str = Field(
        ..., min_length=1,
        description="Identificador único do documento", 
        examples=["DOC-CLIN-2026-8942"]
    )
    tipo_arquivo: TipoArquivoEnum = Field(
        ..., 
        description="Formato do arquivo enviado"
    )
    documento_texto: Optional[str] = Field(
        None, 
        description="Conteúdo textual bruto extraído ou enviado diretamente"
    )
    arquivo_base64: Optional[str] = Field(
        None, 
        description="Arquivo em Base64: PDF, imagem, TXT ou JSON UTF-8 (BOM opcional)"
    )
    canal_origem: str = Field(
        ..., 
        description="Origem da solicitação", 
        examples=["Pronto_Socorro", "Ambulatorio", "Recepcao"]
    )

    def conteudo_para_extracao(self) -> Optional[str]:
        """Decodifica arquivos textuais sem reinterpretar texto enviado literalmente."""
        if self.tipo_arquivo == TipoArquivoEnum.XML:
            try:
                if not self.arquivo_base64 or not base64.b64decode(self.arquivo_base64, validate=True):
                    raise ValueError
            except (binascii.Error, ValueError) as exc:
                raise ValueError("Envie um arquivo XML em Base64 válido.") from exc
            return self.arquivo_base64

        if self.tipo_arquivo == TipoArquivoEnum.JSON:
            try:
                texto = (
                    base64.b64decode(self.arquivo_base64, validate=True).decode("utf-8-sig")
                    if self.arquivo_base64 else (self.documento_texto or "").removeprefix("\ufeff")
                )
                json.loads(texto, parse_constant=_rejeitar_constante_json)
            except (ValueError, RecursionError) as exc:
                raise ValueError("Envie um JSON válido em UTF-8 (BOM opcional).") from exc
            return texto

        if self.tipo_arquivo == TipoArquivoEnum.TEXTO and self.arquivo_base64:
            try:
                bruto = base64.b64decode(self.arquivo_base64, validate=True)
                texto = bruto.decode("utf-8-sig")
            except (binascii.Error, ValueError, UnicodeError) as exc:
                raise ValueError("TXT deve conter Base64 válido e texto UTF-8 (BOM opcional).") from exc
            if not texto.strip() or any(ord(c) < 32 and c not in "\n\r\t" for c in texto):
                raise ValueError("TXT vazio ou com conteúdo binário não permitido.")
            return texto
        return self.arquivo_base64 if self.arquivo_base64 else self.documento_texto
