# -*- coding: utf-8 -*-
"""Testes da análise histórica, categorização e drill-down.

Dados sintéticos genéricos, SQLite temporário.
Rodar: python testes/test_historico.py
"""

import os
import sys
import tempfile
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

import app  # noqa: E402

app.DB_PATH = os.path.join(tempfile.mkdtemp(), "teste.db")
app.USA_SUPABASE = False
app._CONFIG_CACHE.update(config=None, origem=None)
app._REGRAS_CACHE.update(dados=None, origem=None)
app.criar_tabelas_locais()

TOTAL = 0


def ok(nome, condicao):
    global TOTAL
    TOTAL += 1
    assert condicao, f"FALHOU: {nome}"
    print(f"ok {TOTAL:02d} - {nome}")


# ---- categorização automática ----
casos = [
    ("Pix enviado para Maria Exemplo", "despesa",
     "Pix e transferências"),
    ("Pix recebido de Joao Exemplo", "receita",
     "Pix e transferências"),
    ("TED enviada para Fornecedor Exemplo", "despesa",
     "Pix e transferências"),
    ("Pagamento fatura cartao", "despesa", "Fatura e boleto"),
    ("Pagamento de boleto bancario", "despesa", "Fatura e boleto"),
    ("Tarifa pacote servicos", "despesa", "Tarifas e juros"),
    ("Juros cheque especial", "despesa", "Tarifas e juros"),
    ("Saque caixa eletronico", "despesa", "Saque"),
    ("Netflix assinatura", "despesa", "Assinaturas"),
    ("Spotify", "despesa", "Assinaturas"),
    ("Salario mensal empresa", "receita", "Salário e renda"),
    ("Adiantamento salarial", "receita", "Salário e renda"),
    ("Aluguel apartamento", "despesa", "Moradia"),
    ("Supermercado Exemplo", "despesa", "Alimentação"),
    ("Farmacia Exemplo", "despesa", "Saúde"),
    ("Uber viagem", "despesa", "Transporte"),
    ("Conta de energia Enel", "despesa", "Contas e serviços"),
    ("Compra Shopee", "despesa", "Compras"),
    ("Parcela emprestimo", "despesa", "Dívidas e parcelas"),
    ("Aplicacao CDB", "despesa", "Investimentos"),
    ("XYZ123 sem sentido", "despesa", "Banco"),
]
for descricao, tipo, esperado in casos:
    categoria, regra = app.classificar_descricao(descricao, tipo)
    ok(f"categoriza {descricao!r} -> {esperado} (regra {regra})",
       categoria == esperado and bool(regra))

categoria, regra = app.classificar_descricao(
    "Pix enviado para Loja Exemplo", "despesa",
    [{"termo": "loja exemplo", "categoria": "Compras"}])
ok("regra do dono vence a padrão",
   categoria == "Compras" and "Sua regra" in regra)

# ---- regras do dono persistem ----
app.salvar_regras_categoria(
    [{"termo": "Padaria do Bairro", "categoria": "Lazer"}])
regras, origem = app.carregar_regras_categoria(forcar=True)
ok("regras persistem local",
   regras == [{"termo": "Padaria do Bairro", "categoria": "Lazer"}]
   and origem == "local")
ok("validação descarta regra quebrada",
   app.validar_regras_categoria(
       [{"termo": "", "categoria": "Lazer"}, "lixo",
        {"termo": "x", "categoria": "Compras"}])
   == [{"termo": "x", "categoria": "Compras"}])
app.salvar_regras_categoria([])

# ---- dados sintéticos de 2026 ----
def lanc(id_, data, tipo, categoria, descricao, valor, banco="Banco A",
         manual=0):
    return {"id": id_, "data": data, "tipo": tipo,
            "categoria": categoria, "descricao": descricao,
            "valor": valor, "banco": banco, "conta": "Conta 1234",
            "origem_id": f"pluggy:{id_}", "categoria_manual": manual,
            "transferencia_interna": 0}


