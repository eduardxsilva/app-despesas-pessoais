# -*- coding: utf-8 -*-
"""Testes: classificação de contas + dívidas automáticas.

Regras: só saldo disponível (e cheque especial pelo saldo real)
entra no saldo livre; conta "não é saldo livre"/ignorar fica fora
com motivo; saldo negativo e fatura viram dívida automática sem
duplicar; cheque especial nunca vira dívida.
Dados fictícios, SQLite temporário, Supabase simulado por mock.
Rodar: python testes/test_classificacao_dividas.py
"""

import json
import os
import sys
import tempfile
import urllib.error
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

import app  # noqa: E402

app.DB_PATH = os.path.join(tempfile.mkdtemp(), "teste.db")
app.USA_SUPABASE = False
app._CONFIG_CACHE.update(config=None, origem=None)
app._CLASSIFICACAO_CACHE.update(dados=None, origem=None)
app.criar_tabelas_locais()

TOTAL = 0


def ok(nome, condicao):
    global TOTAL
    TOTAL += 1
    assert condicao, f"FALHOU: {nome}"
    print(f"ok {TOTAL:02d} - {nome}")


def saldos_ficticios():
    return {"quando": "2026-12-28", "saldo_total": 0.0, "bancos": [
        {"indice": 0, "banco": "Banco A", "saldo_total": 1000.0,
         "saldos": [["Conta ····1111", 1000.0, "a" * 16,
                     "BANK/CHECKING_ACCOUNT"]]},
        {"indice": 1, "banco": "Banco B", "saldo_total": 300.0,
         "saldos": [["Fatura ····2222", 300.0, "b" * 16,
                     "BANK/CHECKING_ACCOUNT"]]},
        {"indice": 2, "banco": "Banco C", "saldo_total": -200.0,
         "saldos": [["Conta ····3333", -200.0, "c" * 16,
                     "BANK/CHECKING_ACCOUNT"]]},
        {"indice": 3, "banco": "Banco D", "saldo_total": 500.0,
         "saldos": [["Cartão ····4444", 500.0, "d" * 16,
                     "CREDIT/CREDIT_CARD"]]},
    ]}


# ---- padrão: cartão fora do disponível sem marcação ----
# Saldo de cartão é fatura ou limite, nunca dinheiro guardado:
# sem marcação do dono ele não entra no disponível nem no livre.
resumo = app.resumo_saldos_bancos(saldos_ficticios(), {})
ok("cartão fora do disponível por padrão",
   resumo["disponivel_total"] == 1100.0
   and resumo["fora_total"] == 500.0
   and resumo["fora_lista"][0]["banco"] == "Banco D")

# ---- marcar não é saldo livre: sai do disponível, com motivo ----
onde = app.salvar_classificacao_conta(
    "Banco B", "Fatura ····2222", "nao_livre",
    "Fatura / limite garantido", "b" * 16)
ok("marcação grava local", onde == "local")
classificacoes, origem = app.carregar_classificacao_contas()
ok("marcação persiste e relê",
   origem == "local" and len(classificacoes) == 1)
app._CLASSIFICACAO_CACHE.update(dados=None, origem=None)
classificacoes, _ = app.carregar_classificacao_contas()
ok("marcação sobrevive sem cache", len(classificacoes) == 1)
resumo = app.resumo_saldos_bancos(saldos_ficticios())
ok("não livre sai do disponível",
   resumo["disponivel_total"] == 800.0
   and resumo["fora_total"] == 800.0)
ok("fora lista com motivo",
   any(c["motivo"] == "Fatura / limite garantido"
       and c["banco"] == "Banco B" for c in resumo["fora_lista"]))
ok("número completo nunca na chave",
   all(len(k.split("····")[-1]) <= 4 for k in classificacoes))

# ---- ignorar também sai; cheque especial reduz disponível ----
app.salvar_classificacao_conta("Banco D", "Cartão ····4444",
                               "ignorar", "", "d" * 16)
app.salvar_classificacao_conta("Banco C", "Conta ····3333",
                               "cheque_especial", "", "c" * 16)
resumo = app.resumo_saldos_bancos(saldos_ficticios())
ok("ignorar fora, cheque especial reduz disponível",
   resumo["disponivel_total"] == 800.0
   and resumo["fora_total"] == 800.0)
ok("cheque especial não está na lista de fora",
   all(c["classe"] != "cheque_especial"
       for c in resumo["fora_lista"]))

# ---- dívidas automáticas: fatura marcada gera, cheque não ----
contagens = app.sincronizar_dividas_automaticas(
    saldos_ficticios(), hoje=date(2026, 12, 28))
dividas, _ = app.listar_dividas()
automaticas = [d for d in dividas if d.get("origem") == "automatica"]
ok("só a fatura marcada vira dívida",
   contagens["criadas"] == 1 and len(automaticas) == 1
   and automaticas[0]["valor_atual"] == 300.0
   and automaticas[0]["tipo_automatica"] == "fatura"
   and automaticas[0]["status"] == "em aberto")
