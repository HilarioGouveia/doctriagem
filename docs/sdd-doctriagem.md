# Documento de Design de Software (SDD) — DocTriagem

**Projeto:** DocTriagem — Agente Autônomo para Triagem, Extração e Roteamento de Documentos em geral

**Versão do documento:** 1.2

**Atualização:** 29/11/2026

**Status:** Fluxos síncrono e assíncrono implementados. Busca híbrida disponível para documentos do fluxo síncrono com índice persistido. Homologação ponta a ponta do fluxo assíncrono e ensaios de capacidade pendentes.

**Ecossistema:** Python 3.11, PostgreSQL 17+, LangGraph, FastAPI, Streamlit e armazenamento de objetos compatível com o adaptador OCI.

---

## 1. Visão Geral e Objetivos do Sistema

### 1.1 Contexto e Justificativa de Negócio

Ambientes hospitalares, clínicas e operadoras de saúde processam volumes massivos de laudos, prescrições, atestados e guias TISS/TUSS diariamente. O trabalho manual de digitação e triagem gera atrasos no fluxo de pronto-atendimento e custos com glosas hospitalares. O **DocTriagem** provê um pipeline autônomo com inteligência multimodal para classificar documentos clínicos, extrair dados essenciais estruturados, aplicar regras de contingência (*Human-in-the-Loop*) e persistir o ciclo de vida documental em armazenamento configurável (memória, emulador OCI ou OCI real).

Os perfis Clínico, Geral e Nota fiscal cobrem documentos de saúde, documentos administrativos e conferência fiscal. Cada execução registra o perfil e a versão aplicada. O fluxo assíncrono organiza ingestões individuais e em lote.

### 1.2 Requisitos Mandatórios (MVP)

* **Ingestão multimodal** via requisições JSON e uploads PDF, JPG/JPEG, PNG, TXT ou JSON. O perfil Nota fiscal também aceita XML de NF-e modelo 55.

* **Classificação e extração estruturada** com schemas por perfil e leitura determinística de XML de NF-e quando aplicável.

* **Grafo de Decisão Condicional:** Orquestração de regras clínicas com nós e arestas condicionais (*Conditional Edges*) para detecção de urgências e revisão humana independentes: um caso pode exigir ambas.

* **Persistência:** Os originais são armazenados pelo adaptador definido em `STORAGE_MODE`. O fluxo síncrono usa os prefixos `processados/`, `auditoria_humana/` e `fluxo/`. O fluxo assíncrono mantém estados, resultados e decisões no PostgreSQL.

* **Interfaces do Sistema:** API REST via FastAPI para automações e painel web via Streamlit para gestão e auditoria.

---

## 2. Arquitetura do Sistema

O sistema combina **Arquitetura Hexagonal (Ports & Adapters)**, **Clean Architecture** e **Monólito Modular**. A implementação atual está organizada por camadas (`domain`, `application`, `infrastructure`, `presentation`), com portas para IA, armazenamento e notificações. A organização por módulos de negócio discutida como evolução ainda não foi implementada. As decisões efetivamente aplicadas ao fluxo estão em `application/workflows/graph.py`, `nodes.py` e `rules.py`.

```
┌────────────────────────────────────────────────────────────────────────┐
│                        PRESENTATION LAYER                              │
│   FastAPI Endpoints (/triagem, /health)  │  Streamlit UI & Dashboards  │
└───────────────────────────────────┬────────────────────────────────────┘
                                    │ Chama DTOs / Casos de Uso
┌───────────────────────────────────▼────────────────────────────────────┐
│                        APPLICATION LAYER                               │
│  • Schemas Pydantic (Input/Output DTOs)                                │
│  • Workflows & Grafo Condicional LangGraph (State, Nodes, Edges)       │
│  • Casos de Uso: ProcessarTriagemUseCase                               │
└───────────────────┬────────────────────────────────┬───────────────────┘
                    │                                │
   Implementa Portas│                                │ Depende do Domínio Puro
                    │                                │
┌───────────────────▼──────────────┐   ┌─────────────▼───────────────────┐
│       INFRASTRUCTURE LAYER       │   │          DOMAIN LAYER           │
│  • GeminiLLMAdapter              │   │  • Entidades: TriagemClinica,   │
│  • OpenAILLMAdapter (Alternativa)│   │    Paciente, DocumentoClinico   │
│  • OCIStorageAdapter             │   │  • Value Objects: CID10,        │
│  • WebhookNotifierAdapter        │   │    NivelPrioridade, Score       │
│  • OCI Client Factory            │   │  • Interfaces (Ports): LLMPort, │
│                                  │   │    StoragePort, NotifierPort    │
└──────────────────────────────────┘   └─────────────────────────────────┘

```

