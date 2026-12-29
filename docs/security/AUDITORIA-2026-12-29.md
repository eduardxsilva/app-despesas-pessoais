# Auditoria de segurança — 2026-12-29 (distribuição pública)

Escopo: somente o aplicativo público "Minhas Despesas" (código,
configuração, SQL, testes e documentação deste repositório), na
perspectiva de quem instala a própria cópia com o próprio
Supabase/Pluggy/secrets. Reauditoria contra referenciais novos e
recursos recentes (manter conectado, Face ID/passkey, tema
lembrado, responsividade, guia Android, segmentados, próximos
vencimentos), sem repetir o que `docs/seguranca.md`,
`docs/plano-de-incidente.md` e o README já cobriam. Método,
resultados e limitações em `SECURITY_TESTING.md`; aplicabilidade
de cada referencial em `SECURITY_REQUIREMENTS.md`.

## Decisão

**APPROVED WITH CONDITIONS** para distribuição pública.

Nenhum achado crítico. O achado alto e os médios/baixos corrigíveis
em código foram corrigidos e testados nesta auditoria. As
condições restantes são de quem instala (seção própria abaixo) e
resíduos declarados da plataforma — sem cumpri-las, a aprovação
não vale para aquela instalação.

Contagem: **0 críticos, 1 alto, 4 médios, 6 baixos**, mais
resíduos/condições documentados.

## Achados

### PUB-HIGH-01 — Aplicativo abria sem senha (fail-open) · corrigido

- Evidência: `exigir_senha()` retornava aberto sem
  `APP_PASSWORD_HASH`/`APP_PASSWORD`, e a reautenticação liberava
  ação sensível com aviso. Uma cópia publicada pública por engano,
  ou com o exemplo de secrets colado sem preencher, expunha dados,
  ações e sincronização bancária na primeira abertura.
- Referencial: ASVS 5.0 L2 (autenticação/configuração), API Top 10
  (Broken Authentication, Security Misconfiguration), SP 800-63-4,
  MASVS-AUTH.
- Correção: fail-closed. Sem credencial, com hash malformado ou
  com senha legada de menos de 16 caracteres, só a tela de
  configuração aparece; reautenticação bloqueia em vez de liberar.
  README e documentos atualizados (`APP_PASSWORD_HASH`
  obrigatório). Suítes AppTest ajustadas para credencial fictícia.

### PUB-MED-01 — SQL de menor privilégio desatualizado · corrigido

- Evidência: `docs/supabase-menor-privilegio.sql` cobria só 4
  tabelas; faltavam `reservas`, `metas`, `sessoes_persistentes`,
  `passkeys` e colunas novas. Quem seguia o caminho recomendado
  quebrava recursos recentes ou voltava para a chave ampla.
- Referencial: ASVS (autorização/configuração), API Top 10
  (BOLA, Security Misconfiguration), CIS/ISO (menor privilégio).
- Correção: SQL reescrito idempotente cobrindo as 8 tabelas, RLS,
  grants e políticas só do papel `app_despesas`, sem grant para
  `anon`/`authenticated`; teste trava a cobertura.

### PUB-MED-02 — Sair não limpava estado sensível da sessão · corrigido

- Evidência: `_sair()` mantinha cache de dados, computações,
  backup criptografado pronto e linha de hash na sessão do
  navegador após logout/expiração.
- Referencial: ASVS (sessão), MASVS-STORAGE, SP 800-63-4.
- Correção: sair/expirar limpa essas chaves (tema lembrado, que é
  preferência não sensível, continua).

### PUB-MED-03 — Importação CSV sem reautenticação · corrigido

- Evidência: exportar/restaurar pediam senha de novo; importar
  CSV (escrita em massa) não.
- Referencial: ASVS (autenticação/autorização), API Top 10 (BFLA).
- Correção: importação atrás da mesma reautenticação de 5 min.

### PUB-MED-04 — Lacunas de mascaramento em nomes livres · corrigido

- Evidência: descrição/observação eram mascaradas, mas credor e
  banco da dívida, nome de recorrente/meta, banco/conta do
  lançamento e nome da conta vindo da API podiam gravar
  CPF/CNPJ/número longo em claro.
- Referencial: ASVS (proteção de dados), MASVS-PRIVACY, LGPD
  (minimização, perspectiva de quem instala).
- Correção: mascaramento em todos esses campos ao gravar, com
  testes. Efeito conhecido: rótulo de conta que continha número
  longo muda na ressincronização e a classificação daquela conta
  pode precisar ser refeita uma vez.

### Baixos corrigidos

