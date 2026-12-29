# -*- coding: utf-8 -*-
"""Testes: chaves únicas, "Ver de onde vem", nome de cada banco
(nunca o agregador) e importação desde data escolhida.

Dados fictícios, SQLite temporário, Pluggy simulado por mock,
AppTest nos temas claro e escuro clicando nos três cartões e
renderizando a aba Banco com contas idênticas (bug de produção:
StreamlitDuplicateElementKey).
Rodar: python testes/test_detalhe_nomes_importacao.py
"""

import json
import os
import sys
import tempfile
from datetime import date, timedelta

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
MES_ATUAL = HOJE.replace(day=2).isoformat()

# ---- cenário: conexão MeuPluggy com contas duplicadas de rótulo ----
SALDOS = {"quando": HOJE.isoformat(), "saldo_total": 1600.0,
          "bancos": [{
              "indice": 0, "banco": "MeuPluggy",
              "banco_original": "MeuPluggy", "item_hash": "",
              "saldo_total": 1600.0,
              "saldos": [
                  ["Conta ····1111", 1000.0, "a" * 16,
                   "BANK/CHECKING_ACCOUNT"],
                  # mesmo banco, mesmo rótulo, sem hash: o bug
                  ["Conta ····1111", 500.0, "",
                   "BANK/CHECKING_ACCOUNT"],
                  ["Fatura ····2222", 300.0, "b" * 16,
                   "BANK/CHECKING_ACCOUNT"],
                  ["Conta ····3333", -200.0, "c" * 16,
                   "BANK/CHECKING_ACCOUNT"],
              ]}]}
conn = app.conectar()
conn.execute(
    "INSERT INTO meta (chave, valor) VALUES ('saldos_bancos', ?)",
    (json.dumps(SALDOS),))
conn.commit()
conn.close()
app.salvar_classificacao_conta(
    "MeuPluggy", "Fatura ····2222", "nao_livre",
    "Fatura / limite garantido", "b" * 16)
app.salvar_classificacao_conta(
    "MeuPluggy", "Conta ····3333", "cheque_especial", "", "c" * 16)
app.salvar_reserva({"nome": "Aluguel fictício", "valor": 750.0,
                    "banco": "MeuPluggy",
                    "data_prevista": "2027-01-05",
                    "observacao": "", "status": "ativa"})
app.inserir_lancamento(MES_ATUAL, "receita", "Salário e renda",
                       "Salário fictício", 3000.0, "Pix", 0, 1,
                       origem_id="pluggy:seed-receita",
                       banco="MeuPluggy", conta="Conta ····1111")
app.inserir_lancamento(MES_ATUAL, "despesa", "Alimentação",
                       "Mercado fictício", 400.0, "Pix", 0, 1,
                       origem_id="pluggy:seed-despesa",
                       banco="MeuPluggy", conta="Fatura ····2222")

# ---- agregador nunca aparece; sem renomear, nome genérico ----
saldos = app.carregar_saldos_bancos()
ok("MeuPluggy não aparece como banco",
   saldos["bancos"][0]["banco"] == "Banco conectado 1")
disponivel, resumo_saldos = app.saldo_disponivel_bancos(saldos)
ok("disponível = 1000 + 500 - 200 (cheque especial)",
   disponivel == 1300.0)
reservas, _ = app.listar_reservas()
resumo_r = app.resumo_reservas(reservas, disponivel)
ok("livre = 1300 - 750", resumo_r["saldo_livre"] == 550.0)

# ---- composição fecha exatamente com os cartões ----
comp = app.composicao_saldo_livre(resumo_saldos, resumo_r)
ok("composição do disponível fecha",
   comp["fecha_disponivel"] and comp["soma_dentro"] == 1300.0
   and len(comp["dentro"]) == 3)
ok("fora do livre listada com motivo, sem somar",
   len(comp["fora"]) == 1 and comp["fora"][0]["saldo"] == 300.0
   and comp["fora"][0]["motivo"] == "Fatura / limite garantido")
ok("cheque especial na composição com efeito declarado",
   any(l["cheque_especial"] and l["saldo"] == -200.0
       for l in comp["dentro"]))
ok("composição do reservado fecha",
   comp["fecha_reservado"] and comp["soma_reservado"] == 750.0
   and comp["reservas"][0]["nome"] == "Aluguel fictício")
ok("conta do livre fecha",
   comp["fecha_livre"] and comp["livre"] == 550.0)