### 2.1 Camadas do Sistema

1. **Domain (Núcleo Puro):** Isento de dependências de bibliotecas de terceiros. Contém a lógica das entidades clínicas, cálculo de hash criptográfico de integridade e objetos de valor com validações matemáticas e clínicas.

2. **Application (Orquestração):** Define os contratos de entrada e saída via Pydantic (`TriagemRequestDTO`, `TriagemResponseDTO`), a máquina de estados do LangGraph e o caso de uso `ProcessarTriagemUseCase`.

3. **Infrastructure (Adaptadores Técnicos):** Implementações concretas das portas abstratas. Integra o SDK `google-genai` para extração multimodal com *Structured Outputs*, SDK `oci` para persistência em Object Storage e webhooks de notificação.

4. **Presentation (Apresentação):** Routers modulares FastAPI para comunicação HTTP REST e interface web Streamlit para visualização assistida por humanos.

### 2.2 Ingestão assíncrona e execução

A API registra lotes, documentos e execuções no PostgreSQL e grava os bytes originais no armazenamento compartilhado. O worker em `scripts/worker_triagem.py` reserva uma execução disponível, lê o original, seleciona o grafo e grava o resultado. A fila usa o próprio PostgreSQL. A reserva usa `FOR UPDATE SKIP LOCKED` e tem prazo de expiração. O worker alterna três preferências pela classe interativa e uma pela classe em lote, podendo reservar trabalho da outra classe quando a preferida está vazia.

Falhas operacionais durante o processamento podem retornar a execução à fila, com até três tentativas. Uma reserva expirada pode ser retomada por outro worker. A finalização exige a reserva vigente, evitando que um worker cuja reserva expirou sobrescreva o resultado registrado por outro. A homologação sob concorrência e a medição de capacidade permanecem pendentes.

---

## 3. Modelo de Dados e Contratos de Interface

### 3.1 DTO de entrada da triagem síncrona (`TriagemRequestDTO`)

Valida os formatos permitidos e a origem antes de disparar o fluxo:

```python
class TipoArquivoEnum(str, Enum):
    PDF = "PDF"
    IMAGEM = "IMAGEM"
    JSON = "JSON"
    TEXTO = "TEXTO"
    XML = "XML"

class TriagemRequestDTO(BaseModel):
    perfil_dominio: str = "clinico"
    acompanhamento_id: UUID | None = None
    documento_id: str
    tipo_arquivo: TipoArquivoEnum
    documento_texto: Optional[str] = None
    arquivo_base64: Optional[str] = None
    canal_origem: str

```

### 3.1.1 Normalização e validação de TXT

`TriagemRequestDTO.conteudo_para_extracao()` decodifica `arquivo_base64` com
validação estrita quando `tipo_arquivo=TEXTO`. Os bytes devem ser UTF-8, com BOM
opcional. Acentos e quebras de linha são preservados; o original é armazenado sem
alteração. Texto em `documento_texto` permanece literal, mesmo se parecer Base64.

O upload aceita PDF, PNG, JPG/JPEG, TXT, JSON e XML no perfil Nota fiscal, identificados por extensão ou MIME. Formato não
reconhecido retorna 415; arquivo sem bytes retorna 400; TXT sem texto útil, com
codificação inválida ou caracteres binários de controle retorna 422. Base64 inválido
para TEXTO enviado via JSON também retorna 422, sem chamar a extração. Essa validação
não equivale à inspeção completa de assinatura e conteúdo de todos os formatos.