ok("cheque especial negativo não gera dívida",
   not any("Banco C" in d["credor"] for d in dividas))
ok("conta ignorada não gera dívida",
   not any("Banco D" in d["credor"] for d in dividas))

# ---- ressincronizar atualiza sem duplicar ----
novos = saldos_ficticios()
novos["bancos"][1]["saldos"] = [["Fatura ····2222", 250.0,
                                 "b" * 16, "BANK/CHECKING_ACCOUNT"]]
contagens = app.sincronizar_dividas_automaticas(
    novos, hoje=date(2026, 12, 29))
dividas, _ = app.listar_dividas()
automaticas = [d for d in dividas if d.get("origem") == "automatica"]
ok("atualiza valor sem duplicar",
   contagens["atualizadas"] == 1 and len(automaticas) == 1
   and automaticas[0]["valor_atual"] == 250.0
   and automaticas[0]["valor_original"] == 300.0
   and automaticas[0]["atualizado_em"] == "2026-12-29")

# ---- observação e ocultar sobrevivem à sincronização ----
app.salvar_observacao_divida_automatica(automaticas[0], "conferir")
app.alterar_oculta_divida(
    [d for d in app.listar_dividas()[0]
     if d.get("origem") == "automatica"][0], True)
app.sincronizar_dividas_automaticas(novos, hoje=date(2026, 12, 30))
dividas, _ = app.listar_dividas()
auto = [d for d in dividas if d.get("origem") == "automatica"][0]
ok("observação e ocultação preservadas",
   auto["observacao"] == "conferir" and int(auto["oculta"]) == 1)
ok("oculta fora do total",
   app.resumo_dividas(dividas)["total_automatica"] == 0.0
   and app.resumo_dividas(dividas)["ocultas"] == 1)
app.alterar_oculta_divida(auto, False)

# ---- saldo negativo comum gera; voltar a positivo quita ----
app.salvar_classificacao_conta("Banco C", "Conta ····3333",
                               "disponivel", "", "c" * 16)
contagens = app.sincronizar_dividas_automaticas(
    saldos_ficticios(), hoje=date(2026, 12, 30))
dividas, _ = app.listar_dividas()
negativa = [d for d in dividas if "Banco C" in d["credor"]]
ok("saldo negativo gera dívida",
   contagens["criadas"] == 1 and len(negativa) == 1
   and negativa[0]["valor_atual"] == 200.0
   and negativa[0]["tipo_automatica"] == "saldo_negativo")
positivos = saldos_ficticios()
positivos["bancos"][2]["saldos"] = [["Conta ····3333", 50.0,
                                     "c" * 16,
                                     "BANK/CHECKING_ACCOUNT"]]
contagens = app.sincronizar_dividas_automaticas(
    positivos, hoje=date(2026, 12, 31))
dividas, _ = app.listar_dividas()
negativa = [d for d in dividas if "Banco C" in d["credor"]][0]
ok("voltar a positivo quita automaticamente",
   contagens["quitadas"] == 1
   and negativa["status"] == "quitada"
   and negativa["valor_atual"] == 0.0)

# ---- fatura de cartão pelo tipo; paga quita ----
app.salvar_classificacao_conta("Banco D", "Cartão ····4444",
                               "disponivel", "", "d" * 16)
app.sincronizar_dividas_automaticas(saldos_ficticios(),
                                    hoje=date(2026, 12, 31))
dividas, _ = app.listar_dividas()
cartao = [d for d in dividas if "Banco D" in d["credor"]]
ok("fatura de cartão gera pelo tipo CREDIT",
   len(cartao) == 1 and cartao[0]["valor_atual"] == 500.0
   and cartao[0]["tipo_automatica"] == "fatura_cartao")
pagos = saldos_ficticios()
pagos["bancos"][3]["saldos"] = [["Cartão ····4444", 0.0, "d" * 16,
                                 "CREDIT/CREDIT_CARD"]]
app.sincronizar_dividas_automaticas(pagos, hoje=date(2027, 1, 2))
dividas, _ = app.listar_dividas()
cartao = [d for d in dividas if "Banco D" in d["credor"]][0]
ok("fatura paga quita automaticamente",
   cartao["status"] == "quitada" and cartao["valor_atual"] == 0.0)

# ---- desmarcar exibição em Dívidas encerra a automática ----
app.salvar_classificacao_conta(
    "Banco B", "Fatura ····2222", "nao_livre",
    "Fatura / limite garantido", "b" * 16, em_dividas=False)
app.sincronizar_dividas_automaticas(saldos_ficticios(),
                                    hoje=date(2027, 1, 3))
dividas, _ = app.listar_dividas()
fatura_b = [d for d in dividas if "Banco B" in d["credor"]][0]
ok("desmarcar exibição encerra a fatura em Dívidas",
   fatura_b["status"] == "quitada")
resumo = app.resumo_saldos_bancos(saldos_ficticios())
ok("mas continua fora do saldo livre",
   any(c["banco"] == "Banco B" for c in resumo["fora_lista"]))
