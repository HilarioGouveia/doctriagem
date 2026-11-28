"""Perfis publicados e versões reconhecidas pelo DocTriagem."""
from dataclasses import dataclass
from typing import Callable

from pydantic import BaseModel

from application.workflows.fiscal import INSTRUCAO_FISCAL, ExtracaoFiscalSchema, criar_grafo_fiscal
from application.workflows.graph import criar_grafo_triagem
from domain.ports.llm_port import LLMPort


@dataclass(frozen=True)
class PerfilTriagem:
    id: str
    versao: str
    nome: str
    criar_grafo: Callable[[LLMPort], object]
    esquema_ollama: type[BaseModel] | None = None
    instrucao_ollama: str | None = None


CLINICO_V1 = PerfilTriagem("clinico", "1", "Clínico", criar_grafo_triagem)
FISCAL_V1 = PerfilTriagem("fiscal", "1", "Nota fiscal", criar_grafo_fiscal, ExtracaoFiscalSchema, INSTRUCAO_FISCAL)
PERFIS_PUBLICADOS = {perfil.id: perfil for perfil in (CLINICO_V1, FISCAL_V1)}
PERFIS_VERSIONADOS = {(perfil.id, perfil.versao): perfil for perfil in PERFIS_PUBLICADOS.values()}
