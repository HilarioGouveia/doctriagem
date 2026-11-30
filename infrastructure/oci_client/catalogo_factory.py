"""Armazenamento do catálogo compartilhado ou persistente local em modo memória."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3

from application.catalogo_perfis import CatalogoPerfis
from config.settings import settings
from infrastructure.oci_client.storage_factory import get_storage_adapter


class ArmazenamentoPerfisLocal:
    def __init__(self, caminho: Path):
        self.caminho = caminho

    def _conectar(self):
        banco = sqlite3.connect(self.caminho)
        try:
            banco.execute("""
                CREATE TABLE IF NOT EXISTS perfis_publicados (
                    bucket TEXT NOT NULL, chave TEXT NOT NULL, dados TEXT NOT NULL,
                    PRIMARY KEY (bucket, chave)
                )
            """)
        except Exception:
            banco.close()
            raise
        return banco

    def criar_json_exclusivo(self, bucket_name, object_name, json_data):
        with closing(self._conectar()) as banco, banco:
            cursor = banco.execute(
                "INSERT INTO perfis_publicados VALUES (?, ?, ?) ON CONFLICT DO NOTHING",
                (bucket_name, object_name, json.dumps(json_data)),
            )
            return cursor.rowcount == 1

    def obter_json(self, bucket_name, object_name):
        if not self.caminho.exists():
            return None
        with closing(self._conectar()) as banco:
            linha = banco.execute("SELECT dados FROM perfis_publicados WHERE bucket = ? AND chave = ?",
                                  (bucket_name, object_name)).fetchone()
        return json.loads(linha[0]) if linha else None

    def listar_objetos_por_prefixo(self, bucket_name, prefixo):
        if not self.caminho.exists():
            return []
        with closing(self._conectar()) as banco:
            linhas = banco.execute(
                "SELECT chave FROM perfis_publicados WHERE bucket = ? AND substr(chave, 1, ?) = ?",
                (bucket_name, len(prefixo), prefixo),
            ).fetchall()
        return [linha[0] for linha in linhas]


def get_catalogo_perfis():
    storage = (ArmazenamentoPerfisLocal(Path(settings.DOCTRIAGEM_PERFIS_DB))
               if settings.STORAGE_MODE == "memory" else get_storage_adapter())
    return CatalogoPerfis(storage, settings.OCI_BUCKET_NAME)
