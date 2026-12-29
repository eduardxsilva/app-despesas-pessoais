# Plano de incidente — App Minhas Despesas (1 página)

Guarde este plano fora do app. Versão expandida em
[`security/INCIDENT_RESPONSE.md`](security/INCIDENT_RESPONSE.md). Em suspeita, aja na ordem: **conter,
revogar, rotacionar, restaurar, registrar**. Nada aqui movimenta
dinheiro: a integração bancária é somente leitura.

## 1. Suspeita de vazamento de secrets do Streamlit

1. **Pluggy**: no Pluggy Passport, revogue o acesso via API e gere
   credenciais novas; se a suspeita for forte, revogue também o
   consentimento de cada banco no Passport ou no app do banco.
2. **Supabase**: em Settings → API, gere nova chave secreta e revogue
   a antiga; se usa o papel restrito, gere novo `SUPABASE_JWT`
   (`gerar_jwt_supabase.py`) — e, se o JWT secret vazou, rotacione o
   JWT secret do projeto (invalida todos os tokens).
3. **Senha do app**: gere hash novo com `gerar_hash.py`, substitua
   `APP_PASSWORD_HASH` nos secrets e apague qualquer
   `APP_PASSWORD` antigo.
4. Atualize os secrets do Streamlit com os valores novos, abra o app
   e confirme login, lançamentos, dívidas e sincronização.
5. Confira o registro de ações na aba Dados e os acessos recentes
   nas contas (GitHub, Streamlit, Pluggy, Supabase).

## 2. Conta comprometida (GitHub, Google/Streamlit, Pluggy, Supabase)

1. Troque a senha da conta e revogue sessões/tokens ativos.
2. Ative/confirme 2FA e gere códigos de recuperação novos.
3. Confira compartilhamento: app privado, só você de visualizador;
   repositório privado, nenhum colaborador novo.
4. No Passport, confira bancos conectados e o acesso via API.
5. Se houve acesso aos secrets, trate como o item 1 inteiro.

## 3. Tirar o app do ar (contenção rápida)

- Streamlit Cloud → seu app → Settings: torne o app privado/remova
  visualizadores ou apague o app. Apagar o app não apaga o banco
  (Supabase) nem o código (GitHub); dá para republicar depois.
- Revogar os consentimentos na Pluggy corta a leitura bancária na
  hora, mesmo com o app no ar.

## 4. Dados apagados ou alterados

1. Pare de sincronizar até entender o que houve.
2. Confira a lixeira (aba Dados e aba Dívidas) e restaure o que der.
3. Restaure o backup criptografado mais recente (aba Dados →
   Restaurar); a restauração não duplica o que já existe.
4. Ressincronize os bancos (últimos 60 dias, sem duplicar) e confira
   contagens e saldos contra os apps dos bancos.

## 5. Aparelho perdido ou roubado

1. Troque a senha do app (hash novo) e as senhas das contas da
   cadeia; revogue sessões.
2. Revise consentimentos bancários no Passport.
3. O atalho na tela inicial não guarda dados: sem login no Streamlit
   e sem a senha do app, ele não abre nada.

## 6. Rotação programada (sem incidente)

- `clientSecret` da Pluggy: tem validade definida pelo provedor — rotacionar
  antes, no Passport, e atualizar os secrets.
- `SUPABASE_JWT` (papel restrito): vale 90 dias da geração;
  gere outro antes de vencer (`gerar_jwt_supabase.py`).
- Senha do app e chave do Supabase: rotacionar em suspeita e ao
  trocar de aparelho principal.
- Backup criptografado: mensal; restauração testada a cada
  trimestre em ambiente descartável.

## 7. Registro do incidente

Anote data/hora, o que foi observado, o que foi revogado/rotacionado
e o que foi restaurado. Guarde junto dos backups. Se dados de
terceiros tiverem sido expostos (descrições de transferência),
avalie com calma as obrigações da LGPD para o caso concreto — este
plano não declara conformidade.
