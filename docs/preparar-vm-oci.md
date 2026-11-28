# Preparar uma VM OCI para o MediFlow

Guia para criar a infraestrutura de hospedagem do MediFlow no OCI Compute,
com Ubuntu ARM, rede pública e acesso SSH. Complementa o guia de
[Object Storage](preparar-oci.md): o bucket guarda documentos; a VM executará
a API FastAPI e a interface Streamlit em containers Docker.

O roteiro usa o console OCI e um computador Windows com PowerShell.
Os nomes são referências; não copie OCIDs ou credenciais de outra conta.
Os rótulos do console podem aparecer em português ou inglês.

## 1. Pré-requisitos e custos

- Acesso ao console com permissão para criar recursos Compute e de rede no
  compartimento `mediflow`. O usuário técnico restrito ao bucket não precisa
  receber essas permissões; use a identidade responsável pela infraestrutura.
- Compartimento e bucket preparados conforme [Preparar a OCI](preparar-oci.md).
- Região principal da conta identificada no seletor de regiões como **Região
  home**. Na preparação deste ambiente, foi São Paulo (`sa-saopaulo-1`).
- Local privado e backup para a chave SSH que será baixada.

Confira as condições atuais do Always Free e os recursos já consumidos pela
conta antes de criar a VM. O selo **Always Free elegível** não comprova que
todos os recursos escolhidos estão dentro da franquia disponível.

A documentação consultada em 16/11/2026 informa 200 GB totais de volumes em
blocos Always Free na região principal, compartilhados entre volumes de
inicialização e volumes adicionais. O bucket usa Object Storage e tem franquia
separada. Volumes antigos preservados também precisam entrar na conferência.

No console deste ambiente, o disco padrão de 46,6 GB apareceu com estimativa de
R$ 10,45/mês. Esse valor é uma observação da preparação, não um preço garantido
nem prova de cobrança ou gratuidade. Confira elegibilidade, consumo e faturamento
da sua conta. Créditos temporários de avaliação são diferentes de Always Free.

## 2. Recursos de referência

| Recurso | Nome / configuração |
| --- | --- |
| Compartimento | `mediflow` |
| VCN | `mediflow-vcn`, CIDR `10.0.0.0/16` |
| Gateway de Internet | `mediflow-igw` |
| Sub-rede | `mediflow-subnet-publica`, regional e pública, `10.0.0.0/24` |
| Tabela de roteamento | `Default Route Table for mediflow-vcn` |
| VNIC da VM | `mediflow-vnic` |
| Instância | `mediflow-app` |
| Imagem | `Canonical Ubuntu 24.04 Minimal aarch64` |
| Forma | `VM.Standard.A1.Flex`, 1 OCPU e 6 GB de memória |
| Volume de inicialização | Tamanho padrão da imagem; 46,6 GB na preparação |
| Pilha opcional | `mediflow-app`, no Resource Manager |

O usuário IAM `mediflow-app`, a VM e a pilha são recursos diferentes, mesmo
quando usam o mesmo nome. A VNIC conecta a VM à sub-rede; a sub-rede pertence
à VCN. Os nomes desses três recursos não precisam ser iguais.

Reutilize recursos existentes após conferir suas configurações. Não recrie a
rede a cada tentativa de provisionar uma VM. Se a VCN já possui sub-redes,
escolha um CIDR disponível, sem sobreposição.

## 3. Criar a VCN

Este roteiro cria a rede separadamente para depois selecioná-la no formulário
da VM. Assim é possível conferir explicitamente o acesso público da sub-rede.

1. Abra **☰ → Rede → Redes virtuais na nuvem**.
2. Selecione o compartimento `mediflow` e a região de destino.
3. Clique em **Criar VCN**.
4. Nome: `mediflow-vcn`; compartimento: `mediflow`.
5. Adicione o bloco CIDR IPv4 `10.0.0.0/16`.
6. Deixe IPv6 desativado para este roteiro e crie a VCN.

