# -*- coding: utf-8 -*-
"""Testes: destinos recorrentes em destaque + dívidas de cartão.

Ranking por impacto anual, economia parar/reduzir, essencial
versus cortável por marcação do dono, acompanhamento da meta;
fatura de cartão gerando/atualizando/encerrando dívida, limite
sem fatura não gerando, banco sem fatura declarando.
Dados fictícios, SQLite temporário, Pluggy simulado por mock.
Rodar: python testes/test_destinos_cartoes.py
"""

import os
import sys
import tempfile
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

import app  # noqa: E402

app.DB_PATH = os.path.join(tempfile.mkdtemp(), "teste.db")
app.USA_SUPABASE = False
app._CONFIG_CACHE.update(config=None, origem=None)
app._CLASSIFICACAO_CACHE.update(dados=None, origem=None)
app._DESTINOS_CACHE.update(dados=None, origem=None)
app.criar_tabelas_locais()

TOTAL = 0


def ok(nome, condicao):
    global TOTAL
    TOTAL += 1
    assert condicao, f"FALHOU: {nome}"
    print(f"ok {TOTAL:02d} - {nome}")


def lanc(id_, data_iso, descricao, valor, categoria="Compras",
         tipo="despesa"):
    return {"id": id_, "data": data_iso, "tipo": tipo,
            "categoria": categoria, "descricao": descricao,
            "valor": valor, "pagamento": "Crédito", "pago": 1,
            "banco": "Banco A", "conta": "Cartão ····4444",
            "transferencia_interna": 0}


# ---- destinos: ranking por impacto anual, não frequência ----
inicio, fim = date(2026, 7, 1), date(2026, 12, 28)
lancamentos = []
id_ = 0
# Assinatura mensal de 50 (6x) = 300 no período
for mes in range(7, 13):
    id_ += 1
    lancamentos.append(lanc(
        id_, f"2026-{mes:02d}-10", "Streaming Exemplo",
        50.0, "Assinaturas"))
# Delivery semanal de 80 (20x) = 1600: impacto maior
for semana in range(20):
    id_ += 1
    data = inicio + timedelta(days=7 * semana + 2)
    lancamentos.append(lanc(
        id_, data.isoformat(), "Delivery Exemplo", 80.0,
        "Alimentação"))
# Pix recorrente para pessoa (4x de 200) = 800
for mes in range(9, 13):
    id_ += 1
    lancamentos.append(lanc(
        id_, f"2026-{mes:02d}-05",
        "Pix enviado para Maria Exemplo", 200.0,
        "Pix e transferências"))
# Pagamento de fatura não é destino (duplicaria as compras)
for mes in range(7, 13):
    id_ += 1
    lancamentos.append(lanc(
        id_, f"2026-{mes:02d}-15", "Pagamento fatura cartao",
        900.0, "Fatura e boleto"))
# Aluguel mensal de 750 (6x) = 4500, maior impacto
for mes in range(7, 13):
    id_ += 1
    lancamentos.append(lanc(
        id_, f"2026-{mes:02d}-05", "Aluguel apartamento",
        750.0, "Moradia"))

destinos = app.destinos_recorrentes(
    lancamentos, inicio, fim, {}, hoje=date(2026, 12, 28))
ok("pagamento de fatura fora dos destinos",
   all("fatura" not in d["rotulo"].lower() for d in destinos))
ok("ranking por impacto anual",
   [d["total_periodo"] for d in destinos]
   == sorted((d["total_periodo"] for d in destinos),
             reverse=True)
   and destinos[0]["rotulo"] == "Aluguel apartamento")
delivery = next(d for d in destinos
                if d["rotulo"] == "Delivery Exemplo")
dias = (fim - inicio).days + 1
ok("anualização fecha com a premissa",
   delivery["custo_anualizado"]
   == round(1600 * 365.25 / dias, 2)
   and delivery["custo_mensal"]
   == round(delivery["custo_anualizado"] / 12, 2))
ok("economia parar/metade/10/20 fecha",
   delivery["economia_parar_ano"]
   == delivery["custo_anualizado"]
   and delivery["economia_metade_ano"]
   == round(delivery["custo_anualizado"] / 2, 2)
   and delivery["economia_20_ano"]
   == round(delivery["custo_anualizado"] * 0.2, 2)
   and delivery["economia_10_ano"]
   == round(delivery["custo_anualizado"] * 0.1, 2))
