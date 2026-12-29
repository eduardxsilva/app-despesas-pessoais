-- =====================================================================
-- Menor privilégio no Supabase (caminho recomendado)
-- Execute no SQL Editor do projeto. Idempotente: pode rodar de novo
-- sem apagar dados. Atualizado na auditoria de 2026-12-29 para
-- cobrir TODAS as tabelas e colunas atuais do aplicativo
-- (reservas, metas, sessoes_persistentes e passkeys incluídas;
-- a versão anterior cobria só 4 tabelas e quebrava recursos novos
-- para quem seguia este caminho).
--
-- Cria o papel app_despesas com SELECT/INSERT/UPDATE/DELETE só nas
-- tabelas do aplicativo, sem DDL e sem acesso ao resto do projeto.
-- O aplicativo passa a usar esse papel via JWT customizado
-- (gerar_jwt_supabase.py, validade de 90 dias) + chave
-- publishable/anon, em vez da chave secreta ampla
-- (service_role/sb_secret), que ignora o RLS por desenho.
-- =====================================================================

-- Instalação completa (idempotente): cria as tabelas-base e
-- depois aplica colunas, RLS e privilégios. Pode rodar mais de
-- uma vez, sem apagar dados existentes.
create table if not exists lancamentos (
  id bigint generated always as identity primary key,
  data date not null,
  tipo text not null,
  categoria text not null,
  descricao text not null,
  valor numeric not null,
  pagamento text default 'Pix',
  recorrente int default 0,
  pago int default 1
);
create table if not exists dividas (
  id bigint generated always as identity primary key,
  credor text not null,
  valor_original numeric default 0,
  valor_atual numeric default 0,
  data_negativacao date,
  status text not null default 'negativada',
  parcelas_total int default 0,
  parcelas_pagas int default 0,
  valor_parcela numeric default 0,
  vencimento date,
  observacao text default ''
);
alter table lancamentos add column if not exists origem_id text unique;
alter table lancamentos add column if not exists banco text;
alter table lancamentos add column if not exists conta text;
alter table lancamentos
  add column if not exists transferencia_interna int default 0;
alter table lancamentos
  add column if not exists transferencia_grupo text;
alter table lancamentos add column if not exists excluido_em text;
-- Categoria ajustada pelo dono: reclassificação automática não toca.
alter table lancamentos
  add column if not exists categoria_manual int default 0;
-- Edição completa: observação, ajuste manual do dono (vence a
-- ressincronização) e original do banco para restaurar.
alter table lancamentos
  add column if not exists observacao text default '';
alter table lancamentos
  add column if not exists ajuste_manual int default 0;
alter table lancamentos
  add column if not exists original_json text;
alter table dividas add column if not exists excluido_em text;

create table if not exists configuracao (
  chave text primary key,
  valor text not null
);
create table if not exists auditoria (
  id bigint generated always as identity primary key,
  quando text not null,
  acao text not null,
  detalhe text default ''
);
create table if not exists reservas (
  id bigint generated always as identity primary key,
  nome text not null,
  valor numeric not null default 0,
  banco text default '',
  data_prevista date,
  observacao text default '',
  status text not null default 'ativa',
  excluido_em text
);
create table if not exists metas (
  id bigint generated always as identity primary key,
  nome text not null,
  valor_alvo numeric not null default 0,
  valor_acumulado numeric not null default 0,
  contribuicao_mensal numeric not null default 0,
  prazo date,
  excluido_em text
);

-- Dívidas automáticas (saldo negativo/fatura; cheque especial
-- nunca gera). Classificação de contas fica em configuracao
-- (chave classificacao_contas), sem tabela nova.
alter table dividas add column if not exists origem text default 'manual';
alter table dividas add column if not exists origem_chave text;
alter table dividas add column if not exists banco text default '';
alter table dividas add column if not exists conta text default '';
alter table dividas add column if not exists tipo_automatica text default '';
alter table dividas add column if not exists oculta int default 0;
alter table dividas add column if not exists atualizado_em date;
create unique index if not exists idx_dividas_origem_chave
  on dividas (origem_chave) where origem_chave is not null;