Como alternativa, o assistente **VCN com conectividade com a Internet** cria
sub-redes, gateways e rotas. Se usar o assistente, confira os recursos gerados
e reutilize-os nas próximas etapas, sem criar duplicados.

## 4. Criar o gateway e a rota de Internet

Na página da `mediflow-vcn`:

1. Abra **Gateways → Gateways de Internet → Criar Gateway de Internet**.
2. Nome: `mediflow-igw`; compartimento: `mediflow`.
3. Mantenha o gateway ativado e confirme que fica **Disponível**.
4. Abra **Roteamento → Default Route Table for mediflow-vcn**.
5. Adicione e salve a regra:

| Campo | Valor |
| --- | --- |
| Tipo de destino | Gateway de Internet |
| Bloco CIDR de destino | `0.0.0.0/0` |
| Compartimento do gateway | `mediflow` |
| Gateway de destino | `mediflow-igw` |

A rota permite encaminhar tráfego ao gateway; ela não libera portas por si só.
O aviso sobre ignorar verificação de origem/destino para rotas com alvo em IP
privado não se aplica a esta regra, cujo alvo é um gateway de Internet.

## 5. Criar a sub-rede pública

Abra **mediflow-vcn → Sub-redes → Criar sub-rede** e preencha:

| Campo | Valor |
| --- | --- |
| Nome | `mediflow-subnet-publica` |
| Compartimento | `mediflow` |
| Tipo de sub-rede | Regional |
| Bloco CIDR IPv4 | `10.0.0.0/24` |
| Tabela de roteamento | `Default Route Table for mediflow-vcn` |
| Acesso à sub-rede | **Sub-rede pública** |
| Usar nomes de host de DNS | Ativado |
| Label de DNS | `mediflowpub` |
| Opções DHCP | `Default DHCP Options for mediflow-vcn` |
| Lista de segurança | `Default Security List for mediflow-vcn` |

Crie a sub-rede e confira nos detalhes **Acesso à Sub-rede: Sub-rede Pública**,
CIDR, tabela de roteamento e estado **Disponível**.

Não é necessário adicionar um endereço IPv4 reservado na aba de administração
de IP da sub-rede para continuar. O IP da VM será atribuído no provisionamento.

## 6. Configurar a instância Compute

Abra **☰ → Computação → Instâncias → Criar instância**.

### Informações básicas

- Nome: `mediflow-app`; compartimento: `mediflow`.
- Domínio de disponibilidade: escolha um disponível; neste ambiente apareceu AD-1.
- Imagem: **Canonical Ubuntu 24.04 Minimal aarch64**.
- Tipo: **Máquina virtual**; série: **Ampere**.
- Forma: **VM.Standard.A1.Flex**, com **1 OCPU e 6 GB de memória**.
- Tipo de capacidade: **Capacidade sob demanda**.
- Domínio de falha: deixe vazio, permitindo seleção pela Oracle.

`aarch64` identifica ARM, arquitetura da Ampere A1. A troca de imagem pode
alterar automaticamente a forma: confira ambas novamente antes de avançar.
Uma imagem Ubuntu para AMD/Intel não deve ser usada com Ampere. A AMD Micro
exibida no console tem apenas 1 GB de RAM e não equivale à configuração deste
roteiro.

### Segurança

Na preparação, **Instância blindada** ficou desativada. Mantenha as demais
opções no padrão para reproduzir esse roteiro. Essa seção é diferente das
regras de rede que controlarão o acesso à VM.

### Rede

- Nome da VNIC: `mediflow-vnic`.
- **Selecionar rede virtual na nuvem existente**: compartimento `mediflow`,
  VCN `mediflow-vcn`.
- **Selecionar sub-rede existente**: `mediflow-subnet-publica`.
- IPv4 privado: atribuição automática.
- **Designar endereço IPv4 público automaticamente**: ativado.
- IPv6: desativado; o aviso de ausência de IPv6 não impede este uso com IPv4.