### 3.2 DTO de Saída Padronizado (`TriagemResponseDTO`)

O contrato `TriagemResponseDTO` registra a classificação, a decisão, o estado do armazenamento e `resultado_perfil`. Este último informa perfil, versão, campos extraídos, conflitos, prioridade, confiança e destino. `dados_extraidos` contém a projeção clínica quando aplicável. O estado da indexação tem consulta própria por documento e execução.

A resposta abaixo destaca os campos legados da triagem clínica em um exemplo sintético parcial.

```json
{
  "status": "processado",
  "documento_id": "DOC-CLIN-2026-8942",
  "execucao_id": "execucao-sintetica",
  "acompanhamento_fluxo_confirmado": true,
  "erro_extracao": null,
  "classificacao": {
    "tipo_documento": "Laudo de Exame de Imagem",
    "especialidade": "Radiologia / Pneumologia",
    "nivel_prioridade": "Urgente",
    "score_confianca_classificacao": 0.99
  },
  "dados_extraidos": {
    "paciente": { "nome": "Carlos Eduardo Mendes", "idade": 52 },
    "medico_solicitante": { "nome": "Dra. Renata Silveira", "crm": "145892-SP" },
    "exame_realizado": "Tomografia de Torax com contraste",
    "diagnostico_principal": "Tromboembolismo Pulmonar Agudo (TEP)",
    "cid_sugerido": "I26.9",
    "medicamentos": []
  },
  "decisao_roteamento": {
    "destino_principal": "Fila_Emergencia_Medica",
    "requer_auditoria_humana": false,
    "justificativa_roteamento": "Achado critico de alta gravidade (TEP agudo) detectado em paciente sintomatico.",
    "notificacao_gerada": {
      "canal": "Alerta_Plantao_Medico",
      "mensagem": "ALERTA URGENTE: Laudo critico de TEP Agudo para paciente Carlos Eduardo Mendes no Pronto-Socorro."
    }
  },
  "armazenamento_oci": {
    "bucket": "mediflow-documentos-clinicos",
    "caminho_objeto": "processados/urgentes/DOC-CLIN-2026-8942.json",
    "caminho_documento_bruto": "recebidos/DOC-CLIN-2026-8942.txt",
    "status_backup": "sucesso"
  }
}

```

### 3.3 Contratos da ingestão assíncrona

| Operação | Contrato |
| --- | --- |
| Consultar perfis | `GET /ingestao/perfis` lista os perfis publicados. |
| Criar e acompanhar lotes | `POST /ingestao/lotes` cria um lote. `GET /ingestao/lotes` lista o histórico paginado. `GET /ingestao/lotes/{lote_id}` agrupa documentos pelo estado da execução mais recente. |
| Consultar documentos | `GET /ingestao/documentos` consulta o catálogo. `GET /ingestao/lotes/{lote_id}/documentos` pesquisa por arquivo, ID do documento ou ID da execução e permite filtrar por estado. |
| Receber documento | `POST /ingestao/documentos` recebe arquivo multipart e `perfil_dominio`, com `lote_id`, `documento_id` e `canal_origem` opcionais. Retorna HTTP 202 com o identificador da execução. |
| Consultar execução e original | `GET /ingestao/execucoes/{execucao_id}` retorna estado, tentativas, resultado e erros. O sufixo `/original` recupera os bytes enviados. |
| Registrar decisão | `POST /ingestao/execucoes/{execucao_id}/revisao` recebe a decisão e o parecer. Na aprovação, os campos e destinos permitidos dependem do perfil. A execução passa a `concluida` após aprovação ou rejeição. |
| Reprocessar falha | `POST /ingestao/execucoes/{execucao_id}/reprocessar` cria uma execução vinculada à anterior, reutilizando o documento e a versão do perfil. |

O relacionamento é de um lote para vários documentos e de um documento para várias execuções. Um documento individual tem `lote_id` ausente. Os estados da execução são `pendente`, `processando`, `aguardando_revisao`, `concluida` e `falhou`. O resultado registra modo de processamento, perfil, versão, proveniência da extração, campos extraídos, prioridade, destino sugerido e justificativa. A decisão humana é acrescentada em `revisao_humana`, preservando a extração.

