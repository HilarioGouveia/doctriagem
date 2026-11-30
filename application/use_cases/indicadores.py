"""Indicadores operacionais calculados a partir de eventos observados."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime
from math import ceil
from statistics import mean
from zoneinfo import ZoneInfo

FUSO_PAINEL = ZoneInfo("America/Sao_Paulo")


def data_hora(valor) -> datetime | None:
    if not valor:
        return None
    try:
        instante = valor if isinstance(valor, datetime) else datetime.fromisoformat(valor)
    except (TypeError, ValueError):
        return None
    return instante if instante.tzinfo is not None else None


@dataclass(frozen=True)
class RegistroIndicadores:
    fluxo: str
    documento: str
    perfil: str
    criado: datetime | None
    iniciado: datetime | None
    resultado: datetime | None
    concluido: datetime | None
    espera_revisao: bool
    passou_revisao: bool
    reprocessado: bool
    falha: bool
    conflitos: tuple[str, ...]
    tempo_revisao_minutos: int | None = None


def conflitos_do_resultado(resultado):
    return tuple({
        item["codigo"] for item in resultado.get("conflitos_detectados", [])
        if isinstance(item, dict) and item.get("codigo")
    })


def registro_sincrono(registro):
    doc = registro.get("documento") or {}
    perfil = doc.get("resultado_perfil") or {}
    decisao = doc.get("decisao_roteamento") or {}
    revisao = doc.get("revisao_humana") or {}
    eventos = registro.get("eventos") or []
    etapas = {}
    for evento in eventos:
        instante = data_hora(evento.get("em"))
        if instante is not None:
            etapas.setdefault(evento.get("etapa"), instante)
    finais = [etapas[etapa] for etapa in ("revisao_humana", "processados", "falha") if etapa in etapas]
    resultado = min(finais, default=None)
    pendente = registro.get("etapa") == "revisao_humana"
    passou_revisao = pendente or "revisao_humana" in etapas or bool(revisao)
    falha = bool(registro.get("etapa") == "falha" or doc.get("erro_extracao") or doc.get("erro_extracao_anterior"))
    if pendente or registro.get("etapa") == "falha":
        concluido = None
    elif passou_revisao:
        concluido = data_hora(revisao.get("registrada_em")) or etapas.get("encaminhados") or etapas.get("rejeitados")
    else:
        concluido = etapas.get("encaminhados") or etapas.get("processados")
    return RegistroIndicadores(
        fluxo="sincrono", documento=registro["documento_id"],
        perfil=perfil.get("perfil") or registro.get("perfil") or "clinico",
        criado=etapas.get("recebidos") or data_hora(registro.get("criado_em")),
        iniciado=etapas.get("em_analise"), resultado=resultado, concluido=concluido,
        espera_revisao=pendente, passou_revisao=passou_revisao or bool(decisao.get("requer_auditoria_humana")),
        reprocessado=bool(doc.get("reprocessamento_de") or registro.get("reprocessamento_de")),
        falha=falha, conflitos=conflitos_do_resultado(perfil),
        tempo_revisao_minutos=revisao.get("tempo_revisao_minutos"),
    )


def registro_assincrono(linha):
    resultado = linha.get("resultado") or {}
    revisao = resultado.get("revisao_humana") or {}
    momento = data_hora(linha.get("triagem_finalizada_em"))
    pendente = linha["estado"] == "aguardando_revisao"
    return RegistroIndicadores(
        fluxo="assincrono", documento=str(linha["documento_id"]), perfil=linha["perfil"],
        criado=data_hora(linha.get("criada_em")), iniciado=data_hora(linha.get("analise_iniciada_em")),
        resultado=momento, concluido=(data_hora(linha.get("revisao_concluida_em")) or momento
                                     if linha["estado"] == "concluida" else None),
        espera_revisao=pendente, passou_revisao=pendente or bool(resultado.get("requer_revisao")) or bool(revisao),
        reprocessado=bool(linha.get("reprocessamento_de")),
        falha=linha["estado"] == "falhou" or bool(linha.get("erro")),
        conflitos=conflitos_do_resultado(resultado), tempo_revisao_minutos=revisao.get("tempo_revisao_minutos"),
    )


def intervalo_segundos(inicio, fim):
    if inicio is None or fim is None or fim < inicio:
        return None
    return (fim - inicio).total_seconds()


def estatisticas(tempos):
    validos = sorted(tempo for tempo in tempos if tempo is not None)
    return {
        "media": mean(validos) if validos else None,
        "p95": validos[ceil(0.95 * len(validos)) - 1] if validos else None,
        "amostras": len(validos),
    }


def resumir_indicadores(registros, inicio, fim, agora, tempos_manuais):
    def no_periodo(valor):
        return valor is not None and inicio <= valor < fim

    concluidos = defaultdict(list)
    dias = defaultdict(Counter)
    motivos = Counter()
    totais = Counter()
    analises = []
    esperas = []
    pendencias = 0
    pendencia_mais_antiga = None
    for registro in registros:
        if registro.espera_revisao:
            pendencias += 1
            idade = intervalo_segundos(registro.resultado, agora)
            if idade is not None and (pendencia_mais_antiga is None or idade > pendencia_mais_antiga):
                pendencia_mais_antiga = idade
        if no_periodo(registro.concluido):
            chave = (registro.fluxo, registro.documento)
            concluidos[chave].append(registro)
        if not no_periodo(registro.resultado):
            continue

        totais["execucoes"] += 1
        totais["reprocessamentos"] += registro.reprocessado
        if registro.conflitos:
            totais["com_conflitos"] += 1
            motivos.update(registro.conflitos)
        categoria = "falhas" if registro.falha else "revisoes" if registro.passou_revisao else "automaticos"
        totais[categoria] += 1
        dias[registro.resultado.astimezone(FUSO_PAINEL).date().isoformat()][categoria] += 1
        analises.append(intervalo_segundos(registro.iniciado, registro.resultado))
        if registro.fluxo == "assincrono":
            esperas.append(intervalo_segundos(registro.criado, registro.iniciado))

    estimativas = []
    for execucoes in concluidos.values():
        ultima = max(execucoes, key=lambda registro: registro.concluido)
        referencia = tempos_manuais.get(ultima.perfil)
        revisoes = [registro.tempo_revisao_minutos for registro in execucoes if registro.passou_revisao]
        if referencia is not None and all(tempo is not None for tempo in revisoes):
            estimativas.append(referencia - sum(revisoes))

    elegiveis = totais["automaticos"] + totais["revisoes"]
    return {
        "documentos_processados": len(concluidos), "reprocessamentos": totais["reprocessamentos"],
        "resultado_execucoes": totais["execucoes"], "falhas": totais["falhas"],
        "execucoes_com_conflitos": totais["com_conflitos"],
        "conflitos": [{"codigo": codigo, "quantidade": quantidade} for codigo, quantidade in motivos.most_common()],
        "automaticos": totais["automaticos"],
        "percentual_automaticos": 100 * totais["automaticos"] / elegiveis if elegiveis else None,
        "tempo_analise": estatisticas(analises), "tempo_espera": estatisticas(esperas),
        "pendencias": pendencias, "pendencia_mais_antiga_segundos": pendencia_mais_antiga,
        "horas_economizadas": sum(estimativas) / 60 if estimativas else None,
        "documentos_com_estimativa": len(estimativas),
        "serie_diaria": [
            {"dia": dia, "automaticos": contagem["automaticos"], "revisoes": contagem["revisoes"], "falhas": contagem["falhas"]}
            for dia, contagem in sorted(dias.items())
        ],
    }
