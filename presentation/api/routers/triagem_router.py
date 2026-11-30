"""
Roteador de Apresentação: API REST de Triagem Clínica e Auditoria
Gerencia a ingestão documental, listagem das filas do OCI e homologação Human-in-the-Loop.
"""

import base64
from datetime import date, datetime, timezone
import logging
from typing import Any, Dict, List
from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, UploadFile, status
from pydantic import BaseModel, Field, ValidationError
from starlette.concurrency import run_in_threadpool

from application.catalogo_perfis import CatalogoPerfis, ConflitoPublicacao, PoliticaPublicada
from application.perfis_triagem import CLINICO_V1, PERFIS_PUBLICADOS
from infrastructure.oci_client.catalogo_factory import get_catalogo_perfis
from application.dtos.input_request import TipoArquivoEnum, TriagemRequestDTO
from application.dtos.output_response import TriagemResponseDTO
from application.use_cases.processar_triagem import ProcessarTriagemUseCase
from application.use_cases.acompanhar_fluxo import concluir_homologacao
from application.use_cases import indexar_documento as rag
from application.use_cases.buscar_documentos import buscar
from config.settings import settings
from infrastructure.adapters.ollama_embeddings import OllamaEmbeddings
from application.use_cases.identidade_documento import identificar_relatorio, caminho_execucao, identidade_execucao, listar_relatorios, tem_alta_prioridade
from domain.exceptions import DocumentoJaExiste
from infrastructure.oci_client.client_factory import get_triagem_use_case

logger = logging.getLogger("MediFlowAuditoria")

router = APIRouter(
    prefix="/triagem",
    tags=["Triagem Clínica & Filas"]
)


class HomologacaoAuditoriaDTO(BaseModel):
    """Schema para validação e despacho de documentos pelo auditor humano."""
    documento_id: str
    origem_oci_path: str = Field(..., examples=["auditoria_humana/DOC-CLIN-2026-8942.json"])
    paciente_nome: str
    crm_retificado: str
    diagnostico: str
    cid_homologado: str
    destino_aprovado: str = Field(
        ...,
        examples=[
            "Fila_Emergencia_Medica",
            "Prontuario_Eletronico_Paciente",
            "Farmacia_Hospitalar",
            "Auditoria_de_Autorizacoes",
        ]
    )
    parecer_auditor: str
    tempo_revisao_minutos: int | None = Field(default=None, ge=0, strict=True)
    decisao: str = Field(..., pattern="^(aprovar|rejeitar)$", description="'aprovar' ou 'rejeitar'")


class HomologacaoPerfilDTO(BaseModel):
    documento_id: str
    origem_oci_path: str
    campos_revisados: dict[str, Any] = Field(default_factory=dict)
    destino_aprovado: str | None = None
    parecer_auditor: str = Field(min_length=1)
    tempo_revisao_minutos: int | None = Field(default=None, ge=0, strict=True)
    decisao: str = Field(pattern="^(aprovar|rejeitar)$")


class PublicacaoPerfilDTO(PoliticaPublicada):
    versao_esperada: str = Field(min_length=1)


@router.get("/perfis")
def listar_perfis(catalogo: CatalogoPerfis = Depends(get_catalogo_perfis)):
    return [catalogo.obter_ativo(perfil_id).metadados() for perfil_id in PERFIS_PUBLICADOS]


@router.get("/perfis/{perfil_id}/{versao}")
def obter_perfil(perfil_id: str, versao: str, catalogo: CatalogoPerfis = Depends(get_catalogo_perfis)):
    perfil = catalogo.obter(perfil_id, versao)
    if perfil is None:
        raise HTTPException(404, "Versão do perfil indisponível.")
    return perfil.metadados()


@router.post("/perfis/{perfil_id}/versoes", status_code=201)
def publicar_perfil(perfil_id: str, payload: PublicacaoPerfilDTO, catalogo: CatalogoPerfis = Depends(get_catalogo_perfis)):
    try:
        perfil = catalogo.publicar(perfil_id, payload.versao_esperada, PoliticaPublicada.model_validate(payload.model_dump(exclude={"versao_esperada"}, exclude_unset=True)))
    except ConflitoPublicacao as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if perfil is None:
        raise HTTPException(404, "Perfil de triagem indisponível.")
    return perfil.metadados()


class ReprocessamentoDTO(BaseModel):
    documento_id: str
    origem_oci_path: str
    canal_origem: str = Field(..., min_length=1)