`DOCTRIAGEM_CANAIS_ORIGEM` mapeia códigos persistidos para rótulos do painel. O formulário assíncrono exige uma seleção e aplica o mesmo canal aos documentos daquele envio. A API aceita omissão do campo e rejeita códigos fornecidos fora da lista configurada. A migração 006 acrescenta o canal ao documento, o que mantém a origem ao reprocessar.

---

## 4. Design do Grafo Condicional (LangGraph)

```mermaid
flowchart TD
    A[Extração] --> B{Achado crítico?}
    B -->|Sim| U[Urgência: gerar alerta ao plantão]
    U --> P{Requer auditoria?}
    P -->|Sim| UA[Emergência e revisão humana; registro na auditoria]
    P -->|Não| UP[Emergência; registro em processados/urgentes]
    B -->|Não| R{Requer auditoria?}
    R -->|Sim| H[Revisão humana; registro na auditoria]
    R -->|Não| N[Roteamento padrão]
```

O diagrama representa as decisões internas do perfil clínico no contexto síncrono. No grafo compilado, os nós
`processar_urgencia`, `processar_auditoria` e `processar_padrao` são terminais;
a avaliação de pendências de um caso crítico ocorre dentro do nó de urgência.

### 4.1 Nós e regras de transição

- `extrair_informacoes` invoca `LLMPort` com texto normalizado ou conteúdo multimodal.
  Falhas classificadas de extração produzem `erro_extracao`, score zero e retenção
  para revisão, sem alerta clínico inventado.
- `avaliar_caminho_decisao` verifica primeiro `achado_critico`; caso verdadeiro,
  seleciona urgência. Nos demais casos, usa `requer_auditoria` antes da rota padrão.
- `rules.py` exige revisão quando há falha de extração, score abaixo de 0.85,
  paciente sem nome, CRM fora do formato aceito, receituário sem medicamentos ou
  laudo sem exame e sem diagnóstico. A validação de CRM é sintática e não consulta
  o registro profissional nem comprova sua autenticidade.
- `processar_urgencia` gera alerta para `Alerta_Plantao_Medico` e define destino
  `Fila_Emergencia_Medica`. Se houver pendência, mantém `requer_auditoria_humana=true`
  e grava em `auditoria_humana/{id}.json`; caso contrário, usa
  `processados/urgentes/{id}.json`.
- `processar_auditoria` define `Fila_Revisao_Humana` para casos não críticos com
  pendências. A justificativa registra os motivos disponíveis.
- `processar_padrao` direciona receituários à farmácia, guias/autorizações à auditoria
  de autorizações e outros documentos ao prontuário. O caminho usa
  `processados/{prioridade.lower()}/{id}.json`; a prioridade textual é fornecida
  pela extração. Os mapeamentos adicionais dos objetos de valor não são aplicados
  automaticamente pelo nó.

### 4.2 Urgência e revisão simultâneas

Existe um único relatório na auditoria, consultável em `/triagem/filas/auditoria`
e também em `/triagem/filas/urgencias` quando seu destino é emergência. O
acompanhamento permanece em `revisao_humana`. A homologação é implementada em
`presentation/api/routers/triagem_router.py`, pelo endpoint `/triagem/homologar`.

O caso de uso tenta enviar a notificação após o grafo e antes de persistir o
relatório final. `notificacao_gerada` registra o payload; não comprova entrega
externa. Falhas de envio são registradas em log. As regras clínicas existentes
precisam de validação clínica antes do uso real.

### 4.3 Perfis e escalonamento no worker

