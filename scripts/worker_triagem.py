"""Consumidor da fila PostgreSQL para a triagem documental."""
import logging
from base64 import b64encode
from itertools import cycle
from signal import SIGINT, SIGTERM, signal
from threading import Event
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from application.dtos.resultado_perfil import ResultadoPerfilDTO
from functools import lru_cache
from infrastructure.oci_client.catalogo_factory import get_catalogo_perfis
from application.perfis_triagem import PERFIS_VERSIONADOS
from application.use_cases.reenvio_fiscal import conferir_reenvio_fiscal
from config.settings import settings
from infrastructure.adapters.gemini_llm_adapter import GeminiLLMAdapter
from infrastructure.adapters.ollama_llm_adapter import OllamaLLMAdapter
from infrastructure.adapters.presentation_llm_adapter import adaptadores_simulados
from infrastructure.adapters.tesseract_ocr import TesseractOCR
from infrastructure.oci_client.storage_factory import get_storage_adapter


logger = logging.getLogger(__name__)
MAX_TENTATIVAS = 3
RESERVA_SEGUNDOS = 120
TIPOS = {
    "application/pdf": "PDF",
    "image/jpeg": "IMAGEM",
    "image/png": "IMAGEM",
    "text/plain": "TEXTO",
    "application/json": "JSON",
    "application/xml": "XML",
}


def reservar(banco, classe_preferida, segundos=RESERVA_SEGUNDOS):
    with banco.transaction():
        banco.execute(
            """
            UPDATE doctriagem.execucoes
            SET estado = 'falhou', reserva_id = NULL, reserva_expira_em = NULL,
                triagem_finalizada_em = clock_timestamp(),
                erro = '{"codigo":"tentativas_esgotadas"}'::jsonb
            WHERE estado = 'processando'
              AND reserva_expira_em <= now() AND tentativas >= %s
            """,
            (MAX_TENTATIVAS,),
        )
        return banco.execute(
            """
            WITH proxima AS (
                SELECT id FROM doctriagem.execucoes
                WHERE (estado = 'pendente' AND disponivel_em <= now())
                   OR (estado = 'processando' AND reserva_expira_em <= now())
                ORDER BY (classe_atendimento = %s) DESC, disponivel_em, criada_em, id
                LIMIT 1
                FOR UPDATE SKIP LOCKED
            )
            UPDATE doctriagem.execucoes e
            SET estado = 'processando', tentativas = e.tentativas + 1,
                analise_iniciada_em = coalesce(e.analise_iniciada_em, clock_timestamp()),
                reserva_id = %s, reserva_expira_em = now() + make_interval(secs => %s)
            FROM proxima, doctriagem.documentos d
            WHERE e.id = proxima.id AND d.id = e.documento_id
            RETURNING e.id, e.documento_id, e.reserva_id, e.tentativas, e.perfil, e.versao_perfil,
                      d.chave_original, d.tipo_midia
            """,
            (classe_preferida, uuid4(), segundos),
        ).fetchone()


def finalizar(banco, tarefa, estado, resultado=None, erro=None):
    espera = 2 ** tarefa["tentativas"] if estado == "pendente" else 0
    return banco.execute(
        """
        UPDATE doctriagem.execucoes
        SET estado = %s, resultado = %s, erro = %s,
            triagem_finalizada_em = CASE WHEN %s = 'pendente' THEN NULL ELSE clock_timestamp() END,
            reserva_id = NULL, reserva_expira_em = NULL,
            disponivel_em = now() + make_interval(secs => %s)
        WHERE id = %s AND reserva_id = %s AND reserva_expira_em > now()
        """,
        (
            estado, Jsonb(resultado) if resultado is not None else None,
            Jsonb(erro) if erro is not None else None, estado, espera, tarefa["id"], tarefa["reserva_id"],
        ),
    ).rowcount == 1