def embeddings_da_busca():
    if settings.DOCTRIAGEM_RAG_MODELO:
        return OllamaEmbeddings(settings.DOCTRIAGEM_OLLAMA_URL, settings.DOCTRIAGEM_RAG_MODELO)
    return None


def agendar_indice(use_case, tarefas, doc, *, reindexar=False):
    storage, bucket = use_case.storage, use_case.bucket_name
    reserva = rag.reservar(storage, bucket, doc, reindexar=reindexar)
    if reserva:
        tarefas.add_task(rag.indexar, storage, bucket, doc, reserva, embeddings_da_busca())
    return reserva


def agendar_indice_apos_triagem(use_case, tarefas, resposta):
    if resposta.execucao_id and resposta.armazenamento_oci.status_backup == "sucesso":
        try:
            agendar_indice(use_case, tarefas, resposta.model_dump(mode="json"))
        except Exception:
            logger.warning("Não foi possível agendar a indexação de %s.", resposta.execucao_id)
    return resposta


class ReindexacaoDTO(BaseModel):
    documento_id: str = Field(min_length=1, max_length=256)
    execucao_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    caminho_relatorio: str = Field(min_length=1, max_length=512)


class ConsultaRagDTO(BaseModel):
    documento_id: str = Field(min_length=1, max_length=256)
    execucao_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    perfil: str | None = None
    consulta: str = Field(min_length=1, max_length=1000)
    limite: int = Field(default=5, ge=1, le=20)


class BuscaDocumentalDTO(BaseModel):
    consulta: str = Field(min_length=1, max_length=1000)
    perfil: str | None = None
    inicio: date | None = None
    fim: date | None = None
    limite: int = Field(default=8, ge=1, le=20)


@router.post("/rag/buscar-documentos")
def buscar_documentos(payload: BuscaDocumentalDTO, use_case=Depends(get_triagem_use_case)):
    consulta = payload.consulta.strip()
    if not consulta:
        raise HTTPException(422, "Digite o que deseja buscar.")
    if payload.inicio and payload.fim and payload.inicio > payload.fim:
        raise HTTPException(422, "O início do período deve anteceder o fim.")
    return buscar(
        use_case.storage, use_case.bucket_name, consulta, payload.limite,
        perfil=payload.perfil, inicio=payload.inicio.isoformat() if payload.inicio else None,
        fim=payload.fim.isoformat() if payload.fim else None, embeddings=embeddings_da_busca(),
    )


@router.get("/rag/indice")
def obter_indice(
    documento_id: str, execucao_id: str = Query(pattern=r"^[a-f0-9]{32}$"),
    use_case=Depends(get_triagem_use_case),
):
    indice = use_case.storage.obter_json(use_case.bucket_name, rag.chave_indice(documento_id, execucao_id))
    return rag.metadados(indice) if indice else {"estado": "nao_indexado"}


@router.post("/rag/indice", status_code=202)
def reindexar_documento(payload: ReindexacaoDTO, tarefas: BackgroundTasks, use_case=Depends(get_triagem_use_case)):
    caminho = payload.caminho_relatorio
    sufixo = f"/{caminho_execucao(payload.documento_id, payload.execucao_id)}.json"
    if not caminho.startswith(("processados/", "auditoria_humana/")) or not caminho.endswith(sufixo) or ".." in caminho.split("/"):
        raise HTTPException(422, "Referência de relatório inválida.")
    doc = use_case.storage.obter_json(use_case.bucket_name, caminho)
    if not doc or doc.get("documento_id") != payload.documento_id or doc.get("execucao_id") != payload.execucao_id:
        raise HTTPException(404, "Relatório da execução indisponível.")
    try:
        reserva = agendar_indice(use_case, tarefas, doc, reindexar=True)
    except Exception as exc:
        raise HTTPException(503, "Não foi possível agendar a indexação.") from exc
    if reserva is None:
        raise HTTPException(409, "A indexação está em andamento ou aguarda o armazenamento do documento.")
    return reserva


@router.post("/rag/buscar")
def buscar_trechos(payload: ConsultaRagDTO, use_case=Depends(get_triagem_use_case)):
    indice = use_case.storage.obter_json(
        use_case.bucket_name, rag.chave_indice(payload.documento_id, payload.execucao_id),
    )
    if not indice or indice.get("estado") != "indexado" or (payload.perfil and payload.perfil != indice.get("perfil")):
        raise HTTPException(404, "Índice indisponível para a execução e o perfil informados.")
    return {"indice": rag.metadados(indice), "trechos": rag.recuperar(indice, payload.consulta, payload.limite)}


