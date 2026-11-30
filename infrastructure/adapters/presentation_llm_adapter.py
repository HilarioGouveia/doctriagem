"""Extração predefinida apenas para os exemplos reconhecidos pelo conteúdo."""
import base64
from copy import deepcopy
from datetime import date, timedelta
from hashlib import sha256
from pathlib import Path

from application.workflows.nfe_xml import ler_nfe_xml
from application.workflows.geral import hoje_sao_paulo
from domain.exceptions import FalhaExtracaoIA
from domain.ports.llm_port import LLMPort

EXEMPLOS = Path(__file__).resolve().parents[2] / "presentation_examples"


def normalizar(conteudo):
    texto = conteudo.decode("utf-8-sig") if isinstance(conteudo, bytes) else conteudo
    return texto.replace("\r\n", "\n").strip()


class PresentationLLMAdapter(LLMPort):
    def processar_documento(self, conteudo, tipo_arquivo):
        try:
            # Uploads TXT chegam em base64; texto colado chega diretamente.
            candidatos = [normalizar(conteudo)]
            if isinstance(conteudo, str):
                try:
                    candidatos.append(normalizar(base64.b64decode(conteudo, validate=True)))
                except (ValueError, UnicodeError):
                    pass
            # urgencia_sem_crm não aparece na interface; existe para os testes do Compose.
            for nome in ("rotina", "urgencia", "revisao", "urgencia_sem_crm"):
                esperado = sha256(normalizar((EXEMPLOS / f"{nome}.txt").read_bytes()).encode()).digest()
                if any(sha256(c.encode()).digest() == esperado for c in candidatos):
                    return deepcopy(resultado_exemplo(nome))
        except (UnicodeError, AttributeError):
            pass
        raise FalhaExtracaoIA("exemplo_nao_reconhecido", "Análise simulada: use um dos três arquivos TXT disponíveis em Nova triagem, sem alterar seu conteúdo. Nenhuma LLM foi chamada.")


def texto_simulado(conteudo, tipo_arquivo):
    if tipo_arquivo != "TEXTO":
        return None
    try:
        texto = normalizar(conteudo)
        try:
            return normalizar(base64.b64decode(texto, validate=True))
        except (UnicodeError, ValueError):
            return texto
    except (UnicodeError, AttributeError):
        return None


class FiscalSimuladoAdapter(LLMPort):
    def processar_documento(self, conteudo, tipo_arquivo):
        texto = texto_simulado(conteudo, tipo_arquivo)
        for nome, numero, total in (
            ("nota_fiscal", "001", 12500), ("nota_fiscal_divergente", "002", 12000),
            ("nota_fiscal_chave", "003", 12500),
        ):
            if texto is not None and texto == normalizar((EXEMPLOS / f"{nome}.txt").read_bytes()):
                extracao = {
                    "tipo_documento": "Nota fiscal", "numero_nota": numero, "cnpj_emitente": "00.000.001/0001-36",
                    "valor_total_centavos": total, "score_confianca": 0.96,
                    "itens": [{"descricao": "Material de teste", "valor_total_centavos": 12500}],
                }
                if nome == "nota_fiscal_chave":
                    extracao["chave_acesso_nfe"] = ler_nfe_xml((EXEMPLOS / "nfe_ficticia_chave.xml").read_bytes()).chave_acesso
                return extracao
        raise FalhaExtracaoIA("exemplo_fiscal_nao_reconhecido", "Use uma nota fiscal fictícia do modo simulado.")


def comunicado_demo_prazo(prazo: date | None = None) -> str:
    prazo = prazo or (hoje_sao_paulo() + timedelta(days=1))
    return (
        "Comunicado administrativo fictício\n"
        f"Prazo para confirmar a participação: {prazo:%d/%m/%Y}.\n"
        "A confirmação ainda está pendente."
    )


class GeralSimuladoAdapter(LLMPort):
    def processar_documento(self, conteudo, tipo_arquivo):
        texto = texto_simulado(conteudo, tipo_arquivo)
        if texto == normalizar((EXEMPLOS / "comunicado.txt").read_bytes()):
            return {
                "tipo_documento": "Comunicado", "titulo": "Comunicado interno de manutenção",
                "referencia": "ADM-001", "resumo": "Fechamento do arquivo administrativo para manutenção programada.",
                "score_confianca": 0.96,
            }
        if texto == normalizar((EXEMPLOS / "comunicado_interrupcao.txt").read_bytes()):
            return {
                "tipo_documento": "Comunicado", "titulo": "Comunicado fictício de incidente",
                "referencia": None, "resumo": "O portal de atendimento está indisponível.",
                "score_confianca": 0.96, "servico_afetado": "Portal de atendimento",
                "situacao_interrupcao": "em_andamento",
                "trecho_interrupcao": "O portal de atendimento está indisponível.",
            }
        linhas = texto.splitlines() if texto else []
        if len(linhas) == 3 and linhas[1].startswith("Prazo para confirmar a participação: "):
            try:
                dia, mes, ano = linhas[1].removeprefix("Prazo para confirmar a participação: ").removesuffix(".").split("/")
                prazo = date(int(ano), int(mes), int(dia))
            except ValueError:
                prazo = None
            if prazo and texto == comunicado_demo_prazo(prazo):
                return {
                    "tipo_documento": "Comunicado", "titulo": linhas[0], "referencia": None,
                    "resumo": "Solicitação fictícia de confirmação de participação.",
                    "score_confianca": 0.96, "data_prazo": prazo.isoformat(),
                    "acao_pendente": "Confirmar a participação", "trecho_prazo": linhas[1],
                }
        raise FalhaExtracaoIA("exemplo_geral_nao_reconhecido", "Use um dos comunicados fictícios do modo simulado.")


def adaptadores_simulados():
    return {
        "clinico": PresentationLLMAdapter(),
        "fiscal": FiscalSimuladoAdapter(),
        "geral": GeralSimuladoAdapter(),
    }


def resultado_exemplo(nome):
    if nome == "urgencia_sem_crm":
        resultado = resultado_exemplo("urgencia")
        resultado["paciente"] = {"nome": "Pessoa Ficticia Urgencia Sem CRM", "idade": 71}
        resultado["medico_solicitante"]["crm"] = None
        return resultado
    revisao, urgente = nome == "revisao", nome == "urgencia"
    return {
        "tipo_documento": "Laudo de Exame de Imagem" if urgente else "Receituário Médico",
        "especialidade": "Radiologia" if urgente else "Clínica Geral",
        "nivel_prioridade": "Urgente" if urgente else "Rotina",
        "score_confianca": 0.4 if revisao else 0.96,
        "achado_critico": urgente,
        "paciente": {"nome": None if revisao else "Pessoa Ficticia Urgencia" if urgente else "Pessoa Ficticia Rotina", "idade": None if revisao else 67 if urgente else 54},
        "medico_solicitante": {"nome": None if revisao else "Dr. Exemplo" if urgente else "Dra. Exemplo", "crm": None if revisao else "000002-SP" if urgente else "000001-SP"},
        "exame_realizado": "Tomografia" if urgente else None,
        "diagnostico_principal": "Tromboembolismo pulmonar agudo" if urgente else None if revisao else "Hipertensão em acompanhamento",
        "cid_sugerido": None,
        "medicamentos": ["Losartana 50 mg, 1 comprimido ao dia"] if nome == "rotina" else [],
    }
