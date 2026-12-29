"""Progressão dos meses futuros: fecha mês a mês, alerta negativo,
clique no mês, premissas, dois temas, ocultar valores."""
import os
import sys
import tempfile
from datetime import date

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
    "tesouro_mensal": 200.0, "tesouro_inicio": "2026-01",
    "recorrentes": [
        {"nome": "Aluguel", "valor": 750.0, "dia": 5,
         "tipo": "despesa", "categoria": "Moradia"},
        {"nome": "Internet", "valor": 100.0, "dia": 16,
         "tipo": "despesa", "categoria": "Contas e serviços"},
    ],
    "categorias": {n: 0.0 for n in app.CATEGORIAS_GENERICAS},
}
HOJE = date(2026, 12, 28)
LANC = []
# gasto variável: 300/mês em set, out, nov (meses completos)
for mes in (9, 10, 11):
    LANC.append({"descricao": "Mercado", "valor": 300.0,
                 "data": f"2026-{mes:02d}-10", "tipo": "despesa",
                 "categoria": "Alimentação", "pago": 1})
# fixo não entra no variável
LANC.append({"descricao": "Aluguel", "valor": 750.0,
             "data": "2026-11-05", "tipo": "despesa",
             "categoria": "Moradia", "pago": 1})
# variável já gasto no mês atual: 100
LANC.append({"descricao": "Mercado", "valor": 100.0,
             "data": "2026-12-10", "tipo": "despesa",
             "categoria": "Alimentação", "pago": 1})

var = app.gasto_variavel_medio(LANC, HOJE, 3, CONFIG)
ok("variável médio dos 3 meses completos", var["media"] == 300.0)
ok("variável do mês atual separado",
   var["variavel_mes_atual"] == 100.0)

dados = app.progressao_meses(1000.0, hoje=HOJE, meses=12,
                             config=CONFIG, lancamentos=LANC,
                             reservas=[], dividas=[])
ok("12 meses", len(dados["meses"]) == 12)
ok("começa no mês atual", dados["meses"][0]["atual"]
   and dados["meses"][0]["mes"] == 12)
# mês atual (28/12): entradas já passaram (15 e último dia útil
# 31/12 é futuro! salário ainda entra), comprometido 750+100+200,
# variável restante 300-100=200
atual = dados["meses"][0]
ok("mês atual: só entrada futura conta",
   atual["entra_considerado"] == 1800.0)
ok("mês atual: sem estimativa", atual["variavel"] == 0.0)
ok("mês atual fecha",
   atual["resultado"] == round(1800 - 1050, 2)
   and atual["saldo"] == round(1000 + atual["resultado"], 2))
futuro = dados["meses"][1]
ok("mês futuro: líquido cheio por bolso",
   futuro["entra_total"] == 3000.0
   and futuro["adiantamento"] == 1200.0
   and futuro["salario"] == 1800.0)
ok("mês futuro: comprometido com investimento",
   futuro["comprometido"] == 1050.0
   and futuro["investimento"] == 200.0
   and futuro["recorrentes"] == 850.0)
ok("mês futuro: sem estimativa", futuro["variavel"] == 0.0)
# acumulado fecha mês a mês
saldo = 1000.0
fecha = True
for linha in dados["meses"]:
    saldo = round(saldo + linha["resultado"], 2)
    fecha = fecha and saldo == linha["saldo"]
ok("acumulado fecha mês a mês", fecha
   and dados["saldo_final"] == saldo)

sem = app.progressao_meses(1000.0, hoje=HOJE, meses=12,
                           config=CONFIG, lancamentos=LANC,
                           reservas=[], dividas=[],
                           incluir_variavel=False)
ok("sem cenário estimado: mesmo saldo",
   sem["saldo_final"] == dados["saldo_final"]
   and all(l["variavel"] == 0 for l in dados["meses"]))

# mês negativo alertado
config_pobre = dict(CONFIG, liquido_padrao=900.0,
                    adiantamento=400.0)
neg = app.progressao_meses(100.0, hoje=HOJE, meses=12,
                           config=config_pobre, lancamentos=LANC,
                           reservas=[], dividas=[])
