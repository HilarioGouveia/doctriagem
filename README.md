# DocTriagem — Triagem documental inteligente

> Extração multimodal, classificação, validação e encaminhamento de documentos com armazenamento configurável.

---

## 📌 Visão Geral do Projeto

O **DocTriagem** processa documentos pelos perfis **Clínico**, **Geral** e **Nota fiscal**. Cada execução registra a versão do perfil que define os campos extraídos, o limiar de confiança e as regras de validação. O painel permite publicar novas versões em **Configurações**. A arquitetura usa FastAPI, Streamlit, LangGraph e adaptadores de armazenamento e de modelos.

Consulte o [Documento de Design de Software](docs/sdd-doctriagem.md) para os contratos, as decisões de arquitetura e o estado das integrações.

---

## 🏛️ Diagrama do Fluxo de Decisão Condicional (LangGraph)

Na ingestão assíncrona, a API guarda o original no armazenamento configurado e registra a execução no PostgreSQL. O worker escolhe o grafo pela versão do perfil registrada na execução. O perfil clínico usa arestas condicionais e o perfil fiscal concentra as validações em um nó de conferência.

```mermaid
flowchart TD
    entrada["Ingestão individual ou em lote"] --> fila[("Fila de execuções no PostgreSQL")]
    entrada --> original[("Original no armazenamento configurado")]
    fila --> worker["Worker reserva execução e lê o original"]
    original -.-> worker
    worker --> perfil{"Perfil e versão da execução"}

    subgraph clinico["LangGraph · Perfil clínico"]
        extracao["Extração pelo adaptador"] --> critico{"Achado crítico?"}
        critico -->|Sim| urgencia["Emergência médica com revisão se houver pendências"]
        critico -->|Não| validacao{"Extração falhou, confiança abaixo de 85% ou dados inconsistentes?"}
        validacao -->|Sim| auditoria["Encaminhar para revisão humana"]
        validacao -->|Não| padrao["Destino por tipo documental"]
    end

    subgraph fiscal["LangGraph · Perfil fiscal"]
        formato{"NF-e em XML?"} -->|Sim| xml["Ler XML diretamente"]
        formato -->|Não| extracao_fiscal["Extrair pelo adaptador"]
        xml --> conferencia["Conferir campos obrigatórios, CNPJ, itens e totais"]
        extracao_fiscal --> conferencia
        conferencia --> fiscal_resultado["Conferência fiscal com revisão se houver pendências"]
    end

    perfil -->|Clínico| extracao
    perfil -->|Fiscal| formato
    urgencia --> politica
    auditoria --> politica
    padrao --> politica
    politica{"Ollama clínico com Gemini habilitado e motivo elegível?"}
    politica -->|Sim| externa["Reavaliar com Gemini e conciliar a criticidade"]
    politica -->|Não| resultado
    externa --> resultado
    fiscal_resultado --> resultado["Registrar resultado e destino no PostgreSQL"]
    resultado --> revisao{"Requer revisão humana?"}
    revisao -->|Sim| pendencia["Aguardando revisão"]
    pendencia --> decisao["Auditor registra aprovação ou rejeição no painel"]
    decisao --> concluida["Execução concluída"]
    revisao -->|Não| concluida
```

No modo simulado, o worker usa adaptadores de teste. Com Ollama, uma extração de baixa confiança pode exigir revisão. No perfil clínico, o escalonamento opcional para Gemini considera baixa confiança, erros de extração elegíveis e validações que exigem revisão. Se houver divergência de criticidade, o worker mantém a sinalização de urgência e exige revisão.

Uma falha operacional do worker volta à fila enquanto houver tentativas. Ao esgotá-las, a execução fica com estado `falhou`. As notificações externas e os prefixos do fluxo clínico síncrono são tratados pelo caso de uso síncrono. Na ingestão assíncrona, a sinalização de urgência fica disponível no painel.

---

## 📂 Estrutura Arquitetural do Repositório

Estrutura resumida dos arquivos existentes. A homologação humana está implementada
em `presentation/api/routers/triagem_router.py`; os mocks e fixtures ficam nos
próprios módulos de teste.

```text
doctriagem/
├── .env.example
├── README.md
├── pyproject.toml                   # Metadados e configuração de testes
├── requirements.txt                 # Dependências usadas na imagem Docker
├── Dockerfile
├── docker-compose.yml               # API FastAPI e interface Streamlit
├── docker-compose.oci-local.yml     # Complemento com emulador OCI
├── docker-compose.oci-cloud.yml     # Complemento para Object Storage OCI real
├── docker-compose.test.yml          # API isolada com extração simulada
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
│   ├── dtos/
│   │   ├── input_request.py         # Contrato de entrada e normalização de TXT
│   │   └── output_response.py       # Contrato de saída
│   ├── workflows/
│   │   ├── state.py                 # Estado da triagem
│   │   ├── nodes.py                 # Extração, urgência, rotina e auditoria
│   │   ├── graph.py                 # Construção do grafo e arestas condicionais
│   │   └── rules.py                 # Validações que exigem revisão humana
│   └── use_cases/
│       ├── processar_triagem.py     # Orquestração, notificação e persistência
│       └── acompanhar_fluxo.py      # Etapas e reconciliação do acompanhamento
├── infrastructure/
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
├── presentation_examples/           # Exemplos TXT para extração simulada
├── presentation/
│   ├── api/
│   │   ├── main.py
│   │   ├── auth.py
│   │   └── routers/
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
    ├── serve_simulated_api.py       # Entrada exclusiva da API Compose de testes
    └── demonstracao_cenarios.py     # Demonstração separada contra API ativa
```

---


## ⚙️ Pré-requisitos e Configuração

### 1. Clonar o Repositório e Configurar Variáveis

```bash
git clone https://github.com/HilarioGouveia/doctriagem.git
cd G10-Brasil-Equipo-13
cp .env.example .env
```

Edite o arquivo `.env` com as configurações necessárias. Se ele já existe,
preserve suas credenciais e acrescente apenas os parâmetros que faltam.
Os arquivos de exemplo são modelos; a aplicação lê os arquivos privados:

