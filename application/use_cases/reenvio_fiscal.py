"""Detecta o mesmo original fiscal e a mesma chave de NF-e entre envios."""
from hashlib import sha256

from application.workflows.state import WorkflowTriagemState
from domain.ports.storage_port import StoragePort


def registrar_envio(storage: StoragePort, bucket: str, chave: str, envio: dict) -> tuple[bool, dict | None]:
    anterior = storage.obter_json(bucket, chave)
    if anterior is None:
        if storage.criar_json_exclusivo(bucket, chave, envio):
            return True, None
        anterior = storage.obter_json(bucket, chave)
    return anterior == envio, anterior


def conferir_reenvio_fiscal(
    storage: StoragePort, bucket: str, original: bytes, documento_id: str, decisao: WorkflowTriagemState, *, fluxo: str,
) -> WorkflowTriagemState:
    if not decisao.get("verificar_reenvio_fiscal"):
        return decisao

    chave_original = f"cadastros-fiscais/sha256/{sha256(original).hexdigest()}.json"
    envio = {"documento_id": documento_id, "fluxo": fluxo}
    proprio, anterior = registrar_envio(storage, bucket, chave_original, envio)
    codigo = "reenvio_fiscal"
    mensagem = "Um arquivo fiscal idêntico já foi recebido em outro envio. Confira antes de aprovar."
    if proprio:
        chave_nfe = (decisao.get("dados_llm") or {}).get("chave_acesso_nfe")
        if not chave_nfe:
            return decisao
        chave_identidade = f"cadastros-fiscais/nfe/{sha256(chave_nfe.encode('ascii')).hexdigest()}.json"
        proprio, anterior = registrar_envio(storage, bucket, chave_identidade, envio)
        if proprio:
            return decisao
        codigo = "chave_nfe_repetida"
        mensagem = "A mesma chave de acesso da NF-e consta em outro envio. Confira os documentos antes de aprovar."

    if not isinstance(anterior, dict) or not anterior.get("documento_id"):
        codigo = "verificacao_reenvio_indisponivel"
        mensagem = "Não foi possível confirmar a verificação de reenvio fiscal. Confira o original antes de aprovar."
    conflitos = [
        *(decisao.get("conflitos_detectados") or []),
        {"codigo": codigo, "mensagem": mensagem},
    ]
    justificativa = decisao.get("justificativa_roteamento") if decisao.get("requer_auditoria_humana") else None
    return {
        **decisao,
        "requer_auditoria_humana": True,
        "conflitos_detectados": conflitos,
        "justificativa_roteamento": f"{justificativa} {mensagem}" if justificativa else mensagem,
    }
