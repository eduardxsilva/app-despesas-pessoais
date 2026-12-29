# Minhas Despesas

Aplicativo web de controle financeiro pessoal, mobile-first, feito
para rodar no Streamlit Community Cloud (gratuito) e ser usado pelo
celular, como atalho na tela de início. Cada pessoa publica a sua
própria cópia, com o seu banco de dados e as suas credenciais:
nenhum dado vem pré-carregado e a primeira abertura é zerada, com um
assistente de configuração.

> **Aviso importante:** este é um aplicativo de uso pessoal, de um
> único usuário. Não há isolamento entre usuários: um segundo
> visualizador enxerga e altera tudo. Mantenha o aplicativo
> **privado**, só você como visualizador, e configure a senha do
> aplicativo (`APP_PASSWORD_HASH`) — sem credencial válida ele
> **não abre** (fail-closed), mesmo público por engano. Nunca
> compartilhe seus secrets. Checklist completa em
> [`docs/security/`](docs/security/).

## O que ele faz

- **Visão**: saldo livre em destaque (disponível nos bancos menos
  reservas), últimos valores por conta e agregados (só aqui),
  saldo projetado por janela de vencimento e destinos
  recorrentes em destaque para decidir o que economizar.
- **Lançamentos**: manuais e importados, busca, filtros, cadastro
  rápido, categorias e limites. Todo registro é editável por
  completo (nome, valor, data, categoria, tipo, pago/pendente,
  banco/conta e observação); em lançamento importado, a edição
  vira ajuste manual que a ressincronização não sobrescreve, com
  opção de restaurar o original do banco.
- **Análise histórica**: período mês/trimestre/ano/tudo/
  personalizado, evolução, categorias, pessoas de Pix/TED (quanto
  enviou/recebeu por pessoa), recorrências detectadas e tudo
  clicável para ver o histórico de cada recorte.
- **Planejamento**: projeções de gastos por mês (12 meses) no
  topo, balanço do período, detalhe clicável de cada mês com
  balanços quinzenais dos dois bolsos (adiantamento e salário),
  distribuição da receita, simulações, limites e recorrentes
  editáveis. Valor reservado fica fora da projeção: já foi
  pago/separado.
- **Metas, Reservas e Dívidas**: objetivos com progresso; dinheiro
  já destinado fora do saldo livre; dívidas manuais e automáticas
  (saldo negativo e fatura de cartão; cheque especial nunca vira
  dívida).
- **Banco**: sincronização somente leitura via Open Finance
  (Pluggy/MeuPluggy), importar desde a data escolhida, classificação
  de contas (disponível, não é saldo livre, cheque especial,
  ignorar) e nome de cada banco.
- **Dados**: configuração pessoal, backup criptografado com
  restauração, exportação CSV, lixeira e diagnóstico das tabelas.
- Tema claro ou escuro preto verdadeiro **lembrado neste
  aparelho** (cookie só com "escuro"/"claro" + preferência na
  configuração; sair não apaga o tema, e a tela de senha já abre
  no tema salvo quando o cookie persiste), ocultar valores, layout
  calculado para celular (390×844), datas em dd/mm/aaaa e senha
  própria com bloqueio progressivo. Listas mostram título e número
  principal, com detalhe ao tocar; vencimentos são só leitura.
  Projeções usam só valores reais e lançados (recorrentes do
  cadastro e lançamentos marcados como recorrentes entram em cada
  mês futuro), sem estimativas nem médias históricas. Textos
  explicativos ficam atrás do botão "Como funciona".
- **Manter conectado neste aparelho** (opcional, desmarcado por
  padrão): token opaco de 30 dias guardado no banco só como hash
  com salt, com rotação a cada entrada e revogação ao sair, ao
  trocar a senha ou pelo botão "Desconectar todos os aparelhos".
  Ações sensíveis continuam pedindo a senha.
- **Face ID / passkey** (WebAuthn): cadastro em Mais → Dados →
  Segurança, após senha e reautenticação; a biometria nunca sai do
  aparelho, o servidor guarda só a chave pública. Senha continua
  como caminho de reserva. Cada aba é uma tela dedicada: controles de período
  e pesquisa ficam na Visão (e o seletor de mês, dentro das abas
  que usam período).

## Instalação

Você precisa de três contas gratuitas: GitHub (para o código),
Supabase (banco de dados permanente) e Streamlit Community Cloud
(hospedagem). A integração bancária via Pluggy/MeuPluggy é opcional:
sem ela, o aplicativo funciona com lançamentos manuais e CSV.

