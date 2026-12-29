# -*- coding: utf-8 -*-
"""Saldo projetado por janela de vencimento, com exceção.

Dados sintéticos, cópia isolada, AppTest claro/escuro e ocultar.
Rodar: python testes/test_saldo_projetado.py
"""

import os
import re
import shutil
import sys
import tempfile
from datetime import date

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

EXCECAO_JAN = [{
    "inicio": "2027-01-08", "fim": "2027-01-20",
    "inicio_desconto": "2027-01-08",
    "descricao": "janeiro sintético"}]

cfg = app.validar_config({
    "liquido_padrao": 3000, "adiantamento": 1200,
    "excecoes_desconto": EXCECAO_JAN,
    "recorrentes": [
        {"nome": "Conta dia dez", "categoria": "Contas e serviços",
         "valor": 100, "dia": 10, "tipo": "despesa",
         "pagamento": "Pix"},
        {"nome": "Conta dia dezoito",
         "categoria": "Contas e serviços",
         "valor": 200, "dia": 18, "tipo": "despesa",
         "pagamento": "Pix"},
        {"nome": "Conta dia vinte e cinco",
         "categoria": "Contas e serviços",
         "valor": 300, "dia": 25, "tipo": "despesa",
         "pagamento": "Pix"}]})
ok("padrão dia limite 16 e exceção validada, sem padrão pessoal",
   cfg["dia_limite_desconto_adiantamento"] == 16
   and cfg["excecoes_desconto"] == EXCECAO_JAN
   and app.CONFIG_PADRAO["excecoes_desconto"] == [])
for invalida in (
        {"dia_limite_desconto_adiantamento": 32},
        {"excecoes_desconto": [{"inicio": "2027-01-20",
                                "fim": "2027-01-08",
                                "inicio_desconto": "2027-01-08"}]},
        {"excecoes_desconto": [{"inicio": "x", "fim": "2027-01-08",
                                "inicio_desconto": "2027-01-08"}]}):
    try:
        app.validar_config(invalida)
        raise AssertionError("deveria rejeitar")
    except ValueError:
        pass
ok("parâmetro e exceção inválidos rejeitados", True)

# --- janelas gerais -----------------------------------------------------
sem_excecao = app.validar_config({})
ok("vencimento até dia 16 desconta desde a virada anterior",
   app.data_desconto_compromisso(date(2027, 1, 16), sem_excecao)[0]
   == date(2026, 12, 21)
   and app.data_desconto_compromisso(date(2027, 1, 10),
                                     sem_excecao)[0]
   == date(2026, 12, 21))
ok("vencimento 17 a 20 desconta quando o adiantamento entra",
   app.data_desconto_compromisso(date(2027, 1, 18), sem_excecao)[0]
   == date(2027, 1, 15))
ok("vencimento depois do dia 20 desconta na virada do salário",
   app.data_desconto_compromisso(date(2027, 1, 25), sem_excecao)[0]
   == date(2027, 1, 21)
   and app.data_desconto_compromisso(date(2026, 12, 25),
                                     sem_excecao)[0]
   == date(2026, 12, 21))
ok("exceção move o desconto para a data configurada",
   app.data_desconto_compromisso(date(2027, 1, 10), cfg)
   == (date(2027, 1, 8), "exceção configurada")
   and app.data_desconto_compromisso(date(2027, 1, 18), cfg)[0]
   == date(2027, 1, 8)
   and app.data_desconto_compromisso(date(2027, 1, 5), cfg)[0]
   == date(2026, 12, 21))

# --- hoje 28/12/2026, com a exceção de janeiro --------------------------
lancamentos = [
    {"data": "2027-01-05", "tipo": "despesa",
     "descricao": "Conta antes da exceção", "categoria": "Outros",
     "valor": 50, "pago": 0},
    {"data": "2027-01-10", "tipo": "despesa",
     "descricao": "Pendente da janela", "categoria": "Outros",
     "valor": 70, "pago": 0},
    {"data": "2026-12-25", "tipo": "despesa",
     "descricao": "Pendente depois do corte",
     "categoria": "Outros", "valor": 80, "pago": 0},
    {"data": "2027-01-07", "tipo": "despesa",
     "descricao": "Conta dia dez", "categoria": "Outros",
     "valor": 100, "pago": 1}]
reservas = [{"nome": "Reserva sintética", "valor": 800,
             "data_prevista": "2027-01-05", "status": "ativa"}]
dividas = [
    {"credor": "Negativo sintético", "valor_atual": 259,
     "vencimento": "2027-01-10", "status": "em aberto",
     "origem": "automatica", "tipo_automatica": "saldo_negativo"},
    {"credor": "Fatura sintética", "valor_atual": 400,
     "vencimento": "2027-01-10", "status": "em aberto",
     "origem": "automatica", "tipo_automatica": "fatura_cartao"},
    {"credor": "Manual sem data", "valor_atual": 90,
     "status": "negativada", "origem": "manual"}]
antes = app.saldo_projetado(
    1000, hoje=date(2026, 12, 28), config=cfg,
    lancamentos=lancamentos, reservas=reservas, dividas=dividas)
nomes_aplicados = {i["nome"] for i in antes["descontos_aplicados"]}
ok("28/12: só vencimento anterior a 08/01 e janela aberta descontam",
   nomes_aplicados == {"Conta antes da exceção",
                       "Pendente depois do corte"}
   and antes["total_descontado"] == 130
   and antes["saldo_projetado"] == 870 and antes["fecha"])
