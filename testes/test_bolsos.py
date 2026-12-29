# -*- coding: utf-8 -*-
"""Dois bolsos: adiantamento até o corte, salário depois.

Dados sintéticos, cópia isolada, AppTest claro/escuro e ocultar.
Rodar: python testes/test_bolsos.py
"""

import os
import re
import shutil
import sys
import tempfile
from datetime import date, datetime

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOTAL = 0


def ok(nome, condicao):
    global TOTAL
    TOTAL += 1
    assert condicao, f"FALHOU: {nome}"
    print(f"ok {TOTAL:02d} - {nome}")


copia = tempfile.mkdtemp()
shutil.copy(os.path.join(RAIZ, "app.py"), copia)
if os.path.exists(os.path.join(RAIZ, "icone.png")):
    shutil.copy(os.path.join(RAIZ, "icone.png"), copia)
sys.path.insert(0, copia)
os.chdir(copia)
import app  # noqa: E402

app.USA_SUPABASE = False
app.criar_tabelas_locais()

# --- atribuição pelo corte -------------------------------------------
ok("dia 20 cai no adiantamento, dia 21 no salário",
   app.bolso_da_data(date(2027, 1, 20)) == "adiantamento"
   and app.bolso_da_data(date(2027, 1, 21)) == "salario"
   and app.bolso_da_data("2027-01-20") == "adiantamento")
ok("corte editável muda a atribuição",
   app.bolso_da_data(date(2027, 1, 18), corte=15) == "salario"
   and app.bolso_da_data(date(2027, 1, 15), corte=15)
   == "adiantamento")

# --- último dia útil e feriados --------------------------------------
ok("último dia útil pula fim de semana",
   app.ultimo_dia_util(2027, 1) == date(2027, 1, 29)
   and app.ultimo_dia_util(2027, 2) == date(2027, 2, 26))
ok("último dia útil pula feriado nacional",
   # 31/12/2026 é quinta, dia útil; 25/12/2026 é sexta feriado,
   # mas não é o último dia do mês.
   app.ultimo_dia_util(2026, 12) == date(2026, 12, 31)
   and date(2027, 12, 25) in app.feriados_nacionais(2027))
ok("feriados móveis pela Páscoa",
   date(2027, 3, 26) in app.feriados_nacionais(2027)
   and date(2027, 2, 9) in app.feriados_nacionais(2027)
   and date(2027, 5, 27) in app.feriados_nacionais(2027))

# --- configuração ------------------------------------------------------
cfg = app.validar_config({
    "liquido_padrao": 3000, "adiantamento": 1200,
    "recorrentes": [
        {"nome": "Conta A", "categoria": "Contas e serviços",
         "valor": 500, "dia": 20, "tipo": "despesa",
         "pagamento": "Pix"},
        {"nome": "Conta B", "categoria": "Contas e serviços",
         "valor": 700, "dia": 21, "tipo": "despesa",
         "pagamento": "Pix"}]})
ok("padrões dia 15 e corte 20 sem valor pessoal no código",
   cfg["dia_adiantamento"] == 15 and cfg["dia_corte_bolso"] == 20
   and app.CONFIG_PADRAO["adiantamento"] == 0.0)
cfg2 = app.validar_config({"dia_adiantamento": 10,
                           "dia_corte_bolso": 18})
ok("dias editáveis validados",
   cfg2["dia_adiantamento"] == 10 and cfg2["dia_corte_bolso"] == 18)
for invalido in ({"dia_corte_bolso": 32}, {"dia_adiantamento": 0},
                 {"dia_corte_bolso": "x"}):
    try:
        app.validar_config(invalido)
        raise AssertionError("deveria rejeitar")
    except ValueError:
        pass
ok("dia inválido rejeitado", True)