def avaliar_documento(grafo, entrada, original, *, modelo_local, grafo_externo=None):
    local = grafo.invoke(entrada)
    if entrada["tipo_arquivo"] == "XML":
        return local, {"provedor": "xml_nfe", "modelo": None}, False
    origem = {"provedor": "ollama" if modelo_local else "simulado", "modelo": modelo_local}
    erro_local = local.get("erro_extracao") or {}
    baixa_confianca = local.get("score_confianca", 0) < settings.DOCTRIAGEM_CONFIANCA_LOCAL
    if not modelo_local:
        return local, origem, False
    motivo = erro_local.get("codigo") or (
        "baixa_confianca" if baixa_confianca else
        "validacao_requer_revisao" if local.get("requer_auditoria_humana") else None
    )
    if not grafo_externo or not motivo or motivo == "texto_invalido":
        return local, {**origem, "motivo_escalonamento": motivo}, baixa_confianca

    entrada_externa = entrada.copy()
    if entrada["tipo_arquivo"] in {"TEXTO", "JSON"}:
        entrada_externa["conteudo"] = original.decode("utf-8-sig")
    externa = grafo_externo.invoke(entrada_externa)
    trilha = {
        **origem, "motivo_escalonamento": motivo,
        "modelo_local": modelo_local, "modelo_externo": settings.GEMINI_MODEL_NAME,
    }
    if externa.get("erro_extracao"):
        return local, {**trilha, "falha_externa": externa["erro_extracao"]["codigo"]}, True

    critico_local = bool(local.get("achado_critico"))
    critico_externo = bool(externa.get("achado_critico"))
    divergencia = not erro_local and critico_local != critico_externo
    if critico_local and not critico_externo:
        return local, {**trilha, "divergencia_criticidade": True}, True
    return externa, {
        **trilha, "provedor": "gemini", "modelo": settings.GEMINI_MODEL_NAME,
        "divergencia_criticidade": divergencia,
    }, divergencia


def processar_proxima(banco, storage, bucket, grafos, classe_preferida, *, modelo_local=None, grafos_externos=None, resolver_grafos=None):
    segundos = RESERVA_SEGUNDOS
    if modelo_local:
        segundos += settings.DOCTRIAGEM_OLLAMA_TIMEOUT
        if settings.DOCTRIAGEM_OCR_ATIVO:
            segundos += settings.DOCTRIAGEM_OCR_TIMEOUT
        if grafos_externos:
            segundos += (settings.GEMINI_TIMEOUT_MS + 999) // 1000
    tarefa = reservar(banco, classe_preferida, segundos=segundos)
    if not tarefa:
        return False

    chave_perfil = (tarefa["perfil"], tarefa["versao_perfil"])
    try:
        grafo = grafos.get(chave_perfil)
        grafo_externo = (grafos_externos or {}).get(chave_perfil)
        if grafo is None and resolver_grafos is not None:
            grafo, grafo_externo = resolver_grafos(*chave_perfil)
        if grafo is None:
            logger.warning("Perfil de triagem indisponível na execução %s.", tarefa["id"])
            finalizar(banco, tarefa, "falhou", erro={
                "codigo": "perfil_indisponivel",
                "mensagem": "A versão do perfil desta execução não está disponível no worker.",
            })
            return True

        original = storage.obter_arquivo(bucket, tarefa["chave_original"])
        if not original:
            raise ValueError("Original indisponível.")
        entrada = {
            "documento_id": str(tarefa["documento_id"]),
            "conteudo": b64encode(original).decode("ascii"),
            "tipo_arquivo": TIPOS[tarefa["tipo_midia"]],
        }
        decisao, origem, revisao_adicional = avaliar_documento(
            grafo, entrada, original, modelo_local=modelo_local, grafo_externo=grafo_externo
        )
        decisao = conferir_reenvio_fiscal(
            storage, bucket, original, entrada["documento_id"], decisao, fluxo="assincrono",
        )
    except Exception as exc:
        logger.warning("Falha na execução %s (%s).", tarefa["id"], type(exc).__name__)
        estado = "falhou" if tarefa["tentativas"] >= MAX_TENTATIVAS else "pendente"
        finalizar(banco, tarefa, estado, erro={"codigo": "processamento_indisponivel"})
        return True

    perfil = ResultadoPerfilDTO.da_decisao(*chave_perfil, decisao, revisao_adicional=revisao_adicional)
    resultado = {
        **perfil.model_dump(mode="json"),
        "modo": "deterministico" if entrada["tipo_arquivo"] == "XML" else ("ia" if modelo_local else "simulado"),
        "extracao": origem,
    }
    finalizar(
        banco, tarefa, "aguardando_revisao" if perfil.requer_revisao else "concluida",
        resultado=resultado, erro=decisao.get("erro_extracao"),
    )
    return True