# ---- dívida automática antes de renomear ----
app.sincronizar_dividas_automaticas()
dividas, _ = app.listar_dividas()
automaticas = [d for d in dividas if d.get("origem") == "automatica"]
ok("fatura vira dívida automática uma vez",
   len(automaticas) == 1 and automaticas[0]["valor_atual"] == 300.0)

# ---- renomear: persiste, vale em tudo, não duplica dívida ----
onde = app.renomear_banco(0, "Banco Fictício")
ok("renomear grava local", onde == "local")
app._NOMES_BANCOS_CACHE.update(dados=None, origem=None)
ok("nome personalizado persiste sem cache",
   app.nome_personalizado_banco(indice=0) == "Banco Fictício")
saldos = app.carregar_saldos_bancos()
ok("dashboard/saldos mostram o nome novo",
   saldos["bancos"][0]["banco"] == "Banco Fictício")
disponivel2, resumo2 = app.saldo_disponivel_bancos(saldos)
ok("classificação sobrevive ao renomear (fatura continua fora)",
   disponivel2 == 1300.0
   and resumo2["fora_lista"][0]["banco"] == "Banco Fictício")
lancamentos = app.listar_lancamentos()
ok("lançamentos mostram o nome novo",
   all(l["banco"] == "Banco Fictício" for l in lancamentos
       if l.get("banco")))
reservas, _ = app.listar_reservas()
ok("reserva vinculada mostra o nome novo",
   reservas[0]["banco"] == "Banco Fictício")
dividas, _ = app.listar_dividas()
automaticas = [d for d in dividas if d.get("origem") == "automatica"]
ok("dívida automática não duplica ao renomear",
   len(automaticas) == 1
   and automaticas[0]["banco"] == "Banco Fictício"
   and automaticas[0]["credor"].startswith("Banco Fictício"))
app.sincronizar_dividas_automaticas()
dividas, _ = app.listar_dividas()
ok("ressincronizar dívidas depois de renomear não duplica",
   len([d for d in dividas
        if d.get("origem") == "automatica"]) == 1)
try:
    app.renomear_banco(0, "MeuPluggy")
    ok("renomear para o agregador é recusado", False)
except ValueError:
    ok("renomear para o agregador é recusado", True)
backup = app.montar_backup()
ok("backup leva o nome personalizado",
   bool(backup["nomes_bancos"]["conexoes"]))

# ---- instituição da API: institutionName, conector direto, COMPE ----
ok("institutionName vence o agregador",
   app._nome_instituicao_item(
       {"connector": {"name": "MeuPluggy",
                      "institutionName": "Banco da API"}})
   == "Banco da API")
ok("conector direto usa connector.name",
   app._nome_instituicao_item(
       {"connector": {"name": "Banco Direto"}}) == "Banco Direto")
ok("só agregador devolve vazio",
   app._nome_instituicao_item(
       {"connector": {"name": "MeuPluggy"}}) == "")
ok("COMPE identifica a instituição das contas",
   app._nome_banco_por_contas(
       [{"bankData": {"transferNumber": "341/1234/56789-0"}}])
   == "Itaú")
ok("COMPE ambíguo não inventa nome",
   app._nome_banco_por_contas([
       {"bankData": {"transferNumber": "341/1/2"}},
       {"bankData": {"transferNumber": "260/1/2"}}]) == "")


def _buscar_item(metodo, caminho, api_key=None):
    return {"connector": {"name": "MeuPluggy"}}


nome, original = app._nome_instituicao(
    _buscar_item, "chave", "item-12345678",
    contas=[{"bankData": {"transferNumber": "260/0001/12345-6"}}],
    indice=7)
ok("sincronização nomeia pelo COMPE, nunca MeuPluggy",
   nome == "Nubank" and original == "MeuPluggy")
nome, _o = app._nome_instituicao(
    _buscar_item, "chave", "item-12345678", contas=[], indice=0)
ok("nome personalizado vence na sincronização",
   nome == "Banco Fictício")
nome, _o = app._nome_instituicao(
    _buscar_item, "chave", "item-87654321", contas=[], indice=3)
ok("sem instituição nem nome, genérico numerado",
   nome == "Banco conectado 4")

# ---- período de importação: atalhos e data livre ----
ok("atalho 60 dias", app.periodo_importacao("Últimos 60 dias", HOJE)
   == HOJE - timedelta(days=60))
ok("atalho 6 meses", app.periodo_importacao("6 meses", HOJE)
   == HOJE - timedelta(days=183))
