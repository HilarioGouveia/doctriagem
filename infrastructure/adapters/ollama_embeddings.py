"""Vetores para busca documental gerados pelo Ollama da instalação local."""
from math import isfinite, sqrt
from urllib.parse import urlsplit

import requests


class OllamaEmbeddings:
    def __init__(self, url, modelo):
        self.url = url.rstrip("/")
        self.modelo = modelo

    def gerar(self, textos):
        destino = urlsplit(self.url)
        if destino.scheme not in {"http", "https"} or destino.hostname not in {
            "127.0.0.1", "::1", "localhost", "ollama", "host.docker.internal",
        } or destino.username or destino.password or destino.query or destino.fragment or destino.path:
            raise ValueError("Configure um endereço local para o Ollama.")
        with requests.Session() as sessao:
            sessao.trust_env = False
            resposta = sessao.post(
                f"{self.url}/api/embed", json={"model": self.modelo, "input": textos},
                timeout=(1, 20), allow_redirects=False,
            )
            resposta.raise_for_status()
            if resposta.status_code != 200:
                raise ValueError("Resposta inesperada do Ollama.")
            vetores = resposta.json().get("embeddings") or []
        if len(vetores) != len(textos) or len({len(vetor) for vetor in vetores}) != 1:
            raise ValueError("Quantidade ou dimensões incompatíveis de vetores.")
        normalizados = []
        for vetor in vetores:
            norma = sqrt(sum(valor * valor for valor in vetor))
            if not norma or not isfinite(norma):
                raise ValueError("Vetor de magnitude inválida.")
            normalizados.append([valor / norma for valor in vetor])
        return normalizados
