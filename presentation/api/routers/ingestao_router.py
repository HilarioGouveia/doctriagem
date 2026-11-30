"""Ingestão assíncrona e consulta das execuções registradas no PostgreSQL."""
from contextlib import contextmanager
from hashlib import sha256
from pathlib import PurePosixPath
from typing import Annotated, Any, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, File, Form, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel, Field, StringConstraints, ValidationError
from starlette.concurrency import run_in_threadpool

from application.perfis_triagem import CLINICO_V1, PERFIS_PUBLICADOS, PerfilTriagem
from infrastructure.oci_client.catalogo_factory import get_catalogo_perfis
from config.settings import settings
from infrastructure.oci_client.storage_factory import get_storage_adapter

router = APIRouter(prefix="/ingestao", tags=["Ingestão"])
FORMATOS = {
    ".pdf": "application/pdf",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".txt": "text/plain",
    ".json": "application/json",
    ".xml": "application/xml",
}
LIMITE_ARQUIVO = 200 * 1024 * 1024

TextoCorrigido = Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)]
EstadoExecucao = Literal["pendente", "processando", "aguardando_revisao", "concluida", "falhou"]


class RevisaoExecucaoDTO(BaseModel):
    decisao: Literal["aprovar", "rejeitar"]
    parecer: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
    paciente_nome: TextoCorrigido = ""
    crm: TextoCorrigido = ""
    diagnostico: TextoCorrigido = ""
    cid: TextoCorrigido = ""
    destino: str | None = None
    campos_revisados: dict[str, Any] | None = None
    tempo_revisao_minutos: int | None = Field(default=None, ge=0, strict=True)
    numero_nota: TextoCorrigido = ""
    cnpj_emitente: TextoCorrigido = ""
    valor_total_centavos: int | None = Field(None, ge=0)


@contextmanager
def conectar():
    dsn = settings.DOCTRIAGEM_DATABASE_URL.get_secret_value()
    if not dsn:
        raise HTTPException(503, "PostgreSQL da ingestão não configurado.")

    import psycopg
    from psycopg.rows import dict_row

    try:
        with psycopg.connect(dsn, connect_timeout=5, row_factory=dict_row) as banco:
            yield banco
    except psycopg.OperationalError as exc:
        raise HTTPException(503, "PostgreSQL da ingestão indisponível.") from exc
    except (psycopg.errors.InvalidSchemaName, psycopg.errors.UndefinedTable, psycopg.errors.UndefinedColumn) as exc:
        raise HTTPException(503, "Aplique as migrações do PostgreSQL antes de usar a ingestão.") from exc


@router.get("/perfis")
def listar_perfis():
    catalogo = get_catalogo_perfis()
    return [{"id": perfil.id, "nome": perfil.nome, "versao": perfil.versao}
            for perfil in (catalogo.obter_ativo(perfil_id) for perfil_id in PERFIS_PUBLICADOS)]


@router.post("/lotes", status_code=201)
def criar_lote():
    with conectar() as banco:
        return banco.execute(
            "INSERT INTO doctriagem.lotes DEFAULT VALUES RETURNING id AS lote_id, criado_em"
        ).fetchone()


@router.get("/resumo")
def consultar_resumo_ingestao():
    with conectar() as banco:
        contagens = banco.execute(
            """
            SELECT ultima.estado, count(*) AS quantidade
            FROM doctriagem.documentos d
            JOIN LATERAL (
                SELECT estado FROM doctriagem.execucoes WHERE documento_id = d.id
                ORDER BY criada_em DESC, id DESC LIMIT 1
            ) ultima ON true
            GROUP BY ultima.estado
            """,
        ).fetchall()
        lotes = consultar_lotes_paginados(banco, limite=5, offset=0)
    return {"por_estado": {linha["estado"]: linha["quantidade"] for linha in contagens}, "lotes_recentes": lotes}


def consultar_lotes_paginados(banco, limite, offset):
    return banco.execute(
        """
        SELECT l.id AS lote_id, l.criado_em,
               (SELECT count(*) FROM doctriagem.documentos d WHERE d.lote_id = l.id) AS documentos
        FROM doctriagem.lotes l
        ORDER BY l.criado_em DESC, l.id DESC LIMIT %s OFFSET %s
        """,
        (limite, offset),
    ).fetchall()


@router.get("/lotes")
def listar_lotes(offset: int = Query(0, ge=0), limite: int = Query(25, ge=1, le=100)):
    with conectar() as banco:
        lotes = consultar_lotes_paginados(banco, limite=limite + 1, offset=offset)
    return {"lotes": lotes[:limite], "tem_mais": len(lotes) > limite}


