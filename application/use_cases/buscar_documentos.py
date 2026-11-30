"""Recuperação híbrida dos relatórios presentes no catálogo documental."""
from collections import Counter

from application.use_cases.identidade_documento import listar_relatorios
from application.use_cases.indexar_documento import chave_indice, recuperar


def buscar(storage, bucket, consulta, limite, *, perfil=None, inicio=None, fim=None, embeddings=None):
    indices = []
    for doc in listar_relatorios(storage, bucket):
        perfil_id = (doc.get("resultado_perfil") or {}).get("perfil")
        criado_em = doc.get("criado_em") or ""
        if perfil and perfil_id != perfil:
            continue
        if (inicio and criado_em[:10] < inicio) or (fim and (not criado_em or criado_em[:10] > fim)):
            continue
        if not doc.get("execucao_id"):
            continue
        indice = storage.obter_json(bucket, chave_indice(doc["documento_id"], doc["execucao_id"]))
        if indice and indice["estado"] == "indexado":
            indices.append((doc, indice))

    modelo = embeddings.modelo if embeddings else None
    cobertura = sum(bool(modelo and indice.get("modelo_semantico") == modelo) for _, indice in indices)
    vetor = None
    semantica = "sem_vetores" if embeddings else "desativada"
    if cobertura:
        try:
            vetor, = embeddings.gerar([f"task: search result | query: {consulta}"])
            semantica = "ativa"
        except (ValueError, TypeError, AttributeError, ArithmeticError, OSError):
            semantica = "indisponivel"

    ids_exatos = set()
    lexical, semanticos = {}, {}
    for posicao, (doc, indice) in enumerate(indices):
        if doc["documento_id"].casefold() == consulta.casefold():
            ids_exatos.add(posicao)
        correspondencias = recuperar(indice, consulta, limite)
        if posicao in ids_exatos and not correspondencias:
            lexical[posicao, 1] = 0
        for trecho in correspondencias:
            lexical[posicao, trecho["trecho"]] = trecho["termos_encontrados"]
        if vetor is not None and indice.get("modelo_semantico") == modelo:
            for numero, embedding in enumerate(indice["vetores"], 1):
                if len(embedding) != len(vetor):
                    continue
                similaridade = sum(a * b for a, b in zip(vetor, embedding))
                if similaridade >= 0.30:
                    semanticos[posicao, numero] = similaridade

    pesos = Counter()
    for classificacao in (lexical, semanticos):
        for pos, chave in enumerate(sorted(classificacao, key=lambda item: (-classificacao[item], item)), 1):
            pesos[chave] += 1 / (60 + pos)
    resultados, vistos = [], set()
    for chave in sorted(pesos, key=lambda item: (item[0] not in ids_exatos, -pesos[item], item)):
        documento, numero = chave
        doc, indice = indices[documento]
        if doc["documento_id"] in vistos:
            continue
        vistos.add(doc["documento_id"])
        resultados.append({
            "documento_id": doc["documento_id"], "execucao_id": doc["execucao_id"],
            "registro_id": doc["registro_id"], "perfil": indice.get("perfil"),
            "criado_em": doc.get("criado_em"), "trecho": indice["trechos"][numero - 1],
            "numero_trecho": numero, "fonte": indice.get("fonte"),
            "por_termos": chave in lexical, "por_semantica": chave in semanticos,
        })
        if len(resultados) == limite:
            break
    return {"resultados": resultados, "semantica": semantica, "cobertura_semantica": cobertura, "documentos_indexados": len(indices)}