# --- ciclo: individuais, agregado, estouro ----------------------------
ciclo = app.ciclo_bolsos(
    2027, 1, config=cfg,
    lancamentos=[
        {"data": "2027-01-20", "tipo": "despesa",
         "descricao": "Conta A", "categoria": "Contas e serviços",
         "valor": 500, "pago": 1},
        {"data": "2027-01-25", "tipo": "despesa",
         "descricao": "Mercado", "categoria": "Alimentação",
         "valor": 200, "pago": 1},
        {"data": "2027-01-10", "tipo": "despesa",
         "descricao": "Pendente solto", "categoria": "Outros",
         "valor": 50, "pago": 0},
        {"data": "2027-01-10", "tipo": "receita",
         "descricao": "Receita", "categoria": "Salário e renda",
         "valor": 999, "pago": 1}],
    reservas=[{"nome": "Aluguel sintético", "valor": 800,
               "data_prevista": "2027-01-05", "status": "ativa"},
              {"nome": "Sem data", "valor": 100, "status": "ativa"}],
    dividas=[{"credor": "Cartão sintético", "valor_atual": 900,
              "valor_parcela": 300, "vencimento": "2027-01-28",
              "status": "em aberto"},
             {"credor": "Sem vencimento", "valor_atual": 400,
              "status": "negativada"}])
adi = ciclo["bolsos"]["adiantamento"]
sal = ciclo["bolsos"]["salario"]
ok("entra: adiantamento dia 15 e salário líquido menos ele",
   adi["entra"] == 1200 and adi["data_entrada"] == "2027-01-15"
   and sal["entra"] == 1800
   and sal["data_entrada"] == "2027-01-29")
ok("compromisso pago conta uma vez só, no já saiu",
   # pendente dia 10/01 pertence ao salário de dezembro
   adi["comprometido"] == 0 and adi["saiu"] == 500
   and [c["nome"] for c in adi["itens_ja_saiu"]] == ["Conta A"])
ok("reservado fora do cálculo, dívida depois do corte",
   not any(c["origem"] == "Reserva"
           for b in ciclo["bolsos"].values()
           for c in b["itens_comprometidos"])
   # reserva com uso 05/01 é do ciclo de dezembro; sem data fica
   and ciclo["total_reservado_fora_calculo"] == 100
   and {i["nome"] for i in ciclo["reservas_fora_calculo"]}
   == {"Sem data"}
   and any(c["origem"] == "Dívida"
           for c in sal["itens_comprometidos"]))
ok("reserva não estoura bolso: já foi paga",
   adi["sobra"] == 700 and not adi["estourado"]
   and sal["sobra"] == 600 and not sal["estourado"]
   and not ciclo["algum_estourado"])
ok("listas por bolso fecham com os totais",
   sum(c["valor"] for c in adi["itens_comprometidos"])
   == adi["comprometido"]
   and sum(c["valor"] for c in sal["itens_saiu"]) == sal["saiu"]
   and adi["fecha"] and sal["fecha"])
ok("agregado fecha com o líquido",
   ciclo["agregado"] == {"entra": 3000.0, "comprometido": 1000.0,
                         "saiu": 700.0, "sobra": 1300.0,
                         "receitas_recorrentes": 0.0,
                         "fecha": True})
ok("sem data fica fora, declarado, sem inventar bolso",
   {i["nome"] for i in ciclo["sem_data"]}
   == {"Sem vencimento"})

# virada de mês/ano e mês especial
cfg_especial = app.validar_config({
    "liquido_padrao": 3000, "adiantamento": 1200,
    "liquido_especial": {"2027-01": 3300}})
dez = app.ciclo_bolsos(2026, 12, config=cfg_especial)
jan = app.ciclo_bolsos(2027, 1, config=cfg_especial)
ok("virada de ano e líquido especial do mês",
   dez["liquido"] == 3000 and jan["liquido"] == 3300
   and jan["salario"] == 2100
   and dez["bolsos"]["salario"]["data_entrada"] == "2026-12-31")

ok("sem configuração não inventa número",
   not app.ciclo_bolsos(2027, 1, config=app.validar_config({}))
   ["configurado"])

# --- projeção ----------------------------------------------------------
proj = app.projecao_bolsos(meses=4, config=cfg,
                           hoje=date(2026, 12, 10))
ok("projeção atravessa a virada de ano por bolso",
   [(c["ano"], c["mes"]) for c in proj]
   == [(2026, 12), (2027, 1), (2027, 2), (2027, 3)]
   and all(c["bolsos"]["adiantamento"]["comprometido"] == 500
           and c["bolsos"]["salario"]["comprometido"] == 700
           for c in proj)
   and all(c["agregado"]["fecha"] for c in proj))