ok("28/12: próximo desconto é 08/01 com a faixa da exceção",
   antes["proximo_desconto"]["data"] == "2027-01-08"
   and antes["proximo_desconto"]["total"] == 670
   # salário de 31/12 (1800) entra antes do desconto de 08/01
   and antes["proximo_desconto"]["total_entradas_antes"] == 1800
   and antes["proximo_desconto"]["saldo_projetado_apos"] == 2000)
ok("sem dupla contagem: reserva, pago, saldo negativo, sem data",
   {i["nome"] for i in antes["excluidos"]} >= {
       "Reserva sintética", "Negativo sintético",
       "Manual sem data"}
   and "Conta dia dez" not in nomes_aplicados
   and all(i["valor"] != 800
           for i in antes["descontos_aplicados"]))
# A recorrente de 10/01 foi casada com o lançamento pago de
# 07/01; a fatura de 10/01 e o pendente de 10/01 entram em 08/01.
ok("linha do tempo agrupa por data de desconto",
   [g["data"] for g in antes["proximos_descontos"][:2]]
   == ["2027-01-08", "2027-01-21"])

# --- em 08/01/2027 a exceção abre ---------------------------------------
depois = app.saldo_projetado(
    1000, hoje=date(2027, 1, 8), config=cfg,
    lancamentos=lancamentos, reservas=reservas, dividas=dividas)
ok("08/01: vencimentos de 08 a 20/01 passam a descontar",
   depois["total_descontado"] == 800
   and depois["saldo_projetado"] == 200
   and depois["proximo_desconto"]["data"] == "2027-01-21"
   # 21/01: vencimento de 25/01 (300) + janela de fevereiro
   # até dia 16 (100); adiantamento de 15/01 entra antes
   and depois["proximo_desconto"]["total"] == 400
   and depois["proximo_desconto"]["saldo_projetado_apos"] == 1000)

# --- sem exceção, janeiro até 16 já descontaria em 28/12 ----------------
cfg_sem = app.validar_config({
    "recorrentes": cfg["recorrentes"]})
sem = app.saldo_projetado(
    1000, hoje=date(2026, 12, 28), config=cfg_sem,
    lancamentos=[], reservas=[], dividas=[])
ok("sem exceção: vencimento até 16 já desconta em 28/12",
   {i["nome"] for i in sem["descontos_aplicados"]}
   == {"Conta dia dez"}
   and sem["proximo_desconto"]["data"] == "2027-01-15")

# compromisso casado com reserva não desconta de novo
casado = app.saldo_projetado(
    1000, hoje=date(2026, 12, 28), config=cfg_sem,
    lancamentos=[{"data": "2027-01-05", "tipo": "despesa",
                  "descricao": "Aluguel sintético",
                  "categoria": "Moradia", "valor": 800,
                  "pago": 0}],
    reservas=[{"nome": "Aluguel sintético", "valor": 800,
               "data_prevista": "2027-01-05", "status": "ativa"}],
    dividas=[])
ok("compromisso coberto por reserva não desconta duas vezes",
   all(i["nome"] != "Aluguel sintético"
       for i in casado["descontos_aplicados"])
   and any("reserva" in i["motivo"]
           for i in casado["excluidos"]))

# --- AppTest --------------------------------------------------------------
app.salvar_config(cfg)
app.salvar_reserva({"nome": "Reserva sintética", "valor": 800.0,
                    "banco": "", "data_prevista": "2027-01-05"})
hoje = date.today()
app.inserir_lancamento(
    hoje.isoformat(), "despesa", "Alimentação",
    "Mercado sintético", 123.0, "Pix", 0, 1,
    origem_id="pluggy:projetado1")
app.salvar_saldos_bancos([{
    "indice": 0, "banco": "Banco Sintético", "banco_original": "",
    "item_hash": "a" * 16, "saldo_total": 2000.0,
    "saldos": [["Conta ····1234", 2000.0, "1" * 16, "BANK"]]}])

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
    at = abrir("Planejamento", escuro=escuro)
    texto = "\n".join(textos(at))
    rotulo = "escuro" if escuro else "claro"
    ok(f"sem exceção e projetado no Planejamento: {rotulo}",
       not at.exception
       and "Saldo projetado por janela de vencimento" in texto)
    at = abrir("Mais", escuro=escuro)
    at.session_state["sub_mais"] = "Dados"
    at.run()
    texto = "\n".join(textos(at))
    ok(f"parâmetros editáveis nos Dados: {rotulo}",
       not at.exception
       and "Configuração pessoal" in texto)

at = abrir("Planejamento", ocultar=True)
ok("ocultar valores não vaza no projetado",
   not at.exception
   and not [t for t in textos(at) if padrao_valor.search(t)])

at = abrir("Planejamento")
at.session_state["plan_projetado"] = True
at.run()
botoes = [b for b in at.button
          if "descontos já aplicados" in (b.label or "")]
ok("lista de descontos é clicável", bool(botoes))
botoes[0].click().run()
texto = "\n".join(textos(at))
ok("clique abre descontos e tratamentos sem dupla contagem",
   not at.exception
   and "Fora do desconto, e por quê" in texto
   and "já subtraída do saldo livre" in texto)

print(f"\n{TOTAL} verificações OK")