@router.post("/reprocessar", response_model=TriagemResponseDTO)
def reprocessar_documento(payload: ReprocessamentoDTO, tarefas: BackgroundTasks, use_case=Depends(get_triagem_use_case)):
    caminho = payload.origem_oci_path
    if not caminho.startswith(("processados/", "auditoria_humana/", "fluxo/")) or ".." in caminho.split("/"):
        raise HTTPException(422, "Selecione um relatório ou acompanhamento existente.")
    anterior = use_case.storage.obter_json(use_case.bucket_name, caminho)
    if not anterior:
        raise HTTPException(404, "Execução anterior não localizada.")
    if anterior.get("documento_id") != payload.documento_id:
        raise HTTPException(422, "O identificador não corresponde à execução selecionada.")
    doc = anterior.get("documento") or anterior
    bruto = doc.get("armazenamento_oci", {}).get("caminho_documento_bruto") or anterior.get("caminho_documento_bruto")
    if not bruto or not bruto.startswith("recebidos/") or ".." in bruto.split("/"):
        raise HTTPException(409, "Execução sem referência válida ao original; reprocessamento indisponível.")
    conteudo = use_case.storage.obter_arquivo(use_case.bucket_name, bruto)
    if not conteudo:
        raise HTTPException(409, "Original indisponível; verifique versões ou cópias antes de reprocessar.")
    tipo = doc.get("tipo_arquivo") or anterior.get("tipo_arquivo") or ("PDF" if bruto.endswith(".pdf") else "IMAGEM" if bruto.endswith((".jpg", ".jpeg", ".png")) else "TEXTO")
    perfil = doc.get("resultado_perfil") or anterior
    try:
        request = TriagemRequestDTO(documento_id=payload.documento_id, tipo_arquivo=tipo,
            arquivo_base64=base64.b64encode(conteudo).decode("ascii"), canal_origem=payload.canal_origem,
            perfil_dominio=perfil.get("perfil", CLINICO_V1.id))
        execucao_anterior = identidade_execucao(anterior, caminho)
        resposta = use_case.executar(
            request, reprocessamento_de=caminho, execucao_anterior_id=execucao_anterior,
            versao_perfil=perfil.get("versao_perfil", CLINICO_V1.versao),
        )
        return agendar_indice_apos_triagem(use_case, tarefas, resposta)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(500, "Falha ao reprocessar o documento. Consulte o acompanhamento da execução.") from exc


# -------------------------------------------------------------------------
# 1. Endpoints de Ingestão e Processamento
# -------------------------------------------------------------------------

@router.post(
    "",
    response_model=TriagemResponseDTO,
    status_code=status.HTTP_200_OK,
    summary="Processar e triar documento clínico via JSON",
    description="Recebe carga estruturada (JSON/Base64), executa o grafo condicional e persiste no OCI."
)
def processar_documento_json(
    request: TriagemRequestDTO,
    tarefas: BackgroundTasks,
    use_case: ProcessarTriagemUseCase = Depends(get_triagem_use_case)
) -> TriagemResponseDTO:
    """Endpoint primário de triagem automatizada via requisição JSON estruturada."""
    try:
        resposta = use_case.executar(request)
        return agendar_indice_apos_triagem(use_case, tarefas, resposta)
    except DocumentoJaExiste as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as ve:
        raise HTTPException(
            # Literal: a constante mudou de nome entre versões do Starlette.
            status_code=422,
            detail=f"Inconsistência cadastral ou clínica: {str(ve)}"
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Falha na triagem do documento: {str(exc)}"
        )


