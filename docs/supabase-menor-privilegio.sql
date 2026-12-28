-- =====================================================================
-- Menor privilégio no Supabase
-- Execute no SQL Editor do projeto. Idempotente: pode rodar de novo.
--
-- Cria as tabelas que faltam (configuracao, auditoria), adiciona a
-- coluna excluido_em (lixeira) e cria o papel app_despesas com
-- SELECT/INSERT/UPDATE/DELETE SÓ nas tabelas do app, sem DDL.
-- O app passa a usar esse papel via JWT customizado (gerar_jwt_supabase.py)
-- + chave publishable/anon, em vez da chave secreta ampla.
-- =====================================================================

-- Tabelas base (se ainda não existirem)
create table if not exists lancamentos (
  id bigint generated always as identity primary key,
  data date not null,
  tipo text not null,
  categoria text not null,
  descricao text not null,
  valor numeric not null,
  pagamento text default 'Pix',
  recorrente int default 0,
  pago int default 1,
  origem_id text unique,
  banco text,
  conta text,
  transferencia_interna int default 0,
  transferencia_grupo text,
  excluido_em timestamptz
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
  observacao text default '',
  excluido_em timestamptz
);
create table if not exists configuracao (
  chave text primary key,
  valor text not null
);
create table if not exists auditoria (
  id bigint generated always as identity primary key,
  quando timestamptz not null,
  acao text not null,
  detalhe text default ''
);

-- Colunas novas em tabelas que já existiam
alter table lancamentos add column if not exists origem_id text unique;
alter table lancamentos add column if not exists banco text;
alter table lancamentos add column if not exists conta text;
alter table lancamentos add column if not exists transferencia_interna int default 0;
alter table lancamentos add column if not exists transferencia_grupo text;
alter table lancamentos add column if not exists excluido_em timestamptz;
alter table dividas add column if not exists excluido_em timestamptz;

-- RLS ligado em tudo, sem políticas para anon/authenticated:
-- a chave pública continua sem acesso a nada.
alter table lancamentos enable row level security;
alter table dividas enable row level security;
alter table configuracao enable row level security;
alter table auditoria enable row level security;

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

revoke all on lancamentos, dividas, configuracao, auditoria
  from anon, authenticated;
grant usage on schema public to app_despesas;
grant select, insert, update, delete
  on lancamentos, dividas, configuracao, auditoria to app_despesas;
-- Sequências das colunas identity (insert precisa)
grant usage, select on all sequences in schema public to app_despesas;

-- Políticas RLS só para o papel do app. using/with check true aqui é
-- seguro porque NENHUM outro papel tem política nem grant, e o JWT
-- desse papel só existe nos secrets do servidor do app.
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

-- Conferência (deve retornar só as 4 tabelas, sem DDL):
-- select table_name, privilege_type from information_schema.role_table_grants
-- where grantee = 'app_despesas' order by 1, 2;
