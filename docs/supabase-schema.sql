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
grant usage on schema public to service_role;
grant all privileges on table public.lancamentos to service_role;
grant all privileges on table public.dividas to service_role;
grant all privileges on table public.configuracao to service_role;
grant all privileges on table public.auditoria to service_role;
grant all privileges on table public.metas to service_role;
grant all privileges on table public.reservas to service_role;
grant usage, select on all sequences in schema public to service_role;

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
grant all privileges on table public.sessoes_persistentes to service_role;
grant all privileges on table public.passkeys to service_role;