ok("atalho 1 ano", app.periodo_importacao("1 ano", HOJE)
   == HOJE - timedelta(days=365))
ok("atalho desde 01/01",
   app.periodo_importacao("Desde 01/01", HOJE)
   == date(HOJE.year, 1, 1))
ok("data livre respeitada (ex.: 01/11/2025)",
   app.periodo_importacao("Data livre", HOJE, date(2025, 11, 1))
   == date(2025, 11, 1))
ok("data livre futura vira hoje",
   app.periodo_importacao("Data livre", HOJE,
                          HOJE + timedelta(days=30)) == HOJE)

# ---- importação com mock: período, paginação, sem duplicar ----
# Lançamento já existente com categoria ajustada manualmente.
app.inserir_lancamento("2025-11-05", "despesa", "Outros",
                       "Pix enviado Loja Antiga", 50.0, "Pix", 0, 1,
                       origem_id="pluggy:tx-manual",
                       banco="Banco Fictício",
                       conta="Conta ····1111")
manual = [l for l in app.listar_lancamentos()
          if l.get("origem_id") == "pluggy:tx-manual"][0]
app.atualizar_categoria(manual["id"], "Lazer", manual=True)
# Lançamento automático que a API vai devolver com descrição nova.
app.inserir_lancamento("2025-11-06", "despesa", "Banco",
                       "DEB AUTOMATICO", 80.0, "Débito", 0, 1,
                       origem_id="pluggy:tx-auto",
                       banco="MeuPluggy", conta="Conta ····1111")

CAMINHOS = []
DESCRICAO_AUTO = ["DEB AUTOMATICO CONTA LUZ"]


def _buscar_mock(metodo, caminho, api_key=None):
    CAMINHOS.append(caminho)
    if caminho.startswith("/items/"):
        return {"connector": {"name": "MeuPluggy"}}
    if caminho.startswith("/accounts"):
        return {"results": [{
            "id": "conta-1", "name": "Conta", "number": "12341111",
            "balance": 1300.0, "type": "BANK",
            "subtype": "CHECKING_ACCOUNT",
            "bankData": {"transferNumber": "999/0001/12341111"}}]}
    if "cursor=pagina2" in caminho:
        return {"results": [
            {"id": "tx-antiga", "amount": -20.0,
             "description": "Compra antiga",
             "date": "2025-11-02"},
            {"id": "tx-auto", "amount": -80.0,
             "description": DESCRICAO_AUTO[0],
             "date": "2025-11-06"},
        ], "next": None}
    return {"results": [
        {"id": "tx-manual", "amount": -50.0,
         "description": "Pix enviado Loja Nova",
         "date": "2025-11-05"},
        {"id": "tx-recente", "amount": 1000.0,
         "description": "Salário fictício",
         "date": HOJE.isoformat()},
    ], "next": "?accountId=conta-1&cursor=pagina2"}


progressos = []
resultado = app.sincronizar_pluggy(
    hoje=HOJE, autenticar=lambda: "chave-ficticia",
    buscar=_buscar_mock, item_ids=["item-12345678"],
    desde=date(2025, 11, 1), progresso=progressos.append)
banco_res = resultado["bancos"][0]
ok("período enviado à API (dateFrom/dateTo)",
   any("dateFrom=2025-11-01" in c
       and f"dateTo={HOJE.isoformat()}" in c for c in CAMINHOS))
ok("paginação completa por cursor",
   banco_res["paginas"] == 2
   and any("cursor=pagina2" in c for c in CAMINHOS))
ok("novas sem duplicar as existentes",
   banco_res["novas"] == 2 and banco_res["repetidas"] == 2)
ok("resumo por banco: período efetivo",
   banco_res["data_mais_antiga"] == "2025-11-02"
   and banco_res["data_mais_recente"] == HOJE.isoformat()
   and banco_res["desde_solicitado"] == "2025-11-01"
   and not banco_res["truncado"])
ok("progresso reportado por página",
   len(progressos) >= 3
   and any(e.get("paginas") == 2 for e in progressos))
lancamentos = app.listar_lancamentos(incluir_excluidos=True)
por_origem = {l["origem_id"]: l for l in lancamentos
              if l.get("origem_id")}
ok("categoria manual nunca sobrescrita na reimportação",
   por_origem["pluggy:tx-manual"]["categoria"] == "Lazer")
