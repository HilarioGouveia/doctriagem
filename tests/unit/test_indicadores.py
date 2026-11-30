from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from fastapi.testclient import TestClient

from application.use_cases.indicadores import registro_assincrono, registro_sincrono, resumir_indicadores
from config.settings import Settings
from infrastructure.adapters.memory_storage_adapter import MemoryStorageAdapter
from infrastructure.oci_client import catalogo_factory, client_factory
from presentation.api.main import app

BASE = datetime(2026, 11, 29, 3, tzinfo=timezone.utc)


def test_indicadores_distinguem_pendencia_falha_reprocessamento_e_tempo():
    def sincrono(doc, segundos, *, reprocessado=False):
        return registro_sincrono({
            "documento_id": doc, "etapa": "encaminhados",
            "documento": {"reprocessamento_de": "original" if reprocessado else None},
            "eventos": [
                {"etapa": "em_analise", "em": BASE.isoformat()},
                {"etapa": "processados", "em": (BASE + timedelta(seconds=segundos)).isoformat()},
                {"etapa": "encaminhados", "em": (BASE + timedelta(seconds=segundos)).isoformat()},
            ],
        })

    pendente = registro_assincrono({
        "documento_id": "ASSINC", "perfil": "fiscal", "estado": "aguardando_revisao",
        "criada_em": BASE, "analise_iniciada_em": BASE + timedelta(seconds=10),
        "triagem_finalizada_em": BASE + timedelta(seconds=40),
        "resultado": {"requer_revisao": True, "conflitos_detectados": [{"codigo": "chave_nfe_repetida"}]},
    })
    falha = registro_sincrono({
        "documento_id": "FALHOU", "etapa": "falha", "eventos": [{"etapa": "falha", "em": BASE.isoformat()}],
    })
    legado_sem_tempo = registro_assincrono({
        "documento_id": "LEGADO", "perfil": "fiscal", "estado": "aguardando_revisao", "criada_em": BASE,
    })
    resumo = resumir_indicadores(
        [sincrono("SYNC", 20), sincrono("SYNC", 30, reprocessado=True), pendente, falha, legado_sem_tempo],
        BASE, BASE + timedelta(days=1), BASE + timedelta(seconds=100), {"clinico": 12},
    )
    assert resumo["documentos_processados"] == 1
    assert resumo["reprocessamentos"] == 1
    assert resumo["automaticos"] == 2
    assert resumo["falhas"] == 1 and resumo["execucoes_com_conflitos"] == 1
    assert resumo["pendencias"] == 2 and resumo["pendencia_mais_antiga_segundos"] == 60
    assert resumo["tempo_espera"] == {"media": 10, "p95": 10, "amostras": 1}
    assert resumo["tempo_analise"]["p95"] == 30
    assert resumo["horas_economizadas"] == 0.2
    assert resumo["serie_diaria"] == [{"dia": "2026-11-29", "automaticos": 2, "revisoes": 1, "falhas": 1}]


def test_estimativa_desconta_revisoes_e_exige_tempo_informado():
    def revisado(minutos):
        return registro_assincrono({
            "documento_id": "ASSINC", "perfil": "fiscal", "estado": "concluida", "criada_em": BASE,
            "triagem_finalizada_em": BASE, "revisao_concluida_em": BASE + timedelta(seconds=10),
            "resultado": {"requer_revisao": True, "revisao_humana": {"tempo_revisao_minutos": minutos}},
        })

    intervalo = (BASE, BASE + timedelta(days=1), BASE + timedelta(hours=1), {"fiscal": 15})
    resumo = resumir_indicadores([revisado(3), revisado(2)], *intervalo)
    assert resumo["documentos_processados"] == 1
    assert resumo["horas_economizadas"] == 10 / 60
    assert resumir_indicadores([revisado(None)], *intervalo)["horas_economizadas"] is None


def test_endpoint_filtra_e_expoe_tempo_observado_sem_fabricar_economia(tmp_path):
    cfg = Settings(
        _env_file=None, APP_MODE="presentation", STORAGE_MODE="memory", AUTH_ENABLED=False,
        DOCTRIAGEM_PERFIS_DB=str(tmp_path / "perfis.sqlite3"),
    )
    storage = MemoryStorageAdapter()
    storage.salvar_json(cfg.OCI_BUCKET_NAME, "fluxo/documento/execucao.json", {
        "versao": 1, "documento_id": "DOCUMENTO", "execucao_id": "execucao", "perfil": "geral",
        "etapa": "encaminhados", "criado_em": BASE.isoformat(), "atualizado_em": BASE.isoformat(),
        "eventos": [
            {"etapa": "em_analise", "em": BASE.isoformat()},
            {"etapa": "processados", "em": (BASE + timedelta(seconds=12)).isoformat()},
        ],
    })
    with patch.object(catalogo_factory, "settings", cfg), patch("presentation.api.routers.painel_router.settings", cfg), patch(
        "infrastructure.oci_client.storage_factory.get_storage_adapter", return_value=storage,
    ), TestClient(app) as cliente:
        params = {"inicio": "2026-11-29", "fim": "2026-11-29", "perfil": "geral", "fluxo": "sincrono"}
        resposta = cliente.get("/triagem/indicadores", params=params)
        assert resposta.status_code == 200, resposta.text
        resumo = resposta.json()["indicadores"]
        assert resumo["documentos_processados"] == 1
        assert resumo["tempo_analise"]["media"] == 12
        assert resumo["horas_economizadas"] is None
        assert cliente.get("/triagem/indicadores", params={**params, "perfil": "fiscal"}).json()["indicadores"]["documentos_processados"] == 0
        assert cliente.get("/triagem/indicadores", params={**params, "fim": "2026-11-28"}).status_code == 422