@router.post(
    "/upload",
    response_model=TriagemResponseDTO,
    status_code=status.HTTP_200_OK,
    summary="Upload direto de arquivo (PDF / Imagem / TXT / JSON)",
    description="Recebe arquivo binário via multipart/form-data e executa a triagem multimodal."
)
async def processar_documento_upload(
    tarefas: BackgroundTasks,
    documento_id: str = Form(..., description="ID do documento (ex: DOC-CLIN-2026-8942)"),
    canal_origem: str = Form(..., description="Canal de entrada (ex: Pronto_Socorro, Ambulatorio)"),
    arquivo: UploadFile = File(..., description="Documento PDF, PNG, JPG, TXT ou JSON em UTF-8 (BOM opcional)"),
    use_case: ProcessarTriagemUseCase = Depends(get_triagem_use_case),
    perfil_dominio: str = Form(CLINICO_V1.id),
) -> TriagemResponseDTO:
    """Endpoint para upload de arquivos brutos via formulário multipart."""
    conteudo_bytes = await arquivo.read()
    if not conteudo_bytes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="O arquivo enviado está vazio."
        )

    content_type = (arquivo.content_type or "").lower()
    nome_arquivo = (arquivo.filename or "").lower()

    if "pdf" in content_type or nome_arquivo.endswith(".pdf"):
        tipo_enum = TipoArquivoEnum.PDF
    elif any(fmt in content_type for fmt in ["image", "jpeg", "jpg", "png"]) or any(
        nome_arquivo.endswith(ext) for ext in [".jpg", ".jpeg", ".png"]
    ):
        tipo_enum = TipoArquivoEnum.IMAGEM
    elif nome_arquivo.endswith(".json") or content_type.split(";")[0].strip() == "application/json":
        tipo_enum = TipoArquivoEnum.JSON
    elif nome_arquivo.endswith(".xml") or content_type in {"application/xml", "text/xml"}:
        tipo_enum = TipoArquivoEnum.XML
    elif nome_arquivo.endswith(".txt") or content_type.split(";")[0].strip() == "text/plain":
        tipo_enum = TipoArquivoEnum.TEXTO
    else:
        raise HTTPException(415, "Formato não suportado. Envie PDF, PNG, JPG, TXT ou JSON em UTF-8.")

    b64_conteudo = base64.b64encode(conteudo_bytes).decode("utf-8")

    dto_entrada = TriagemRequestDTO(
        perfil_dominio=perfil_dominio,
        documento_id=documento_id,
        tipo_arquivo=tipo_enum,
        documento_texto=None,
        arquivo_base64=b64_conteudo,
        canal_origem=canal_origem,
    )

    try:
        resposta = await run_in_threadpool(use_case.executar, dto_entrada)
        return await run_in_threadpool(agendar_indice_apos_triagem, use_case, tarefas, resposta)
    except DocumentoJaExiste as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Erro ao processar arquivo: {str(exc)}"
        )


# -------------------------------------------------------------------------
# 2. Endpoints de Consulta das Filas do OCI Object Storage
# -------------------------------------------------------------------------

@router.get("/filas/urgencias", response_model=List[Dict[str, Any]], include_in_schema=False)
@router.get(
    "/filas/alta-prioridade", response_model=List[Dict[str, Any]],
    summary="Listar documentos de alta prioridade",
)
def listar_fila_alta_prioridade(use_case: ProcessarTriagemUseCase = Depends(get_triagem_use_case)):
    casos = (
        doc for doc in listar_relatorios(use_case.storage, use_case.bucket_name)
        if tem_alta_prioridade(doc)
    )
    return sorted(casos, key=lambda doc: doc.get("criado_em") or "", reverse=True)


@router.get(
    "/filas/auditoria",
    response_model=List[Dict[str, Any]],
    summary="Listar pendências de auditoria humana",
    description="Recupera os documentos retidos no prefixo 'auditoria_humana/' no bucket OCI."
)
def listar_fila_auditoria(
    use_case: ProcessarTriagemUseCase = Depends(get_triagem_use_case)
) -> List[Dict[str, Any]]:
    """Consulta as pendências com score baixo ou conflitos para revisão humana."""
    prefixo = "auditoria_humana/"
    chaves = use_case.storage.listar_objetos_por_prefixo(use_case.bucket_name, prefixo)
    pendencias: List[Dict[str, Any]] = []

    for chave in chaves:
        if chave.endswith(".json"):
            doc = use_case.storage.obter_json(use_case.bucket_name, chave)
            if doc:
                pendencias.append(identificar_relatorio(doc, chave))
    return pendencias


# -------------------------------------------------------------------------
# 3. Endpoint de Homologação Human-in-the-Loop
# -------------------------------------------------------------------------