ok("mês negativo detectado", neg["algum_negativo"]
   and any(l["negativo"] for l in neg["meses"]))

# dívida com vencimento entra no mês certo
divida = [{"credor": "Fatura cartão", "valor_atual": 500.0,
           "vencimento": "2027-02-10", "status": "aberta"}]
com_divida = app.progressao_meses(1000.0, hoje=HOJE, meses=12,
                                  config=CONFIG, lancamentos=LANC,
                                  reservas=[], dividas=divida)
# vencimento 10/02 é pago pelo salário de janeiro
jan = com_divida["meses"][1]
fev = com_divida["meses"][2]
ok("fatura entra no ciclo do salário que a paga",
   jan["mes"] == 1 and jan["dividas"] == 500.0
   and fev["dividas"] == 0.0)

# AppTest: Planejamento e Visão, dois temas, ocultar, clique
from streamlit.testing.v1 import AppTest  # noqa: E402

app.criar_tabelas_locais()
app.salvar_config({"liquido_padrao": 3000.0,
                   "adiantamento": 1200.0,
                   "recorrentes": CONFIG["recorrentes"]})
from datetime import datetime  # noqa: E402
app.salvar_saldos_bancos([{
    "indice": 0, "banco": "Banco Alfa", "banco_original": "",
    "item_hash": "a" * 16, "saldo_total": 1000.0,
    "saldos": [["Conta ····1111", 1000.0, "1" * 16, "BANK"]]}],
    quando=datetime(2026, 12, 28, 17, 5))


def abrir(secao, escuro=False, ocultar=False):
    at = AppTest.from_file(
        os.path.join(os.path.dirname(__file__), "..", "app.py"),
        default_timeout=60)
    # Fail-closed: credencial fictícia + sessão autenticada.
    at.secrets["APP_PASSWORD_HASH"] = "pbkdf2-sha256$100000$c2FsLWZpY3RpY2lvLTEyMw==$LCcODJhKM/P7EQU3wCt1q6MQXoTPJhccy2k8snC4Sc0="
    at.session_state["autenticado"] = True
    at.session_state["autenticado"] = True
    at.session_state["tema_escuro"] = escuro
    at.session_state["ocultar_valores"] = ocultar
    at.session_state["navegacao_principal"] = secao
    at.run()
    assert not at.exception, [str(e.value) for e in at.exception]
    return at


def textos(at):
    partes = [m.value for m in at.markdown]
    partes += [c.value for c in at.caption]
    partes += [f"{m.label} {m.value}" for m in at.metric]
    partes += [e.value for e in at.error]
    partes += [b.label for b in at.button]
    return "\n".join(str(p) for p in partes)


for escuro in (False, True):
    tema = "escuro" if escuro else "claro"
    at = abrir("Planejamento", escuro)
    texto = textos(at)
    ok(f"progressão no Planejamento ({tema})",
       "Progressão dos próximos meses" in texto
       and "mês atual" in texto
       and "Saldo em 12 meses" not in texto
       and "variável estimado" not in texto.lower())
    ok(f"sem texto explicativo ({tema})",
       "Reservado fora do cálculo" not in texto
       and "Recorrentes ativos entram" not in texto)
    botoes = [b for b in at.button
              if str(b.key or "").startswith(
                  "prog_planejamento_resumo_")]
    ok(f"resumo com meses clicáveis ({tema})", len(botoes) == 4)
    botoes[1].click().run()
    texto = textos(at)
    ok(f"clique abre detalhe do mês ({tema})",
       not at.exception and "Quanto entra" in texto
       and "Quanto vai sair" in texto
       and "Saldo acumulado" in texto)
    at = abrir("Início", escuro)
    texto = textos(at)
    ok(f"sem progressão nem atalho no Início ({tema})",
       "Projeções de gastos por mês" not in texto
       and "Abrir o Planejamento" not in texto)

at = abrir("Planejamento", ocultar=True)
import re  # noqa: E402
ok("ocultar valores não vaza na progressão",
   not [t for t in textos(at).splitlines()
        if re.search(r"R\$ \d", t)])

print(f"\n{TOTAL} verificações OK")