dados = [
    lanc(1, "2026-01-05", "receita", "Salário e renda",
         "Salario mensal", 3000),
    lanc(2, "2026-01-10", "despesa", "Pix e transferências",
         "Pix enviado para Maria Exemplo", 200),
    lanc(3, "2026-02-10", "despesa", "Pix e transferências",
         "Pix enviado para Maria Exemplo", 200),
    lanc(4, "2026-03-10", "despesa", "Pix e transferências",
         "Pix enviado para Maria Exemplo", 250),
    lanc(5, "2026-03-15", "receita", "Pix e transferências",
         "Pix recebido de Maria Exemplo", 100),
    lanc(6, "2026-02-05", "receita", "Salário e renda",
         "Salario mensal", 3000),
    lanc(7, "2026-02-20", "despesa", "Alimentação",
         "Supermercado Exemplo", 500),
    lanc(8, "2026-03-20", "despesa", "Alimentação",
         "Supermercado Exemplo", 600),
    lanc(9, "2025-12-20", "despesa", "Alimentação",
         "Supermercado Exemplo", 400),
    lanc(10, "2026-01-15", "despesa", "Assinaturas", "Netflix", 40),
    lanc(11, "2026-02-15", "despesa", "Assinaturas", "Netflix", 40),
    lanc(12, "2026-03-15", "despesa", "Assinaturas", "Netflix", 40),
]

inicio, fim, rotulo = app.periodo_analise("Ano", 2026, 3, dados)
ok("período ano", (inicio, fim) == (date(2026, 1, 1),
                                    date(2026, 12, 31)))
inicio_t, fim_t, _ = app.periodo_analise("Trimestre", 2026, 2, dados)
ok("período trimestre",
   (inicio_t, fim_t) == (date(2026, 1, 1), date(2026, 3, 31)))
inicio_tudo, fim_tudo, _ = app.periodo_analise("Tudo", 2026, 3, dados)
ok("período tudo = cobertura",
   (inicio_tudo, fim_tudo) == (date(2025, 12, 20), date(2026, 3, 20)))
ok("cobertura declarada",
   app.cobertura_dados(dados) == (date(2025, 12, 20),
                                  date(2026, 3, 20)))

hist = app.analisar_historico(dados, date(2026, 1, 1),
                              date(2026, 3, 31))
ok("totais do trimestre",
   hist["totais"]["entradas"] == 6100
   and hist["totais"]["saidas"] == 1870
   and hist["totais"]["saldo"] == 4230)
ok("evolução mês a mês com 3 meses",
   [e["rotulo"] for e in hist["evolucao"]] == ["jan/26", "fev/26",
                                              "mar/26"]
   and hist["evolucao"][0]["saidas"] == 240)
ok("categorias ordenadas",
   hist["categorias"][0]["nome"] == "Alimentação"
   and hist["categorias"][0]["valor"] == 1100)
ok("maior gasto primeiro", hist["maiores"][0]["id"] == 8)
ok("comparação com período anterior existe",
   hist["anterior"]["quantidade"] >= 1
   and hist["variacao"]["saidas"] is not None)

# ---- pessoas no ano ----
pessoas = app.pessoas_periodo(dados, date(2026, 1, 1),
                              date(2026, 12, 31))
maria = pessoas[0]
ok("quanto enviou para a pessoa em 2026",
   maria["nome"] == "Maria Exemplo" and maria["enviado"] == 650
   and maria["recebido"] == 100 and maria["liquido"] == -550
   and maria["quantidade"] == 4)
ok("busca por pessoa sem acento",
   len(app.pessoas_periodo(dados, date(2026, 1, 1),
                           date(2026, 12, 31), "maria")) == 1
   and not app.pessoas_periodo(dados, date(2026, 1, 1),
                               date(2026, 12, 31), "ninguem"))

# ---- recorrências ----
recs = app.detectar_recorrencias(dados, date(2026, 1, 1),
                                 date(2026, 12, 31))