@router.post(
    "/homologar",
    status_code=status.HTTP_200_OK,
    summary="Homologar decisão de auditoria humana",
    description="Retifica dados, destrava a contingência e move o registro no OCI conforme a criticidade."
)
def homologar_documento_auditoria(
    payload: HomologacaoAuditoriaDTO | HomologacaoPerfilDTO,
    use_case: ProcessarTriagemUseCase = Depends(get_triagem_use_case)
) -> Dict[str, Any]:
    """
    Persiste a decisão do auditor no OCI Object Storage:
    - Se aprovado como emergência: move para 'processados/urgentes/'.
    - Se aprovado para rotina/outro setor: move para 'processados/rotina/'.
    - Se rejeitado: move para 'processados/rejeitados/'.
    """
    if not payload.origem_oci_path.startswith("auditoria_humana/") or ".." in payload.origem_oci_path.split("/"):
        raise HTTPException(422, "A origem deve ser uma pendência de auditoria humana.")
    doc_antigo = use_case.storage.obter_json(use_case.bucket_name, payload.origem_oci_path)
    if not doc_antigo:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Documento pendente '{payload.origem_oci_path}' não foi localizado no OCI."
        )

    if doc_antigo.get("documento_id") != payload.documento_id:
        raise HTTPException(422, "O identificador não corresponde ao documento em revisão.")

    resultado = doc_antigo.get("resultado_perfil") or {}
    perfil = get_catalogo_perfis().obter(
        resultado.get("perfil", CLINICO_V1.id), resultado.get("versao_perfil", CLINICO_V1.versao),
    )
    if perfil is None:
        raise HTTPException(422, "Versão do perfil indisponível para revisão.")
    if not payload.parecer_auditor.strip():
        raise HTTPException(422, "Registre o parecer da revisão.")
    if payload.decisao == "aprovar" and payload.destino_aprovado not in dict(perfil.destinos):
        raise HTTPException(422, "Destino não permitido para este perfil.")
    clinico = perfil.id == CLINICO_V1.id
    if isinstance(payload, HomologacaoAuditoriaDTO) and not clinico:
        raise HTTPException(422, "Use o formulário de revisão do perfil desta execução.")

    corrigidos = {}
    if payload.decisao == "aprovar":
        if isinstance(payload, HomologacaoAuditoriaDTO):
            campos = {
                "paciente_nome": payload.paciente_nome, "crm": payload.crm_retificado,
                "diagnostico": payload.diagnostico, "cid": payload.cid_homologado,
            }
        else:
            campos = payload.campos_revisados
        try:
            corrigidos = perfil.esquema_revisao.model_validate(campos, strict=True).model_dump()
        except ValidationError as exc:
            raise HTTPException(422, "Confira os identificadores e valores informados.") from exc

    if corrigidos and not clinico:
        resultado["campos_extraidos"].update(corrigidos)
        tipo = "Nota fiscal" if perfil.id == "fiscal" else resultado.get("tipo_documento") or "Outro"
        resultado.update(tipo_documento=tipo)
        resultado["campos_extraidos"]["tipo_documento"] = tipo
        doc_antigo.setdefault("classificacao", {})["tipo_documento"] = tipo

    if payload.decisao == "aprovar":
        doc_antigo["status"] = "processado"
        # A falha original continua auditável; a revisão humana resolveu a pendência.
        if doc_antigo.get("erro_extracao"):
            doc_antigo["erro_extracao_anterior"] = doc_antigo.pop("erro_extracao")
        if clinico:
            dados = doc_antigo.setdefault("dados_extraidos", {})
            for campo in perfil.campos_revisao:
                destino_campo = dados
                for chave in campo.caminho[:-1]:
                    destino_campo = destino_campo.setdefault(chave, {})
                destino_campo[campo.caminho[-1]] = corrigidos[campo.id]

        doc_antigo.setdefault("decisao_roteamento", {})
        doc_antigo["decisao_roteamento"]["destino_principal"] = payload.destino_aprovado
        doc_antigo["decisao_roteamento"]["requer_auditoria_humana"] = False
        doc_antigo["decisao_roteamento"]["justificativa_roteamento"] = (
            f"Homologado e retificado por auditor humano: {payload.parecer_auditor}"
        )

        doc_antigo.setdefault("classificacao", {})

        if resultado and clinico:
            resultado["campos_extraidos"].update(doc_antigo["dados_extraidos"])

        # Direcionamento dinâmico conforme a gravidade aprovada
        if payload.destino_aprovado == "Fila_Emergencia_Medica":
            subpasta = "urgentes"
            doc_antigo["classificacao"]["nivel_prioridade"] = "Urgente"
            doc_antigo["decisao_roteamento"]["notificacao_gerada"] = {
                "canal": "Alerta_Plantao_Medico",
                "mensagem": f"ALERTA URGENTE: Paciente {corrigidos['paciente_nome']} despachado para emergência médica."
            }
        elif not clinico and resultado.get("alta_prioridade"):
            subpasta = "prioritarios"
            doc_antigo["classificacao"]["nivel_prioridade"] = "Prioritário"
        else:
            subpasta = "rotina"
            doc_antigo["classificacao"]["nivel_prioridade"] = "Rotina"
            doc_antigo["decisao_roteamento"]["notificacao_gerada"] = None

        pasta = f"processados/{subpasta}"

    else:
        # Fluxo de rejeição
        pasta = "processados/rejeitados"
        doc_antigo["status"] = "erro"
        doc_antigo.setdefault("decisao_roteamento", {})
        doc_antigo["decisao_roteamento"]["requer_auditoria_humana"] = False
        doc_antigo["decisao_roteamento"]["justificativa_roteamento"] = (
            f"Documento rejeitado em auditoria humana: {payload.parecer_auditor}"
        )

    aprovado = payload.decisao == "aprovar"
    if resultado:
        if aprovado:
            resultado.update(
                prioridade=doc_antigo["classificacao"]["nivel_prioridade"],
                alta_prioridade=(payload.destino_aprovado == "Fila_Emergencia_Medica" if clinico else bool(resultado.get("alta_prioridade"))),
            )
        resultado.update(
            requer_revisao=False,
            rota_destino=payload.destino_aprovado if aprovado else None,
            justificativa=doc_antigo["decisao_roteamento"]["justificativa_roteamento"],
        )

    doc_antigo["revisao_humana"] = {
        "decisao": payload.decisao, "registrada_em": datetime.now(timezone.utc).isoformat(),
    }
    if payload.tempo_revisao_minutos is not None:
        doc_antigo["revisao_humana"]["tempo_revisao_minutos"] = payload.tempo_revisao_minutos

    # A chave de origem distingue legados que compartilham execucao_id.
    execucao = identidade_execucao(doc_antigo, payload.origem_oci_path)
    if doc_antigo.get("execucao_id") and doc_antigo["execucao_id"] != execucao:
        doc_antigo["execucao_legada_id"] = doc_antigo["execucao_id"]
    doc_antigo["execucao_id"] = execucao
    novo_caminho = f"{pasta}/{caminho_execucao(payload.documento_id, execucao)}.json"
    doc_antigo.setdefault("armazenamento_oci", {})
    doc_antigo["armazenamento_oci"]["caminho_objeto"] = novo_caminho
    doc_antigo["armazenamento_oci"]["status_backup"] = "sucesso"

    sucesso = use_case.storage.mover_objeto(
        bucket_name=use_case.bucket_name,
        origem=payload.origem_oci_path,
        destino=novo_caminho,
        novos_dados=doc_antigo,
    )

    if not sucesso:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Falha ao movimentar e persistir o registro no OCI Object Storage."
        )

    acompanhamento_confirmado = True
    try:
        concluir_homologacao(
            use_case.storage, use_case.bucket_name, doc_antigo, payload.decisao == "aprovar",
            origem=payload.origem_oci_path,
        )
    except Exception:
        acompanhamento_confirmado = False
        logger.error("Decisão persistida, mas acompanhamento não confirmado para %s", payload.documento_id)

    notificacao_enviada = None
    if payload.decisao == "aprovar" and payload.destino_aprovado == "Fila_Emergencia_Medica":
        alerta = doc_antigo["decisao_roteamento"]["notificacao_gerada"]
        try:
            contexto = {
                "documento_id": payload.documento_id,
                "perfil_dominio": perfil.id,
                "prioridade_documento": "Urgente",
                "resumo": "Alta prioridade confirmada em revisão humana.",
            }
            notificacao_enviada = bool(use_case.notifier.enviar_alerta_urgencia(
                canal=alerta["canal"], mensagem=alerta["mensagem"], contexto=contexto,
            ))
        except Exception:
            notificacao_enviada = False
            logger.exception("Falha ao notificar homologação urgente de %s", payload.documento_id)
        if not notificacao_enviada:
            logger.error("Homologação de %s persistida, mas o notificador falhou", payload.documento_id)

    return {
        "status": "sucesso",
        "documento_id": payload.documento_id,
        "destino_aprovado": payload.destino_aprovado if payload.decisao == "aprovar" else "Rejeitado",
        "caminho_novo_oci": novo_caminho,
        "notificacao_enviada": notificacao_enviada,
        "acompanhamento_fluxo_confirmado": acompanhamento_confirmado,
    }
