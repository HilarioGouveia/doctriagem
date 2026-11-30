"""Índice lexical e semântico por execução para recuperação de trechos."""
from collections import Counter
from datetime import datetime, timedelta, timezone
from io import BytesIO
import json
import logging
import re
from threading import Lock
from unicodedata import normalize

from pypdf import PdfReader

from application.use_cases.identidade_documento import caminho_execucao

logger = logging.getLogger(__name__)
VERSAO = "lexical-v1"
_lock = Lock()
PRAZO_EXECUCAO = timedelta(minutes=15)


def chave_indice(documento_id, execucao_id):
    return f"indices_rag/{caminho_execucao(documento_id, execucao_id)}.json"


def metadados(indice):
    dados = {chave: valor for chave, valor in indice.items() if chave not in {"trechos", "termos", "vetores"}}
    if dados["estado"] in {"na_fila", "indexando"}:
        if datetime.now(timezone.utc) - datetime.fromisoformat(dados["atualizado_em"]) >= PRAZO_EXECUCAO:
            dados["estado"] = "interrompido"
    return dados


def reservar(storage, bucket, doc, *, reindexar=False):
    armazenamento = doc.get("armazenamento_oci") or {}
    if armazenamento.get("status_backup") != "sucesso" or not armazenamento.get("caminho_documento_bruto"):
        return None
    chave = chave_indice(doc["documento_id"], doc["execucao_id"])
    agora = datetime.now(timezone.utc)
    with _lock:
        atual = storage.obter_json(bucket, chave) or {}
        estado = atual.get("estado")
        if estado in {"na_fila", "indexando"}:
            if agora - datetime.fromisoformat(atual["atualizado_em"]) < PRAZO_EXECUCAO:
                return None
        elif estado == "indexado" and not reindexar:
            return None
        reserva = {
            "estado": "na_fila", "versao_indice": VERSAO, "atualizado_em": agora.isoformat(),
            "documento_id": doc["documento_id"], "execucao_id": doc["execucao_id"],
            "perfil": (doc.get("resultado_perfil") or {}).get("perfil"),
            "quantidade_trechos": 0,
        }
        if not storage.salvar_json(bucket, chave, reserva):
            raise RuntimeError("Falha ao salvar a indexação na fila.")
        return reserva


def _texto(storage, bucket, doc):
    original = storage.obter_arquivo(bucket, doc["armazenamento_oci"]["caminho_documento_bruto"])
    if not original:
        raise ValueError("Original indisponível.")
    tipo = doc.get("tipo_arquivo")
    if tipo in {"TEXTO", "JSON", "XML"}:
        return original.decode("utf-8-sig"), "texto_original"
    if tipo == "PDF":
        try:
            texto = "\n".join(pagina.extract_text() or "" for pagina in PdfReader(BytesIO(original)).pages)
        except Exception:
            texto = ""
        if texto.strip():
            return texto, "texto_original"
    campos = (doc.get("resultado_perfil") or {}).get("campos_extraidos") or doc.get("dados_extraidos")
    if not campos or doc.get("erro_extracao"):
        raise ValueError("Não há texto extraído para indexar.")
    return json.dumps(campos, ensure_ascii=False, indent=2), "campos_extraidos"


def indexar(storage, bucket, doc, reserva, embeddings=None):
    chave = chave_indice(reserva["documento_id"], reserva["execucao_id"])
    indice = {**reserva, "estado": "indexando", "atualizado_em": datetime.now(timezone.utc).isoformat()}
    try:
        if not storage.salvar_json(bucket, chave, indice):
            raise RuntimeError("Falha ao registrar início da indexação.")
        texto, fonte = _texto(storage, bucket, doc)
        texto = " ".join(texto.split())
        if not texto:
            raise ValueError("Não há texto para indexar.")
        trechos = []
        inicio = 0
        while inicio < len(texto):
            fim = min(inicio + 1200, len(texto))
            if fim < len(texto):
                corte = texto.rfind(" ", inicio + 600, fim)
                if corte != -1:
                    fim = corte
            trechos.append(texto[inicio:fim].strip())
            if fim == len(texto):
                break
            inicio = fim - 150
        agora = datetime.now(timezone.utc).isoformat()
        termos = {}
        for numero, trecho in enumerate(trechos, start=1):
            for termo in _termos(trecho):
                termos.setdefault(termo, []).append(numero)
        dados = {
            **indice, "estado": "indexado", "atualizado_em": agora, "indexado_em": agora,
            "fonte": fonte, "quantidade_trechos": len(trechos), "trechos": trechos, "termos": termos,
        }
        if embeddings is not None:
            try:
                vetores = []
                for inicio in range(0, len(trechos), 16):
                    lote = trechos[inicio:inicio + 16]
                    vetores.extend(embeddings.gerar([f"title: none | text: {trecho}" for trecho in lote]))
                dados.update(versao_indice="hibrido-v1", modelo_semantico=embeddings.modelo, vetores=vetores)
            except (ValueError, TypeError, AttributeError, ArithmeticError, OSError):
                logger.info("Índice por termos mantido para %s.", reserva["execucao_id"])
        dados["atualizado_em"] = dados["indexado_em"] = datetime.now(timezone.utc).isoformat()
        if not storage.salvar_json(bucket, chave, dados):
            raise RuntimeError("Falha ao gravar o índice.")
    except Exception:
        logger.warning("Falha na indexação da execução %s.", reserva["execucao_id"])
        try:
            storage.salvar_json(bucket, chave, {
                **indice, "estado": "falha", "atualizado_em": datetime.now(timezone.utc).isoformat(),
            })
        except Exception:
            logger.warning("Estado de indexação indisponível para %s.", reserva["execucao_id"])


def _termos(texto):
    sem_acentos = normalize("NFKD", texto.casefold()).encode("ascii", "ignore").decode()
    return set(re.findall(r"[a-z0-9]+", sem_acentos))


def recuperar(indice, consulta, limite):
    ocorrencias = Counter()
    for termo in _termos(consulta):
        ocorrencias.update(indice["termos"].get(termo, ()))
    melhores = sorted(ocorrencias.items(), key=lambda item: (-item[1], item[0]))[:limite]
    return [
        {"trecho": numero, "texto": indice["trechos"][numero - 1], "termos_encontrados": score}
        for numero, score in melhores
    ]