@router.get("/lotes/{lote_id}")
def consultar_lote(lote_id: UUID):
    with conectar() as banco:
        lote = banco.execute(
            """
            SELECT id AS lote_id, criado_em FROM doctriagem.lotes WHERE id = %s
            """,
            (lote_id,),
        ).fetchone()
        if not lote:
            raise HTTPException(404, "Lote não encontrado.")
        progresso = banco.execute(
            """
            SELECT ultima.estado, count(*) AS quantidade
            FROM doctriagem.documentos d
            JOIN LATERAL (
                SELECT estado FROM doctriagem.execucoes
                WHERE documento_id = d.id
                ORDER BY criada_em DESC, id DESC LIMIT 1
            ) ultima ON true
            WHERE d.lote_id = %s
            GROUP BY ultima.estado
            """,
            (lote_id,),
        ).fetchall()
    return {**lote, "por_estado": {item["estado"]: item["quantidade"] for item in progresso}}


@router.get("/lotes/{lote_id}/documentos")
def listar_documentos_lote(
    lote_id: UUID, estado: EstadoExecucao | None = None,
    offset: int = Query(0, ge=0), limite: int = Query(25, ge=1, le=100),
    busca: str = Query("", max_length=200),
):
    termo = busca.strip()
    with conectar() as banco:
        if not banco.execute("SELECT 1 FROM doctriagem.lotes WHERE id = %s", (lote_id,)).fetchone():
            raise HTTPException(404, "Lote não encontrado.")
        documentos = banco.execute(
            """
            SELECT d.id AS documento_id, d.nome_arquivo, d.canal_origem, ultima.id AS execucao_id,
                   ultima.estado, ultima.tentativas, ultima.criada_em
            FROM doctriagem.documentos d
            JOIN LATERAL (
                SELECT id, estado, tentativas, criada_em FROM doctriagem.execucoes
                WHERE documento_id = d.id
                ORDER BY criada_em DESC, id DESC LIMIT 1
            ) ultima ON true
            WHERE d.lote_id = %s AND (%s::text IS NULL OR ultima.estado = %s)
              AND (
                   %s::text = ''
                   OR strpos(lower(d.nome_arquivo), lower(%s)) > 0
                   OR strpos(d.id::text, lower(%s)) > 0
                   OR strpos(ultima.id::text, lower(%s)) > 0
              )
            ORDER BY d.criado_em, d.id
            LIMIT %s OFFSET %s
            """,
            (lote_id, estado, estado, termo, termo, termo, termo, limite + 1, offset),
        ).fetchall()
    return {"documentos": documentos[:limite], "tem_mais": len(documentos) > limite}


def registrar_documento(documento_id, lote_id, perfil: PerfilTriagem, nome, extensao, conteudo, canal_origem=None):
    tipo_midia = FORMATOS[extensao]
    chave = f"recebidos/{documento_id}/{sha256(conteudo).hexdigest()}{extensao}"
    classe = "lote" if lote_id else "interativa"

    with conectar() as banco:
        if lote_id and not banco.execute(
            "SELECT 1 FROM doctriagem.lotes WHERE id = %s", (lote_id,)
        ).fetchone():
            raise HTTPException(404, "Lote não encontrado.")

        inserido = banco.execute(
            """
            INSERT INTO doctriagem.documentos (id, lote_id, nome_arquivo, tipo_midia, chave_original, canal_origem)
            VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (id) DO NOTHING
            RETURNING id
            """,
            (documento_id, lote_id, nome, tipo_midia, chave, canal_origem),
        ).fetchone()
        if not inserido:
            anterior = banco.execute(
                """
                SELECT e.id AS execucao_id, e.documento_id, e.estado, e.perfil,
                       d.lote_id, d.nome_arquivo, d.chave_original, d.canal_origem
                FROM doctriagem.execucoes e
                JOIN doctriagem.documentos d ON d.id = e.documento_id
                WHERE d.id = %s
                ORDER BY e.criada_em, e.id
                LIMIT 1
                """,
                (documento_id,),
            ).fetchone()
            if (
                not anterior
                or anterior["lote_id"] != lote_id
                or anterior["perfil"] != perfil.id
                or anterior["nome_arquivo"] != nome
                or anterior["chave_original"] != chave
                or anterior["canal_origem"] != canal_origem
            ):
                raise HTTPException(409, "O identificador já pertence a outro envio.")
            return {campo: anterior[campo] for campo in ("execucao_id", "documento_id", "lote_id", "estado")}

        try:
            original = get_storage_adapter().salvar_arquivo(
                settings.OCI_BUCKET_NAME, chave, conteudo, content_type=tipo_midia
            )
        except Exception as exc:
            raise HTTPException(503, "Original não pôde ser salvo.") from exc
        if not original:
            raise HTTPException(503, "Armazenamento não confirmou o original.")

        execucao = banco.execute(
            """
            INSERT INTO doctriagem.execucoes (documento_id, perfil, versao_perfil, classe_atendimento)
            VALUES (%s, %s, %s, %s)
            RETURNING id AS execucao_id, documento_id, estado
            """,
            (documento_id, perfil.id, perfil.versao, classe),
        ).fetchone()
        return {**execucao, "lote_id": lote_id}


