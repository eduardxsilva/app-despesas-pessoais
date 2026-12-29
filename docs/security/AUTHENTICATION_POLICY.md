# Política de autenticação e sessão — Minhas Despesas

Um usuário por instalação. Não há cadastro de contas, convites,
papéis nem recuperação de senha por e-mail: quem perde a senha
gera um hash novo e troca o secret na hospedagem.

## Credencial principal

- `APP_PASSWORD_HASH` é **obrigatório**: PBKDF2-HMAC-SHA256,
  600 mil iterações, salt aleatório de 16 bytes, formato
  versionado `pbkdf2-sha256$iterações$salt$hash`, gerado por
  `gerar_hash.py` com senha de **16+ caracteres, única** para este
  aplicativo. A senha em si nunca fica nos secrets, no código, em
  log ou na tela.
- `APP_PASSWORD` em texto claro é legado de compatibilidade, só
  aceito com 16+ caracteres. A tela Dados → Segurança gera a linha
  do hash da senha atual (atrás de reautenticação, sem mostrar a
  senha) para migrar; depois apague a linha antiga. Com hash e
  texto claro juntos, o hash manda e a tela avisa para apagar o
  texto claro.
- **Fail-closed:** sem credencial, com hash malformado (inclui o
  exemplo não preenchido de `secrets.toml.example`) ou com senha
  legada curta, o aplicativo mostra só a tela de configuração e
  nenhum dado, ação ou sincronização acontece. Isso vale também
  com o aplicativo privado no Streamlit: a senha é a segunda
  camada, não um enfeite.
- Verificação em tempo constante (`hmac.compare_digest`),
  iterações fora da faixa de 100 mil–5 milhões recusadas, erro
  genérico ("Senha incorreta") sem revelar o motivo.
- Bloqueio progressivo após falhas (atraso crescente e, da 5ª
  falha, bloqueio que dobra até o teto de 1 h), contado no
  processo — abrir outra aba não zera enquanto o processo viver.
  Limite declarado: reinício da hospedagem ou múltiplas instâncias
  zeram o contador; a defesa principal é a senha longa e única.
  Efeito colateral conhecido: um atacante pode travar o dono por
  até 1 h; não há desbloqueio remoto além de esperar ou reiniciar
  o aplicativo na hospedagem.

## Sessão

- Sessão comum: expira por inatividade em 30 min e tem teto
  absoluto de 12 h. Sair ou expirar limpa da sessão do navegador o
  cache de dados, computações, backup pronto e linha de hash.
- **Manter conectado** (opcional, desmarcado por padrão, só em
  aparelho próprio): token opaco `seletor.verificador` de 256
  bits, guardado no banco só como hash com salt, expiração
  absoluta de 30 dias, rotação a cada entrada automática (o token
  anterior morre), reconferência periódica de revogação e
  revogação ao sair, ao trocar a senha e em "Desconectar todos os
  aparelhos". Cookie `SameSite=Lax; Secure; Path=/`; o Streamlit
  não oferece cookie `HttpOnly` ao aplicativo — limite declarado
  na ajuda da caixa e compensado por entropia, hash no servidor,
  rotação, revogação e reautenticação em ação sensível. A senha
  nunca é salva no navegador. Em alguns ambientes o cookie pode
  não persistir ao recarregar: senha e Face ID seguem como
  caminhos de entrada.
- Cookie de tema (`md_tema`, "escuro"/"claro", 1 ano) é preferência
  não sensível, lida antes da tela de senha para ela abrir no tema
  salvo; sair não apaga o tema. Não carrega identidade nem dado
  financeiro.

## Face ID / passkey (WebAuthn)

- Cadastro só com sessão autenticada **e** reautenticação, em
  Mais → Dados → Segurança. Exige HTTPS e o domínio real do
  deploy (o RP ID é o host do aplicativo; trocar de domínio pede
  cadastro novo).
- O aparelho desbloqueia a chave privada com biometria; o
  aplicativo nunca recebe rosto nem biometria, só a assinatura.
  Servidor guarda só a chave pública (ES256), contador e versão da
  senha.
- Verificação completa no servidor: desafio aleatório de uso
  único com expiração de 5 min, tipo de cerimônia, origem,
  `crossOrigin` recusado, hash do RP ID, flags de presença e de
  verificação do usuário, contador anti-clone e assinatura.
  Attestation `none` (sem prova de modelo do autenticador).
- Trocar a senha revoga passkeys e sessões persistentes.
  "Revogar Face ID de todos os aparelhos" exige reautenticação.
  Sem as tabelas `passkeys`/`sessoes_persistentes` do schema, os
  recursos avisam e o aplicativo segue só com senha.
- Não se declara nível AAL formal (NIST SP 800-63-4): senha é um
  fator; passkey com verificação do usuário é resistente a
  phishing pelo desenho WebAuthn, mas o conjunto não é apresentado
  como autenticação multifator certificada.

## Reautenticação

Vale 5 min e é exigida para: exportar backup, restaurar backup,
exportar CSV, importar CSV, apagar importados em massa, purgar a
lixeira, excluir dívida, gerar o hash da senha atual e gerenciar
Face ID/aparelhos conectados. Falha de reautenticação conta no
mesmo bloqueio progressivo e fica na auditoria (só ação e
contagem). Sem credencial válida, ação sensível fica bloqueada —
não libera com aviso.

## Contas da cadeia

GitHub, Streamlit, Supabase e Pluggy são parte da autenticação na
prática: quem entra nelas lê secrets ou dados. Condição de quem
instala: senha forte e única e **2FA ativado** nas quatro, revisão
periódica de visualizadores/colaboradores e rotação de
credenciais conforme `INCIDENT_RESPONSE.md`.