### 1. Código no seu GitHub

Faça um fork ou copie este repositório para a sua conta. Mantenha o
repositório **privado** se preferir; o aplicativo publicado é que
precisa ficar privado no Streamlit Cloud (passo 4).

### 2. Banco de dados no Supabase

1. Crie uma conta em <https://supabase.com> e um projeto novo
   (plano gratuito; escolha a região mais perto de você).
2. No projeto, abra **SQL Editor** e execute todo o conteúdo de
   [`docs/supabase-schema.sql`](docs/supabase-schema.sql). Ele cria as
   tabelas, liga o RLS (Row Level Security) sem políticas públicas e
   concede privilégios só ao papel de servidor. É idempotente: pode
   rodar de novo sem apagar dados.
3. Em **Settings → API**, anote a **Project URL** e a chave secreta
   (`sb_secret_...` ou a legada `service_role`). Nunca use a chave
   pública (`anon`/`sb_publishable_`) sozinha neste aplicativo e
   nunca compartilhe a chave secreta.

**Recomendado (menor privilégio):** depois que o aplicativo abrir
com a chave secreta, execute
[`docs/supabase-menor-privilegio.sql`](docs/supabase-menor-privilegio.sql)
(cobre todas as tabelas atuais), gere um token com
`gerar_jwt_supabase.py` (validade de 90 dias; gere outro antes de
vencer) e use a chave publicável junto do `SUPABASE_JWT`, em vez
da chave secreta ampla — que ignora o RLS e alcança o projeto
inteiro se vazar. Confira que lançamentos e dívidas carregam e só
então retire a chave ampla dos secrets.

### 3. Bancos via Pluggy/MeuPluggy (opcional)

1. Crie sua conta no Pluggy/MeuPluggy e conecte seus bancos pelo
   Open Finance, com consentimento somente de leitura.
2. No painel, em **Acesso via API**, selecione as conexões que o
   aplicativo pode ler e crie as credenciais de API
   (`clientId` e `clientSecret`).
3. Anote o `itemId` de cada conexão selecionada.

O aplicativo nunca movimenta dinheiro: a integração é somente de
leitura de saldos e transações.

### 4. Publicar no Streamlit Community Cloud

1. Crie uma conta em <https://share.streamlit.io> conectada ao seu
   GitHub.
2. **New app**: escolha o seu repositório, branch `main` e arquivo
   `app.py`.
3. Em **Advanced settings → Secrets**, cole os secrets abaixo com os
   seus valores (veja também
   [`.streamlit/secrets.toml.example`](.streamlit/secrets.toml.example)).
4. Publique e, nas configurações de compartilhamento do aplicativo,
   deixe **privado**, só você como visualizador.

### Secrets

| Secret | Obrigatório | Onde obter |
| --- | --- | --- |
| `APP_PASSWORD_HASH` | **Obrigatório** | Gere com `python gerar_hash.py` (senha de 16+ caracteres, única) e cole o hash. Sem ele — ou com hash malformado — o aplicativo não abre. Alternativa legada: `APP_PASSWORD` em texto com 16+ caracteres, menos segura; migre e apague. |
| `SUPABASE_URL` | Para dados permanentes | Supabase → Settings → API → Project URL. |
| `SUPABASE_KEY` | Para dados permanentes | Supabase → Settings → API → chave secreta (ou publicável, se usar `SUPABASE_JWT`). |
| `SUPABASE_JWT` | Opcional | Gerado por `gerar_jwt_supabase.py` após o SQL de menor privilégio. |
| `PLUGGY_CLIENT_ID` | Só com bancos | Pluggy → Acesso via API → credenciais. |
| `PLUGGY_CLIENT_SECRET` | Só com bancos | Pluggy → Acesso via API → credenciais. |
| `PLUGGY_ITEM_IDS` | Só com bancos | `itemId` de cada conexão, separados por vírgula. `PLUGGY_ITEM_ID` único também é aceito. |
| `CONFIG_PESSOAL_JSON` | Não | Migração opcional da configuração; o normal é configurar pela tela. |

Sem Supabase, os dados ficam num banco local temporário da sessão e
se perdem ao reiniciar. Sem credencial válida o aplicativo não abre
(fail-closed): configure a senha **antes** de conectar bancos.
`CONFIG_PESSOAL_JSON` é só migração: depois de salvar a configuração
pela tela, apague esse secret.

### 5. Atalho no celular (iPhone e Android)

