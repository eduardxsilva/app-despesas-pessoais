# -*- coding: utf-8 -*-
"""Auditoria de usabilidade 2026-12-28: testes de regressão.

Dados sintéticos, cópia isolada do app, AppTest nas 9 seções nos
temas claro/escuro, com e sem ocultar valores.
Rodar: python testes/test_usabilidade.py
"""

import os
import re
import shutil
import sys
import tempfile
from datetime import date, timedelta

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RAIZ)

TOTAL = 0


def ok(nome, condicao):
    global TOTAL
    TOTAL += 1
    assert condicao, f"FALHOU: {nome}"
    print(f"ok {TOTAL:02d} - {nome}")


codigo = open(os.path.join(RAIZ, "app.py"), encoding="utf-8").read()

# ---- regressões de código ----
ok("recorrentes usa enumerate (sem NameError indice_rec)",
   "for indice_rec, rec in enumerate(listar_recorrentes())" in codigo)
ok("seletor de ano não está preso em 2026-2030",
   "range(2026, 2031)" not in codigo
   and "hoje.year - 6" in codigo)
ok("busca global não filtra Banco/Dados",
   "aba_banco(lancamentos_completos)" in codigo
   and "aba_dados(lancamentos_completos)" in codigo)
ok("reauth de restaurar/purgar arma estado (sem beco)",
   "confirmar_restaurar_backup" in codigo
   and "confirmar_purgar_" in codigo)
ok("excluir meta pede confirmação e tem lixeira",
   "confirmar_excluir_meta_" in codigo
   and "Lixeira de metas" in codigo
   and "def restaurar_meta" in codigo)
ok("apagar regra pede confirmação",
   "confirmar_apagar_regra_" in codigo)
ok("login é formulário (Enter entra)",
   'st.form("form_login")' in codigo)
ok("drilldown fecha ao trocar período/banco",
   "drilldown_assinatura" in codigo)
ok("importação CSV extraída (erro não aborta a seção)",
   "def _importar_csv_texto" in codigo)
ok("formulários de reserva/meta com chaves únicas",
   'key=f"{prefixo}_nome"' in codigo
   and 'key=f"{chave_meta}_nome"' in codigo)
ok("CSS: toque 48px em form-submit/inputs/toggle",
   "stFormSubmitButton" in codigo
   and 'div[data-testid="stToggle"] label' in codigo)
ok("CSS: colunas empilham no celular",
   # Layout iPhone 13: grade de no máximo 2 colunas em 390px,
   # substituindo o flex mínimo de 140px da auditoria anterior.
   "flex:1 1 calc(50% - 6px) !important" in codigo)
ok("sem nome técnico de ícone nem emoji no código",
   ":material/" not in codigo)
ok("terminologia: seção, não aba, nos textos",
   "na seção Banco" in codigo and "na aba Banco" not in codigo)

# ---- AppTest: 9 seções x temas x ocultar ----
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
app.salvar_config({
    "liquido_padrao": 3000.0, "vr_mensal": 500.0,
    "adiantamento": 800.0, "tesouro_mensal": 100.0,
    "tesouro_inicio": "2027-02",
    "categorias": {"Alimentação": 600.0, "Moradia": 900.0},
    "recorrentes": [{"nome": "Aluguel sintético",
                     "categoria": "Moradia", "valor": 900.0, "dia": 5,
                     "tipo": "despesa", "pagamento": "Pix"}],
    "pontuais": [], "dividas_iniciais": []})
app._CONFIG_CACHE.update(config=None, origem=None)
app.inserir_lancamento(hoje.replace(day=1).isoformat(), "receita",
                       "Salário e renda", "Salário sintético", 3000.0,
                       "Pix", 0, 1)
app.inserir_lancamento(hoje.isoformat(), "despesa", "Moradia",
                       "Aluguel sintético", 900.0, "Pix", 1, 0)
for i in range(6):
    d = (hoje - timedelta(days=30 * i)).isoformat()
    app.inserir_lancamento(d, "despesa", "Pix e transferências",
                           "Pix enviado para Pessoa Sintética",
                           100.0 + i, "Pix", 0, 1,
                           origem_id=f"pluggy:sint{i}",
                           banco="Banco Sintético",
                           conta="Conta ····1234")
    app.inserir_lancamento(d, "despesa", "Alimentação",
                           "Mercado Sintético", 250.0, "Débito", 0, 1,
                           origem_id=f"pluggy:merc{i}",
                           banco="Banco Sintético",
                           conta="Conta ····1234")
app.salvar_reserva({"nome": "Reserva A", "valor": 400.0,
                    "banco": "Banco Sintético",
                    "data_prevista": "2027-01-05"})
app.salvar_reserva({"nome": "Reserva B", "valor": 150.0, "banco": ""})
app.salvar_meta({"nome": "Meta A", "valor_alvo": 2000.0,
                 "valor_acumulado": 500.0,
                 "contribuicao_mensal": 100.0, "prazo": None})
app.salvar_meta({"nome": "Meta B", "valor_alvo": 5000.0,
                 "valor_acumulado": 1000.0,
                 "contribuicao_mensal": 200.0, "prazo": None})