pix_maria = [r for r in recs if "Maria" in r["rotulo"]]
ok("pix recorrente detectado",
   pix_maria and pix_maria[0]["ocorrencias"] == 3
   and pix_maria[0]["total"] == 650
   and pix_maria[0]["valor_tipico"] == 200
   and pix_maria[0]["frequencia"] == "mensal")
ok("próxima esperada = última + intervalo típico",
   pix_maria[0]["ultima_data"] == "2026-03-10"
   and pix_maria[0]["proxima_esperada"] == "2026-04-09")
assinatura = [r for r in recs if r["rotulo"] == "Netflix"]
ok("assinatura recorrente detectada",
   assinatura and assinatura[0]["total"] == 120)

# ---- drill-down ----
por_cat = app.filtrar_drilldown(
    dados, {"tipo": "categoria", "valor": "Alimentação"},
    date(2026, 1, 1), date(2026, 12, 31))
ok("drill-down categoria", [l["id"] for l in por_cat] == [8, 7])
por_pessoa = app.filtrar_drilldown(
    dados, {"tipo": "pessoa", "valor": "MARIA EXEMPLO"},
    date(2026, 1, 1), date(2026, 12, 31))
ok("drill-down pessoa", len(por_pessoa) == 4
   and sum(l["valor"] for l in por_pessoa
           if l["tipo"] == "despesa") == 650)
por_mes = app.filtrar_drilldown(
    dados, {"tipo": "mes", "ano": 2026, "mes": 2},
    date(2026, 1, 1), date(2026, 12, 31))
ok("drill-down mês", {l["id"] for l in por_mes} == {3, 6, 7, 11})
por_rec = app.filtrar_drilldown(
    dados, {"tipo": "recorrencia", "ids": pix_maria[0]["ids"]},
    date(2026, 1, 1), date(2026, 12, 31))
ok("drill-down recorrência", len(por_rec) == 3)

# ---- reclassificação: manual vence ----
app.inserir_lancamento("2026-01-10", "despesa", "Banco",
                       "Pix enviado para Maria Exemplo", 200,
                       origem_id="pluggy:reclass1", banco="Banco A")
app.inserir_lancamento("2026-01-11", "despesa", "Banco",
                       "Supermercado Exemplo", 300,
                       origem_id="pluggy:reclass2", banco="Banco A")
app.inserir_lancamento("2026-01-12", "despesa", "Lazer",
                       "Gasto manual qualquer", 50)
importados = app.listar_lancamentos()
manual_alvo = [l for l in importados
               if l["descricao"] == "Supermercado Exemplo"][0]
app.atualizar_categoria(manual_alvo["id"], "Compras")  # ajuste dele
resultado = app.reclassificar_importados(app.listar_lancamentos())
depois = {l["descricao"]: l for l in app.listar_lancamentos()}
ok("reclassifica importado em Banco",
   depois["Pix enviado para Maria Exemplo"]["categoria"]
   == "Pix e transferências" and resultado["alterados"] == 1)
ok("manual vence a reclassificação",
   depois["Supermercado Exemplo"]["categoria"] == "Compras"
   and resultado["mantidos_manuais"] == 1)
ok("lançamento manual não é tocado",
   depois["Gasto manual qualquer"]["categoria"] == "Lazer")

# ---- performance básica: milhares de lançamentos ----
muitos = [lanc(1000 + i, f"2026-{1 + i % 12:02d}-10", "despesa",
               "Pix e transferências",
               "Pix enviado para Pessoa "
               + chr(65 + (i % 50) // 26) + chr(97 + (i % 50) % 26)
               + " Exemplo", 10 + i % 90)
          for i in range(5000)]
hist_muitos = app.analisar_historico(muitos, date(2026, 1, 1),
                                     date(2026, 12, 31))
ok("5000 lançamentos analisados",
   hist_muitos["totais"]["quantidade"] == 5000
   and len(app.pessoas_periodo(muitos, date(2026, 1, 1),
                               date(2026, 12, 31))) == 50)

print(f"\n{TOTAL} verificações OK")