ok("frequência, típico e última",
   delivery["frequencia"] == "semanal"
   and delivery["valor_tipico"] == 80.0
   and delivery["ocorrencias"] == 20
   and delivery["ultima_data"] > "2026-11-01")
pessoa = next(d for d in destinos if d["tipo"].startswith("Pessoa"))
ok("pessoa recorrente identificada",
   pessoa["rotulo"] == "Maria Exemplo"
   and pessoa["total_periodo"] == 800.0)
ok("sem marcação, nada é presumido essencial",
   all(d["classe"] == "a_classificar" for d in destinos))

# tendência: gasto que dobra na segunda metade sobe
crescente = [lanc(100 + i, (inicio + timedelta(days=30 * i)
                            ).isoformat(),
                  "Loja Crescente", 10.0 if i < 3 else 40.0)
             for i in range(6)]
dest_cresc = app.destinos_recorrentes(
    crescente, inicio, fim, {}, hoje=date(2026, 12, 28))
ok("tendência subindo detectada",
   dest_cresc and dest_cresc[0]["tendencia"] == "subindo")

# ---- marcação: essencial, meta e acompanhamento ----
chave_aluguel = destinos[0]["chave"]
app.salvar_marcacao_destino(chave_aluguel, "essencial", "",
                            rotulo="Aluguel apartamento")
app.salvar_marcacao_destino(
    delivery["chave"], "cortavel", "parar",
    rotulo="Delivery Exemplo",
    base_mensal=delivery["custo_mensal"], hoje=date(2026, 10, 1))
marcacoes, origem = app.carregar_marcacoes_destinos(forcar=True)
ok("marcações persistem",
   origem == "local" and len(marcacoes) == 2
   and marcacoes[chave_aluguel]["classe"] == "essencial"
   and marcacoes[delivery["chave"]]["meta"] == "parar"
   and marcacoes[delivery["chave"]]["marcado_em"] == "2026-10-01")
destinos2 = app.destinos_recorrentes(
    lancamentos, inicio, fim, marcacoes, hoje=date(2026, 12, 28))
ok("essencial sai do grupo de corte pela marcação",
   next(d for d in destinos2
        if d["chave"] == chave_aluguel)["classe"] == "essencial")
acomp = app.acompanhamento_destino(
    delivery["chave"], marcacoes[delivery["chave"]],
    lancamentos, hoje=date(2026, 12, 28))
ok("acompanhamento compara com a base sem inventar",
   acomp is not None and acomp["dias"] >= 30
   and acomp["base_mensal"] == delivery["custo_mensal"]
   and acomp["status"] in ("caiu", "subiu", "igual"))
cedo = app.acompanhamento_destino(
    delivery["chave"], marcacoes[delivery["chave"]],
    lancamentos, hoje=date(2026, 10, 15))
ok("antes de 30 dias declara cedo demais",
   cedo["status"] == "cedo")
# parou de verdade: nenhum gasto depois da marcação
sem_depois = [l for l in lancamentos
              if str(l["data"]) <= "2026-10-01"]
acomp2 = app.acompanhamento_destino(
    delivery["chave"], marcacoes[delivery["chave"]],
    sem_depois, hoje=date(2026, 12, 28))
ok("parar de verdade aparece como caiu",
   acomp2["status"] == "caiu"
   and acomp2["total_depois"] == 0.0)

# ---- fatura do cartão: valor e fontes ----
ok("saldo do cartão é a fatura",
   app.fatura_do_cartao(500.0, 2000.0, 1500.0)
   == (500.0, "saldo_cartao"))
ok("limite exibido como saldo não vira dívida",
   app.fatura_do_cartao(4200.0, 4200.0, 4200.0)
   == (None, "limite_sem_fatura"))
ok("saldo zerado com limite usado é fatura",
   app.fatura_do_cartao(0.0, 2000.0, 1400.0)
   == (600.0, "limite_usado"))
ok("limite sem fatura não gera valor",
   app.fatura_do_cartao(0.0, 2000.0, 2000.0)[0] is None)
ok("mínimo sem total declara sem inventar",
   app.fatura_do_cartao(0.0, None, None,
                        {"pagamento_minimo": 100.0})
   == (None, "fatura_sem_total"))