@router.get("/documentos")
def listar_documentos(
    busca: str = Query("", max_length=200), estado: EstadoExecucao | None = None,
    origem: Literal["individual", "lote"] | None = None,
    offset: int = Query(0, ge=0), limite: int = Query(25, ge=1, le=100),
):
    termo = busca.strip()
    with conectar() as banco:
        documentos = banco.execute(
            """
            SELECT d.id AS documento_id, d.nome_arquivo, d.lote_id, d.criado_em,
                   ultima.id AS execucao_id, ultima.estado, ultima.paciente, ultima.perfil,
                   ultima.tentativas, ultima.classe_atendimento, ultima.disponivel_em,
                   ultima.reserva_expira_em,
                   coalesce(ultima.resultado #>> '{revisao_humana,numero_nota}',
                            ultima.resultado #>> '{campos_extraidos,numero_nota}') AS numero_nota,
                   ultima.resultado #>> '{campos_extraidos,tipo_documento}' AS tipo_documento
            FROM doctriagem.documentos d
            JOIN LATERAL (
                SELECT e.id, e.estado, e.resultado, e.perfil, e.tentativas, e.classe_atendimento,
                       e.disponivel_em, e.reserva_expira_em,
                       coalesce(e.resultado #>> '{revisao_humana,paciente_nome}',
                                e.resultado #>> '{campos_extraidos,paciente,nome}') AS paciente
                FROM doctriagem.execucoes e WHERE e.documento_id = d.id
                ORDER BY e.criada_em DESC, e.id DESC LIMIT 1
            ) ultima ON true
            WHERE (%(estado)s::text IS NULL OR ultima.estado = %(estado)s)
              AND (%(origem)s::text IS NULL
                   OR (%(origem)s = 'lote' AND d.lote_id IS NOT NULL)
                   OR (%(origem)s = 'individual' AND d.lote_id IS NULL))
              AND (%(busca)s = ''
                   OR strpos(lower(d.nome_arquivo), lower(%(busca)s)) > 0
                   OR strpos(lower(ultima.paciente), lower(%(busca)s)) > 0
                   OR strpos(lower(coalesce(ultima.resultado #>> '{revisao_humana,numero_nota}',
                                            ultima.resultado #>> '{campos_extraidos,numero_nota}')), lower(%(busca)s)) > 0
                   OR strpos(d.id::text, lower(%(busca)s)) > 0
                   OR strpos(ultima.id::text, lower(%(busca)s)) > 0)
            ORDER BY d.criado_em DESC, d.id DESC
            LIMIT %(limite)s OFFSET %(offset)s
            """,
            {"origem": origem, "estado": estado, "busca": termo, "limite": limite + 1, "offset": offset},
        ).fetchall()
    return {"documentos": documentos[:limite], "tem_mais": len(documentos) > limite}


@router.post("/documentos", status_code=202)
async def enviar_documento(
    arquivo: UploadFile = File(...),
    perfil_dominio: str = Form(...),
    lote_id: UUID | None = Form(None),
    documento_id: UUID | None = Form(None),
    canal_origem: str | None = Form(None, max_length=100),
):
    if canal_origem is not None and canal_origem not in settings.DOCTRIAGEM_CANAIS_ORIGEM:
        raise HTTPException(422, "Canal de origem desconhecido.")
    perfil = await run_in_threadpool(lambda: get_catalogo_perfis().obter_ativo(perfil_dominio))
    if perfil is None:
        raise HTTPException(422, "Perfil de triagem desconhecido.")
    nome = PurePosixPath((arquivo.filename or "").replace("\\", "/")).name
    extensao = PurePosixPath(nome).suffix.lower()
    if extensao not in FORMATOS:
        raise HTTPException(415, "Formato não suportado. Envie PDF, JPG, PNG, TXT, JSON ou XML de NF-e.")
    if extensao == ".xml" and perfil.id != "fiscal":
        raise HTTPException(415, "XML de NF-e está disponível no perfil Nota fiscal.")
    conteudo = await arquivo.read(LIMITE_ARQUIVO + 1)
    if not conteudo:
        raise HTTPException(400, "O arquivo enviado está vazio.")
    if len(conteudo) > LIMITE_ARQUIVO:
        raise HTTPException(413, "O arquivo excede 200 MiB.")

    return await run_in_threadpool(
        registrar_documento, documento_id or uuid4(), lote_id, perfil, nome, extensao, conteudo, canal_origem=canal_origem
    )


