# Arquitetura de segurança — Minhas Despesas

Documento para quem instala e para quem mantém o código público.
Complementa [`../seguranca.md`](../seguranca.md) (resumo operacional)
e [`../plano-de-incidente.md`](../plano-de-incidente.md) (resposta).
Não é certificação nem declaração de conformidade com nenhum
referencial.

## Modelo de implantação

- **Um usuário por instalação.** Não há contas, convites, papéis nem
  isolamento entre usuários. Cada pessoa publica a própria cópia,
  com o próprio Supabase, os próprios secrets e, se quiser, a
  própria integração bancária. Adicionar um segundo visualizador ao
  aplicativo publicado dá a essa pessoa acesso total aos dados e às
  ações: é proibido pelo desenho, não uma configuração suportada.
- **Aplicativo web mobile-first** (Streamlit), instalável como
  atalho na tela inicial (iPhone/Android). Não é aplicativo nativo
  de loja: não há binário, Keychain/Keystore próprio nem
  certificate pinning para auditar (ver aplicabilidade MASVS em
  `SECURITY_REQUIREMENTS.md`).
- **Servidor é o único cliente das APIs.** O navegador nunca recebe
  chave do Supabase, credencial da Pluggy nem senha do banco. Toda
  chamada externa sai do processo do Streamlit, com URL base fixa
  e caminho validado contra lista de endpoints/tabelas permitidos.

## Componentes e fronteiras de confiança

| Componente | Papel | Fronteira |
| --- | --- | --- |
| Navegador do dono | Interface, cookie de sessão persistente, cookie de tema, cerimônia WebAuthn | Não confiável para autorização: tudo é conferido no servidor |
| Processo Streamlit (`app.py`) | Autenticação, validação, regras de dinheiro, chamadas às APIs | Guarda os secrets em memória; quem lê os secrets lê os dados |
| Supabase/PostgREST | Persistência permanente (lançamentos, dívidas, reservas, metas, configuração, auditoria, sessões, passkeys) | RLS ligado sem políticas públicas; só o servidor, com chave secreta ou papel restrito via JWT, lê e grava |
| Pluggy/MeuPluggy (Open Finance) | Leitura de saldos e transações com consentimento do dono | Somente leitura: o aplicativo nunca movimenta dinheiro, nunca pede senha bancária e nunca guarda credencial bancária |
| SQLite local | Fallback sem Supabase e retrato de saldos/auditoria local | Disco efêmero no Streamlit Cloud; dado local não é permanente |
| Componente passkey (`componente_passkey/`) | Ponte WebAuthn no navegador | Só transporta desafio e assinatura; biometria nunca sai do aparelho |

## Controles principais

1. **Fail-closed na primeira abertura.** Sem `APP_PASSWORD_HASH`
   válido (ou, legado, `APP_PASSWORD` com 16+ caracteres), o
   aplicativo mostra apenas a tela de configuração e não expõe
   dado nenhum — mesmo se o aplicativo estiver público no
   Streamlit. Ver `AUTHENTICATION_POLICY.md`.
2. **Senha com hash forte** (PBKDF2-HMAC-SHA256, 600 mil
   iterações, salt aleatório), bloqueio progressivo após falhas,
   sessão com expiração por inatividade (30 min) e teto (12 h),
   reautenticação de 5 min para exportar, restaurar, importar CSV,
   apagar em massa, purgar lixeira e gerenciar Face ID/aparelhos.
3. **Manter conectado opcional** (desmarcado por padrão): token
   opaco de 256 bits, guardado no banco só como hash com salt,
   expiração absoluta de 30 dias, rotação a cada entrada,
   revogação ao sair, ao trocar a senha e em "Desconectar todos
   os aparelhos". Cookie `SameSite=Lax; Secure; Path=/`. Limite
   declarado: o Streamlit não oferece cookie `HttpOnly` ao
   aplicativo, então o cookie é legível por script da própria
   página; compensações são entropia, hash no servidor, rotação,
   revogação e reautenticação em ação sensível.
4. **Face ID/passkey (WebAuthn, ES256)**: desafio aleatório de uso
   único com expiração de 5 min, conferência de origem, RP ID,
   flags de presença e verificação do usuário, contador
   anti-clone e assinatura verificados no servidor. O servidor
   guarda só a chave pública. Cadastro exige sessão autenticada e
   reautenticação. Senha continua como caminho de reserva.
5. **Banco com RLS sem políticas públicas** e, recomendado, papel
   restrito `app_despesas` (menor privilégio,
   `../supabase-menor-privilegio.sql` + `SUPABASE_JWT`), sem DDL e
   sem acesso ao resto do projeto Supabase. A chave secreta ampla
   (`service_role`/`sb_secret_`) ignora o RLS por desenho: quem a
   tem, tem o banco inteiro.
6. **Secrets fora do código**, só nos secrets da hospedagem. O
   `.gitignore` bloqueia secrets, bancos locais, backups e CSVs.
   Nenhum dado pessoal vem pré-carregado: a configuração inicial é
   zerada e genérica.
7. **Validação e minimização na entrada**: tipos, faixas de valor
   e data, tamanho de texto, remoção de caracteres de controle e
   mascaramento de CPF/CNPJ e números longos em descrições,
   observações, credores, nomes e rótulos de conta antes de gravar
   e ao exibir/exportar. Conta bancária é guardada como nome +
   no máximo os últimos 4 dígitos.
8. **Saída segura**: escape de HTML em texto vindo de fora,
   neutralização de injeção de fórmula em CSV, erros genéricos na
   tela (`showErrorDetails = "none"`), auditoria só com data, ação
   e contagem — sem valores, descrições ou credenciais.
9. **Limites de recurso**: tetos de listagem com truncamento
   declarado, paginação completa do PostgREST, resposta externa
   limitada a 5 MB, timeouts, tetos de contas/transações/páginas
   na sincronização, upload limitado no servidor
   (`maxUploadSize = 5`) e nos parsers (CSV 1 MB/5000 linhas,
   backup 5 MB).
10. **Backup criptografado** AES-256-GCM com chave derivada por
    PBKDF2 (600 mil iterações) de senha própria de 12+
    caracteres; restauração valida cada registro e não duplica.
    CSV em texto claro existe, atrás de reautenticação e com aviso.

## O que a arquitetura não faz

- Não isola usuários, não tem recuperação de senha por e-mail,
  não movimenta dinheiro, não guarda número completo de cartão
  (PAN/CVV nunca são pedidos, lidos ou gravados — ver PCI DSS em
  `SECURITY_REQUIREMENTS.md`).
- Não protege contra quem já tem acesso aos secrets da hospedagem
  ou à conta do dono nos provedores: proteja GitHub, Streamlit,
  Supabase e Pluggy com senha forte e 2FA.
- Não garante disponibilidade: planos gratuitos pausam, consentimento
  bancário expira e o histórico depende do que cada banco entrega.