# --- AppTest ------------------------------------------------------------
app.salvar_config(cfg)
app.salvar_saldos_bancos([{
    "indice": 0, "banco": "Banco Alfa", "banco_original": "",
    "item_hash": "b" * 16, "saldo_total": 2000.0,
    "saldos": [["Conta ····1111", 2000.0, "3" * 16, "BANK"]]}],
    quando=datetime(2026, 12, 28, 17, 5))
app.salvar_reserva({"nome": "Aluguel sintético", "valor": 800.0,
                    "banco": "", "data_prevista": "2027-01-05"})
hoje = date.today()
app.inserir_lancamento(
    hoje.isoformat(), "despesa", "Alimentação", "Mercado sintético",
    123.0, "Pix", 0, 1, origem_id="pluggy:bolsos1")

from streamlit.testing.v1 import AppTest  # noqa: E402

padrao_valor = re.compile(r"R\\$ -?[\\d.]+,\\d{2}")


def textos(at):
    out = []
    for tipo in ("markdown", "caption", "metric", "info",
                 "warning", "error", "success", "text"):
        for el in getattr(at, tipo, []) or []:
            for attr in ("value", "body", "label"):
                v = getattr(el, attr, None)
                if v:
                    out.append(str(v))
    out += [b.label or "" for b in at.button]
    return out


def abrir(secao, escuro=False, ocultar=False):
    at = AppTest.from_file(os.path.join(copia, "app.py"),
                           default_timeout=60)
    # Fail-closed: credencial fictícia + sessão autenticada.
    at.secrets["APP_PASSWORD_HASH"] = "pbkdf2-sha256$100000$c2FsLWZpY3RpY2lvLTEyMw==$LCcODJhKM/P7EQU3wCt1q6MQXoTPJhccy2k8snC4Sc0="
    at.session_state["autenticado"] = True
    at.session_state["tema_escuro"] = escuro
    at.session_state["ocultar_valores"] = ocultar
    at.session_state["navegacao_principal"] = secao
    at.run()
    return at


for escuro in (False, True):
    for secao in ("Início", "Planejamento"):
        at = abrir(secao, escuro=escuro)
        rotulo = f"{secao} {'escuro' if escuro else 'claro'}"
        texto = "\n".join(textos(at))
        ok(f"sem exceção: {rotulo}", not at.exception)
        if secao == "Início":
            ok(f"sem bolsos nem atalho no Início: {rotulo}",
               "Dois bolsos: adiantamento e salário"
               not in texto)
        else:
            botao = next(b for b in at.button
                         if b.key == "painel_plan_bolsos")
            botao.click().run()
            texto = "\n".join(textos(at))
            ok(f"dois bolsos a um toque: {rotulo}",
               "Dois bolsos: adiantamento e salário" in texto
               and "Bolso Adiantamento" in texto
               and "Bolso Salário" in texto
               and "Agregado dos dois bolsos" in texto
               and "Ciclo atual" in texto
               and "Próximo ciclo" in texto)
    at = abrir("Planejamento", escuro=escuro)
    texto = "\n".join(textos(at))
    ok(f"projeções e balanço no planejamento "
       f"{'escuro' if escuro else 'claro'}",
       "Progressão dos próximos meses" in texto
       and "Projeção completa de 12 meses e balanço" in texto
       and texto.index("Progressão dos próximos meses")
       < texto.index("Dois bolsos: adiantamento e salário"))

for secao in ("Início", "Planejamento"):
    at = abrir(secao, ocultar=True)
    ok(f"ocultar valores não vaza: {secao}",
       not at.exception
       and not [t for t in textos(at) if padrao_valor.search(t)])

# clique num bolso abre a lista dele, com voltar
at = abrir("Planejamento")
next(b for b in at.button
     if b.key == "painel_plan_bolsos").click().run()
botoes = [b for b in at.button
          if (b.key or "").startswith("bolso_")
          and b.key.endswith("_adiantamento")]
ok("bolso é clicável", bool(botoes))
botoes[0].click().run()
texto = "\n".join(textos(at))
ok("clique abre compromissos do bolso com voltar",
   not at.exception
   and "Comprometido (ainda vai sair)" in texto
   and "sai do Bolso Adiantamento" in texto
   and "Voltar para os dois bolsos" in texto)

print(f"\n{TOTAL} verificações OK")