@router.get("/execucoes/{execucao_id}")
def consultar_execucao(execucao_id: UUID):
    with conectar() as banco:
        execucao = banco.execute(
            """
            SELECT e.id AS execucao_id, e.documento_id, d.lote_id, d.nome_arquivo, d.canal_origem,
                   e.perfil, e.versao_perfil, e.estado,
                   e.tentativas, e.criada_em, e.resultado, e.erro, e.reprocessamento_de,
                   nova.id AS reprocessamento_id
            FROM doctriagem.execucoes e
            JOIN doctriagem.documentos d ON d.id = e.documento_id
            LEFT JOIN doctriagem.execucoes nova ON nova.reprocessamento_de = e.id
            WHERE e.id = %s
            """,
            (execucao_id,),
        ).fetchone()
    if not execucao:
        raise HTTPException(404, "Execução não encontrada.")
    return execucao


@router.post("/execucoes/{execucao_id}/reprocessar", status_code=202)
def reprocessar_execucao(execucao_id: UUID):
    with conectar() as banco:
        original = banco.execute(
            "SELECT estado FROM doctriagem.execucoes WHERE id = %s", (execucao_id,),
        ).fetchone()
        if not original:
            raise HTTPException(404, "Execução não encontrada.")
        if original["estado"] != "falhou":
            raise HTTPException(409, "Somente execuções com falha podem ser reprocessadas.")

        nova = banco.execute(
            """
            INSERT INTO doctriagem.execucoes (
                documento_id, perfil, versao_perfil, classe_atendimento, reprocessamento_de
            )
            SELECT documento_id, perfil, versao_perfil, classe_atendimento, id
            FROM doctriagem.execucoes WHERE id = %s
            ON CONFLICT (reprocessamento_de) DO NOTHING
            RETURNING id AS execucao_id, documento_id, estado, reprocessamento_de
            """,
            (execucao_id,),
        ).fetchone()
        if nova is None:
            nova = banco.execute(
                """
                SELECT id AS execucao_id, documento_id, estado, reprocessamento_de
                FROM doctriagem.execucoes WHERE reprocessamento_de = %s
                """,
                (execucao_id,),
            ).fetchone()
    return nova


@router.get("/revisoes")
def listar_revisoes(offset: int = Query(0, ge=0), limite: int = Query(25, ge=1, le=100)):
    with conectar() as banco:
        pendencias = banco.execute(
            """
            SELECT e.id AS execucao_id, d.nome_arquivo, d.lote_id, e.criada_em,
                   coalesce(e.resultado->'alta_prioridade' = 'true'::jsonb, false) AS alta_prioridade
            FROM doctriagem.execucoes e
            JOIN doctriagem.documentos d ON d.id = e.documento_id
            WHERE e.estado = 'aguardando_revisao'
            ORDER BY alta_prioridade DESC, e.criada_em, e.id
            LIMIT %s OFFSET %s
            """,
            (limite + 1, offset),
        ).fetchall()
    return {"pendencias": pendencias[:limite], "tem_mais": len(pendencias) > limite}