Se o botão de IP público estiver bloqueado com a mensagem **Você deve selecionar
uma sub-rede pública**, confira a sub-rede escolhida. Na preparação, criar a
VCN e a sub-rede separadamente e selecioná-las como existentes resolveu esse
bloqueio. Não conclua esperando acesso direto por SSH sem conferir o IP público.

### Chave SSH

1. Em **Adicionar chaves SSH**, selecione **Gerar um par de chaves para mim**.
2. Clique em **Fazer download da chave privada** antes de sair do formulário.
3. Guarde o `.key` fora do repositório, por exemplo em
   `C:\Users\SEU_USUARIO\.ssh\mediflow-vm.key`, com acesso restrito e backup.
4. Opcionalmente, baixe também a chave pública.

A chave pública correspondente será associada à VM. Não é necessário anexar
a chave privada ao formulário, ao Git ou ao chat. Se reiniciar a criação com
um novo par gerado, baixe a chave daquele novo formulário.

| Credencial | Uso |
| --- | --- |
| Chave SSH privada `.key` | Acessar o sistema operacional da VM |
| Chave privada de API OCI `.pem` | Assinar chamadas do SDK ao Object Storage |
| Usuário, senha e MFA do console | Entrar no console Oracle Cloud |

A extensão não torna essas credenciais intercambiáveis. Se a chave SSH privada
for perdida, não será possível baixá-la novamente pelo formulário encerrado;
será necessário recuperar o acesso por outro procedimento autorizado.

### Armazenamento e revisão

- Mantenha o tamanho padrão do volume de inicialização.
- Mantenha **Criptografia em trânsito** ativada.
- Use chave de criptografia gerenciada pela Oracle.
- Não anexe volumes adicionais para esta instalação inicial.
- Confira a estimativa e a franquia antes de clicar em **Criar**.

Confirme na revisão a imagem ARM, a forma A1, a memória, a rede existente e a
atribuição de IP público. Após criar, aguarde a instância ficar em execução e
anote o IP público exibido nos detalhes.

## 7. Tratar falta de capacidade

Na tentativa de 16/11/2026, a criação não foi concluída. O log do Resource
Manager apresentou:

```text
Plan: 1 to add, 0 to change, 0 to destroy.
Error: 500-InternalError, Out of host capacity.
```

Isso informa indisponibilidade de capacidade do host para a solicitação de VM.
Nesse caso, trocar a chave OCI, recriar o bucket ou repetir a configuração da
rede não resolve a causa indicada pelo log.

1. Se um domínio de falha estiver fixado, remova essa seleção.
2. Se houver outro domínio de disponibilidade disponível, avalie tentar nele.
3. Se houver apenas AD-1 e o domínio de falha já estiver vazio, tente mais tarde.
4. Preserve a configuração como pilha para facilitar a próxima tentativa.

Não há horário garantido de liberação. Outra região exige verificar novamente
elegibilidade, custos e recursos regionais; outra arquitetura exige imagem
compatível. Não faça essas trocas automaticamente para contornar a falta de
capacidade.

## 8. Salvar como pilha e tentar novamente

**Salvar como pilha** armazena a configuração Terraform no **Resource Manager**.
É diferente de criar imediatamente a instância e não configura o MediFlow dentro
da VM.

1. Na revisão da instância, clique em **Salvar como pilha**.
2. Nome: `mediflow-app`; compartimento: `mediflow`.
3. Descrição sugerida: `VM MediFlow — Ubuntu ARM, A1 Flex, 1 OCPU e 6 GB`.
4. Deixe provedores Terraform personalizados desmarcados e mantenha a versão
   padrão oferecida pelo serviço.
5. Avance, confira as variáveis e deixe **Executar aplicação** desmarcado para
   apenas guardar a configuração.
6. Clique em **Criar** e preserve a chave SSH baixada para essa configuração.

O estado **Ativo** da pilha significa que ela foi salva, não que a VM existe.

Para tentar provisionar:

