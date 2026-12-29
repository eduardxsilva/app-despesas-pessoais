# -*- coding: utf-8 -*-
"""Testes: seletor de banco com nome resolvido, nunca só
"Banco conectado N" sem pista.

Cenário do print do dono: saldos sincronizados sem instituição
utilizável (só o agregador) faziam o seletor da reserva mostrar
"Banco conectado 1, 2, 3, 4". Agora: nome personalizado vence,
instituição da sincronização/COMPE/nome da conta nomeia na
próxima sincronização, genérico mostra pista da conta (final
mascarado + tipo, sem valor) e caminho direto para renomear, e
renomear reflete nos seletores sem ressincronizar.
Dados fictícios, SQLite temporário, AppTest claro/escuro.
Rodar: python testes/test_nome_banco_seletores.py
"""

import json
import os
import sys
import tempfile
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

import app  # noqa: E402

PASTA_TEMP = tempfile.mkdtemp()
app.DB_PATH = os.path.join(PASTA_TEMP, "teste.db")
os.environ["DESPESAS_TESTE_DB"] = app.DB_PATH
app.USA_SUPABASE = False
app._CONFIG_CACHE.update(config=None, origem=None)
app._CLASSIFICACAO_CACHE.update(dados=None, origem=None)
app._NOMES_BANCOS_CACHE.update(dados=None, origem=None)
app.criar_tabelas_locais()

TOTAL = 0


def ok(nome, condicao):
    global TOTAL
    TOTAL += 1
    assert condicao, f"FALHOU: {nome}"
    print(f"ok {TOTAL:02d} - {nome}")


HOJE = date.today()

# ---- saldos já gravados sem instituição (só o agregador) ----
SALDOS = {"quando": HOJE.isoformat(), "saldo_total": 2500.0,
          "bancos": [
              {"indice": 0, "banco": "MeuPluggy",
               "banco_original": "MeuPluggy", "item_hash": "",
               "saldo_total": 1000.0,
               "saldos": [["Conta ····1111", 1000.0, "a" * 16,
                           "BANK/CHECKING_ACCOUNT"]]},
              {"indice": 1, "banco": "Banco conectado 2",
               "banco_original": "MeuPluggy", "item_hash": "",
               "saldo_total": 500.0,
               "saldos": [["Cartão ····2222", 500.0, "b" * 16,
                           "CREDIT/CREDIT_CARD"]]},
              {"indice": 2, "banco": "Banco da API",
               "banco_original": "MeuPluggy", "item_hash": "",
               "saldo_total": 700.0,
               "saldos": [["Conta ····3333", 700.0, "c" * 16,
                           "BANK/SAVINGS_ACCOUNT"]]},
              {"indice": 3, "banco": "Banco da API",
               "banco_original": "MeuPluggy", "item_hash": "",
               "saldo_total": 300.0,
               "saldos": [["Conta ····4444", 300.0, "d" * 16,
                           "BANK/CHECKING_ACCOUNT"]]},
          ]}
conn = app.conectar()
conn.execute(
    "INSERT INTO meta (chave, valor) VALUES ('saldos_bancos', ?)",
    (json.dumps(SALDOS),))
conn.commit()
conn.close()
app.salvar_reserva({"nome": "Reserva fictícia", "valor": 100.0,
                    "banco": "Banco conectado 1",
                    "data_prevista": None, "observacao": "",
                    "status": "ativa"})
app.inserir_lancamento(HOJE.isoformat(), "despesa", "Alimentação",
                       "Mercado fictício", 50.0, "Pix", 0, 1,
                       origem_id="pluggy:seed-generico",
                       banco="Banco conectado 1",
                       conta="Conta ····1111")
app.inserir_lancamento(HOJE.isoformat(), "despesa", "Alimentação",
                       "Padaria fictícia", 30.0, "Pix", 0, 1,
                       origem_id="pluggy:seed-api",
                       banco="Banco da API", conta="Conta ····3333")