@router.get("/urgencias", include_in_schema=False)
@router.get("/alta-prioridade")
def listar_alta_prioridade(
    offset: int = Query(0, ge=0), limite: int = Query(25, ge=1, le=100), perfil: str | None = None,
):
    if perfil is not None and perfil not in PERFIS_PUBLICADOS:
        raise HTTPException(422, "Perfil de triagem desconhecido.")
    with conectar() as banco:
        casos = banco.execute(
            """
            SELECT e.id AS execucao_id, e.documento_id, e.estado, e.criada_em, e.perfil,
                   d.nome_arquivo, d.lote_id, e.resultado->>'justificativa' AS justificativa,
                   coalesce(e.resultado->>'tipo_documento',
                            e.resultado #>> '{campos_extraidos,tipo_documento}') AS tipo_documento,
                   coalesce(e.resultado #>> '{campos_extraidos,titulo}',
                            e.resultado #>> '{campos_extraidos,numero_nota}') AS referencia,
                   coalesce(e.resultado #>> '{revisao_humana,paciente_nome}',
                            e.resultado #>> '{campos_extraidos,paciente,nome}') AS paciente,
                   coalesce(e.resultado #>> '{revisao_humana,destino}',
                            e.resultado->>'rota_destino') AS destino
            FROM doctriagem.execucoes e
            JOIN doctriagem.documentos d ON d.id = e.documento_id
            WHERE (e.resultado @> '{"alta_prioridade":true}'::jsonb
                   OR e.resultado @> '{"revisao_humana":{"decisao":"aprovar","destino":"Fila_Emergencia_Medica"}}'::jsonb)
              AND (%s::text IS NULL OR e.perfil = %s)
              AND (e.resultado #>> '{revisao_humana,decisao}') IS DISTINCT FROM 'rejeitar'
            ORDER BY e.criada_em DESC, e.id DESC
            LIMIT %s OFFSET %s
            """,
            (perfil, perfil, limite + 1, offset),
        ).fetchall()
    return {"casos": casos[:limite], "tem_mais": len(casos) > limite}


@router.get("/execucoes/{execucao_id}/original")
def obter_original_execucao(execucao_id: UUID):
    with conectar() as banco:
        documento = banco.execute(
            """
            SELECT d.chave_original, d.tipo_midia
            FROM doctriagem.execucoes e JOIN doctriagem.documentos d ON d.id = e.documento_id
            WHERE e.id = %s
            """,
            (execucao_id,),
        ).fetchone()
    if not documento:
        raise HTTPException(404, "Execução não encontrada.")
    try:
        original = get_storage_adapter().obter_arquivo(settings.OCI_BUCKET_NAME, documento["chave_original"])
    except Exception as exc:
        raise HTTPException(503, "Armazenamento do original indisponível.") from exc
    if original is None:
        raise HTTPException(404, "Original indisponível.")
    return Response(original, media_type=documento["tipo_midia"], headers={
        "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Content-Disposition": "attachment",
    })


@router.post("/execucoes/{execucao_id}/revisao")
def registrar_revisao(execucao_id: UUID, revisao: RevisaoExecucaoDTO):
    from psycopg.types.json import Jsonb

    decisao = revisao.model_dump(include={"decisao", "parecer", "tempo_revisao_minutos"}, exclude_none=True)
    with conectar() as banco:
        execucao = banco.execute(
            "SELECT perfil, versao_perfil, estado FROM doctriagem.execucoes WHERE id = %s", (execucao_id,),
        ).fetchone()
        if not execucao:
            raise HTTPException(404, "Execução não encontrada.")
        if execucao["estado"] != "aguardando_revisao":
            raise HTTPException(409, "A execução não está mais aguardando revisão.")
        perfil = get_catalogo_perfis().obter(execucao["perfil"], execucao["versao_perfil"])
        if perfil is None:
            raise HTTPException(422, "Versão do perfil indisponível para revisão.")
        if revisao.decisao == "aprovar":
            if revisao.destino not in dict(perfil.destinos):
                raise HTTPException(422, "Destino não permitido para este perfil.")
            decisao["destino"] = revisao.destino
            campos = revisao.campos_revisados
            legado = perfil.id in {CLINICO_V1.id, "fiscal"}
            if campos is None and legado:
                campos = revisao.model_dump(include=set(perfil.esquema_revisao.model_fields))
            try:
                corrigidos = perfil.esquema_revisao.model_validate(campos, strict=True).model_dump()
            except ValidationError as exc:
                raise HTTPException(422, "Confira os identificadores e valores informados.") from exc
            if legado:
                decisao.update(corrigidos)
            else:
                decisao["campos_revisados"] = corrigidos
        atualizada = banco.execute(
            """
            UPDATE doctriagem.execucoes
            SET estado = 'concluida', revisao_concluida_em = clock_timestamp(),
                resultado = coalesce(resultado, '{}'::jsonb) ||
                jsonb_build_object('revisao_humana', %s::jsonb || jsonb_build_object('registrada_em', now()))
            WHERE id = %s AND estado = 'aguardando_revisao'
            RETURNING id AS execucao_id, estado, resultado->'revisao_humana' AS revisao
            """,
            (Jsonb(decisao), execucao_id),
        ).fetchone()
        if atualizada:
            return atualizada
    raise HTTPException(409, "A execução não está mais aguardando revisão.")
