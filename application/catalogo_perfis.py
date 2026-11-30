"""Publicação de políticas sobre versões de perfil definidas na aplicação."""
from dataclasses import replace
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field

from application.perfis_triagem import PERFIS_PUBLICADOS, PERFIS_VERSIONADOS, PerfilTriagem


class ArmazenamentoPerfis(Protocol):
    def criar_json_exclusivo(self, bucket_name: str, object_name: str, json_data: dict) -> bool: ...
    def obter_json(self, bucket_name: str, object_name: str) -> dict | None: ...
    def listar_objetos_por_prefixo(self, bucket_name: str, prefixo: str) -> list[str]: ...


class PoliticaPublicada(BaseModel):
    model_config = ConfigDict(extra="forbid")

    limiar_confianca: float = Field(ge=0, le=1)
    tempo_manual_minutos: int | None = Field(default=None, gt=0, strict=True)
    janela_prazo_dias: int | None = Field(default=None, ge=0, le=365, strict=True)
    priorizar_interrupcao: bool | None = Field(default=None, strict=True)
    detectar_reenvio_fiscal: bool | None = Field(default=None, strict=True)
    verificacoes_ativas: list[str] | None = None
    destinos_permitidos: list[str] | None = None

    def aplicar(self, perfil: PerfilTriagem) -> PerfilTriagem:
        if self.janela_prazo_dias is not None and perfil.politica.janela_prazo_dias is None:
            raise ValueError("Este perfil não possui regra de prazo.")
        janela = perfil.politica.janela_prazo_dias if self.janela_prazo_dias is None else self.janela_prazo_dias

        if self.priorizar_interrupcao is not None and not perfil.suporta_interrupcao:
            raise ValueError("Este perfil não possui regra de interrupção.")
        interrupcao = perfil.politica.priorizar_interrupcao if self.priorizar_interrupcao is None else self.priorizar_interrupcao

        if self.detectar_reenvio_fiscal is not None and not perfil.suporta_reenvio_fiscal:
            raise ValueError("Este perfil não possui verificação de reenvio fiscal.")
        reenvio = perfil.politica.detectar_reenvio_fiscal if self.detectar_reenvio_fiscal is None else self.detectar_reenvio_fiscal

        regras = perfil.politica.campos_obrigatorios
        if self.verificacoes_ativas is not None:
            ativas = set(self.verificacoes_ativas)
            disponiveis = {regra.codigo for regra in perfil.verificacoes}
            if not ativas <= disponiveis or not set(perfil.verificacoes_fixas) <= ativas:
                raise ValueError("Verificações inválidas ou obrigatórias ausentes.")
            regras = tuple(regra for regra in perfil.verificacoes if regra.codigo in ativas)

        destinos = perfil.destinos
        disponiveis = perfil.destinos_disponiveis or perfil.destinos
        if self.destinos_permitidos is not None:
            selecionados = set(self.destinos_permitidos)
            fixos = set(perfil.destinos_fixos)
            if not selecionados or not selecionados <= dict(disponiveis).keys() or not fixos <= selecionados:
                raise ValueError("Selecione destinos do perfil e inclua todos os destinos obrigatórios.")
            if fixos and not selecionados - fixos:
                raise ValueError("Selecione pelo menos um destino de rotina para a homologação.")
            destinos = tuple(item for item in disponiveis if item[0] in selecionados)

        politica = perfil.politica.model_copy(update={
            "limiar_confianca": self.limiar_confianca,
            "janela_prazo_dias": janela,
            "priorizar_interrupcao": interrupcao,
            "detectar_reenvio_fiscal": reenvio,
            "campos_obrigatorios": regras,
        })
        tempo_manual = (self.tempo_manual_minutos if "tempo_manual_minutos" in self.model_fields_set
                        else perfil.tempo_manual_minutos)
        return replace(perfil, politica=politica, destinos=destinos, destinos_disponiveis=disponiveis,
                       tempo_manual_minutos=tempo_manual)

    @classmethod
    def do_perfil(cls, perfil: PerfilTriagem):
        return cls(
            limiar_confianca=perfil.politica.limiar_confianca,
            tempo_manual_minutos=perfil.tempo_manual_minutos,
            janela_prazo_dias=perfil.politica.janela_prazo_dias,
            priorizar_interrupcao=perfil.politica.priorizar_interrupcao if perfil.suporta_interrupcao else None,
            detectar_reenvio_fiscal=perfil.politica.detectar_reenvio_fiscal if perfil.suporta_reenvio_fiscal else None,
            verificacoes_ativas=[regra.codigo for regra in perfil.politica.campos_obrigatorios],
            destinos_permitidos=[chave for chave, _ in perfil.destinos],
        )


class ConflitoPublicacao(Exception):
    pass


class CatalogoPerfis:
    def __init__(self, storage: ArmazenamentoPerfis, bucket: str):
        self.storage = storage
        self.bucket = bucket

    def _prefixo(self, perfil_id: str, versao_base: str):
        return f"configuracao/perfis/{perfil_id}/{versao_base}/"

    def obter(self, perfil_id: str, versao: str):
        if perfil := PERFIS_VERSIONADOS.get((perfil_id, versao)):
            return perfil
        base, _, revisao = versao.rpartition(".")
        perfil = PERFIS_VERSIONADOS.get((perfil_id, base))
        if perfil is None or not revisao.isascii() or not revisao.isdecimal() or revisao.startswith("0"):
            return None
        chave = f"{self._prefixo(perfil_id, base)}{revisao}.json"
        dados = self.storage.obter_json(self.bucket, chave)
        if dados is None:
            return None
        publicado = PoliticaPublicada.model_validate(dados)
        return replace(publicado.aplicar(perfil), versao=versao)

    def obter_ativo(self, perfil_id: str):
        perfil = PERFIS_PUBLICADOS.get(perfil_id)
        if perfil is None:
            return None
        prefixo = self._prefixo(perfil_id, perfil.versao)
        sufixos = (
            chave.removeprefix(prefixo).removesuffix(".json")
            for chave in self.storage.listar_objetos_por_prefixo(self.bucket, prefixo) if chave.endswith(".json")
        )
        revisao = max((int(s) for s in sufixos if s.isascii() and s.isdecimal() and not s.startswith("0")), default=0)
        if not revisao:
            return perfil
        ativo = self.obter(perfil_id, f"{perfil.versao}.{revisao}")
        if ativo is None:
            raise RuntimeError("Versão publicada indisponível.")
        return ativo

    def publicar(self, perfil_id: str, versao_esperada: str, configuracao: PoliticaPublicada):
        ativo = self.obter_ativo(perfil_id)
        if ativo is None:
            return None
        if ativo.versao != versao_esperada:
            raise ConflitoPublicacao("A versão ativa mudou. Recarregue os dados antes de publicar.")
        atualizado = configuracao.aplicar(ativo)
        configuracao_atualizada = PoliticaPublicada.do_perfil(atualizado)
        if configuracao_atualizada == PoliticaPublicada.do_perfil(ativo):
            raise ValueError("Altere a política antes de publicar uma nova versão.")
        dados = configuracao_atualizada.model_dump(exclude_none=True)
        base = PERFIS_PUBLICADOS[perfil_id].versao
        revisao = 1 if ativo.versao == base else int(ativo.versao.rsplit(".", 1)[1]) + 1
        chave = f"{self._prefixo(perfil_id, base)}{revisao}.json"
        if not self.storage.criar_json_exclusivo(self.bucket, chave, dados):
            raise ConflitoPublicacao("A versão ativa mudou. Recarregue os dados antes de publicar.")
        return replace(atualizado, versao=f"{base}.{revisao}")
