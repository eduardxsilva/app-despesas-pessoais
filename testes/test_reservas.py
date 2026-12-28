# -*- coding: utf-8 -*-
"""Testes das reservas: saldo livre = total - reservas ativas.

Dados fictícios, SQLite temporário, Supabase simulado por mock.
Rodar: python testes/test_reservas.py
"""

import os
import sys
import tempfile
import urllib.error

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

import app  # noqa: E402

app.DB_PATH = os.path.join(tempfile.mkdtemp(), "teste.db")
app.USA_SUPABASE = False
app._CONFIG_CACHE.update(config=None, origem=None)
app.criar_tabelas_locais()

TOTAL = 0


def ok(nome, condicao):
    global TOTAL
    TOTAL += 1
    assert condicao, f"FALHOU: {nome}"
    print(f"ok {TOTAL:02d} - {nome}")


# ---- validação central ----
r = app.validar_reserva("Aluguel", 900, "Banco A", "2027-01-05", "obs")
ok("valida e normaliza", r["nome"] == "Aluguel" and r["valor"] == 900
   and r["status"] == "ativa" and r["data_prevista"] == "2027-01-05")
for nome, args in [
        ("nome vazio", ("", 10)),
        ("valor zero", ("X", 0)),
        ("valor negativo", ("X", -5)),
        ("valor NaN", ("X", float("nan"))),
        ("status inválido", ("X", 10, "", None, "", "congelada")),
        ("data inválida", ("X", 10, "", "05/03/2027"))]:
    try:
        app.validar_reserva(*args)
        ok(f"rejeita {nome}", False)
    except ValueError:
        ok(f"rejeita {nome}", True)
ok("documento mascarado no nome/observação",
   "123" not in app.validar_reserva(
       "Pagar " + "123" + ".456.789-09", 10, "", None,
       "cpf " + "123" + ".456.789-09")["nome"])

# ---- CRUD local ----
app.salvar_reserva({"nome": "Aluguel", "valor": 900,
                    "banco": "Banco A", "data_prevista": "2027-01-05"})
app.salvar_reserva({"nome": "Pessoa B", "valor": 210.50,
                    "banco": "Banco C"})
reservas, origem = app.listar_reservas()
ok("duas reservas locais", len(reservas) == 2 and origem == "local")
aluguel = [x for x in reservas if x["nome"] == "Aluguel"][0]
app.salvar_reserva({"nome": "Aluguel", "valor": 950,
                    "banco": "Banco A",
                    "data_prevista": "2027-01-05"}, aluguel["id"])
reservas, _ = app.listar_reservas()
ok("edição atualiza valor",
   [x for x in reservas if x["nome"] == "Aluguel"][0]["valor"] == 950)

# ---- cálculo: livre = total - reservas ativas ----
resumo = app.resumo_reservas(reservas, saldo_total=2000)
ok("total reservado", resumo["total_reservado"] == 1160.50)
ok("saldo livre = total - reservas",
   resumo["saldo_livre"] == 839.50)
ok("percentual reservado",
   abs(resumo["percentual_reservado"] - 1160.50 / 2000) < 1e-9)
ok("sem total, livre é None (não inventa)",
   app.resumo_reservas(reservas)["saldo_livre"] is None)
negativo = app.resumo_reservas(reservas, saldo_total=500)
ok("reserva maior que total: livre negativo visível",
   negativo["saldo_livre"] == -660.50 and negativo["livre_negativo"])

# ---- usada sai do cálculo, reativar volta ----
pessoa = [x for x in reservas if x["nome"] == "Pessoa B"][0]
app.alterar_status_reserva(pessoa["id"], "usada")
reservas, _ = app.listar_reservas()
resumo = app.resumo_reservas(reservas, saldo_total=2000)
ok("usada sai do cálculo e fica no histórico",
   resumo["total_reservado"] == 950
   and len(resumo["usadas"]) == 1
   and resumo["saldo_livre"] == 1050)
app.alterar_status_reserva(pessoa["id"], "ativa")
reservas, _ = app.listar_reservas()
ok("reativar volta para a conta",
   app.resumo_reservas(reservas, 2000)["total_reservado"] == 1160.50)

# ---- lixeira / restaurar ----
app.excluir_reserva(pessoa["id"])
reservas, _ = app.listar_reservas()
ok("excluída some da lista e da conta",
   len(reservas) == 1
   and app.resumo_reservas(reservas, 2000)["total_reservado"] == 950)
todas, _ = app.listar_reservas(incluir_excluidas=True)
ok("lixeira guarda a excluída",
   any(x.get("excluido_em") for x in todas))
app.restaurar_reserva(pessoa["id"])
reservas, _ = app.listar_reservas()
ok("restaurar devolve reserva", len(reservas) == 2)

# ---- correspondência óbvia com conta a vencer ----
conta = {"descricao": "Aluguel", "categoria": "Moradia", "valor": 950}
ok("correspondência por nome+valor",
   app.reserva_correspondente(conta, reservas)["nome"] == "Aluguel")
ok("valor diferente não casa",
   app.reserva_correspondente(
       {"descricao": "Aluguel", "categoria": "Moradia", "valor": 900},
       reservas) is None)
ok("nome diferente não casa",
   app.reserva_correspondente(
       {"descricao": "Condomínio", "categoria": "Moradia",
        "valor": 950}, reservas) is None)

# ---- insight fundamentado ----
ins = app.insights_financeiros([], 2026, 12, {}, reservas=reservas,
                               saldo_total_bancos=2000)
ok("insight de reservas com a conta aberta",
   any(i["tipo"] == "reservas" and "839,50" in i["detalhe"]
       for i in ins))
ins_neg = app.insights_financeiros([], 2026, 12, {}, reservas=reservas,
                                   saldo_total_bancos=500)
ok("insight alerta livre negativo",
   any("passam do saldo disponível" in i["detalhe"] for i in ins_neg))
ok("sem reservas, sem insight de reservas",
   not any(i["tipo"] == "reservas"
           for i in app.insights_financeiros([], 2026, 12, {})))

# ---- degradação sem tabela no Supabase ----
app.USA_SUPABASE = True
original = app._supabase_request


def sem_tabela(metodo, caminho, corpo=None, prefer=None):
    raise urllib.error.HTTPError(
        "https://x.supabase.co", 404, "not found", None, None)


app._supabase_request = sem_tabela
try:
    reservas_fb, origem_fb = app.listar_reservas()
    ok("sem tabela degrada para local com aviso de origem",
       origem_fb == "local-fallback" and len(reservas_fb) == 2)
    ok("salvar sem tabela cai para local",
       app.salvar_reserva({"nome": "Temporária", "valor": 10})
       == "local-fallback")
finally:
    app._supabase_request = original
    app.USA_SUPABASE = False
reservas, _ = app.listar_reservas()
ok("reserva do fallback ficou local", len(reservas) == 3)

# ---- backup ida e volta sem duplicar ----
backup = app.montar_backup()
ok("backup inclui reservas", len(backup["reservas"]) == 3)
resultado = app.restaurar_backup(backup)
ok("restaurar não duplica reservas",
   resultado["reservas_novas"] == 0)

# ---- SQL idempotente ----
ok("SQL embutido cria reservas com RLS",
   "create table if not exists reservas" in app.SQL_ATUALIZACAO_SUPABASE
   and "alter table reservas enable row level security"
   in app.SQL_ATUALIZACAO_SUPABASE)
ok("diagnóstico inclui reservas",
   any(d["tabela"] == "reservas" for d in app.diagnostico_banco()))

print(f"\n{TOTAL} verificações OK")