O aplicativo é web e responsivo: o layout se adapta
automaticamente à largura da tela do aparelho (celulares de
320 a 430px, tablet e desktop), sem configuração. O tema
escuro escolhido fica lembrado ao sair e voltar.

- **iPhone (Safari):** abra o endereço do seu aplicativo →
  Compartilhar → **Adicionar à Tela de Início** → nomeie
  "Despesas". Ele abre pelo ícone, em tela cheia.
- **Android (Chrome):** abra o endereço do seu aplicativo →
  menu **⋮** → **Adicionar à tela inicial** (ou **Instalar
  aplicativo**, se o Chrome oferecer essa opção) → confirme o
  nome "Despesas" e **Adicionar**. O ícone aparece na tela
  inicial e abre o aplicativo direto, em tela cheia quando o
  Chrome permite. Se abrir dentro do navegador, feche a aba e
  abra pelo ícone novo; se o menu não mostrar a opção, atualize
  o Chrome e tente de novo pelo endereço HTTPS do aplicativo.

No Android, o desbloqueio por digital ou rosto funciona pela
mesma passkey do Face ID no iPhone (WebAuthn): cadastre em
Mais → Dados → Segurança, depois de entrar com a senha. Exige
HTTPS e o domínio real do seu deploy; trocar de domínio pede
cadastro novo. O "manter conectado" tem a limitação descrita
em Limitações honestas, igual nos dois sistemas.

É um aplicativo web instalável pela tela inicial, não um
aplicativo de Play Store. Publicar na loja seria um passo
futuro opcional (empacotar como TWA, com conta de
desenvolvedor paga); nada disso é necessário para usar.

Na primeira abertura, o assistente pede salário líquido,
adiantamento, dias dos bolsos e uma conta fixa inicial. Depois,
conecte os bancos na seção Banco ou lance manualmente.

## Segurança e privacidade

Checklist de quem instala (condições da auditoria de 2026-12-29):

1. `APP_PASSWORD_HASH` válido nos secrets antes da primeira
   abertura com dados; senha longa, única, guardada no seu
   gerenciador de senhas.
2. Aplicativo **privado** no Streamlit Cloud, só você como
   visualizador — nunca adicione outra pessoa.
3. **2FA ativado** em GitHub, Streamlit, Supabase e Pluggy.
4. Menor privilégio no Supabase (passo 2) e rotação do
   `SUPABASE_JWT` a cada 90 dias; credenciais da Pluggy rotacionadas
   antes do vencimento e consentimentos revogados quando não usar.
5. Backup criptografado mensal, com a senha do backup guardada em
   lugar separado, e restauração testada de tempos em tempos.
6. Atualizar a sua cópia quando houver release/correção de
   segurança e acompanhar as dependências (Dependabot semanal no
   repositório; workflow de CI com testes + `pip-audit` preparado
   e pendente de ativação pelo mantenedor — ver
   `docs/security/AUDITORIA-2026-12-29.md`; a sua cópia só recebe
   a correção quando você atualiza e republica).

- Senha própria com hash PBKDF2, bloqueio progressivo, sessão com
  expiração e reautenticação para exportar, importar, restaurar e
  apagar.
- RLS ligado sem políticas públicas; só o servidor do aplicativo,
  com a chave secreta ou papel restrito, lê e grava.
- Secrets só no Streamlit Cloud, nunca no código, em prints ou em
  mensagens. Se algo vazar, rotacione a chave no Supabase/Pluggy e
  troque a senha.
- Backup criptografado (AES-256-GCM) na seção Dados; guarde o arquivo
  e a senha do backup em lugares separados.
- Detalhes em [`docs/seguranca.md`](docs/seguranca.md),
  [`docs/plano-de-incidente.md`](docs/plano-de-incidente.md) e
  [`docs/security/`](docs/security/) (arquitetura, ameaças,
  requisitos, autenticação, proteção de dados, incidente, testes e
  a auditoria de 2026-12-29).

## Limitações honestas

- Um único usuário por instalação; sem contas, convites ou papéis.
- O histórico bancário depende do que cada banco entrega pelo Open
  Finance; dados novos podem levar até 24h e o consentimento pode
  expirar, exigindo reconexão.
- Nome da instituição pode vir como nome do agregador; o aplicativo
  tenta resolver pelo código do banco e permite renomear cada
  conexão uma vez.
- Fatura e limite de cartão dependem do que a API entrega; limite
  nunca é tratado como saldo, e banco que não entrega fatura é
  declarado na tela.
