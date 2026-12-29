# -*- coding: utf-8 -*-
"""Últimos valores: individuais primeiro, agregados depois.

Dados sintéticos, cópia isolada, AppTest claro/escuro e ocultar.
Rodar: python testes/test_ultimos_valores.py
"""

import os
import re
import shutil
import sys
import tempfile
from datetime import date, datetime, timedelta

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
hoje = date.today()

SALDOS = {
    "quando": "2026-12-28T17:05", "saldo_total": 0.0,
    "bancos": [
        {"indice": 0, "banco": "Banco Alfa", "banco_original": "",
         "item_hash": "a" * 16, "quando": "2026-12-28T17:05",
         "saldo_total": 0.0,
         "saldos": [
             ["Conta ····1111", 900.0, "1" * 16,
              "BANK/CHECKING_ACCOUNT"],
             ["Cartão ····2222", 300.0, "2" * 16,
              "CREDIT/CREDIT_CARD", 2000.0, 1700.0]]},
        {"indice": 1, "banco": "Banco Beta", "banco_original": "",
         "item_hash": "b" * 16, "quando": "2026-12-27T09:30",
         "saldo_total": 0.0,
         "saldos": [
             ["Conta ····3333", 1500.0, "3" * 16,
              "BANK/CHECKING_ACCOUNT"],
             ["Conta ····4444", -100.0, "4" * 16,
              "BANK/OVERDRAFT"],
             ["Garantia ····5555", 500.0, "5" * 16,
              "BANK/CHECKING_ACCOUNT"]]},
    ]}
CLASSIFICACOES = {
    app.chave_conta("Banco Beta", "Conta ····4444"): {
        "classe": "cheque_especial", "motivo": "",
        "banco": "Banco Beta", "rotulo": "Conta ····4444",
        "hash": "4" * 16, "em_dividas": True},
    app.chave_conta("Banco Beta", "Garantia ····5555"): {
        "classe": "nao_livre", "motivo": "Conta de garantia",
        "banco": "Banco Beta", "rotulo": "Garantia ····5555",
        "hash": "5" * 16, "em_dividas": False},
    app.chave_conta("Banco Alfa", "Conta ····1111"): {
        "classe": "ignorar", "motivo": "",
        "banco": "Banco Alfa", "rotulo": "Conta ····1111",
        "hash": "1" * 16, "em_dividas": True},
}
# Alfa 1111 ignorada: dentro = 1500 - 100 = 1400; fora = 900+500+300
RESERVAS = [{"nome": "Reserva sintética", "valor": 400.0,
             "banco": "Banco Beta", "status": "ativa"}]

dados = app.ultimos_valores_disponiveis(
    SALDOS, CLASSIFICACOES, reservas=RESERVAS)
ok("individuais: dentro primeiro, maior valor primeiro",
   [c["rotulo"] for c in dados["individuais"][:2]]
   == ["Conta ····3333", "Conta ····4444"])
ok("fora depois, maior valor primeiro",
   [c["rotulo"] for c in dados["individuais"][2:]]
   == ["Conta ····1111", "Garantia ····5555", "Cartão ····2222"])
ok("individuais somam o agregado disponível",
   dados["agregados"]["disponivel"] == 1400.0
   and dados["fecha_disponivel"])
ok("fora do disponível separado com motivos",
   dados["agregados"]["fora_total"] == 1700.0
   and dados["fecha_fora"]
   and "Conta de garantia" in dados["agregados"]["motivos_fora"])
ok("reservado e livre fecham com os cartões",
   dados["agregados"]["reservado"] == 400.0
   and dados["agregados"]["livre"] == 1000.0
   and dados["fecha_livre"])
cartao = [c for c in dados["individuais"]
          if c["rotulo"].startswith("Cartão")][0]
ok("cartão/fatura rotulado e fora do disponível",
   "Cartão/fatura" in cartao["classe_rotulo"]
   and not cartao["entra_no_disponivel"]
   and cartao["limite"] == 2000.0)
cheque = [c for c in dados["individuais"]
          if c["classe"] == "cheque_especial"][0]
ok("cheque especial entra pelo saldo real",
   cheque["entra_no_disponivel"] and cheque["saldo"] == -100.0)
ok("data/hora da sincronização por conta",
   dados["individuais"][0]["quando"] == "2026-12-27T09:30"
   and app._formatar_quando("2026-12-27T09:30")
   == "27/12/2026 às 09:30"
   and app._formatar_quando("2026-12-27") == "27/12/2026"
   and app._formatar_quando(None) == "—")

so_beta = app.ultimos_valores_disponiveis(
    SALDOS, CLASSIFICACOES, reservas=RESERVAS,
    banco_filtro="Banco Beta")
ok("análise com banco específico: só contas dele",
   {c["banco"] for c in so_beta["individuais"]} == {"Banco Beta"}
   and so_beta["agregados"]["disponivel"] == 1400.0
   and so_beta["agregados"]["fora_total"] == 500.0)
ok("banco específico: livre continua global",
   so_beta["agregados"]["livre"] == 1000.0
   and so_beta["agregados"]["disponivel_global"] == 1400.0)
ok("sem saldos não inventa valor",
   not app.ultimos_valores_disponiveis(
       {"bancos": []}, {})["tem_saldos"])

# salvar preserva data/hora por banco ao mesclar
app.salvar_saldos_bancos([{
    "indice": 0, "banco": "Banco Alfa", "banco_original": "",
    "item_hash": "a" * 16, "saldo_total": 900.0,
    "saldos": [["Conta ····1111", 900.0, "1" * 16, "BANK"]]}],
    quando=datetime(2026, 12, 28, 17, 5))
