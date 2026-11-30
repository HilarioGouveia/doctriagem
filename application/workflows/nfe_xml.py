"""Leitura dos campos de triagem no leiaute XML da NF-e (modelo 55)."""
from dataclasses import dataclass
from decimal import Decimal
import re
from xml.etree.ElementTree import Element, ParseError

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

from domain.exceptions import FalhaExtracaoIA

NAMESPACE = "http://www.portalfiscal.inf.br/nfe"
NS = {"nfe": NAMESPACE}
VALOR_XML = re.compile(r"[0-9]{1,13}(?:\.[0-9]{1,2})?")


@dataclass
class LeituraNFe:
    campos: dict
    chave_acesso: str | None
    total_produtos_centavos: int | None
    itens_compoem_total: list[bool | None]


def ler_campo(elemento: Element, caminho: str) -> str | None:
    return elemento.findtext(caminho, default="", namespaces=NS).strip() or None


def ler_centavos(elemento: Element, caminho: str) -> int | None:
    valor = ler_campo(elemento, caminho)
    return int(Decimal(valor) * 100) if valor and VALOR_XML.fullmatch(valor) else None


def ler_nfe_xml(conteudo: bytes) -> LeituraNFe:
    try:
        raiz = ElementTree.fromstring(conteudo, forbid_dtd=True)
    except (ParseError, DefusedXmlException, ValueError) as exc:
        raise FalhaExtracaoIA("xml_nfe_invalido", "O XML da NF-e é inválido ou contém uma estrutura não suportada.") from exc

    if raiz.tag == f"{{{NAMESPACE}}}NFe":
        notas = [raiz]
    elif raiz.tag == f"{{{NAMESPACE}}}nfeProc":
        notas = raiz.findall("nfe:NFe", NS)
    else:
        notas = []
    info = notas[0].findall("nfe:infNFe", NS) if len(notas) == 1 else []
    if len(info) != 1 or ler_campo(info[0], "nfe:ide/nfe:mod") != "55":
        raise FalhaExtracaoIA("xml_nfe_nao_reconhecido", "O XML deve conter uma NF-e no modelo 55.")

    nota = info[0]
    itens = []
    compoem_total = []
    for detalhe in nota.findall("nfe:det", NS):
        indicador = ler_campo(detalhe, "nfe:prod/nfe:indTot")
        compoem_total.append({"0": False, "1": True}.get(indicador))
        itens.append({
            "descricao": ler_campo(detalhe, "nfe:prod/nfe:xProd") or "Item sem descrição",
            "valor_total_centavos": ler_centavos(detalhe, "nfe:prod/nfe:vProd"),
        })
    identificador = nota.get("Id", "")
    return LeituraNFe(
        chave_acesso=identificador[3:] if identificador.startswith("NFe") else None,
        campos={
            "tipo_documento": "Nota fiscal", "numero_nota": ler_campo(nota, "nfe:ide/nfe:nNF"),
            "cnpj_emitente": ler_campo(nota, "nfe:emit/nfe:CNPJ"),
            "valor_total_centavos": ler_centavos(nota, "nfe:total/nfe:ICMSTot/nfe:vNF"),
            "itens": itens, "score_confianca": 1.0,
        },
        total_produtos_centavos=ler_centavos(nota, "nfe:total/nfe:ICMSTot/nfe:vProd"),
        itens_compoem_total=compoem_total,
    )