- **Clínico (`clinico`, versão `1`).** Reutiliza o grafo clínico das seções anteriores. A alta prioridade fica disponível na fila de urgências do painel. O worker assíncrono grava o resultado e a pendência, enquanto a emissão de notificações externas descrita na seção 4.2 pertence ao caso de uso síncrono.
- **Nota fiscal (`fiscal`, versão `1`).** O nó de conferência valida número da nota, CNPJ, itens e total em centavos. Para NF-e modelo 55, lê o XML diretamente e confere o total de produtos com os itens que compõem esse total. Para outros formatos suportados, usa o adaptador de extração. Confiança abaixo de 85%, campos ausentes ou inconsistências podem gerar revisão humana. O destino fiscal é `Conferencia_Fiscal`.
- **Escalonamento.** O worker pode usar extração simulada ou Ollama. No perfil clínico com Gemini habilitado, baixa confiança, falhas elegíveis de extração ou pendências de validação podem disparar a reavaliação externa. O limiar do escalonamento é configurado em `DOCTRIAGEM_CONFIANCA_LOCAL`. Falha externa ou divergência de criticidade exige revisão. Na divergência, o worker preserva a indicação de urgência.

O diagrama do [README](README.md) mostra o fluxo completo da fila até o registro da decisão.

---

### 4.4 Políticas de perfil e provedores

O catálogo publica versões de perfil com schema de extração, instruções, limiar de confiança, campos obrigatórios, destinos e regras próprias. **Configurações** permite ajustar as políticas expostas pelo perfil e publicar uma versão com controle de concorrência. Cada execução usa a versão registrada.

O LangGraph organiza os fluxos através da porta `LLMPort`. A fábrica da triagem operacional instancia Gemini. No worker, Ollama é configurável e o escalonamento externo para Gemini depende do perfil e da política em vigor. O adaptador OpenAI existente usa o schema clínico. Sua adaptação aos perfis e seleção na fábrica são trabalho futuro. Groq segue como opção para avaliação de classificação, resumo e geração textual. A integração de um segundo provedor pode reutilizar a porta e os grafos existentes.

## 5. Armazenamento e execução local

### 5.1 Índice híbrido e Busca inteligente

A API agenda a indexação após o fluxo síncrono confirmar o salvamento do original e do relatório. A tarefa roda em segundo plano no processo FastAPI. O índice é persistido por execução em `indices_rag/<hash-do-documento>/<execução>.json`, no mesmo adaptador de armazenamento da triagem. Em modo memória, os índices duram enquanto o processo da API estiver ativo.

O indexador divide o texto em trechos com sobreposição e persiste um índice invertido. Para PDFs textuais usa o texto do original. Para imagem ou PDF sem texto disponível, pode indexar os campos extraídos. A representação semântica usa vetores gerados pelo Ollama local e registra o modelo usado. Com o modelo indisponível, o índice por termos continua pesquisável. Uma tarefa interrompida pode ser reagendada pelo painel.

| Operação | Contrato |
| --- | --- |
| `GET /triagem/rag/indice` | Consulta o estado e os metadados por documento e execução. |
| `POST /triagem/rag/indice` | Agenda a indexação ou reindexação a partir de um relatório persistido. |
| `POST /triagem/rag/buscar` | Recupera trechos por termos em uma execução. |
| `POST /triagem/rag/buscar-documentos` | Combina as classificações lexical e semântica dos relatórios indexados do catálogo, com filtros opcionais por perfil e período. |

As rotas de busca seguem a autenticação da API. A busca global usa o catálogo de relatórios e devolve trechos com referência à execução. Os vetores e o índice invertido ficam no armazenamento interno. Os documentos indexados antes da introdução dos embeddings continuam disponíveis pela busca lexical e podem ganhar vetores por reindexação.

### 5.2 Painel e armazenamento configurável

Nova triagem apresenta Ingestão, Extração, Classificação, Validação, Roteamento e Armazenamento em uma página com atalhos e estados por etapa. O card de indexação mostra status, fonte, quantidade de trechos, versão e horário. A Busca inteligente abre pela Dock ou pela barra lateral. O Dashboard, no Módulo Gerencial, consolida indicadores operacionais e estima horas economizadas com os tempos manuais configurados por perfil.

`STORAGE_MODE` seleciona `memory`, `emulator` ou `oci`, por meio de
`infrastructure/oci_client/storage_factory.py`. Falhas em OCI ou emulador não
acionam armazenamento em memória automaticamente.