def saldos_cartoes():
    return {"quando": "2026-12-28", "saldo_total": 0.0, "bancos": [
        {"indice": 0, "banco": "Banco A", "saldo_total": 1000.0,
         "saldos": [
             ["Conta ····1111", 1000.0, "a" * 16,
              "BANK/CHECKING_ACCOUNT"],
             ["Cartão ····4444", 500.0, "d" * 16,
              "CREDIT/CREDIT_CARD", 2000.0, 1500.0,
              {"vencimento_fatura": "2027-01-10",
               "fatura_api_status": "ok"}]]},
        {"indice": 1, "banco": "Banco B", "saldo_total": 0.0,
         "saldos": [
             # cartão disfarçado de conta de pagamento, saldo 0,
             # limite usado de 600
             ["Conta pagamento ····2222", 0.0, "b" * 16,
              "PAYMENT_ACCOUNT", 2000.0, 1400.0,
              {"vencimento_fatura": "2027-01-05",
               "fatura_api_status": "erro"}]]},
        {"indice": 2, "banco": "Banco C", "saldo_total": 4200.0,
         "saldos": [
             ["Cartão ····3333", 4200.0, "c" * 16,
              "CREDIT/CREDIT_CARD", 4200.0, 4200.0,
              {"fatura_api_status": "sem_fatura"}]]},
        {"indice": 3, "banco": "Banco D", "saldo_total": -200.0,
         "saldos": [
             ["Conta ····5555", -200.0, "e" * 16,
              "BANK/CHECKING_ACCOUNT"]]},
    ]}


resumo = app.resumo_saldos_bancos(saldos_cartoes(), {})
contas = {c["rotulo"]: c for b in resumo["por_banco"]
          for c in b["contas"]}
ok("cartão disfarçado reconhecido e fora do disponível",
   contas["Conta pagamento ····2222"]["eh_cartao"]
   and resumo["disponivel_total"] == 800.0)

contagens = app.sincronizar_dividas_automaticas(
    saldos_cartoes(), hoje=date(2026, 12, 28))
dividas, _ = app.listar_dividas()
automaticas = [d for d in dividas
               if d.get("origem") == "automatica"]
por_credor = {d["credor"]: d for d in automaticas}
ok("faturas de cartão aparecem em Dívidas",
   contagens["criadas"] == 3
   and por_credor["Banco A · Cartão ····4444"]["valor_atual"]
   == 500.0
   and por_credor["Banco A · Cartão ····4444"]["tipo_automatica"]
   == "fatura_cartao"
   and por_credor["Banco A · Cartão ····4444"]["vencimento"]
   == "2027-01-10")
ok("fatura pelo limite usado aparece",
   por_credor["Banco B · Conta pagamento ····2222"]
   ["valor_atual"] == 600.0)
ok("limite sem fatura não vira dívida",
   not any("Banco C" in d["credor"] for d in automaticas))
ok("saldo negativo continua virando dívida",
   por_credor["Banco D · Conta ····5555"]["tipo_automatica"]
   == "saldo_negativo")

resumo_d = app.resumo_dividas(dividas)
ok("quebra cartão/negativo/manual fecha com o total",
   resumo_d["total_cartao"] == 1100.0
   and resumo_d["total_saldo_negativo"] == 200.0
   and resumo_d["total_manual"] == 0.0
   and resumo_d["total_atual"] == 1300.0)

# atualizar sem duplicar e encerrar ao pagar
novos = saldos_cartoes()
novos["bancos"][0]["saldos"][1] = [
    "Cartão ····4444", 0.0, "d" * 16, "CREDIT/CREDIT_CARD",
    2000.0, 2000.0, {"fatura_api_status": "ok"}]
novos["bancos"][1]["saldos"][0] = [
    "Conta pagamento ····2222", 0.0, "b" * 16,
    "PAYMENT_ACCOUNT", 2000.0, 1300.0,
    {"vencimento_fatura": "2027-02-05",
     "fatura_api_status": "ok"}]
contagens = app.sincronizar_dividas_automaticas(
    novos, hoje=date(2027, 1, 15))
dividas, _ = app.listar_dividas()
automaticas = [d for d in dividas
               if d.get("origem") == "automatica"]
por_credor = {d["credor"]: d for d in automaticas}
ok("fatura paga encerra, outra atualiza sem duplicar",
   len(automaticas) == 3
   and por_credor["Banco A · Cartão ····4444"]["status"]
   == "quitada"
   and por_credor["Banco B · Conta pagamento ····2222"]
   ["valor_atual"] == 700.0
   and por_credor["Banco B · Conta pagamento ····2222"]
   ["vencimento"] == "2027-02-05")

# banco sem fatura da API é declarado
sem = app.bancos_sem_fatura_api(saldos_cartoes(), {})
ok("banco sem fatura da API declarado",
   any(i["banco"] == "Banco B" for i in sem)
   and any(i["banco"] == "Banco D" for i in sem))

