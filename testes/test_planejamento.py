# -*- coding: utf-8 -*-
"""Planejamento redesenhado: projeções no topo, balanço, detalhe
do mês com balanços quinzenais e reservado fora do cálculo.

Dados sintéticos. Rodar: python testes/test_planejamento.py
"""
import os
import re
import sys
import tempfile
from datetime import date, datetime

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["APP_DB_PATH"] = os.path.join(
    tempfile.mkdtemp(), "teste.db")
import app  # noqa: E402

TOTAL = 0


def ok(nome, condicao):
    global TOTAL
    assert condicao, f"FALHOU: {nome}"
    TOTAL += 1
    print(f"ok {TOTAL} - {nome}")


CONFIG = {
    "liquido_padrao": 3000.0, "adiantamento": 1200.0,
    "dia_adiantamento": 15, "dia_corte_bolso": 20,
    "liquido_especial": {"2027-02": 2700.0},
    "tesouro_mensal": 200.0, "tesouro_inicio": "2026-01",
    "recorrentes": [
        {"nome": "Moradia sintética", "valor": 750.0, "dia": 5,
         "tipo": "despesa", "categoria": "Moradia"},
        {"nome": "Internet sintética", "valor": 100.0, "dia": 16,
         "tipo": "despesa", "categoria": "Contas e serviços"},
        {"nome": "Conta do salário", "valor": 300.0, "dia": 25,
         "tipo": "despesa", "categoria": "Contas e serviços"},
    ],
    "categorias": {n: 0.0 for n in app.CATEGORIAS_GENERICAS},
}
HOJE = date(2026, 12, 28)
LANC = []
for mes in (9, 10, 11):
    LANC.append({"descricao": "Mercado", "valor": 300.0,
                 "data": f"2026-{mes:02d}-10", "tipo": "despesa",
                 "categoria": "Alimentação", "pago": 1})
# Lançamentos reais de fevereiro/2027 para o detalhe do mês.
LANC += [
    {"descricao": "Receita extra sintética", "valor": 400.0,
     "data": "2027-02-12", "tipo": "receita",
     "categoria": "Outros", "pago": 1},
    {"descricao": "Mercado", "valor": 250.0,
     "data": "2027-02-18", "tipo": "despesa",
     "categoria": "Alimentação", "pago": 1},
    {"descricao": "Transferência própria", "valor": 999.0,
     "data": "2027-02-18", "tipo": "despesa",
     "categoria": "Outros", "pago": 1,
     "transferencia_interna": 1},
]
RESERVA = [{"nome": "Reserva sintética", "valor": 800.0,
            "data_prevista": "2027-02-05", "status": "ativa",
            "banco": "Banco Alfa"}]
DIVIDA = [{"credor": "Fatura sintética", "valor_atual": 500.0,
           "vencimento": "2027-02-10", "status": "aberta"}]

sem_reserva = app.progressao_meses(
    1000.0, hoje=HOJE, meses=12, config=CONFIG,
    lancamentos=LANC, reservas=[], dividas=DIVIDA)
com_reserva = app.progressao_meses(
    1000.0, hoje=HOJE, meses=12, config=CONFIG,
    lancamentos=LANC, reservas=RESERVA, dividas=DIVIDA)
ok("reservado não muda projeção nem saldo final",
   [l["resultado"] for l in com_reserva["meses"]]
   == [l["resultado"] for l in sem_reserva["meses"]]
   and com_reserva["saldo_final"] == sem_reserva["saldo_final"]
   and all(l["reservas"] == 0 for l in com_reserva["meses"]))
fev = com_reserva["meses"][2]
ok("reservado declarado fora do cálculo no mês dele",
   fev["mes"] == 2
   and fev["reservas_fora_calculo"] == 800.0
   and fev["ciclo"]["total_reservado_fora_calculo"] == 800.0
   and not any(c["origem"] == "Reserva"
               for b in fev["ciclo"]["bolsos"].values()
               for c in b["itens_comprometidos"]))
ok("mês especial respeitado e declarado nos dados",
   fev["especial"] and fev["liquido"] == 2700.0
   and fev["salario"] == 1500.0
   and not com_reserva["meses"][1]["especial"])

balanco = app.balanco_progressao(com_reserva)
ok("balanço do período fecha",
   balanco["fecha"]
   and balanco["resultado"]
   == round(balanco["receitas"] - balanco["despesas"]
            - balanco["investimento"] - balanco["variavel"], 2)
   and balanco["saldo_final"]
   == round(balanco["saldo_inicial"] + balanco["resultado"], 2))