app.salvar_classificacao_conta(
    "Banco B", "Fatura ····2222", "nao_livre",
    "Fatura / limite garantido", "b" * 16, em_dividas=True)
app.sincronizar_dividas_automaticas(saldos_ficticios(),
                                    hoje=date(2027, 1, 4))
dividas, _ = app.listar_dividas()
fatura_b = [d for d in dividas if "Banco B" in d["credor"]][0]
ok("remarcar exibição reativa a mesma dívida",
   fatura_b["status"] == "em aberto"
   and fatura_b["valor_atual"] == 300.0
   and len([d for d in dividas if "Banco B" in d["credor"]]) == 1)

# ---- cheque especial detectado pelo tipo, sem marcação ----
conta_od = {"banco": "Banco E", "rotulo": "Conta ····5555",
            "saldo": -900.0, "classe": "disponivel", "motivo": "",
            "em_dividas": True, "tipo_conta": "BANK/OVERDRAFT"}
ok("cheque especial detectado pelo tipo não gera dívida",
   app.divida_automatica_da_conta(conta_od) is None)
conta_nome = dict(conta_od, tipo_conta="BANK/CHECKING_ACCOUNT",
                  rotulo="Cheque especial ····5555")
ok("cheque especial pelo nome não gera dívida",
   app.divida_automatica_da_conta(conta_nome) is None)

# cenário final: só a fatura do Banco B aberta
finais = saldos_ficticios()
finais["bancos"][2]["saldos"] = [["Conta ····3333", 50.0, "c" * 16,
                                  "BANK/CHECKING_ACCOUNT"]]
finais["bancos"][3]["saldos"] = [["Cartão ····4444", 0.0, "d" * 16,
                                  "CREDIT/CREDIT_CARD"]]
app.sincronizar_dividas_automaticas(finais, hoje=date(2027, 1, 5))

# ---- manuais intactas e totais manuais + automáticas ----
app.salvar_divida({
    "credor": "Credor fictício", "valor_original": 100.0,
    "valor_atual": 80.0, "data_negativacao": "2026-12-01",
    "status": "negativada", "parcelas_total": 0, "parcelas_pagas": 0,
    "valor_parcela": 0.0, "vencimento": None, "observacao": ""})
dividas, _ = app.listar_dividas()
resumo_d = app.resumo_dividas(dividas)
ok("total = manuais + automáticas ativas",
   resumo_d["total_manual"] == 80.0
   and resumo_d["total_automatica"] == 300.0
   and resumo_d["total_atual"] == 380.0)
ins = app.insights_financeiros([], 2026, 12, {}, dividas=dividas)
ok("insight de dívidas sem cheque especial",
   any(i["tipo"] == "dividas" and "380,00" in i["detalhe"]
       and "Cheque especial não entra" in i["detalhe"]
       for i in ins))

# ---- validação da classificação ----
try:
    app.salvar_classificacao_conta("Banco A", "Conta", "congelada")
    ok("classe inválida rejeitada", False)
except ValueError:
    ok("classe inválida rejeitada", True)
limpo = app.validar_classificacao_contas({"contas": {
    "x|y": {"classe": "nao_livre", "motivo": "inventado",
            "banco": "Banco X", "rotulo": "Conta 12345678901",
            "hash": "zz"}}})
ok("motivo inválido vira Outro e rótulo mascarado",
   limpo["x|y"]["motivo"] == "Outro"
   and "12345678901" not in limpo["x|y"]["rotulo"]
   and limpo["x|y"]["hash"] == "")

# ---- degradação: Supabase sem tabela configuracao ----
app.USA_SUPABASE = True
original = app._supabase_request


def _sem_tabela(metodo, caminho, corpo=None, prefer=None):
    raise urllib.error.HTTPError(
        "https://exemplo.supabase.co", 404, "not found", None, None)


app._supabase_request = _sem_tabela
app._CLASSIFICACAO_CACHE.update(dados=None, origem=None)
onde = app.salvar_classificacao_conta(
    "Banco A", "Conta ····1111", "ignorar", "", "a" * 16)
ok("sem tabela, marcação degrada para local com aviso",
   onde == "local-fallback")
app._CLASSIFICACAO_CACHE.update(dados=None, origem=None)
classificacoes, origem = app.carregar_classificacao_contas()
ok("leitura degradada avisa origem",
   origem == "local-fallback" and len(classificacoes) >= 1)
app._supabase_request = original
app.USA_SUPABASE = False
app.salvar_classificacao_conta("Banco A", "Conta ····1111",
                               "disponivel", "", "a" * 16)

# ---- backup leva classificação e automáticas sem duplicar ----
backup = app.montar_backup()
ok("backup inclui classificação",
   bool(backup["classificacao_contas"]["contas"]))
resultado = app.restaurar_backup(backup)
dividas, _ = app.listar_dividas(incluir_excluidas=True)
ok("restaurar no mesmo banco não duplica automáticas",
   resultado["dividas_novas"] == 0
   and len([d for d in dividas
            if d.get("origem") == "automatica"]) == 3)

print(f"\n{TOTAL} verificações OK")
