"""Consultas do painel. Não realizam chamadas de inferência ou envio de alertas."""
from datetime import date, datetime, time, timedelta, timezone
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response

from infrastructure.oci_client.client_factory import get_triagem_use_case
from config.settings import settings
from application.use_cases.acompanhar_fluxo import chave_fluxo, consultar_fluxo
from application.use_cases.identidade_documento import listar_relatorios
from application.use_cases.indicadores import FUSO_PAINEL, registro_assincrono, registro_sincrono, resumir_indicadores
from application.perfis_triagem import PERFIS_PUBLICADOS
from infrastructure.oci_client.catalogo_factory import get_catalogo_perfis
from presentation.api.routers.ingestao_router import conectar

router = APIRouter(prefix="/triagem", tags=["Painel"])


@router.get("/indicadores")
def consultar_indicadores(
    inicio: date, fim: date, fluxo: Literal["todos", "sincrono", "assincrono"] = "todos",
    perfil: str | None = None,
):
    if inicio > fim or fim == date.max:
        raise HTTPException(422, "Informe um período válido.")
    if perfil is not None and perfil not in PERFIS_PUBLICADOS:
        raise HTTPException(422, "Perfil de triagem desconhecido.")
    de = datetime.combine(inicio, time.min, FUSO_PAINEL)
    ate = datetime.combine(fim + timedelta(days=1), time.min, FUSO_PAINEL)
    registros = []
    indisponiveis = {}
    assincrono_configurado = bool(settings.DOCTRIAGEM_DATABASE_URL.get_secret_value())
    if fluxo != "assincrono":
        try:
            from infrastructure.oci_client.storage_factory import get_storage_adapter

            fatos = consultar_fluxo(get_storage_adapter(), settings.OCI_BUCKET_NAME)
            registros.extend(registro_sincrono(registro) for registro in fatos)
        except Exception:
            indisponiveis["sincrono"] = "Armazenamento indisponível."
    if fluxo != "sincrono" and assincrono_configurado:
        try:
            with conectar() as banco:
                linhas = banco.execute(
                    """
                    SELECT documento_id, perfil, estado, criada_em, analise_iniciada_em,
                           triagem_finalizada_em, revisao_concluida_em, reprocessamento_de,
                           resultado, erro
                    FROM doctriagem.execucoes
                    WHERE (triagem_finalizada_em >= %s AND triagem_finalizada_em < %s)
                       OR (revisao_concluida_em >= %s AND revisao_concluida_em < %s)
                       OR estado = 'aguardando_revisao'
                    """,
                    (de, ate, de, ate),
                ).fetchall()
            registros.extend(registro_assincrono(linha) for linha in linhas)
        except HTTPException as exc:
            indisponiveis["assincrono"] = exc.detail
    elif fluxo == "assincrono":
        indisponiveis["assincrono"] = "PostgreSQL da ingestão não configurado."

    perfis = (perfil,) if perfil else PERFIS_PUBLICADOS
    tempos_manuais = {}
    try:
        catalogo = get_catalogo_perfis()
        tempos_manuais = {chave: catalogo.obter_ativo(chave).tempo_manual_minutos for chave in perfis}
    except Exception:
        indisponiveis["estimativa"] = "Referências de tempo manual indisponíveis."

    filtrados = (registro for registro in registros if perfil is None or registro.perfil == perfil)
    indicadores = resumir_indicadores(filtrados, de, ate, datetime.now(timezone.utc), tempos_manuais)
    return {"indicadores": indicadores, "fontes_indisponiveis": indisponiveis}