- Projeções são contas simples com premissas visíveis, sem
  rendimento presumido e sem promessa de resultado.
- Manter conectado: o Streamlit não oferece cookie HttpOnly ao
  aplicativo, então o cookie de sessão é gravado por componente e
  pode não persistir em alguns ambientes (recarregar a página pode
  voltar para a tela de senha). Use só em aparelho seu; Face ID e
  senha seguem como caminhos de entrada. Não é promessa de
  funcionamento em todo deploy.
- Face ID exige HTTPS e o domínio real do seu deploy (o RP da
  passkey é o domínio do aplicativo); trocar de domínio exige
  cadastrar de novo. Sem as tabelas `sessoes_persistentes` e
  `passkeys` do schema, os dois recursos avisam e o aplicativo
  segue só com senha.
- Planos gratuitos têm limites (um aplicativo privado no Streamlit
  Cloud, pausa por inatividade no Supabase gratuito).

## Solução de problemas

- **Erro 403 ao ler o Supabase:** as tabelas nasceram pelo SQL Editor
  e o papel de servidor ficou sem privilégio. Rode
  `docs/supabase-schema.sql` de novo; ele inclui os `grant` para
  `service_role`. Não desative o RLS nem crie política pública.
- **Só aparecem 1000 lançamentos:** é o limite padrão de linhas por
  resposta do PostgREST. O aplicativo pagina a leitura até o fim;
  se a contagem parar em número redondo, atualize o código e
  recarregue. Teto de segurança atingido é declarado na tela.
- **Banco aparece com nome do agregador:** renomeie a conexão em
  Banco → "Nome deste banco" uma vez; vale em todas as telas.
- **Fatura versus limite:** valor redondo alto em conta de cartão
  costuma ser limite, não saldo. Cartão nunca entra no disponível;
  fatura em aberto aparece em Dívidas. Se algo estiver classificado
  errado, ajuste em Banco → "Esta conta é".
- **Senha recusada ou esquecida:** gere um novo hash com
  `gerar_hash.py`, atualize `APP_PASSWORD_HASH` nos secrets e
  reinicie o aplicativo. Não há recuperação por e-mail. Se você
  ainda usa `APP_PASSWORD` em texto claro, a seção Dados →
  "Segurança desta instalação" gera a linha
  `APP_PASSWORD_HASH = "..."` da senha atual (atrás de
  reautenticação, sem mostrar a senha) para colar nos secrets;
  depois apague a linha antiga.
- **Aplicativo lento ao clicar:** a primeira leitura após acordar é a
  mais lenta; depois os dados ficam em cache de sessão com idade
  declarada e botão "Atualizar dados".

## Fonte e responsividade

A fonte é a nativa do aparelho (SF no iPhone, Roboto no
Android, Segoe UI no Windows), com números tabulares nos
valores: legível em tela pequena, diacríticos do português
corretos e zero download ou rastreio de fonte externa. O
layout responde à largura da tela (320–430px de celular,
tablet e desktop), não ao modelo do aparelho.

## Desenvolvimento

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
python gerar_hash.py   # cole a linha em .streamlit/secrets.toml
streamlit run app.py
```

Sem `APP_PASSWORD_HASH` válido no `.streamlit/secrets.toml` local
(arquivo ignorado pelo Git, nunca commite), o aplicativo mostra só
a tela de configuração — é o comportamento fail-closed, também no
desenvolvimento.

Testes (dados fictícios, sem rede):

```bash
for t in testes/test_*.py; do python "$t" || break; done
```

## Licença

MIT. Veja [`LICENSE`](LICENSE).

## Ícones de bancos

Os arquivos em `icones-bancos/` são usados localmente, sem hotlink.
Nubank, Mercado Pago, PicPay, PagSeguro, Neon, Cora e Modal são ícones
reais do projeto Simple Icons (https://simpleicons.org), distribuídos
sob CC0 1.0 Universal; as marcas pertencem aos respectivos donos e o
uso aqui é apenas identificação da conta do próprio usuário. Os demais
(Itaú, C6 Bank, RecargaPay, Banco do Brasil, Bradesco, Santander, Caixa,
Inter, Stone, XP, BTG Pactual, Safra, Sicredi, Sicoob, Pan, Citibank,
Banrisul, Original, Agibank, Digio, Efí e Asaas) não existem no Simple
Icons e usam símbolo simplificado próprio na cor oficial aproximada.
Banco desconhecido cai para a inicial colorida.
