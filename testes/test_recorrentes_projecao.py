"""Recorrentes nas projeções e Lançamentos com lista primeiro.

Recorrente ativo entra todo mês no vencimento (despesa,
investimento e receita), item a item no detalhe, somado no
balanço, nos bolsos e no saldo projetado, sem dupla contagem
com lançamento gerado/pago e sem reserva já paga. Desligar
tira da projeção. Lançamentos: lista primeiro, formulário
atrás do botão "Novo lançamento".
"""
import copy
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
    "tesouro_mensal": 0.0, "tesouro_inicio": None,
    "recorrentes": [
        {"nome": "Aluguel", "valor": 900.0, "dia": 5,
         "tipo": "despesa", "categoria": "Moradia"},
        {"nome": "Internet", "valor": 100.0, "dia": 25,
         "tipo": "despesa", "categoria": "Contas e serviços"},
        {"nome": "Aporte fundo", "valor": 200.0, "dia": 10,
         "tipo": "investimento", "categoria": "Investimentos"},
        {"nome": "Freela fixo", "valor": 500.0, "dia": 18,
         "tipo": "receita", "categoria": "Salário e renda"},
        {"nome": "Academia pausada", "valor": 90.0, "dia": 8,
         "tipo": "despesa", "categoria": "Saúde",
         "ativo": False},
    ],
    "categorias": {n: 0.0 for n in app.CATEGORIAS_GENERICAS},
}
HOJE = date(2026, 12, 28)
RESERVA = [{"nome": "Aluguel", "valor": 900.0, "status": "ativa",
            "data_prevista": "2027-02-05", "banco": "Banco X"}]

dados = app.progressao_meses(1000.0, hoje=HOJE, meses=12,
                             config=CONFIG, lancamentos=[],
                             reservas=RESERVA, dividas=[])
fev = dados["meses"][2]
ok("mês futuro é fev/2027", (fev["ano"], fev["mes"]) == (2027, 2))
ok("recorrentes despesa no mês", fev["recorrentes"] == 1000.0)
ok("recorrente investimento separado",
   fev["recorrentes_investimento"] == 200.0
   and fev["investimento"] == 200.0)
ok("recorrente receita entra", fev["recorrentes_receita"] == 500.0
   and fev["entra_considerado"] == 3500.0)
ok("pausada fora da projeção",
   all(i["nome"] != "Academia pausada"
       for b in fev["ciclo"]["bolsos"].values()
       for i in b["itens_comprometidos"]))
ok("balanço do mês fecha com recorrentes",
   fev["resultado"] == 3500.0 - 1000.0 - 200.0 - fev["variavel"])
det = app.detalhe_mes_planejamento(fev, [])
nomes = [i["nome"] for i in det["recorrentes_mes"]]
ok("detalhe item a item",
   # ciclo de fevereiro: freela 18/02, internet 25/02 e o
   # começo de março pago pelo salário de fevereiro
   nomes == ["Freela fixo", "Internet", "Aluguel",
             "Aporte fundo"])
ok("detalhe fecha", det["fecha"])
ok("reserva fora do cálculo", fev["reservas"] == 0.0
   and dados["meses"][1]["reservas_fora_calculo"] == 900.0)
bolsos = fev["ciclo"]["bolsos"]
ok("bolso adiantamento com recorrentes",
   bolsos["adiantamento"]["comprometido"] == 0.0
   and bolsos["adiantamento"]["entra"] == 1700.0)
ok("bolso salário com recorrente",
   # internet 25/02 + aluguel 05/03 + aporte 10/03
   bolsos["salario"]["comprometido"] == 1200.0
   and bolsos["salario"]["entra"] == 1800.0)
bal = app.balanco_progressao(dados)
ok("balanço do período fecha", bal["fecha"])
ok("receitas do balanço incluem recorrente",
   bal["receitas"] >= 12 * 500.0)

