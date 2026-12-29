# Segurança — Minhas Despesas

Aplicativo de uso pessoal, um único usuário por instalação. Este
documento resume as camadas de proteção e o que depende de você.
Detalhe completo (arquitetura, ameaças, requisitos, autenticação,
dados, incidente, testes e auditoria de 2026-12-29) em
[`security/`](security/).

## Camadas

1. **Aplicativo privado no Streamlit Cloud**, só você como
   visualizador. Não há isolamento entre usuários: nunca adicione
   outro visualizador.
2. **Senha própria do aplicativo** (`APP_PASSWORD_HASH`, PBKDF2),
   obrigatória: sem credencial válida o aplicativo não abre
   (fail-closed). Bloqueio progressivo após tentativas, sessão com
   expiração e reautenticação para exportar, importar, restaurar e
   apagar em massa.
3. **Banco de dados com RLS ligado** e sem políticas públicas: só o
   servidor do aplicativo lê e grava. Opção de menor privilégio com
   papel restrito e `SUPABASE_JWT` em
   `docs/supabase-menor-privilegio.sql`.
4. **Integração bancária somente leitura** via Open Finance
   (Pluggy/MeuPluggy). O aplicativo nunca movimenta dinheiro, nunca
   pede senha do banco e nunca guarda credencial bancária.
5. **Secrets fora do código**: só nos secrets do Streamlit Cloud.
   O `.gitignore` bloqueia secrets, bancos locais, backups e CSVs.
6. **Backup criptografado** (AES-256-GCM) com restauração testada e
   lixeira com restaurar para exclusões.
7. **Mascaramento** de CPF/CNPJ e números longos em descrições,
   exportação CSV protegida contra injeção de fórmula e escape de
   HTML em todo texto vindo de fora.

## O que só você faz

- Ativar 2FA em GitHub, Streamlit, Supabase e Pluggy.
- Usar senha forte e única no aplicativo (16+ caracteres); gerar o
  hash com `gerar_hash.py` em vez de guardar a senha em texto.
- Atualizar a sua cópia quando houver correção de segurança e
  acompanhar dependências (CI + Dependabot no repositório); a
  correção só chega à sua instalação quando você republica.
- Conferir de tempos em tempos que o aplicativo continua privado e
  que nenhum colaborador novo entrou no repositório.
- Rotacionar as credenciais da Pluggy antes do vencimento e a chave
  do Supabase se houver qualquer suspeita de vazamento.
- Guardar backup criptografado e a senha dele em lugares separados.
- Revogar consentimentos bancários que não usa mais, no Pluggy ou
  no aplicativo do banco.

## Limites conhecidos

- Quem tiver acesso aos secrets do Streamlit Cloud tem acesso aos
  dados: proteja essa conta como a conta do banco.
- A chave secreta ampla do Supabase ignora o RLS por desenho; o
  papel restrito reduz esse alcance e é o caminho recomendado.
- Planos gratuitos podem pausar por inatividade; o primeiro acesso
  depois da pausa é mais lento.
- Em incidente, siga `docs/plano-de-incidente.md`: conter, revogar,
  rotacionar, restaurar, registrar.