No fluxo síncrono:

- `recebidos/`: originais recebidos.
- `processados/urgentes/`: resultados críticos sem pendências de revisão.
- `processados/{prioridade}/`: resultados da rota padrão.
- `auditoria_humana/`: resultados que exigem revisão, inclusive urgentes.
- `fluxo/`: registros e eventos de acompanhamento por documento.

No fluxo assíncrono, a chave do original segue o formato
`recebidos/{documento_id}/{sha256}{extensão}`. Os dados das execuções ficam no
PostgreSQL, configurado por `DOCTRIAGEM_DATABASE_URL`. API e worker devem usar
armazenamento persistente compartilhado. O modo `memory` atende testes na mesma API.

O Compose principal executa API e interface e inclui o worker no perfil `worker`.
`docker-compose.postgres.yml` provisiona e migra o banco em PostgreSQL existente
ou pelo perfil `postgres-local`. `docker-compose.oci-local.yml` acrescenta o
emulador Floci OCI para a API e o worker. O README reúne os comandos operacionais.

No fluxo síncrono, a fábrica operacional usa Gemini. O modo de apresentação exige
memória e usa exemplos conhecidos quando a LLM real está desabilitada. A extração
e o escalonamento do worker seguem a configuração da seção 4.3.

---

## 6. Testes e validação dos cenários

| ID | Cenário | Resultado esperado | Persistência |
| --- | --- | --- | --- |
| TC-01 | Rotina com dados válidos | Farmácia; sem revisão humana | `processados/rotina/` |
| TC-02 | Achado crítico com dados válidos | Emergência e alerta ao plantão | `processados/urgentes/` |
| TC-03 | Ambiguidade sem achado crítico | Revisão humana com justificativa | `auditoria_humana/` |
| TC-04 | Achado crítico com CRM ausente | Emergência, alerta e revisão simultâneos | Registro único em `auditoria_humana/`, visível nas duas filas |
| TC-05 | Upload TXT UTF-8 com ou sem BOM | Texto exato e legível entregue ao adaptador | Bytes originais preservados |
| TC-06 | TXT inválido ou formato não suportado | Erro HTTP apropriado; extração não chamada | Sem processamento clínico |

### 6.1 Camadas de verificação

- `tests/unit/test_regressoes_triagem.py`: 13 casos de regressão de urgência com
  pendências e ingestão TXT, usando LLM simulado e armazenamento em memória.
- `tests/unit/test_gemini_resilience.py`: extrações simuladas no cliente Gemini,
  cenários de roteamento e falhas do provedor, sem chamadas reais ao Gemini.
- `tests/integration/test_oci_emulator.py`: SDK OCI e emulador, com LLM simulado,
  auditando ingestão, armazenamento, consulta e homologação via `TestClient`.
- `tests/integration/test_compose_cenarios.py`: rotina, urgência e ambiguidade
  por HTTP real contra a API Compose, verificando originais e relatórios pelo SDK
  OCI, filas e acompanhamento. Exige `RUN_COMPOSE_TESTS=1` e infraestrutura ativa.
- `tests/demonstracao_cenarios.py`: verificação separada contra API ativa; depende
  da configuração do operador e não faz parte da coleta padrão do pytest.
  Pode usar Gemini real, sem substituir os testes determinísticos.

### 6.2 Validações do fluxo assíncrono

- PostgreSQL 17.12 temporário com dados fictícios. Foram verificados histórico,
  paginação, contagens por estado, busca combinada com filtro, isolamento entre
  lotes e consulta de execução.
- PostgreSQL 17 temporário com migração 006. Foram verificados envio com canal
  configurado, rejeição de código desconhecido, repetição do envio e consulta do
  canal no lote e na execução.
- Testes de interface do Streamlit com serviços simulados. Foram verificados o
  histórico paginado, o progresso do lote, a exibição do resultado fiscal e a
  prévia do XML original.

