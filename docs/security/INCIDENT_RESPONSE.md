# Resposta a incidentes — Minhas Despesas

Versão expandida de [`../plano-de-incidente.md`](../plano-de-incidente.md)
(que continua valendo como resumo de 1 página; em divergência,
este documento manda). Guarde fora do aplicativo. Ordem geral:
**conter, revogar, rotacionar, restaurar, registrar**. Nada aqui
movimenta dinheiro: a integração bancária é somente leitura.

## Papéis

Projeto público de dono único por instalação: quem instala é quem
responde pelo próprio incidente. O mantenedor do código corrige
vulnerabilidade do código (ver `SECURITY.md` na raiz); ele não tem
acesso à sua instalação, aos seus secrets nem aos seus dados.

## Cenários

### 1. Suspeita de vazamento de secrets da hospedagem

1. **Pluggy:** revogue o acesso via API no Passport e gere
   credenciais novas; se a suspeita for forte, revogue também o
   consentimento de cada banco no Passport ou no aplicativo do
   banco.
2. **Supabase:** gere nova chave secreta e revogue a antiga; se usa
   o papel restrito, gere novo `SUPABASE_JWT`
   (`gerar_jwt_supabase.py`) — e, se o JWT secret vazou, rotacione
   o JWT secret do projeto (invalida todos os tokens).
3. **Senha do aplicativo:** hash novo com `gerar_hash.py`,
   substitua `APP_PASSWORD_HASH` e apague qualquer `APP_PASSWORD`
   antigo. Trocar a senha revoga sessões persistentes e passkeys.
4. Atualize os secrets, abra o aplicativo e confirme login,
   lançamentos, dívidas e sincronização.
5. Confira a auditoria na aba Dados e os acessos recentes nas
   contas (GitHub, Streamlit, Pluggy, Supabase). A auditoria do
   aplicativo guarda só data, ação e contagem — ela não prova
   ausência de acesso; os registros dos provedores mandam.

### 2. Conta comprometida (GitHub, Streamlit, Pluggy, Supabase)

1. Troque a senha da conta, revogue sessões/tokens e confirme 2FA
   com códigos de recuperação novos.
2. Confira compartilhamento: aplicativo privado, só você de
   visualizador; repositório sem colaborador novo; bancos e acesso
   via API no Passport.
3. Se houve acesso aos secrets, trate como o cenário 1 inteiro.

### 3. Contenção rápida (tirar do ar)

- Streamlit Cloud → aplicativo → Settings: torne privado, remova
  visualizadores ou apague o aplicativo. Apagar o aplicativo não
  apaga o banco (Supabase) nem o código (GitHub).
- Revogar consentimentos na Pluggy corta a leitura bancária na
  hora, mesmo com o aplicativo no ar.
- "Desconectar todos os aparelhos" e "Revogar Face ID" (Dados →
  Segurança, com reautenticação) cortam sessões e passkeys.

### 4. Dados apagados ou alterados

1. Pare de sincronizar até entender o que houve.
2. Confira as lixeiras (Dados e Dívidas) e restaure o que der.
3. Restaure o backup criptografado mais recente (não duplica o que
   já existe; configuração só se você marcar a opção).
4. Ressincronize os bancos e confira contagens e saldos contra os
   aplicativos dos bancos. Divergência de saldo se resolve pelo
   banco, não pelo aplicativo.

### 5. Aparelho perdido ou roubado

1. De outro aparelho: troque a senha do aplicativo (hash novo —
   revoga sessões e passkeys), troque as senhas da cadeia e
   revogue sessões.
2. Revise consentimentos bancários no Passport.
3. O atalho na tela inicial não guarda dados; com "manter
   conectado" ativo naquele aparelho, a troca de senha é o corte
   efetivo.

### 6. Vulnerabilidade no código público

Reporte conforme `SECURITY.md` (sem dados pessoais nem secrets).
Correção sai como atualização do repositório; quem instala precisa
atualizar a própria cópia e republicar — a correção não chega
sozinha à instalação de ninguém.

## Rotação programada (sem incidente)

| Credencial | Cadência |
| --- | --- |
| `SUPABASE_JWT` (papel restrito) | 90 dias (validade do token) |
| `clientSecret` da Pluggy | Antes do vencimento definido pelo provedor |
| Senha do aplicativo e chave do Supabase | Em suspeita e ao trocar de aparelho principal |
| Backup criptografado | Mensal; restauração testada a cada trimestre em ambiente descartável |
| Dependências da cópia | Acompanhar Dependabot/releases; atualizar e republicar |

## Registro

Anote data/hora, o que foi observado, o que foi revogado/
rotacionado e o que foi restaurado; guarde junto dos backups. Se
dados de terceiros tiverem sido expostos (descrições de
transferência), avalie as obrigações da LGPD para o caso concreto
— este plano não declara conformidade nem substitui orientação
jurídica.