# cheque especial continua fora mesmo com cartão junto
app.salvar_classificacao_conta(
    "Banco D", "Conta ····5555", "cheque_especial", "", "e" * 16)
app.sincronizar_dividas_automaticas(
    saldos_cartoes(), hoje=date(2027, 1, 16))
dividas, _ = app.listar_dividas()
ok("cheque especial encerra a dívida de saldo negativo",
   next(d for d in dividas if "Banco D" in d["credor"])
   ["status"] == "quitada")

# ---- sincronização: cartão sem saldo não some; /bills lido ----
chamadas = []


def buscar_falso(metodo, caminho, api_key):
    chamadas.append(caminho)
    if caminho.startswith("/accounts"):
        return {"results": [
            {"id": "conta-cartao", "name": "Cartão Exemplo",
             "number": "9999", "type": "CREDIT",
             "subtype": "CREDIT_CARD", "balance": None,
             "creditData": {"creditLimit": 3000.0,
                            "availableCreditLimit": 2400.0,
                            "balanceDueDate": "2027-01-12",
                            "minimumPayment": 90.0}},
            {"id": "conta-corrente", "name": "Conta Exemplo",
             "number": "1111", "type": "BANK",
             "subtype": "CHECKING_ACCOUNT", "balance": 100.0},
        ]}
    if caminho.startswith("/bills"):
        return {"results": [
            {"id": "f1", "dueDate": "2026-12-12",
             "totalAmount": 450.0, "minimumPaymentAmount": 67.5},
            {"id": "f2", "dueDate": "2027-01-12",
             "totalAmount": 600.0, "minimumPaymentAmount": 90.0},
        ]}
    if caminho.startswith("/items/"):
        return {"connector": {"name": "Banco Exemplo"}}
    return {"results": []}


resultado = app.sincronizar_pluggy(
    hoje=date(2026, 12, 28), autenticar=lambda: "chave-teste",
    buscar=buscar_falso, item_ids=["item-teste-1"])
banco = resultado["bancos"][0]
ok("sincronização lê faturas do cartão",
   any(c.startswith("/bills") for c in chamadas)
   and not banco["erro"])
saldos_sync = {item[0]: item for item in banco["saldos"]}
cartao_sync = next(v for k, v in saldos_sync.items()
                   if "Cartão" in k)
ok("cartão sem saldo na API não some do retrato",
   cartao_sync[1] == 0.0
   and cartao_sync[6]["saldo_api_ausente"]
   and cartao_sync[6]["fatura_fechada_valor"] == 600.0
   and cartao_sync[6]["fatura_api_status"] == "ok")
registro = app.salvar_saldos_bancos(resultado["bancos"])
resumo_sync = app.resumo_saldos_bancos(registro, {})
conta_sync = next(c for b in resumo_sync["por_banco"]
                  for c in b["contas"] if c["eh_cartao"])
ok("fatura pelo limite usado após sincronizar",
   conta_sync["fatura_valor"] == 600.0
   and conta_sync["vencimento_fatura"] == "2027-01-12")

# ---- AppTest: Visão, Análise e Dívidas nos dois temas ----
from streamlit.testing.v1 import AppTest  # noqa: E402

for tema in (False, True):
    at = AppTest.from_file(
        os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), "app.py"),
        default_timeout=60)
    at.session_state["tema_escuro"] = tema
    at.run()
    ok(f"AppTest Visão sem exceção (escuro={tema})",
       not at.exception)
    textos = " ".join(
        str(getattr(el, "value", ""))
        for el in list(at.markdown) + list(at.caption))
    ok(f"sem ranking de destinos no Início (escuro={tema})",
       "Destinos recorrentes em destaque" not in textos)
    at.session_state["navegacao_principal"] = "Mais"
    at.session_state["sub_mais"] = "Dívidas"
    at.run()
    ok(f"AppTest Dívidas sem exceção (escuro={tema})",
       not at.exception)
    textos = " ".join(
        str(getattr(el, "label", "") or getattr(el, "value", ""))
        for el in list(at.markdown) + list(at.caption)
        + list(at.metric))
    ok(f"quebra de dívidas na tela (escuro={tema})",
       "Faturas de cartão" in textos)
    at.session_state["navegacao_principal"] = "Análise"
    at.run()
    ok(f"AppTest Análise sem exceção (escuro={tema})",
       not at.exception)

print(f"\n{TOTAL} verificações OK")