Ainda estão pendentes a homologação ponta a ponta pelo painel com worker e
armazenamento compartilhado, os testes de concorrência e recuperação sob falha
com múltiplos workers e a medição de capacidade com lotes representativos.

---

## 7. Rastreabilidade de arquivos do projeto

Estrutura resumida. O router síncrono trata a homologação clínica e o router
assíncrono registra decisões por execução.

```text
doctriagem/
├── README.md
├── pyproject.toml                   # Metadados e configuração de testes
├── requirements.txt                 # Dependências usadas na imagem Docker
├── Dockerfile
├── docker-compose.yml               # API FastAPI e interface Streamlit
├── docker-compose.oci-local.yml     # Complemento com emulador OCI
├── docker-compose.postgres.yml      # Provisionamento e migrações PostgreSQL
├── config/
│   └── settings.py                  # Configurações e seleção de ambiente
├── domain/
│   ├── entities/
│   │   ├── paciente.py
│   │   ├── documento_clinico.py
│   │   └── triagem.py
│   ├── value_objects/
│   │   ├── prioridade.py
│   │   ├── score.py                 # ScoreConfianca e limiar de confiança
│   │   └── cid.py
│   └── ports/
│       ├── llm_port.py
│       ├── storage_port.py
│       └── notifier_port.py
├── application/
│   ├── perfis_triagem.py            # Registro de perfis e versões
│   ├── dtos/
│   │   ├── input_request.py         # Contrato de entrada e normalização de TXT
│   │   └── output_response.py       # Contrato de saída
│   ├── workflows/
│   │   ├── state.py                 # Estado da triagem
│   │   ├── nodes.py                 # Extração, urgência, rotina e auditoria
│   │   ├── graph.py                 # Construção do grafo e arestas condicionais
│   │   ├── fiscal.py                # Grafo de conferência fiscal
│   │   ├── nfe_xml.py               # Leitura direta de NF-e
│   │   └── rules.py                 # Validações que exigem revisão humana
│   └── use_cases/
│       ├── processar_triagem.py     # Orquestração, notificação e persistência
│       └── acompanhar_fluxo.py      # Etapas e reconciliação do acompanhamento
├── infrastructure/
│   ├── postgres/migrations/         # Tabelas, índices e evolução da fila
│   ├── adapters/
│   │   ├── gemini_llm_adapter.py
│   │   ├── openai_llm_adapter.py     # Alternativa disponível; sem fallback automático
│   │   ├── presentation_llm_adapter.py
│   │   ├── schemas_llm.py
│   │   ├── oci_storage_adapter.py
│   │   ├── memory_storage_adapter.py
│   │   └── webhook_notifier.py
│   ├── oci_client/
│   │   ├── client_factory.py        # Composição dos adaptadores
│   │   ├── storage_factory.py       # Memória, emulador ou OCI real
│   │   └── wait_storage.py
│   └── diagnostico.py
├── scripts/
│   ├── migrar_postgres.sql          # Aplicação versionada das migrações
│   └── worker_triagem.py           # Reserva, processamento e finalização
├── presentation_examples/           # Exemplos TXT para extração simulada
├── presentation/
│   ├── api/
│   │   ├── main.py
│   │   ├── auth.py
│   │   └── routers/
│   │       ├── ingestao_router.py   # Lotes, execuções e revisão assíncrona
│   │       ├── triagem_router.py    # Ingestão, filas e homologação humana
│   │       ├── health_router.py
│   │       └── painel_router.py
│   └── web/
│       ├── app.py
│       ├── api_client.py
│       ├── auth.py
│       ├── components/
│       ├── app_pages/              # Páginas do painel
│       └── views/
│           ├── fila_urgencias.py
│           └── auditoria.py
└── tests/
    ├── unit/                       # Regras, fluxos e adaptadores simulados
    ├── integration/
    │   ├── test_oci_emulator.py     # SDK OCI, auditoria e homologação
    │   └── test_compose_cenarios.py # Três cenários por HTTP com emulador OCI
    ├── serve_simulated_api.py       # Entrada da API com extração simulada
    └── demonstracao_cenarios.py     # Demonstração separada contra API ativa
```