def main():
    dsn = settings.DOCTRIAGEM_DATABASE_URL.get_secret_value()
    if not dsn or settings.STORAGE_MODE == "memory":
        raise SystemExit("Configure DOCTRIAGEM_DATABASE_URL e armazenamento compartilhado para o worker.")
    logging.basicConfig(level=logging.INFO)
    parar = Event()
    for sinal in (SIGINT, SIGTERM):
        signal(sinal, lambda *_: parar.set())

    storage = get_storage_adapter()
    modelo_local = None
    adaptador_externo = None
    if settings.DOCTRIAGEM_WORKER_LLM == "ollama":
        modelo_local = settings.DOCTRIAGEM_OLLAMA_MODELO
        ocr = TesseractOCR(
            settings.DOCTRIAGEM_OCR_EXECUTAVEL, settings.DOCTRIAGEM_OCR_IDIOMA, settings.DOCTRIAGEM_OCR_TIMEOUT,
        ) if settings.DOCTRIAGEM_OCR_ATIVO else None
        adaptadores = {
            chave: OllamaLLMAdapter(
                settings.DOCTRIAGEM_OLLAMA_URL, modelo_local, settings.DOCTRIAGEM_OLLAMA_TIMEOUT,
                ocr=ocr, esquema=perfil.esquema_extracao, instrucao=perfil.instrucao_extracao,
            ) for chave, perfil in PERFIS_VERSIONADOS.items()
        }
        if settings.DOCTRIAGEM_ESCALONAR_GEMINI:
            if not settings.GEMINI_API_KEY:
                raise SystemExit("Configure GEMINI_API_KEY para habilitar o escalonamento externo.")
            adaptador_externo = GeminiLLMAdapter(
                api_key=settings.GEMINI_API_KEY, model_name=settings.GEMINI_MODEL_NAME,
                timeout_ms=settings.GEMINI_TIMEOUT_MS, max_attempts=1,
            )
    else:
        simulados = adaptadores_simulados()
        adaptadores = {chave: simulados[perfil.id] for chave, perfil in PERFIS_VERSIONADOS.items()}
    grafos = {
        chave: perfil.criar_grafo(adaptadores[(perfil.id, perfil.versao_base)]) for chave, perfil in PERFIS_VERSIONADOS.items()
    }
    grafos_externos = {
        chave: perfil.criar_grafo(adaptador_externo) for chave, perfil in PERFIS_VERSIONADOS.items()
        if perfil.id == "clinico"
    } if adaptador_externo else None
    catalogo = get_catalogo_perfis()

    @lru_cache(maxsize=64)
    def resolver_grafos(perfil_id, versao):
        perfil = catalogo.obter(perfil_id, versao)
        if perfil is None:
            return None, None
        externo = perfil.criar_grafo(adaptador_externo) if adaptador_externo and perfil.id == "clinico" else None
        return perfil.criar_grafo(adaptadores[(perfil.id, perfil.versao_base)]), externo

    prioridades = cycle(("interativa", "interativa", "interativa", "lote"))

    while not parar.is_set():
        try:
            with psycopg.connect(dsn, connect_timeout=5, autocommit=True, row_factory=dict_row) as banco:
                while not parar.is_set():
                    if not processar_proxima(
                        banco, storage, settings.OCI_BUCKET_NAME, grafos, next(prioridades),
                        modelo_local=modelo_local, grafos_externos=grafos_externos, resolver_grafos=resolver_grafos,
                    ):
                        parar.wait(1)
        except psycopg.OperationalError:
            logger.warning("PostgreSQL indisponível; tentando reconectar.")
            parar.wait(5)


if __name__ == "__main__":
    main()