| Arquivo | Finalidade | Quando configurar |
| --- | --- | --- |
| `.env` | Gemini, armazenamento, autenticação e alertas | Em todas as instalações |
| `.streamlit/secrets.toml` | Cliente OAuth/OIDC e segredo do cookie de login | Quando `AUTH_ENABLED=true` |

#### Parâmetros do `.env`

| Parâmetro | Uso e valor inicial |
| --- | --- |
| `APP_ENV` | Ambiente de hospedagem exibido na sidebar: `local` (padrão) ou `cloud`. Defina `cloud` na implantação; Docker e OCI não determinam esse valor. |
| `APP_MODE` | `operational` (padrão) ou `presentation`. Apresentação exige memória e desabilita webhooks externos. |
| `PRESENTATION_USE_LLM` | Em apresentação: `false` (padrão) simula os exemplos sem LLM; `true` usa Gemini real, sem fallback automático. |
| `GEMINI_API_KEY` | Chave da API Gemini para processar documentos, em qualquer modo de armazenamento. |
| `GEMINI_MODEL_NAME` | Modelo usado na análise; padrão `gemini-3.5-flash`. |
| `STORAGE_MODE` | `memory`: dados perdidos ao reiniciar; `emulator`: OCI local em Docker; `oci`: Oracle Cloud real. Padrão `memory`. |
| `OCI_SERVICE_ENDPOINT` | Endereço do emulador, usado somente em `emulator`. Para a API no Windows: `http://localhost:4599`. |
| `OCI_NAMESPACE` | Namespace do armazenamento em `emulator` e `oci`; pode ser fictício no emulador e deve ser real na nuvem. |
| `OCI_BUCKET_NAME` | Bucket em `emulator` e `oci`. Criado automaticamente no emulador; deve existir na OCI real. |
| `OCI_CONFIG_FILE` | Arquivo de credenciais Oracle, necessário somente em `oci`; padrão `~/.oci/config`. Deve estar acessível no ambiente da API. |
| `OCI_CONFIG_PROFILE` | Perfil dentro do arquivo de credenciais Oracle; padrão `DEFAULT`. |
| `AUTH_ENABLED` | `false`: acesso sem login; `true`: login na interface e token de serviço na API. Configure o mesmo valor nos dois serviços. |
| `AUTH_PROVIDER` | Nome da seção do provedor em `secrets.toml`; padrão `google`, correspondente a `[auth.google]`. |
| `AUTH_ALLOWED_EMAILS` | E-mails autorizados separados por vírgula; obrigatório com autenticação ativa. A conta também deve ter e-mail verificado pelo provedor. |
| `MEDIFLOW_API_TOKEN` | Segredo aleatório de pelo menos 32 caracteres, idêntico na interface e na API; obrigatório com autenticação ativa. Não é o token Google do usuário. |
| `WEBHOOK_URL` | Opcional. Vazio registra alertas apenas em log; preenchido envia ao webhook configurado. |

Para começar sem login e sem OCI, preencha a chave Gemini e mantenha:

```ini
GEMINI_API_KEY="sua_chave_gemini"
GEMINI_MODEL_NAME="gemini-3.5-flash"
STORAGE_MODE="memory"
AUTH_ENABLED="false"
```

O login independe do armazenamento: pode ser ativado em `memory`, `emulator`
ou `oci`. Parar o emulador não muda o modo automaticamente; uma API configurada
como `emulator` continua precisando dele para armazenar e consultar documentos.

A sidebar mostra ambiente, autenticação e armazenamento separadamente. Em
**Armazenamento e integrações**, a execução da interface indica Docker quando
o marcador `/.dockerenv` está presente, ou Python direto quando ausente. Essa
identificação se refere ao servidor Streamlit; a API pode executar separadamente.

#### Parâmetros do `.streamlit/secrets.toml`

Para habilitar o login, copie o modelo somente se o arquivo privado ainda não existe:

```powershell
Copy-Item .streamlit/secrets.example.toml .streamlit/secrets.toml
```

| Seção e parâmetro | Finalidade |
| --- | --- |
| `[auth]` → `redirect_uri` | Endereço de retorno do login. Localmente: `http://localhost:8501/oauth2callback`; deve coincidir com o cadastrado no provedor. |
| `[auth]` → `cookie_secret` | Segredo aleatório para o cookie de sessão; gere um valor diferente de `MEDIFLOW_API_TOKEN`. |
| `[auth.google]` → `client_id` | Identificador do cliente OAuth cadastrado para a aplicação no Google. |
| `[auth.google]` → `client_secret` | Segredo do mesmo cliente OAuth. A chave Gemini não substitui esse valor. |
| `[auth.google]` → `server_metadata_url` | Metadados OIDC do provedor; o modelo já contém o endereço do Google. |

Configure o cliente OAuth e os secrets antes de definir `AUTH_ENABLED=true`,
preencher os e-mails autorizados e definir o token de serviço no `.env`.
O passo a passo está em [Autenticação OIDC](docs/autenticacao.md).
Mantenha `.env` e `.streamlit/secrets.toml` fora do Git.

#### Configuração ao executar com Docker

O Compose pode definir valores que têm prioridade sobre o `.env`:

- `docker-compose.oci-local.yml` configura a API com `STORAGE_MODE=emulator`
  e `OCI_SERVICE_ENDPOINT=http://oci-emulator:4599`. O volume do Docker preserva
  os dados entre reinícios. Veja [OCI local em container](#oci-local-em-container).
- `docker-compose.auth.yml` força `AUTH_ENABLED=true` na interface e na API,
  exige os e-mails e o token de serviço e monta `secrets.toml` na interface.
  Pode ser usado com ou sem o complemento do emulador.

Após alterar configurações, reinicie os processos Python. No Docker, execute
novamente `docker compose` com os mesmos arquivos `-f` e `up -d` para aplicar
o ambiente atualizado aos containers; apenas `restart` não atualiza as variáveis.
Use `--build` quando precisar reconstruir a imagem, como após mudar dependências.

### 2. Execução Rápida via Docker Compose

#### Provisionar o PostgreSQL 17

O Compose de provisionamento usa o cliente `psql` para conectar à instância definida
pela implantação. Ele verifica a versão do servidor e cria apenas o banco `doctriagem`
quando estiver ausente. Execute essa etapa antes de construir a imagem do painel e da API.

Para reaproveitar uma instância existente, configure a conexão em PowerShell e execute:

```powershell
$env:DOCTRIAGEM_PGHOST = "host.docker.internal"  # Docker Desktop com PostgreSQL no host
$env:DOCTRIAGEM_PGUSER = "usuario_provisionamento"
$env:DOCTRIAGEM_PGPASSWORD = Read-Host "Senha do PostgreSQL" -MaskInput
$env:DOCTRIAGEM_DB_OWNER = "doctriagem_app"     # papel previamente criado na instância
docker compose -f docker-compose.postgres.yml run --rm provisionar-banco
```

Para uma instância remota, use o endereço acessível ao contêiner e configure
`DOCTRIAGEM_PGSSLMODE` conforme a política da infraestrutura. A porta padrão é `5432`
(`DOCTRIAGEM_PGPORT`) e o banco de manutenção padrão é `postgres`
(`DOCTRIAGEM_PGMAINTENANCE_DB`). A criação exige `CREATEDB` e, ao informar um dono,
permissão para atribuir o banco a esse papel. Se o banco já existir, a tarefa não
altera seu proprietário, suas permissões ou seu conteúdo.

Para desenvolvimento com um servidor descartável ou local dedicado, em um terminal
sem as variáveis de provisionamento da instância externa, use:

```powershell
$env:DOCTRIAGEM_PGPASSWORD = Read-Host "Senha da instância local" -MaskInput
docker compose -f docker-compose.postgres.yml --profile postgres-local up -d --wait postgres
if ($LASTEXITCODE -ne 0) { throw "O PostgreSQL local não iniciou." }
docker compose -f docker-compose.postgres.yml run --rm -e PGHOST=postgres -e PGPORT=5432 -e PGUSER=postgres -e PGDATABASE=postgres -e DOCTRIAGEM_DB_OWNER= provisionar-banco
```

O perfil local usa um volume próprio e mantém a porta do banco na rede interna do
Compose.

#### Aplicar as migrações do DocTriagem

Depois de provisionar o banco, use as credenciais do proprietário do banco ou de um
papel de migração autorizado no esquema `doctriagem`:

```powershell
docker compose -f docker-compose.postgres.yml run --rm migrar-banco
```

Para o perfil local, use `docker compose -f docker-compose.postgres.yml run --rm -e PGHOST=postgres migrar-banco`.
A migração registra a versão aplicada e pode ser executada novamente. Ela prepara as
tabelas de lotes, documentos e execuções.

#### Registrar ingestões no PostgreSQL

Configure `DOCTRIAGEM_DATABASE_URL` no ambiente da API com a conexão ao banco
`doctriagem`. Use armazenamento compartilhado entre processos para os originais que
serão lidos pelo worker. O armazenamento em memória serve para testes na mesma API.

| Operação | Endpoint |
| --- | --- |
| Abrir lote | `POST /ingestao/lotes` |
| Consultar perfis publicados | `GET /ingestao/perfis` |
| Enviar documento | `POST /ingestao/documentos` com multipart `arquivo`, `perfil_dominio=clinico` e `lote_id` opcional |
| Consultar progresso | `GET /ingestao/lotes/{lote_id}` |
| Listar documentos do lote | `GET /ingestao/lotes/{lote_id}/documentos`, com `estado`, `offset` e `limite` opcionais |
| Consultar execução | `GET /ingestao/execucoes/{execucao_id}` |
| Consultar catálogo assíncrono | `GET /ingestao/documentos`, com busca, estado, origem e paginação |

Para reenviar após uma falha de conexão, informe um UUID em `documento_id` e repita
o mesmo UUID, arquivo, perfil e lote. A resposta de ingestão é HTTP 202 com a execução
registrada.
O painel carrega os perfis publicados pela API: **Clínico** e **Nota fiscal**, ambos na versão `1`.
O worker seleciona o grafo pela versão gravada na execução, inclusive em reprocessamentos.
Na tela de envio, **Amostras fictícias do perfil** permite baixar arquivos para experimentar o fluxo.

O perfil fiscal extrai número, CNPJ, itens e total em centavos e sinaliza divergências
para revisão. No modo simulado, use `presentation_examples/nota_fiscal.txt` e
`presentation_examples/nota_fiscal_divergente.txt`. Com Ollama, o worker usa um esquema
de extração fiscal próprio. O escalonamento para Gemini está disponível para o perfil clínico.

O perfil **Nota fiscal** também lê diretamente XML de NF-e (modelo 55). Ele extrai
número, CNPJ, itens, total de produtos e total da nota sem chamar uma LLM. A soma
dos itens marcados para compor o total é comparada ao total de produtos do XML.
Use `presentation_examples/nfe_ficticia.xml` para testar. Essa conferência lê os dados
do arquivo. A verificação de assinatura e autorização fiscal fica fora desta etapa.
No painel, abra **Ingestão assíncrona** para enviar arquivos à fila e consultar
recibos por execução ou lote. **Nova triagem** mantém o fluxo síncrono.
Ao acompanhar um lote, filtre os documentos por estado e abra a execução desejada
direto da lista. A lista mostra a execução mais recente de cada documento.
Em **Documentos › Envios assíncronos**, consulte os documentos individuais
e em lote por arquivo, paciente ou ID e abra o recibo da execução mais recente.
Na **Central de triagem**, a aba **Fila assíncrona** abre por padrão quando a API
tem conexão PostgreSQL configurada. Ela resume a situação atual dos documentos e
permite abrir os lotes recentes e as filas de revisão e urgência.
Em **Filas de processamento › Fila assíncrona**, consulte o estado atual, a classe de
atendimento e as tentativas. Para itens em processamento, a fila também exibe o
vencimento da reserva do worker.

Para uma execução com estado **Falhou**, abra o recibo e use **Reprocessar documento**.
O worker recebe uma nova execução para o mesmo documento e preserva o resultado e
as tentativas da anterior. Repetir a solicitação abre o mesmo reprocessamento.

Use **Revisão humana › Fila assíncrona** para abrir o original de uma pendência,
compará-lo com a extração e registrar aprovação ou rejeição com parecer. A decisão
fica na execução PostgreSQL, junto com a extração original. O destino escolhido é
registrado na decisão. O fluxo assíncrono ainda não entrega o documento ao destino externo.

Em **Urgências › Fila assíncrona**, aparecem execuções sinalizadas como alta prioridade,
inclusive quando aguardam revisão. A mesma fila inclui aprovações encaminhadas para
emergência pela revisão e retira os documentos rejeitados. O acesso à revisão abre
a execução selecionada. A listagem não dispara alertas externos.

#### Configurar canais de origem

Defina no `.env` os códigos persistidos e os rótulos exibidos no painel.

```dotenv
DOCTRIAGEM_CANAIS_ORIGEM='{"Portal":"Portal do cliente","Email":"E-mail","Recepcao":"Recepção"}'
```

Reinicie a API e o painel para carregar a lista. No Compose, recrie os serviços
para aplicar as novas variáveis. Na ingestão assíncrona, a origem escolhida vale
para todos os arquivos do envio e fica associada a cada documento. Para a API
assíncrona, envie o código no campo multipart opcional `canal_origem`.
Aplique a migração PostgreSQL 006 antes de usar a versão atualizada.

#### Executar o worker simulado

Depois de aplicar a migração, configure `DOCTRIAGEM_DATABASE_URL` e o mesmo
armazenamento persistente na API e no worker. Para executar diretamente no ambiente
Python, use `python -m scripts.worker_triagem`. No Compose, inicie somente o serviço
`doctriagem-worker` com `docker compose --profile worker up -d --build doctriagem-worker`.

O worker usa os documentos fictícios em `presentation_examples/` e não chama uma
LLM nem dispara notificações. As decisões e pendências simuladas ficam no registro
da execução. A seleção dá preferência a envios interativos em três de cada quatro
buscas e a lotes na quarta, usando a outra classe se a preferida estiver vazia.
Reservas expiram após dois minutos. Falhas técnicas são repetidas até três tentativas.

#### Usar Ollama no worker

Com o Ollama instalado e o modelo baixado, configure `DOCTRIAGEM_WORKER_LLM=ollama`.
O modelo padrão é `qwen2.5:1.5b`, configurável via `DOCTRIAGEM_OLLAMA_MODELO`.
Use `DOCTRIAGEM_OLLAMA_URL` para apontar ao servidor acessível pelo worker. O padrão
é `http://127.0.0.1:11434` para execução direta. Em contêiner, informe o endereço
que a rede do Compose consegue alcançar. A extração local aceita TXT ou JSON em UTF-8
e PDFs com texto selecionável, com até 8.000 caracteres extraídos. Com
`DOCTRIAGEM_OCR_ATIVO=true`, o worker também lê imagens JPG/PNG e usa OCR nas páginas
do PDF que não têm texto extraível. As páginas textuais mantêm a extração direta.
PDFs protegidos e documentos que o OCR não consegue ler seguem para revisão ou para
o escalonamento externo, quando habilitado.

A imagem Docker inclui Tesseract e os dados de português. Fora do Docker, instale
o Tesseract e configure `DOCTRIAGEM_OCR_EXECUTAVEL` se o binário estiver fora do PATH.
O idioma padrão é `por` e o limite de tempo padrão é de 45 segundos por documento,
configuráveis com `DOCTRIAGEM_OCR_IDIOMA` e `DOCTRIAGEM_OCR_TIMEOUT`.

Para testar em CPU no Docker Desktop, é possível executar o Ollama com porta
restrita ao computador local e guardar os pesos em um volume Docker:

```powershell
docker run -d --name doctriagem-ollama -p 127.0.0.1:11434:11434 -v doctriagem-ollama-modelos:/root/.ollama -e OLLAMA_NO_CLOUD=1 ollama/ollama
docker exec doctriagem-ollama ollama pull qwen2.5:1.5b
```

Para reutilizar o contêiner em outro momento, execute `docker start doctriagem-ollama`.
Use os documentos fictícios em `presentation_examples/` para validar as primeiras inferências.

O escalonamento externo fica desabilitado por padrão. Em uma implantação autorizada
a enviar documentos ao Gemini, configure `DOCTRIAGEM_ESCALONAR_GEMINI=true` e
`GEMINI_API_KEY`. Falha local, confiança abaixo de `DOCTRIAGEM_CONFIANCA_LOCAL`
(padrão `0.85`) ou pendências de validação podem acionar a segunda análise. Uma
divergência de criticidade mantém a indicação de alta prioridade e pede revisão.
O timeout do Ollama é de 150 segundos por padrão (`DOCTRIAGEM_OLLAMA_TIMEOUT`).
A reserva inclui os timeouts configurados dos modelos. O resultado registra o
provedor, modelo e motivo do escalonamento. O worker não envia alertas externos.

Para iniciar a API FastAPI (porta 8000) e a UI Streamlit (porta 8501) simultaneamente:

```bash
docker-compose up --build -d

```

---

## 🧪 Demonstração dos 3 Cenários Obrigatórios

Execute o script automatizado para verificar a conformidade dos três cenários avaliados:

```bash
python tests/demonstracao_cenarios.py

```

| Cenário | Entrada | Decisão do Grafo | Destino OCI Always Free |
| --- | --- | --- | --- |
| **1. Rotina**<br> | Receita médica ambulatorial legível.

 | Aprovado automaticamente sem contingência humana.

 | `processados/rotina/`<br> |
| **2. Urgência**<br> | Laudo de imagem com TEP agudo detectado.

 | `Fila_Emergencia_Medica` + Disparo imediato de alerta.

 | `processados/urgentes/`<br> |
| **3. Ambiguidade**<br> | Documento rasurado ou CRM ausente (score < 0.85).

 | `requer_auditoria_humana: true` $\rightarrow$ Fila Streamlit.

 | `auditoria_humana/`<br> |

---

## ☁️ Oracle Cloud Infrastructure (OCI Always Free)

Para preparar uma conta do zero, consulte o [guia de configuração da OCI](docs/preparar-oci.md):
compartimento, bucket privado, domínio, usuário sem administração, políticas,
chave de API, execução local com Docker e validação da persistência.

### Executar e testar com OCI real

Este complemento conecta a aplicação ao Object Storage real; a API e a interface
continuam rodando no computador onde o Docker foi iniciado. O bucket deve existir.

1. Prepare os recursos e a chave do usuário restrito conforme o guia acima.
2. Fora do repositório, mantenha a chave privada e um arquivo `config.docker`
   copiado do exemplo da OCI, com `key_file=/run/oci/mediflow_api_key.pem`.
3. No `.env`, preserve suas demais configurações e preencha:

```dotenv
APP_ENV="local"
APP_MODE="operational"
STORAGE_MODE="oci"
OCI_NAMESPACE="<NAMESPACE_REAL_DO_BUCKET>"
OCI_BUCKET_NAME="mediflow-documentos-clinicos"
OCI_CONFIG_PROFILE="DEFAULT"
OCI_CONFIG_HOST_FILE="C:/Users/SEU_USUARIO/.oci/config.docker"
OCI_KEY_HOST_FILE="C:/Users/SEU_USUARIO/.oci/mediflow_api_key.pem"
GEMINI_API_KEY="<CHAVE_GEMINI_VALIDA>"
```

Os caminhos `HOST` são absolutos no computador e devem apontar para arquivos
existentes. O Compose monta ambos somente na API, como leitura, e define
`OCI_CONFIG_FILE=/run/oci/config` dentro do container. Não coloque as credenciais
no projeto ou na imagem. Em Linux/macOS, adapte os caminhos do host.

4. Na raiz do repositório, execute:

```powershell
docker compose -f docker-compose.yml -f docker-compose.oci-cloud.yml config --quiet
docker compose -f docker-compose.yml -f docker-compose.oci-cloud.yml up --build -d
```

Interface: [localhost:8501](http://localhost:8501).
API: [localhost:8000/docs](http://localhost:8000/docs).
Não combine esse complemento com `docker-compose.oci-local.yml`, que força o
emulador. Confira nomes e portas antes de iniciar se outra cópia já estiver rodando.

5. Em **Armazenamento e integrações**, verifique as conexões. O armazenamento
   deve indicar `oci`, com consulta ao bucket concluída. Também é possível consultar:

```powershell
Invoke-RestMethod 'http://localhost:8000/health/ready'
Invoke-RestMethod 'http://localhost:8000/triagem/diagnostico?conexoes=true'
```

Com autenticação ativa, envie o token de serviço nas rotas protegidas, conforme
[Autenticação OIDC](docs/autenticacao.md). A consulta ao bucket comprova leitura.

6. Envie um documento sintético em **Nova triagem**, usando um ID novo. Confirme
   ausência de erro de extração, `status_backup="sucesso"` e recuperação do original
   pelo histórico. No console OCI, confira `recebidos/`, o relatório em
   `processados/` ou `auditoria_humana/` e o acompanhamento em `fluxo/`.
7. Recrie a API e confira que o documento continua acessível:

```powershell
docker compose -f docker-compose.yml -f docker-compose.oci-cloud.yml up -d --force-recreate --no-deps mediflow-api
```

Use esse mesmo comando após alterar o `.env` ou as credenciais. Alterações de
código exigem reconstrução com `--build`. As triagens operacionais usam Gemini;
um teste de conexão OCI não valida a chave Gemini nem sua cota.

Para incluir o envio de alertas por e-mail, configure o
[notificador](docs/webhook-email.md) e acrescente `-f docker-compose.email.yml`
aos comandos. O webhook é opcional e não faz parte da autenticação OCI.

A persistência do MediFlow está alinhada às restrições de custo zero do programa ONE:

* **OCI Object Storage**: Organização lógica de buckets por status (`/recebidos`, `/processados`, `/auditoria_humana`).

* **OCI Compute Instance (Opcional)**: Execução conteinerizada via VM Ampere A1 (ARM) ou AMD Micro da camada Always Free.

Para criar a infraestrutura de hospedagem, consulte
[Preparar uma VM OCI](docs/preparar-vm-oci.md). O guia inclui VCN, sub-rede
pública, chave SSH, pilha do Resource Manager e tratamento de falta de capacidade.


## Estado de validacao (17/10/2026)

A homologacao de emergencia
persiste o registro antes de chamar o notificador; a resposta inclui `notificacao_enviada`.
Uma falha de notificacao nao desfaz a homologacao.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
python -m pytest tests/unit
python -m uvicorn presentation.api.main:app --host 127.0.0.1 --port 8000
```

Em outro terminal, com o ambiente virtual ativado:

```powershell
python -m streamlit run presentation/web/app.py
```

Edite `.env` com suas configuracoes. `WEBHOOK_URL` e opcional; sem URL, o notificador
registra o alerta apenas em log. O retorno positivo do notificador nesse modo nao
comprova entrega a uma equipe externa.

O armazenamento agora e escolhido explicitamente por `STORAGE_MODE`: `memory`,
`emulator` ou `oci`. O padrao `memory` perde os dados ao reiniciar e pode retornar
`status_backup="sucesso"` para operacoes simuladas. Esse modo nao comprova
persistencia em nuvem. Com `oci` ou `emulator`, erros nao ativam memoria
silenciosamente. Para OCI real no Docker, as credenciais OCI e a
chave privada precisam ser disponibilizadas por montagem de volume, com caminhos
validos dentro do container. O complemento `docker-compose.oci-cloud.yml`
configura essa montagem; veja o roteiro de OCI real acima.

Na verificacao historica de 17/10, a conexao Gemini terminou em `ConnectError`,
e OCI real e webhook externo ainda nao tinham sido validados. Em 22/10/2026,
foram validados acesso OCI real, gravacao/leitura/listagem/exclusao de objeto
sintetico e tres triagens com originais e relatorios persistidos. O webhook local
tambem enviou um e-mail de teste pelo Gmail, com recebimento confirmado.
Essas evidencias se referem ao ambiente configurado e devem ser repetidas em
outras instalacoes. Os tres cenarios em
`tests/demonstracao_cenarios.py` exigem a API ativa na porta 8000 e configuracao de IA;
execute-os separadamente dos testes unitarios.

### Painel operacional

**Armazenamento e integrações** lista objetos reais via
`GET /triagem/armazenamento/objetos`, com contagens para `recebidos/`,
`processados/`, `auditoria_humana/` e `fluxo/`. A tabela permite filtrar área e
caminho; não lê o conteúdo dos objetos. As contagens representam objetos, não
documentos únicos. Falhas são estados do processamento e não uma pasta fictícia.
Nome, extensão e caminho vêm das chaves listadas; data, tamanho e integridade
não são verificados. Falha na consulta aparece como indisponibilidade, não como zero.

Em **Nova triagem**, escolha **Enviar arquivo** (PDF, JPG, JPEG, PNG, TXT ou JSON) ou
**Fotografar documento**. A câmera captura uma página por vez, pede permissão
ao navegador e depende de câmera disponível e contexto seguro (localhost ou HTTPS).
Capture uma imagem legível e clique em **Executar triagem** para iniciar a análise.
Se a câmera não estiver disponível, use o upload. Não há integração com scanner
físico nem correção automática de perspectiva. Texto e JSON seguem disponíveis na
API; não aparecem como entradas separadas na interface do atendente.
Na apresentação simulada, a câmera fica desabilitada: use os exemplos TXT.

#### Modo Apresentação

Configure no `.env` e reinicie a API:

```dotenv
APP_MODE="presentation"
PRESENTATION_USE_LLM="false"
STORAGE_MODE="memory"
```

O aviso amarelo permanente identifica a apresentação. Em **Nova triagem**, baixe
um dos três exemplos TXT (rotina, urgência e revisão humana) e faça seu upload.
A extração simulada reconhece o conteúdo desses arquivos, inclusive após renomear,
e retorna dados predefinidos. As regras de roteamento, filas, original, histórico
e homologação continuam usando o backend normal. Arquivos desconhecidos não recebem
resultados inventados: a análise fica não concluída, com orientação e revisão humana.

Não há chamada à LLM no modo simulado. Os documentos e resultados ficam somente
na memória da API e são compartilhados pelos usuários dessa instância; reiniciar
a API descarta esses registros. Alertas externos ficam desabilitados mesmo com
`WEBHOOK_URL` preenchido; mensagens ainda podem aparecer nos logs. Use somente
documentos fictícios. A apresentação não valida a integração com Gemini.

Para demonstrar Gemini de verdade, use `PRESENTATION_USE_LLM="true"` e reinicie
a API. O aviso identifica a análise real, que depende de chave, rede e cota, envia
conteúdo ao provedor e não muda silenciosamente para simulação em caso de falha.
O armazenamento continua temporário e os webhooks continuam desabilitados.

Para voltar à operação normal, use `APP_MODE="operational"` e reinicie a API.
Apresentação com `STORAGE_MODE` diferente de `memory` é rejeitada na inicialização.
No Docker, use o Compose base; o complemento `docker-compose.oci-local.yml` força
`emulator` e é incompatível com este modo. Aplique mudanças com `up -d`, usando
`--build` na primeira execução após adicionar esse código. A UI consulta o modo
efetivo da API; não há seletor que altere o modo compartilhado durante a sessão.

O resultado de **Nova triagem** e o detalhe em **Documentos** incluem
um resumo com categoria, especialidade, confiança da classificação e origem
quando registrada. Campos de identificação não preenchidos são apresentados
para conferência, sem presumir ilegibilidade ou obrigatoriedade. Registros antigos
sem canal de origem exibem “Não registrada”. Falhas de extração não exibem a
classificação de contingência como avaliação clínica concluída.

Nos detalhes de **Documentos**, a linha do tempo consulta os eventos
persistidos da mesma execução do documento. Registros antigos sem eventos,
horários ausentes e estados reconciliados são identificados explicitamente.
O registro de destino não comprova entrega externa. Uma falha na consulta do
histórico não bloqueia a leitura do resultado da triagem.

A **Revisão humana** apresenta o original e os campos editáveis lado a lado.
Ao escolher aprovação ou rejeição, mostra as alterações propostas, o parecer e
o destino quando aplicável. A decisão só é enviada após **Confirmar e salvar
decisão**. Cancelar mantém a edição; trocar de pendência ou atualizar os dados
do documento invalida a confirmação preparada. Alterações adicionais no formulário
precisam ser submetidas novamente para atualizar o resumo antes de confirmar.

#### Diagnóstico de configuração e feedback

Ao abrir uma sessão, a interface consulta `GET /triagem/diagnostico` e mostra
problemas previsíveis com orientações de correção. O diagnóstico identifica chave
Gemini ausente ou de exemplo, configuração OCI inválida, armazenamento temporário,
autenticação da API e alertas somente em log. A configuração OIDC incompleta é
tratada pela tela de login antes do acesso ao painel. Valores inválidos rejeitados
na inicialização da API devem ser corrigidos no terminal para que ela possa iniciar.

Em **Armazenamento e integrações**, **Verificar conexões** atualiza o diagnóstico
e consulta o bucket usando o SDK OCI, com timeout e sem repetição automática.
Essa consulta não grava documentos nem cria buckets; se o emulador estiver vazio,
o bucket poderá precisar ser inicializado pela execução normal do app.
Não há inferência Gemini nem envio de webhook nessa verificação. Uma chave
preenchida não comprova validade ou cota; leitura do bucket não comprova escrita.

O diagnóstico informa o instante da consulta, não é monitoramento contínuo.
**Atualizar dados** refaz a inspeção de configuração. Erros conhecidos de Gemini
ou armazenamento desabilitam novas triagens, preservando as páginas de consulta.
Após mudar `.env`, reinicie a API (ou recrie os containers com `up -d`) e atualize
o diagnóstico. Uma API sem o novo endpoint precisa ser reiniciada para carregá-lo.

Login nativo OIDC, autorização por e-mail e proteção da API estão preparados em
[docs/autenticacao.md](docs/autenticacao.md). O acesso local permanece sem login
até configurar o cliente OAuth real, os secrets e ativar `AUTH_ENABLED` nos dois serviços.

O **Módulo Operacional** reúne a Central de triagem, Nova triagem, Ingestão assíncrona, Alta prioridade, Revisão humana, Documentos e Filas de processamento. No **Módulo Gerencial**, o **Dashboard** reúne indicadores de volume, tempo médio, falhas, encaminhamentos automáticos e estimativa de horas economizadas. A estimativa usa as referências de tempo manual configuradas por perfil.

Em **Nova triagem**, os atalhos percorrem uma página única na ordem **Ingestão → Extração → Classificação → Validação → Roteamento → Armazenamento**. A ingestão oferece upload ou câmera. A extração apresenta o original junto dos campos quando disponível, e a classificação mostra o perfil e a versão aplicada. O roteamento mostra o destino e a necessidade de revisão. O armazenamento informa se o original e o relatório foram salvos e disponibiliza os downloads.

#### Busca inteligente

A Dock e a barra lateral dão acesso à busca por termos e por similaridade semântica. Os resultados podem ser filtrados por perfil e período e incluem trechos com acesso ao documento correspondente. A triagem síncrona agenda a indexação em segundo plano após salvar o original e o relatório.

Com o Ollama local em execução, baixe o modelo de embeddings:

```powershell
ollama pull embeddinggemma
```

`DOCTRIAGEM_OLLAMA_URL` define o endereço do serviço local. `DOCTRIAGEM_RAG_MODELO` usa `embeddinggemma` por padrão. Se o serviço estiver indisponível, a busca por termos continua disponível. Para adicionar vetores a um documento já indexado por termos, abra **Documentos** e use **Reindexar documento** no card de indexação.

#### Provedores de extração

O fluxo síncrono operacional usa Gemini. O worker pode usar Ollama e, no perfil clínico, escalar casos elegíveis para Gemini quando configurado. O adaptador clínico da OpenAI está no repositório e sua integração aos perfis e à seleção de provedor permanece planejada. Groq é uma opção para avaliação em tarefas de texto.

### Filas de processamento

A pagina Filas de processamento apresenta Recebidos, Em analise, Revisao humana,
Processados e Encaminhados. O quadro consulta `GET /triagem/filas/processamento`
a cada cinco segundos e oferece busca e filtros por categoria, prioridade e destino.
A movimentacao e automatica; abrir uma pendencia seleciona o documento na revisao.
Falhas e rejeitados aparecem separadamente, sem serem tratados como encaminhados.

O acompanhamento e salvo no mesmo adaptador de armazenamento, em `fluxo/<hash-do-id>.json`,
com identificador da execucao, ultima etapa e eventos com horario UTC. Documentos
anteriores usam seu resultado armazenado, sem horarios retroativos. O historico de
etapas corresponde a execucao atual, nao a um log imutavel de todas as reexecucoes.
Use identificadores unicos por documento. Uma nova execucao com o mesmo ID substitui
seu acompanhamento; resultados de execucoes anteriores nao encerram a nova tentativa.

Processados e uma etapa transitoria entre a triagem concluida e o registro do destino;
pode aparecer apenas no historico do cartao. Encaminhado indica destino registrado,
sem confirmar recebimento pelo setor, entrega de alerta ou atendimento. Nao e uma
fila de tarefas em segundo plano: a ingestao continua sincrona, executada fora do
event loop da API para permitir consultas concorrentes. O quadro mostra a ultima
etapa persistida; uma interrupcao abrupta do processo pode deixar essa etapa sem
conclusao ate a proxima execucao. No modo memoria, os registros continuam efemeros.

Os indicadores fixos foram removidos. Falhas de consulta aparecem como erro, e o
modo em memoria e identificado. A tela Integracoes informa o modo dos adaptadores;
ela nao executa inferencia, teste de conexao OCI ou envio de alertas. O painel de
urgencias nao informa entrega de notificacao sem comprovacao.

A API inclui `GET /triagem/historico`, `GET /triagem/integracoes` e
`GET /triagem/original?caminho=recebidos/...`. Reinicie a API para carregar as rotas
novas. Instale as dependencias atualizadas com `python -m pip install -r requirements.txt`
para habilitar o visualizador PDF nativo. Sem o complemento PDF, o original continua
disponivel para download. O tema visual fica em `.streamlit/config.toml`.

Os testes em `tests/unit/test_painel.py` cobrem as consultas do painel, recuperacao
do original, paginacao OCI, falhas de consulta e preservacao do resultado ao navegar.

O retorno de `salvar_arquivo` e verificado: se o original nao for salvo,
`status_backup="falha"`, mesmo que o relatorio JSON seja salvo depois.

Nao versione `.env`, ambientes virtuais, credenciais OCI ou chaves privadas.

## OCI local em container

O complemento Compose usa [Floci OCI](https://github.com/floci-io/floci-oci),
emulador de terceiros, na versao fixada `0.5.0`. Usa o SDK `oci` nativo e o mesmo
`OCIStorageAdapter` da nuvem. A fabrica de infraestrutura escolhe o ambiente;
dominio, grafo e casos de uso dependem somente de `StoragePort`. O adaptador de
memoria e separado. O emulador nao valida IAM real, assinaturas ou custos Always Free.

Para subir API, interface e emulador:

```powershell
docker compose -f docker-compose.yml -f docker-compose.oci-local.yml up --build -d
```

Interface: http://localhost:8501. API: http://localhost:8000/docs.
O emulador atende apenas na interface local, porta 4599. O bucket configurado em
`OCI_BUCKET_NAME` e criado automaticamente no ambiente emulado. O namespace e
descoberto pelo SDK. Uma chave RSA ficticia e gerada em memoria para assinar as
requisicoes locais; nenhuma credencial Oracle real e usada. O volume nomeado
`oci-local-data` preserva os documentos; nao use `down -v` se quiser mante-los.
Nao e necessario montar o socket Docker no emulador de Object Storage.
O complemento configura a API e o worker para usarem o mesmo emulador. Para testar
a ingestão assíncrona, configure o acesso ao PostgreSQL migrado em `DOCTRIAGEM_DATABASE_URL`
e inclua `--profile worker` ao subir o Compose.

Para usar a API executada no Windows com somente o emulador em Docker:

```powershell
docker compose -f docker-compose.yml -f docker-compose.oci-local.yml up -d oci-emulator
```

Configure no `.env`: `STORAGE_MODE="emulator"` e
`OCI_SERVICE_ENDPOINT="http://localhost:4599"`, e reinicie a API. O complemento
Compose define esses valores para os containers automaticamente, sem alterar `.env`.

Teste de integracao real com o SDK OCI, sem chamadas Gemini:

```powershell
$env:RUN_OCI_EMULATOR_TESTS="1"
.\.venv\Scripts\python.exe -m pytest tests/integration/test_oci_emulator.py
```

O teste cria documentos sinteticos em um bucket de teste, consulta o original e o
historico pela API e homologa a auditoria, verificando gravacao, listagem, leitura,
movimentacao e remocao. Remove apenas os objetos que ele proprio criou.

Para conferir persistencia apos reinicio do container:

```powershell
.\.venv\Scripts\python.exe scripts/validar_oci_local.py gravar
docker compose -f docker-compose.yml -f docker-compose.oci-local.yml restart oci-emulator
.\.venv\Scripts\python.exe scripts/validar_oci_local.py conferir
```

Para a nuvem real, use `STORAGE_MODE="oci"`, configure namespace, bucket e
credenciais Oracle e execute sem o complemento `docker-compose.oci-local.yml`.
O bucket deve existir: a criacao automatica esta restrita ao modo emulado.

## Modelo e validacao Gemini

O modelo e configuravel por `GEMINI_MODEL_NAME` no `.env` (padrao:
`gemini-3.5-flash`). Reinicie a API apos alterar o arquivo, pois o servico e
mantido em cache. A tela Integracoes mostra o modelo configurado.

`GEMINI_TIMEOUT_MS` define o timeout de cada chamada (padrao: 20000 ms).
`GEMINI_MAX_ATTEMPTS` limita o total de tentativas (padrao: 3; maximo: 3).
Falhas temporarias de rede, HTTP 408, 429 e 500/502/503/504 recebem tentativas
com espera exponencial e jitter. Erros 400/401/403/404 e respostas invalidas nao
sao repetidos. O SDK tem sua repeticao interna desativada para evitar multiplicacao
de chamadas. A resposta e revalidada com Pydantic antes do roteamento.

Se a extracao falhar, o retorno JSON inclui `status="erro"` e `erro_extracao`
com codigo e mensagem segura. O documento e encaminhado para auditoria humana;
isso nao representa uma classificacao clinica concluida. Campos clinicos vazios e
score zero sao apenas valores de compatibilidade do contrato, nao uma avaliacao
de prioridade. A aprovacao humana resolve o erro atual e conserva o erro anterior
no registro persistido.

Validacao real com dados sinteticos (faz chamadas a API Gemini e pode consumir cota):

```powershell
.\.venv\Scripts\python.exe scripts/validar_gemini.py
.\.venv\Scripts\python.exe scripts/validar_gemini.py --multimodal
```

O primeiro comando verifica rotina, urgencia e ambiguidade. O segundo inclui PDF
digitalizado e PNG sinteticos legiveis. Esses testes nao comprovam precisao clinica
geral, leitura de manuscritos, persistencia OCI real nem entrega de notificacoes.
Falhas de infraestrutura interrompem o teste com codigo de saida diferente de zero.


### Regressões de triagem e integração determinística

Achados críticos geram alerta ao plantão mesmo com pendências de CRM, paciente,
confiança ou consistência. Quando há pendência, o documento permanece como registro
único em `auditoria_humana/`, com destino clínico de emergência e revisão obrigatória.
A consulta `/triagem/filas/urgencias` também inclui esses registros; a consulta de
auditoria mantém a pendência até a homologação. Nesses casos, além do alerta ao
plantão (`notificacao_gerada`), o caso de uso envia o aviso `Email_Auditoria`,
registrado em `decisao_roteamento.notificacoes_adicionais`; a falha de um envio não
impede o outro. A presença de notificação no relatório
registra sua geração, sem comprovar entrega externa. As regras clínicas existentes
não foram ampliadas e precisam de validação clínica antes do uso real.

Uploads TXT aceitam UTF-8 com ou sem BOM. Base64 é validado estritamente e o texto
é decodificado antes da extração; o original permanece byte a byte no armazenamento.
Formatos não reconhecidos retornam 415; TXT com codificação inválida, vazio de texto
ou caracteres binários de controle retorna 422 (arquivo sem bytes retorna 400).
Texto direto no JSON é enviado literalmente, mesmo quando se parece com Base64.

Os testes locais de regressão não exigem Gemini:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/unit/test_regressoes_triagem.py tests/unit/test_gemini_resilience.py
```

Para validar por HTTP os cenários rotina, urgência, revisão e urgência com CRM
ausente contra uma API Compose separada na porta 8001, usando SDK OCI e emulador:

```powershell
docker compose -f docker-compose.yml -f docker-compose.oci-local.yml -f docker-compose.test.yml up --build -d oci-emulator mediflow-test-api
$env:RUN_COMPOSE_TESTS="1"
$env:OCI_SERVICE_ENDPOINT="http://localhost:4599"
.\.venv\Scripts\python.exe -m pytest tests/integration/test_compose_cenarios.py -q
```

Essa API utiliza exclusivamente os exemplos TXT conhecidos de
`presentation_examples/`, com extração predefinida. Não chama Gemini
nem webhooks; não deve ser usada para documentos reais. Os testes conferem o upload,
o original e relatório pelo SDK OCI, a decisão, as filas e o acompanhamento,
removendo apenas os objetos criados por cada execução. Para encerrá-la sem remover
os dados existentes do emulador:

```powershell
docker compose -f docker-compose.yml -f docker-compose.oci-local.yml -f docker-compose.test.yml stop mediflow-test-api
```

`tests/demonstracao_cenarios.py` permanece como verificação separada da API
configurada pelo operador, inclusive com Gemini real. Seus resultados não substituem
os testes determinísticos nem comprovam acesso à OCI real quando executados em memória.