app.salvar_saldos_bancos([{
    "indice": 1, "banco": "Banco Beta", "banco_original": "",
    "item_hash": "b" * 16, "saldo_total": 1400.0,
    "saldos": [["Conta ····3333", 1500.0, "3" * 16, "BANK"],
               ["Conta ····4444", -100.0, "4" * 16, "BANK"]]}],
    quando=datetime(2026, 12, 28, 18, 0))
guardados = {b["banco"]: b
             for b in app.carregar_saldos_bancos()["bancos"]}
ok("mescla preserva data/hora de cada banco",
   guardados["Banco Alfa"]["quando"] == "2026-12-28T17:05"
   and guardados["Banco Beta"]["quando"] == "2026-12-28T18:00")

# dados para AppTest
app.salvar_classificacao_conta(
    "Banco Beta", "Conta ····4444", "cheque_especial", "",
    "4" * 16)
app.salvar_reserva({"nome": "Reserva sintética", "valor": 400.0,
                    "banco": "Banco Beta",
                    "data_prevista": "2027-01-05"})
for i in range(3):
    d = (hoje - timedelta(days=30 * i)).isoformat()
    app.inserir_lancamento(
        d, "receita", "Salário e renda", "Salário sintético",
        2000.0, "Pix", 0, 1, origem_id=f"pluggy:uv{i}",
        banco="Banco Beta", conta="Conta ····3333")
    app.inserir_lancamento(
        d, "despesa", "Moradia", "Aluguel sintético", 800.0,
        "Pix", 0, 1, origem_id=f"pluggy:uvd{i}",
        banco="Banco Beta", conta="Conta ····3333")

# Pluggy fictício só para a seção Banco renderizar na cópia
os.makedirs(os.path.join(copia, ".streamlit"), exist_ok=True)
with open(os.path.join(copia, ".streamlit", "secrets.toml"),
          "w", encoding="utf-8") as arq:
    arq.write('PLUGGY_CLIENT_ID = "sintetico"\n'
              'PLUGGY_CLIENT_SECRET = "sintetico"\n'
              'PLUGGY_ITEM_IDS = "item-sintetico-1,'
              'item-sintetico-2"\n')

from streamlit.testing.v1 import AppTest  # noqa: E402

padrao_valor = re.compile(r"R\$ -?[\d.]+,\d{2}")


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
    # at.secrets substitui o secrets.toml da cópia: repetir a
    # Pluggy fictícia para a seção Banco renderizar igual.
    at.secrets["PLUGGY_CLIENT_ID"] = "sintetico"
    at.secrets["PLUGGY_CLIENT_SECRET"] = "sintetico"
    at.secrets["PLUGGY_ITEM_IDS"] = "item-sintetico-1,item-sintetico-2"
    at.session_state["autenticado"] = True
    at.session_state["tema_escuro"] = escuro
    at.session_state["ocultar_valores"] = ocultar
    at.session_state["navegacao_principal"] = secao
    at.run()
    return at


for escuro in (False, True):
    for secao in ("Início", "Banco", "Análise"):
        at = abrir(secao, escuro=escuro)
        rotulo = f"{secao} {'escuro' if escuro else 'claro'}"
        ok(f"sem exceção: {rotulo}", not at.exception)
        texto = "\n".join(textos(at))
        # AppTest agrupa por tipo de elemento, sem ordem do
        # documento: a ordem individuais→agregados é garantida
        # pela função pura (testada acima) e pelo código do painel.
        if secao == "Banco":
            ok(f"individuais e agregados na tela: {rotulo}",
               "Entram no disponível" in texto
               and "Agregados" in texto
               and "Conta ····3333" in texto
               and "Total disponível" in texto
               and "Saldo livre" in texto)
            ok(f"saldo mais recente rotulado: {rotulo}",
               "Últimos valores disponíveis" in texto)
        else:
            ok(f"painel só em Mais/Bancos: {rotulo}",
               "Últimos valores disponíveis" not in texto)
    at = abrir("Análise", escuro=escuro)
    texto = "\n".join(textos(at))
    ok(f"análise só com movimentação do período "
       f"{'escuro' if escuro else 'claro'}",
       "Movimentação no período" in texto
       and "Últimos valores disponíveis" not in texto)

for secao in ("Início", "Banco", "Análise"):
    at = abrir(secao, ocultar=True)
    ok(f"ocultar valores não vaza: {secao}",
       not at.exception
       and not [t for t in textos(at) if padrao_valor.search(t)])

# clique numa conta abre o detalhe com lançamentos e voltar
at = abrir("Banco")
botoes = [b for b in at.button
          if str(b.key or "").startswith("ultimos_banco_")]
ok("conta individual é clicável", bool(botoes))
botoes[0].click().run()
texto = "\n".join(textos(at))
ok("clique abre detalhe da conta com lançamentos",
   not at.exception
   and "Lançamentos desta conta" in texto
   and "Salário sintético" in texto
   and "Voltar para os últimos valores" in texto
   and "Esta conta é" in texto)

# análise com banco específico
at = abrir("Análise")
seletores = [s for s in at.selectbox if s.label == "Banco"]
ok("análise tem seletor de banco", bool(seletores))
seletores[0].set_value("Banco Beta").run()
texto = "\n".join(textos(at))
ok("análise banco específico filtra movimentação, sem repetir saldo",
   not at.exception
   and "Movimentação no período" in texto
   and "Ver últimos valores" not in texto
   and "Últimos valores disponíveis" not in texto)

print(f"\n{TOTAL} verificações OK")