# Sem dupla contagem: gerado pendente com valor editado e
# gerado pago em outro bolso contam uma vez só.
LANC = [
    {"descricao": "Aluguel", "valor": 780.0, "data": "2027-02-05",
     "tipo": "despesa", "categoria": "Moradia", "pago": 0,
     "recorrente": 1},
    {"descricao": "Internet", "valor": 100.0,
     "data": "2027-02-10", "tipo": "despesa",
     "categoria": "Contas e serviços", "pago": 1,
     "recorrente": 1},
    {"descricao": "Freela fixo", "valor": 500.0,
     "data": "2027-02-18", "tipo": "receita",
     "categoria": "Salário e renda", "pago": 1,
     "recorrente": 1},
]
dados2 = app.progressao_meses(1000.0, hoje=HOJE, meses=12,
                              config=CONFIG, lancamentos=LANC,
                              reservas=[], dividas=[])
jan2 = dados2["meses"][1]
fev2 = dados2["meses"][2]
ok("pendente gerado substitui, sem duplicar",
   # aluguel pendente 05/02 é do salário de janeiro, uma vez só;
   # fevereiro volta ao cadastro (900 + 100), sem somar o pendente
   jan2["recorrentes"] == 780.0 and fev2["recorrentes"] == 1000.0)
ok("pago em outro bolso conta uma vez",
   jan2["saiu_considerado"] == 100.0
   and jan2["resultado"] == 3500.0 - 780.0 - 200.0 - 100.0
   - jan2["variavel"])
ok("receita já recebida não entra de novo",
   fev2["recorrentes_receita"] == 0.0
   and fev2["entra_considerado"] == 3000.0)

# Desligar tira da projeção.
cfg_off = copy.deepcopy(CONFIG)
cfg_off["recorrentes"][0]["ativo"] = False
dados3 = app.progressao_meses(1000.0, hoje=HOJE, meses=12,
                              config=cfg_off, lancamentos=[],
                              reservas=[], dividas=[])
ok("desligar tira da projeção",
   dados3["meses"][2]["recorrentes"] == 100.0)

# Saldo projetado: recorrente despesa+investimento descontam
# na janela; pausada não.
proj = app.saldo_projetado(5000.0, hoje=date(2027, 1, 21),
                           config=CONFIG, lancamentos=[],
                           reservas=[], dividas=[])
nomes_proj = [i["nome"] for i in proj["descontos_aplicados"]]
ok("projetado inclui recorrentes na janela",
   "Aluguel" in nomes_proj and "Aporte fundo" in nomes_proj)
ok("projetado ignora pausada",
   "Academia pausada" not in nomes_proj)

# Config antiga sem ativo = ativa; ativo False preservado.
norm = app.validar_config(
    {"recorrentes": [
        {"nome": "A", "valor": 10, "dia": 5, "tipo": "despesa"},
        {"nome": "B", "valor": 10, "dia": 5, "tipo": "despesa",
         "ativo": False}]})
ok("ativo padrão e preservado",
   norm["recorrentes"][0]["ativo"] is True
   and norm["recorrentes"][1]["ativo"] is False)

# Lançamentos: lista primeiro, formulário sob demanda.
fonte = open(os.path.join(os.path.dirname(__file__), "..",
                          "app.py"), encoding="utf-8").read()
trecho = fonte[fonte.index("def aba_lancamentos"):
               fonte.index("\ndef aba_categorias")]
ok("botão Novo lançamento existe",
   '"Novo lançamento"' in trecho
   and "novo_lancamento_aberto" in trecho)
ok("busca antes do formulário",
   trecho.index("filtro_busca_lancamentos")
   < trecho.index('st.form("novo_lancamento")'))
ok("lista depois do botão, sem formulário aberto por padrão",
   trecho.index("abrir_novo_lancamento")
   < trecho.index("filtrados = lancamentos")
   and "if aberto_novo:" in trecho)


# Cartão só com título: linha clicável não renderiza detalhe.
trecho_linha = fonte[fonte.index("def _linha_clicavel"):
                     fonte.index("def _painel_preguicoso")]
ok("linha clicável só título e valor",
   '_html_linha_compacta(titulo, "", valor_txt' in trecho_linha)
ok("destino abre detalhe ao clicar",
   "destino_detalhe_aberto_" in fonte)
ok("meta detalhe ao tocar na linha com barra",
   "meta_abrir_" in fonte and "barra=proj" in fonte)

print(f"\n{TOTAL} verificações OK")