app.salvar_divida({"credor": "Credor Sintético",
                   "valor_original": 1000.0, "valor_atual": 800.0,
                   "status": "negativada", "data_negativacao": None,
                   "parcelas_total": 0, "parcelas_pagas": 0,
                   "valor_parcela": 0.0, "vencimento": None,
                   "observacao": ""})
app.salvar_saldos_bancos([{
    "indice": 0, "banco": "Banco Sintético", "banco_original": "",
    "item_hash": "abc123", "saldo_total": 1500.0,
    "saldos": [["Conta ····1234", 1500.0, "h1", "BANK"]]}])

# lixeira de metas: excluir e restaurar
meta_id = app.listar_metas()[0][0]["id"]
app.excluir_meta(meta_id)
ok("meta excluída sai da lista",
   all(m["id"] != meta_id for m in app.listar_metas()[0]))
ok("meta excluída aparece na lixeira",
   any(m["id"] == meta_id and m.get("excluido_em")
       for m in app.listar_metas(incluir_excluidas=True)[0]))
app.restaurar_meta(meta_id)
ok("meta restaurada volta",
   any(m["id"] == meta_id for m in app.listar_metas()[0]))

from streamlit.testing.v1 import AppTest  # noqa: E402

SECOES = ["Visão", "Lançamentos", "Análise", "Planejamento", "Metas",
          "Reservas", "Dívidas", "Banco", "Dados"]
padrao_valor = re.compile(r"R\$ -?[\d.]+,\d{2}")


def textos(at):
    out = []
    for tipo in ("markdown", "caption", "metric", "info", "warning",
                 "error", "success", "text", "code"):
        for el in getattr(at, tipo, []) or []:
            for attr in ("value", "body", "label"):
                v = getattr(el, attr, None)
                if v:
                    out.append(str(v))
    out += [b.label or "" for b in at.button]
    return out


for escuro in (False, True):
    for ocultar in (False, True):
        for secao in SECOES:
            at = AppTest.from_file(os.path.join(copia, "app.py"),
                                   default_timeout=60)
            at.session_state["tema_escuro"] = escuro
            at.session_state["ocultar_valores"] = ocultar
            at.session_state["navegacao_principal"] = secao
            at.run()
            rotulo = (f"{secao} tema {'escuro' if escuro else 'claro'}"
                      f" {'ocultando' if ocultar else 'mostrando'}")
            ok(f"sem exceção: {rotulo}", not at.exception)
            if ocultar:
                vazamentos = [t for t in textos(at)
                              if padrao_valor.search(t)]
                ok(f"ocultar valores não vaza: {rotulo}",
                   not vazamentos)

# ---- cartão/limite nunca é saldo disponível (bug Mercado Pago) ----
saldos_cartao = {"quando": "2026-12-28", "saldo_total": 0.0,
                 "bancos": [{"indice": 0, "banco": "Banco Cartão",
                             "saldo_total": 5800.0,
                             "saldos": [
                                 ["Conta ····0927", 5800.0, "e" * 16,
                                  "CREDIT/CREDIT_CARD", 5800.0,
                                  5800.0],
                                 ["Conta ····1111", 200.0, "f" * 16,
                                  "BANK/CHECKING_ACCOUNT"]]}]}
resumo_cartao = app.resumo_saldos_bancos(saldos_cartao, {})
ok("limite/fatura de cartão fora do disponível",
   resumo_cartao["disponivel_total"] == 200.0
   and resumo_cartao["fora_total"] == 5800.0)
conta_cartao = resumo_cartao["por_banco"][0]["contas"][0]
ok("limite guardado separado do saldo",
   conta_cartao["limite"] == 5800.0
   and conta_cartao["limite_disponivel"] == 5800.0)
# Saldo igual ao limite com limite todo disponível é só o
# limite exibido como saldo: não vira dívida (correção
# posterior ao bug; fatura de verdade vira, ver
# test_destinos_cartoes.py).
ok("limite exibido como saldo não vira dívida",
   app.divida_automatica_da_conta(conta_cartao) is None)
ok("tipo ambíguo fora do disponível sem inventar dívida",
   app._padrao_classe_por_tipo("OTHER/UNKNOWN")[0] == "nao_livre"
   and app.divida_automatica_da_conta(
       {"banco": "B", "rotulo": "Conta", "saldo": 900.0,
        "classe": "nao_livre", "motivo": "Outro",
        "em_dividas": False, "padrao_por_tipo": True,
        "tipo_conta": "OTHER/UNKNOWN", "hash": ""}) is None)
ok("Mercado Livre é Compras, não Alimentação",
   app.classificar_descricao("Compra Mercado Livre")[0]
   == "Compras")
ok("busca mantém dígitos",
   app._normalizar_nome("99") == "99")
ok("CSV brasileiro normaliza",
   app._normalizar_linha_csv(
       {"data": "31/12/2026", "tipo": "Despesa",
        "valor": "1.234,56"}) == {"data": "2026-12-31",
                                  "tipo": "despesa",
                                  "valor": "1234.56"})
ok("backup inclui metas",
   "metas" in app.montar_backup())

print(f"\n{TOTAL} verificações OK")
