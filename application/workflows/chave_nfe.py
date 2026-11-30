"""Normalização e validação local da chave de acesso da NF-e."""
from base64 import b64decode
import re


def chave_nfe_consistente(valor: str, cnpj: str | None, numero_nota: str | None) -> str | None:
    chave = re.sub(r"\s+", "", valor).upper()
    if not re.fullmatch(r"[0-9]{6}[0-9A-Z]{12}[0-9]{2}55[0-9]{22}", chave):
        return None
    cnpj_limpo = re.sub(r"[./\s-]", "", cnpj or "").upper()
    numero = (numero_nota or "").strip()
    if chave[6:20] != cnpj_limpo or not re.fullmatch(r"[0-9]{1,9}", numero) or chave[25:34] != numero.zfill(9):
        return None

    # Módulo 11 da chave, incluindo a conversão ASCII menos 48 do CNPJ alfanumérico.
    soma = sum((ord(caractere) - 48) * (2 + indice % 8) for indice, caractere in enumerate(reversed(chave[:-1])))
    resto = soma % 11
    dv = 0 if resto < 2 else 11 - resto
    return chave if chave[-1] == str(dv) else None


def chave_consta_no_texto(chave: str, conteudo: str) -> bool:
    # No Streamlit o TXT é decodificado antes do grafo; o worker também aceita Base64.
    try:
        conteudo = b64decode(conteudo, validate=True).decode("utf-8-sig")
    except (ValueError, UnicodeError):
        pass
    padrao = r"\s*".join(chave)
    return re.search(rf"(?<![A-Z0-9]){padrao}(?![A-Z0-9])", conteudo.upper()) is not None