| ID | Achado | Correção | Referencial |
| --- | --- | --- | --- |
| PUB-LOW-01 | CBOR da passkey sem limite de profundidade/tamanho e base64url sem teto: attestation malformado podia derrubar o processo | Limites de profundidade (16), itens (10 mil), truncamento e base64url (200 mil), erro genérico | ASVS (validação), API Top 10 (consumo de recursos) |
| PUB-LOW-02 | Componente passkey aceitava `postMessage` de qualquer janela | Só aceita mensagem da janela pai | ASVS (frontend), MASVS-PLATFORM |
| PUB-LOW-03 | Upload sem teto no servidor (só no parser), padrão da plataforma muito maior que CSV/backup | `maxUploadSize = 5` em `.streamlit/config.toml` | ASVS (arquivos), API Top 10 (consumo de recursos) |
| PUB-LOW-04 | `SUPABASE_JWT` valia 1 ano | Validade de 90 dias + rotação documentada | API Top 10 (autenticação), SP 800-63-4 |
| PUB-LOW-05 | Sem CI, Dependabot ou `SECURITY.md`: correção de dependência dependia de memória | Dependabot semanal e `SECURITY.md` publicados; workflow de CI preparado, mas a publicação foi recusada pela permissão da integração do GitHub (403 em `.github/workflows/`); ativar exige o mantenedor adicionar o arquivo pela interface do GitHub ou conceder a permissão de workflows — até lá, testes + `pip-audit` rodam localmente e o Dependabot semanal está ativo | SSDF (PS/PW/RV), CSF, CIS |
| PUB-LOW-06 | `.gitignore` sem padrões de chave/certificado/credencial JSON | Padrões adicionados | SSDF (PS), ASVS (configuração) |

### Resíduos e condições (não corrigíveis só em código)

- **Cookie de sessão não é `HttpOnly`** (limite do Streamlit):
  compensado por token opaco com hash no servidor, rotação,
  revogação e reautenticação. "Manter conectado" só em aparelho
  próprio.
- **Bloqueio de senha vive no processo**: reinício zera; atacante
  pode travar o dono por até 1 h. Senha longa e única é a defesa
  principal.
- **Chave ampla do Supabase** continua possível se quem instala
  não adotar o menor privilégio: ela ignora o RLS. Condição
  documentada, não padrão recomendado.
- **Segundo visualizador = acesso total** (sem isolamento, por
  desenho). Condição de uso, sem controle técnico.
- **`pillow 13.0.0` CVE-2026-137940** sem correção publicada e sem
  alcance neste aplicativo (sem processamento de imagem do
  usuário). Revisar a cada atualização; o workflow preparado
  ignora só esse ID.
- **Auditoria mínima e best-effort**: só data/ação/contagem, cópia
  no Supabase quando a tabela existe, listagem local. Não prova
  ausência de acesso; registros dos provedores mandam.
- **Attestation `none`** na passkey e **sem declaração de AAL**:
  aceitável para uso pessoal, declarado.
- **Transitivas flutuam no deploy** (`requirements.txt` com 3
  diretas pinadas; lock é referência e base do `pip-audit`).

## Condições para quem instala

1. `APP_PASSWORD_HASH` válido antes da primeira abertura com
   dados; senha de 16+ caracteres, única.
2. Aplicativo privado no Streamlit Cloud, visualizador único —
   nunca adicionar outra pessoa.
3. 2FA em GitHub, Streamlit, Supabase e Pluggy.
4. Menor privilégio no Supabase e rotação do `SUPABASE_JWT` a cada
   90 dias; credenciais Pluggy rotacionadas e consentimentos
   revogados quando não usar.
5. Backup criptografado mensal, senha do backup separada,
   restauração testada.
6. Atualizar a própria cópia quando houver correção de segurança:
   ela não chega sozinha à instalação de ninguém.
7. Conferir na primeira abertura real: login, tema, manter
   conectado e Face ID no domínio do deploy (cookie/passkey
   dependem da hospedagem).

## Verificação

- Suítes: 30/30 (1.028 verificações) antes; **31/31 (1.054
  verificações)** depois, incluindo a suíte nova
  `testes/test_seguranca_publica.py` (26 verificações) e QA
  AppTest da tela fail-closed e do login claro/escuro.
- `pip-audit`: 1 vulnerabilidade conhecida sem correção e sem
  alcance (acima); restante limpo na data.
- Varredura final de dados pessoais: zero nome/variantes, e-mails,
  URLs pessoais, valores/contas pessoais, segredos, telefone ou
  PAN/CVV no código, testes e documentação; únicos CPF/CNPJ são
  sequenciais fictícios de teste de mascaramento. Valores dos
  testes são fictícios.
- Limitações: Burp/ZAP/Semgrep/Snyk/MobSF indisponíveis e não
  simulados; sem teste contra produção/conta real; sem captura em
  aparelho real. Detalhe em `SECURITY_TESTING.md`.

## Documentação criada/atualizada

`docs/security/` com `SECURITY_ARCHITECTURE.md`, `THREAT_MODEL.md`,
`SECURITY_REQUIREMENTS.md`, `AUTHENTICATION_POLICY.md`,
`DATA_PROTECTION.md`, `INCIDENT_RESPONSE.md`,
`SECURITY_TESTING.md` e este relatório; `SECURITY.md` na raiz;
README, `docs/seguranca.md` e `docs/plano-de-incidente.md`
atualizados sem apagar o conteúdo existente.