ok("balanço igual com e sem reserva",
   app.balanco_progressao(sem_reserva) == balanco)

detalhe = app.detalhe_mes_planejamento(fev, LANC)
ok("detalhe do mês fecha e separa reais de projetados",
   detalhe["fecha"]
   and detalhe["total_receitas_reais"] == 400.0
   and detalhe["total_despesas_reais"] == 250.0
   and len(detalhe["lancamentos_reais"]) == 2)
ok("gastos por categoria somam comprometido mais já saiu",
   round(sum(v for _c, v in detalhe["categorias"]), 2)
   == round(fev["comprometido"] + fev["saiu"], 2))
ok("dívida do mês e reservado fora no detalhe",
   [d["nome"] for d in detalhe["dividas_mes"]]
   == ["Fatura sintética"]
   and detalhe["total_reservado_fora"] == 800.0)
bolsos = fev["ciclo"]["bolsos"]
ok("balanços quinzenais fecham por bolso",
   all(b["fecha"] for b in bolsos.values())
   and bolsos["adiantamento"]["entra"] == 1200.0
   and bolsos["salario"]["entra"] == 1500.0)

# Sem configuração: nada de zero enganoso nos dados.
sem_cfg = app.progressao_meses(
    1000.0, hoje=HOJE, meses=12, config=app.validar_config({}),
    lancamentos=LANC, reservas=RESERVA, dividas=[])
ok("sem configuração, entradas marcadas como não configuradas",
   not sem_cfg["entradas_configuradas"])

# --- AppTest: Planejamento nas duas cópias, dois temas ---------
app.criar_tabelas_locais()
app.salvar_config(CONFIG)
app.salvar_reserva({"nome": "Reserva sintética", "valor": 800.0,
                    "banco": "Banco Alfa",
                    "data_prevista": "2027-02-05"})
app.salvar_saldos_bancos([{
    "indice": 0, "banco": "Banco Alfa", "banco_original": "",
    "item_hash": "a" * 16, "saldo_total": 1800.0,
    "saldos": [["Conta ····1111", 1800.0, "1" * 16, "BANK"]]}],
    quando=datetime(2026, 12, 28, 17, 5))

from streamlit.testing.v1 import AppTest  # noqa: E402


def abrir(escuro=False, ocultar=False):
    at = AppTest.from_file(
        os.path.join(os.path.dirname(__file__), "..", "app.py"),
        default_timeout=60)
    at.session_state["autenticado"] = True
    at.session_state["tema_escuro"] = escuro
    at.session_state["ocultar_valores"] = ocultar
    at.session_state["navegacao_principal"] = "Planejamento"
    at.run()
    assert not at.exception, [str(e.value) for e in at.exception]
    return at


def textos(at):
    partes = [m.value for m in at.markdown]
    partes += [c.value for c in at.caption]
    partes += [f"{m.label} {m.value}" for m in at.metric]
    partes += [e.value for e in at.error]
    partes += [w.value for w in at.warning]
    partes += [h.value for h in at.subheader]
    return "\n".join(str(p) for p in partes)


for escuro in (False, True):
    tema = "escuro" if escuro else "claro"
    at = abrir(escuro)
    texto = textos(at)
    ok(f"estrutura de cima para baixo ({tema})",
       texto.index("Projeções de gastos por mês")
       < texto.index("Balanço do período projetado")
       < texto.index("Dois bolsos: adiantamento e salário")
       < texto.index("Distribuição da receita"))
    ok(f"reservado fora declarado ({tema})",
       "Valor reservado fica fora do cálculo" in texto
       and "já foi pago/separado" in texto)
    botoes = [b for b in at.button
              if str(b.key or "").startswith("prog_planejamento_")]
    ok(f"12 meses clicáveis ({tema})", len(botoes) == 12)
    botoes[2].click().run()
    texto = textos(at)
    ok(f"detalhe do mês completo ({tema})",
       not at.exception
       and "Balanço do mês" in texto
       and "Balanços quinzenais (dois bolsos)" in texto
       and "Gastos por categoria" in texto
       and "Receitas" in texto
       and "Lançamentos reais do mês" in texto
       and "Reservado, fora do cálculo" in texto
       and "Sobra do mês" in texto
       and "Voltar para as projeções por mês"
       in [b.label for b in at.button])

at = abrir(ocultar=True)
ok("ocultar valores não vaza no Planejamento",
   not [t for t in textos(at).splitlines()
        if re.search(r"R\$ \d", t)])

print(f"\n{TOTAL} verificações OK")