# ---- seletor: genérico com pista, instituição limpa ----
opcoes = app.opcoes_bancos_conhecidos()
ok("quatro conexões viram quatro opções", len(opcoes) == 4)
ok("genérico mostra pista da conta, sem valor",
   opcoes[0]["generico"]
   and opcoes[0]["rotulo"]
   == "Banco conectado 1 · Conta ····1111 (conta corrente)"
   and "1000" not in opcoes[0]["rotulo"]
   and "1.000" not in opcoes[0]["rotulo"])
ok("genérico cartão mostra tipo cartão de crédito",
   opcoes[1]["rotulo"]
   == "Banco conectado 2 · Cartão ····2222 (cartão de crédito)")
ok("instituição da sincronização aparece limpa, com pista só "
   "para desambiguar repetida",
   opcoes[2]["valor"] == "Banco da API"
   and not opcoes[2]["generico"]
   and "····3333" in opcoes[2]["rotulo"]
   and "····4444" in opcoes[3]["rotulo"])
ok("bancos_sem_nome lista só os genéricos",
   [o["indice"] for o in app.bancos_sem_nome()] == [0, 1])
rotulos = app.rotulos_filtro_bancos(
    ["Banco conectado 1", "Banco da API"],
    app.listar_lancamentos())
ok("filtro por banco usa nome resolvido + pista",
   rotulos["Banco conectado 1"].startswith("Banco conectado 1 ·")
   and "····1111" in rotulos["Banco conectado 1"]
   and rotulos["Banco da API"].startswith("Banco da API"))

# ---- instituição pelo nome da conta (sem COMPE) ----
ok("nome do cartão identifica a instituição",
   app._nome_banco_por_contas(
       [{"name": "Itau Uniclass Mastercard Platinum",
         "type": "CREDIT"}]) == "Itaú")
ok("instituição de pagamento pelo nome da conta",
   app._nome_banco_por_contas(
       [{"name": "Conta RecargaPay", "type": "BANK"}])
   == "RecargaPay")
ok("nome de conta ambíguo não inventa instituição",
   app._nome_banco_por_contas([
       {"name": "Conta Nubank"}, {"name": "Cartão Itaú"}]) == "")
ok("COMPE novo no mapa identifica",
   app._nome_banco_por_contas(
       [{"bankData": {"transferNumber": "623/0001/12345-6"}}])
   == "Pan")


def _buscar_agregador(metodo, caminho, api_key=None):
    return {"connector": {"name": "MeuPluggy"}}


nome, _o = app._nome_instituicao(
    _buscar_agregador, "chave", "item-11111111",
    contas=[{"name": "Conta RecargaPay", "type": "BANK",
             "bankData": {"transferNumber": "999/0001/1"}}],
    indice=5)
ok("próxima sincronização nomeia pelo nome da conta",
   nome == "RecargaPay")

# ---- renomear reflete no seletor sem ressincronizar ----
app.renomear_banco(0, "Banco do Dono")
opcoes = app.opcoes_bancos_conhecidos()
ok("seletor de reserva mostra o nome personalizado",
   opcoes[0]["valor"] == "Banco do Dono"
   and opcoes[0]["rotulo"] == "Banco do Dono"
   and not opcoes[0]["generico"])
reservas, _ = app.listar_reservas()
ok("reserva gravada com genérico mostra o nome novo",
   reservas[0]["banco"] == "Banco do Dono")
lancamentos = app.listar_lancamentos()
ok("lançamento gravado com genérico mostra o nome novo",
   any(l["banco"] == "Banco do Dono" for l in lancamentos))
ok("só resta um banco sem nome",
   [o["indice"] for o in app.bancos_sem_nome()] == [1])

# renomear sobre instituição: registros antigos acompanham
app.renomear_banco(2, "Meu Banco")
lancamentos = app.listar_lancamentos()
ok("lançamento da instituição antiga mostra o nome do dono",
   any(l["banco"] == "Meu Banco" for l in lancamentos))
opcoes = app.opcoes_bancos_conhecidos()
ok("seletor mostra nome do dono sobre a instituição",
   opcoes[2]["valor"] == "Meu Banco")

# ---- AppTest: Reservas com pista + botão; clique leva ao Banco ----
from streamlit.testing.v1 import AppTest  # noqa: E402