@router.get("/armazenamento/objetos")
def listar_objetos_armazenados(use_case=Depends(get_triagem_use_case)):
    areas = {"recebidos/": "Documentos recebidos", "processados/": "Documentos processados", "auditoria_humana/": "Revisão humana", "fluxo/": "Acompanhamento interno"}
    objetos = []
    contagens = {}
    try:
        for prefixo, area in areas.items():
            chaves = sorted(set(use_case.storage.listar_objetos_por_prefixo(use_case.bucket_name, prefixo)))
            contagens[prefixo] = len(chaves)
            for chave in chaves:
                nome = chave.rsplit("/", 1)[-1]
                extensao = nome.rsplit(".", 1)[-1].upper() if "." in nome else "Não informado"
                objetos.append({"area": area, "nome": nome, "caminho": chave, "tipo": extensao, "estado": "Listado no armazenamento"})
    except Exception:
        raise HTTPException(503, "Não foi possível listar os objetos. Confira a conexão e as permissões do armazenamento.") from None
    return {"bucket": use_case.bucket_name, "modo": use_case.storage.modo, "contagens": contagens, "objetos": objetos}


@router.get("/diagnostico")
def consultar_diagnostico(conexoes: bool = False):
    # Funciona mesmo quando a inicialização dos adaptadores falha.
    from infrastructure.diagnostico import diagnosticar
    return diagnosticar(conexoes)


@router.get("/progresso")
def consultar_progresso(documento_id: str, acompanhamento_id: UUID, use_case=Depends(get_triagem_use_case)):
    caminho = chave_fluxo(documento_id, acompanhamento_id.hex)
    registro = use_case.storage.obter_json(use_case.bucket_name, caminho)
    if not registro or registro.get("documento_id") != documento_id:
        raise HTTPException(404, "Acompanhamento ainda indisponível.")
    return {"etapa": registro["etapa"]}


@router.get("/filas/processamento")
def listar_filas_processamento(use_case=Depends(get_triagem_use_case)):
    return consultar_fluxo(use_case.storage, use_case.bucket_name)


@router.get("/integracoes")
def consultar_integracoes(use_case=Depends(get_triagem_use_case)):
    return {
        "ingestao_assincrona_configurada": bool(settings.DOCTRIAGEM_DATABASE_URL.get_secret_value()),
        "apresentacao": {"ativa": settings.APP_MODE == "presentation", "llm_real": settings.PRESENTATION_USE_LLM},
        "armazenamento": {
            "modo": use_case.storage.modo,
            "bucket": use_case.bucket_name,
            "conexao": "não verificada",
            "namespace": getattr(use_case.storage, "namespace", None),
        },
        "ia": {"provedor": "Simulação de apresentação" if settings.APP_MODE == "presentation" and not settings.PRESENTATION_USE_LLM else "Google Gemini", "modelo": "Respostas predefinidas" if settings.APP_MODE == "presentation" and not settings.PRESENTATION_USE_LLM else settings.GEMINI_MODEL_NAME, "conexao": "não se aplica" if settings.APP_MODE == "presentation" and not settings.PRESENTATION_USE_LLM else "não verificada"},
        "alertas": {
            "modo": "webhook" if use_case.notifier.webhook_url else "somente_log",
            "entrega": "não verificada",
        },
    }


@router.get("/historico")
def listar_historico(use_case=Depends(get_triagem_use_case)):
    return list(listar_relatorios(use_case.storage, use_case.bucket_name))


@router.get("/original")
def obter_original(caminho: str, use_case=Depends(get_triagem_use_case)):
    if not caminho.startswith("recebidos/") or ".." in caminho.split("/"):
        raise HTTPException(422, "Caminho de documento original inválido.")
    conteudo = use_case.storage.obter_arquivo(use_case.bucket_name, caminho)
    if conteudo is None:
        raise HTTPException(404, "Documento original não disponível.")
    tipo = "application/octet-stream"
    if conteudo.startswith(b"%PDF"):
        tipo = "application/pdf"
    elif conteudo.startswith(b"\x89PNG"):
        tipo = "image/png"
    elif conteudo.startswith(b"\xff\xd8"):
        tipo = "image/jpeg"
    elif caminho.endswith((".txt", ".json")):
        tipo = "text/plain; charset=utf-8"
    return Response(conteudo, media_type=tipo, headers={"Cache-Control": "no-store"})