1. Abra **Serviços ao Desenvolvedor → Resource Manager → Pilhas → mediflow-app**.
2. Selecione **Ações → Aplicar**.
3. Confira o plano/configuração. A opção **Automatically approved** executa sem
   uma aprovação separada do plano; use-a somente com a configuração conferida.
4. Clique em **Aplicar** e acompanhe o job em **Jobs → Logs**.
5. Se falhar, leia o erro antes de repetir. Se for `Out of host capacity`, tente
   novamente mais tarde na mesma pilha, sem iniciar jobs simultâneos.

Um job pode falhar após criar parte de uma infraestrutura. Confira o estado e
os recursos antes de duplicar a pilha ou executar qualquer destruição. No log
observado nesta preparação, a falha ocorreu na criação da única instância.

## 9. Preparar acesso e implantação

Depois de a VM existir:

1. Confira a lista de segurança associada à sub-rede. Para administração SSH,
   permita entrada TCP na porta 22 a partir do seu IP público com máscara `/32`.
   Confira também eventuais NSGs associados à VNIC e o firewall do sistema.
2. No PowerShell, conecte usando o arquivo privado e o IP público da VM:

   ```powershell
   ssh -i "C:\Users\SEU_USUARIO\.ssh\mediflow-vm.key" ubuntu@<IP_PUBLICO_DA_VM>
   ```

3. Antes de aceitar a chave do host na primeira conexão, confira a impressão
   digital por um canal confiável da instância. Não desative essa verificação.
4. Instale Docker e o plugin Compose seguindo a documentação oficial para Ubuntu.
5. Transfira ou clone o código e configure os arquivos privados fora da imagem.
6. Adapte os caminhos host para Linux, usando o complemento
   `docker-compose.oci-cloud.yml`, conforme [Preparar a OCI](preparar-oci.md).
7. Configure `APP_ENV=cloud`, `APP_MODE=operational` e `STORAGE_MODE=oci`.

O Compose base publica a API em `127.0.0.1:8000`, mas a interface em todas as
interfaces na porta 8501. Antes de publicá-la, configure HTTPS, login e as
montagens de secrets conforme [Autenticação](autenticacao.md). Ajuste a exposição
da interface para o proxy escolhido; mantenha a API privada. Não libere a porta
8000 na Internet. Para um teste inicial privado, prefira túnel SSH.

O provisionamento da VM não vincula o deploy ao GitHub como no Streamlit Cloud.
Clonar um repositório também não instala atualizações automaticamente. Um fluxo
posterior com GitHub Actions pode automatizar a implantação; `.env`, chaves e
secrets devem continuar fora do repositório.

Após implantar, valide saúde, modo `oci`, triagem sintética, leitura do original
e persistência após recriar a API. O webhook é opcional: sem configuração, os
alertas ficam somente em log e isso não comprova entrega de e-mail.

## 10. Estado da preparação e referências

Em 16/11/2026, foram criados a VCN, o gateway e a sub-rede pública, configurada
a rota de Internet e salva a pilha `mediflow-app`. A tentativa de provisionar
A1 Flex com 1 OCPU e 6 GB falhou por falta de capacidade do host. **O acesso SSH
e a execução do MediFlow dentro dessa VM ainda não foram validados.**

Os testes anteriores de Gemini e Object Storage ocorreram com a aplicação em
Docker no computador local; eles não comprovam implantação no OCI Compute.

Documentação oficial:

- [Criar uma instância](https://docs.oracle.com/en-us/iaas/Content/Compute/Tasks/launchinginstance.htm)
- [Criar uma VCN](https://docs.oracle.com/en-us/iaas/Content/Network/Tasks/create_vcn.htm)
- [Gateway de Internet](https://docs.oracle.com/en-us/iaas/Content/Network/Tasks/managingIGs.htm)
- [Recursos Always Free](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm)
- [Estimativas de custo](https://docs.oracle.com/en-us/iaas/Content/Billing/Tasks/signingup_topic-Estimating_Costs.htm)
- [Instalar Docker no Ubuntu](https://docs.docker.com/engine/install/ubuntu/)