alter table lancamentos enable row level security;
alter table dividas enable row level security;
alter table configuracao enable row level security;
alter table auditoria enable row level security;
alter table metas enable row level security;
alter table reservas enable row level security;
-- Sem políticas para anon/authenticated: ninguém acessa pela API
-- pública. Só o servidor do app, com a chave secreta, lê e grava.
-- Nunca desative o RLS nem crie política using (true).

-- Manter conectado + Face ID (passkey): o token de sessão é
-- guardado só como hash com salt; a passkey guarda só a chave
-- pública. RLS ligado sem políticas para anon/authenticated,
-- como as demais tabelas. Sem estas tabelas, manter conectado
-- e Face ID não funcionam (o app avisa e segue só com senha).
create table if not exists sessoes_persistentes (
  seletor text primary key,
  token_hash text not null,
  salt text not null,
  versao_senha text not null,
  criado_em bigint not null,
  expira_em bigint not null,
  ultimo_uso bigint not null,
  revogado_em bigint
);
create table if not exists passkeys (
  credential_id text primary key,
  chave_x text not null,
  chave_y text not null,
  contador bigint not null default 0,
  versao_senha text not null,
  criado_em bigint not null,
  ultimo_uso bigint,
  revogado_em bigint
);
alter table sessoes_persistentes enable row level security;
alter table passkeys enable row level security;

-- Papel dedicado do aplicativo
do $$
begin
  if not exists (select 1 from pg_roles where rolname = 'app_despesas') then
    create role app_despesas nologin;
  end if;
end
$$;

-- O PostgREST troca para o papel do claim "role" do JWT; para isso o
-- papel authenticator precisa poder assumir app_despesas.
grant app_despesas to authenticator;

revoke all on lancamentos, dividas, configuracao, auditoria, metas, reservas, sessoes_persistentes, passkeys
  from anon, authenticated;
grant usage on schema public to app_despesas;
grant select, insert, update, delete
  on lancamentos, dividas, configuracao, auditoria, metas, reservas, sessoes_persistentes, passkeys to app_despesas;
-- Sequências das colunas identity (insert precisa)
grant usage, select on all sequences in schema public to app_despesas;

-- Políticas RLS só para o papel do aplicativo. using/with check
-- true aqui é seguro porque NENHUM outro papel tem política nem
-- grant, e o JWT desse papel só existe nos secrets do servidor
-- do aplicativo. Nunca crie política para anon/authenticated.
drop policy if exists app_despesas_tudo on lancamentos;
create policy app_despesas_tudo on lancamentos
  for all to app_despesas using (true) with check (true);
drop policy if exists app_despesas_tudo on dividas;
create policy app_despesas_tudo on dividas
  for all to app_despesas using (true) with check (true);
drop policy if exists app_despesas_tudo on configuracao;
create policy app_despesas_tudo on configuracao
  for all to app_despesas using (true) with check (true);
drop policy if exists app_despesas_tudo on auditoria;
create policy app_despesas_tudo on auditoria
  for all to app_despesas using (true) with check (true);
drop policy if exists app_despesas_tudo on metas;
create policy app_despesas_tudo on metas
  for all to app_despesas using (true) with check (true);
drop policy if exists app_despesas_tudo on reservas;
create policy app_despesas_tudo on reservas
  for all to app_despesas using (true) with check (true);
drop policy if exists app_despesas_tudo on sessoes_persistentes;
create policy app_despesas_tudo on sessoes_persistentes
  for all to app_despesas using (true) with check (true);
drop policy if exists app_despesas_tudo on passkeys;
create policy app_despesas_tudo on passkeys
  for all to app_despesas using (true) with check (true);

-- Conferência (deve retornar só as 8 tabelas do aplicativo, sem DDL):
-- select table_name, privilege_type from information_schema.role_table_grants
-- where grantee = 'app_despesas' order by 1, 2;