CODIGO_APP = """
import os, sys
sys.path.insert(0, os.environ["DESPESAS_TESTE_PASTA"])
import app
app.DB_PATH = os.environ["DESPESAS_TESTE_DB"]
app.USA_SUPABASE = False
app._CONFIG_CACHE.update(config=None, origem=None)
app._CLASSIFICACAO_CACHE.update(dados=None, origem=None)
app._NOMES_BANCOS_CACHE.update(dados=None, origem=None)
app.pluggy_configurado = lambda: True
app.pluggy_item_ids = lambda: ["item-00000001", "item-00000002",
                               "item-00000003", "item-00000004"]
app.main()
"""
os.environ["DESPESAS_TESTE_PASTA"] = os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))


def _rodar(secao, escuro=False, ocultar=False):
    at = AppTest.from_string(CODIGO_APP, default_timeout=60)
    # Fail-closed: credencial fictícia + sessão autenticada.
    at.secrets["APP_PASSWORD_HASH"] = "pbkdf2-sha256$100000$c2FsLWZpY3RpY2lvLTEyMw==$LCcODJhKM/P7EQU3wCt1q6MQXoTPJhccy2k8snC4Sc0="
    at.session_state["autenticado"] = True
    at.session_state["navegacao_principal"] = secao
    at.session_state["tema_escuro"] = escuro
    at.session_state["ocultar_valores"] = ocultar
    at.run()
    assert not at.exception, [str(e.value) for e in at.exception]
    return at


def _texto(at):
    partes = [m.value for m in at.markdown]
    partes += [c.value for c in at.caption]
    partes += [w.value for w in at.warning]
    partes += [str(sb.label) for sb in at.selectbox]
    partes += [str(b.label) for b in at.button]
    return "\n".join(str(p) for p in partes)


def _opcoes_selectbox(at, rotulo):
    # formulário de nova reserva é preguiçoso: abre antes
    if not any(sb.label == rotulo for sb in at.selectbox):
        for botao in at.button:
            if botao.key == "painel_nova_reserva":
                botao.click().run()
                break
    for sb in at.selectbox:
        if sb.label == rotulo:
            return list(sb.options)
    raise AssertionError(f"selectbox {rotulo} não encontrado")


for escuro in (False, True):
    tema = "escuro" if escuro else "claro"
    at = _rodar("Reservas", escuro)
    opcoes_tela = _opcoes_selectbox(at, "Onde está guardado")
    ok(f"seletor da reserva com nome e pista ({tema})",
       "Banco do Dono" in opcoes_tela
       and any("Banco conectado 2" in o and "····2222" in o
               and "cartão de crédito" in o
               for o in opcoes_tela)
       and "MeuPluggy" not in " ".join(opcoes_tela))
    ok(f"aviso com caminho para nomear ({tema})",
       "Banco ainda sem nome" in _texto(at)
       and any(b.key == "nomear_bancos_reservas"
               for b in at.button))
    at = _rodar("Análise", escuro)
    opcoes_filtro = _opcoes_selectbox(at, "Banco")
    ok(f"filtro da Análise com nome resolvido ({tema})",
       "Banco do Dono" in opcoes_filtro
       and "Meu Banco" in opcoes_filtro)

# ocultar valores: pista sem valor continua, saldo não vaza
at = _rodar("Reservas", ocultar=True)
opcoes_tela = _opcoes_selectbox(at, "Onde está guardado")
ok("ocultar valores mantém pista sem mostrar saldo",
   any("····2222" in o for o in opcoes_tela)
   and not any("500" in o for o in opcoes_tela))

# botão leva direto para a aba Banco (renomear)
at = _rodar("Reservas")
for botao in at.button:
    if botao.key == "nomear_bancos_reservas":
        botao.click().run()
        break
else:
    raise AssertionError("botão nomear_bancos_reservas ausente")
ok("clique abre Mais/Bancos sem exceção",
   not at.exception
   and at.session_state["navegacao_principal"] == "Mais"
   and at.session_state["sub_mais"] == "Bancos"
   and ("Nome deste banco" in _texto(at)
        or "Bancos — Open Finance" in _texto(at)
        or any("Nome deste banco" in str(e.label)
               for e in at.expander)))

print(f"\n{TOTAL} verificações OK")