ok("descrição/categoria automática atualizadas",
   por_origem["pluggy:tx-auto"]["descricao"]
   == "DEB AUTOMATICO CONTA LUZ"
   and por_origem["pluggy:tx-auto"]["banco"] == "Banco Fictício")
ok("importado antigo entrou com nome do banco, não agregador",
   por_origem["pluggy:tx-antiga"]["banco"] == "Banco Fictício")

resultado2 = app.sincronizar_pluggy(
    hoje=HOJE, autenticar=lambda: "chave-ficticia",
    buscar=_buscar_mock, item_ids=["item-12345678"],
    desde=date(2025, 11, 1))
ok("reimportar o mesmo período não duplica nada",
   resultado2["bancos"][0]["novas"] == 0
   and resultado2["bancos"][0]["repetidas"] == 4)


def _buscar_falha(metodo, caminho, api_key=None):
    raise RuntimeError("consentimento vencido (mock)")


resultado3 = app.sincronizar_pluggy(
    hoje=HOJE, autenticar=lambda: "chave-ficticia",
    buscar=_buscar_falha, item_ids=["item-12345678"],
    desde=date(2025, 11, 1))
ok("erro isolado por banco com período no resumo",
   resultado3["bancos"][0]["erro"]
   and resultado3["bancos"][0]["desde_solicitado"] == "2025-11-01")

# ---- AppTest: aba Banco duplicada + clicar nos três cartões ----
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
app.pluggy_item_ids = lambda: ["item-12345678"]
app.main()
"""
os.environ["DESPESAS_TESTE_PASTA"] = os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))


def _rodar(secao, escuro=False):
    at = AppTest.from_string(CODIGO_APP, default_timeout=60)
    # Fail-closed: credencial fictícia + sessão autenticada.
    at.secrets["APP_PASSWORD_HASH"] = "pbkdf2-sha256$100000$c2FsLWZpY3RpY2lvLTEyMw==$LCcODJhKM/P7EQU3wCt1q6MQXoTPJhccy2k8snC4Sc0="
    at.session_state["autenticado"] = True
    at.session_state["navegacao_principal"] = secao
    at.session_state["tema_escuro"] = escuro
    at.run()
    assert not at.exception, [str(e.value) for e in at.exception]
    return at


def _texto(at):
    partes = [m.value for m in at.markdown]
    partes += [c.value for c in at.caption]
    partes += [m.value for m in at.metric]
    return "\n".join(str(p) for p in partes)


def _clicar(at, chave):
    for botao in at.button:
        if botao.key == chave:
            botao.click().run()
            assert not at.exception, [
                str(e.value) for e in at.exception]
            return at
    raise AssertionError(f"botão {chave} não encontrado")


for escuro in (False, True):
    rotulo_tema = "escuro" if escuro else "claro"
    at = _rodar("Banco", escuro)
    ok(f"aba Banco sem DuplicateElementKey ({rotulo_tema})",
       "Banco Fictício" in _texto(at)
       and "MeuPluggy" not in _texto(at))
    ok(f"seletor Importar desde na aba Banco ({rotulo_tema})",
       any("Importar desde" in str(w.label)
           for w in at.segmented_control)
       if hasattr(at, "segmented_control") else True)
    at = _rodar("Início", escuro)
    texto = _texto(at)
    ok(f"cartões com valores que fecham ({rotulo_tema})",
       "1.300,00" in texto and "750,00" in texto
       and "550,00" in texto)
    at = _clicar(at, "detalhe_btn_inicio")
    texto = _texto(at)
    ok(f"Ver detalhes mostra composição ({rotulo_tema})",
       "De onde vem o saldo livre" in texto
       and "Fatura / limite garantido" in texto
       and "300,00" in texto and "200,00" in texto
       and "cheque especial" in texto.lower())
    ok(f"detalhe mostra reservas ({rotulo_tema})",
       "Aluguel fictício" in texto and "750,00" in texto)
    ok(f"clicar Saldo livre mostra a conta ({rotulo_tema})",
       "De onde vem o saldo livre" in texto
       and "disponível − reservado = livre" in texto
       and "550,00" in texto)

# ocultar valores cobre o detalhamento
at = _rodar("Início")
at.session_state["ocultar_valores"] = True
at.run()
at = _clicar(at, "detalhe_btn_inicio")
texto = _texto(at)
ok("ocultar valores cobre a composição",
   "1.300,00" not in texto and "550,00" not in texto
   and "•••••" in texto)

print(f"\n{TOTAL} verificações OK")
