# -*- coding: utf-8 -*-
"""Testes do redesign premium + robustez de dados (28/12/2026).

Dados fictícios, SQLite temporário, Supabase simulado por mock.
Rodar: python testes/test_premium.py
"""

import os
import sys
import tempfile
import urllib.error
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

import app  # noqa: E402

app.DB_PATH = os.path.join(tempfile.mkdtemp(), "teste.db")
app.USA_SUPABASE = False
app._CONFIG_CACHE.update(config=None, origem=None)
app.criar_tabelas_locais()

TOTAL = 0


def ok(nome, condicao):
    global TOTAL
    TOTAL += 1
    assert condicao, f"FALHOU: {nome}"
    print(f"ok {TOTAL:02d} - {nome}")


def lanc(data, tipo, categoria, descricao, valor, **extra):
    base = {"id": abs(hash((data, descricao, valor))) % 100000,
            "data": data, "tipo": tipo, "categoria": categoria,
            "descricao": descricao, "valor": valor, "pagamento": "Pix",
            "recorrente": 0, "pago": 1}
    base.update(extra)
    return base


DADOS = [
    lanc("2026-11-05", "receita", "Salário e renda", "Salário", 4000),
    lanc("2026-11-10", "despesa", "Alimentação", "Mercado", 600),
    lanc("2026-11-15", "despesa", "Lazer", "Streaming X", 39.90),
    lanc("2026-12-05", "receita", "Salário e renda", "Salário", 4000),
    lanc("2026-12-10", "despesa", "Alimentação", "Mercado", 900),
    lanc("2026-12-15", "despesa", "Lazer", "Streaming X", 39.90),
    lanc("2026-12-16", "despesa", "Lazer", "Café", 12),
    lanc("2026-12-17", "despesa", "Lazer", "Café", 14),
    lanc("2026-12-18", "despesa", "Lazer", "Café", 11),
    lanc("2026-12-20", "investimento", "Investimentos", "Tesouro", 200),
]

# ---- resumo / taxa de economia ----
r = app.resumo_mes(DADOS, 2026, 12, {"Alimentação": 800, "Lazer": 300})
ok("receitas do mês", r["receitas"] == 4000)
ok("despesas do mês", r["despesas"] == 976.90)
ok("economizado", r["economizado"] == 3023.10)
ok("taxa de economia", abs(r["taxa_economia"] - 0.7558) < 0.001)
ok("orçamento disponível", r["orcamento_disponivel"] == 123.10)
ok("variação vs mês anterior", r["variacao_despesas"] > 0.5)
ok("mês vazio sem divisão por zero",
   app.resumo_mes([], 2026, 12)["taxa_economia"] is None)

# ---- assinaturas / pequenos recorrentes ----
ass = app.detectar_assinaturas(DADOS)
ok("assinatura detectada", len(ass) == 1
   and ass[0]["descricao"] == "Streaming X" and ass[0]["meses"] == 2)
ok("custo anual da assinatura", ass[0]["custo_anual"] == 478.80)
peq = app.gastos_pequenos_recorrentes(DADOS, 2026, 12)
ok("pequenos recorrentes somados", peq and peq[0]["total"] == 37)

# ---- insights fundamentados ----
ins = app.insights_financeiros(DADOS, 2026, 12, {"Alimentação": 800},
                               hoje=date(2026, 12, 20))
tipos = {i["tipo"] for i in ins}
ok("insight acima do orçamento", "acima_do_orcamento" in tipos)
ok("insight de crescimento", "crescimento" in tipos)
ok("insight de assinaturas", "assinaturas" in tipos)
ok("insights trazem números", all("R$" in i["detalhe"] for i in ins))
ok("sem dados, sem insight inventado",
   app.insights_financeiros([], 2026, 12, {}) == [])

# ---- simulação ----
sim = app.simular_cenario(4000, 3000, 0.10, 12, aporte_extra=100)
ok("simulação sobra atual", sim["sobra_atual_mensal"] == 1000)
ok("simulação sobra cenário", sim["sobra_cenario_mensal"] == 1400)
ok("simulação acumulado", sim["acumulado_cenario"] == 16800)

# ---- metas ----
meta = app.validar_meta("Reserva", 6000, 1000, 500, "2027-12-01")
proj = app.projecao_meta(meta, hoje=date(2026, 12, 28))
ok("meta progresso", abs(proj["progresso"] - 1 / 6) < 0.001)
ok("meta meses restantes", proj["meses_restantes"] == 10)
ok("meta conclusão estimada", proj["conclusao_estimada"] == "2027-10-28")
ok("meta contribuição necessária",
   abs(proj["contribuicao_necessaria"] - 5000 / 12) < 0.01)
app.salvar_meta(meta)
metas, origem = app.listar_metas()
ok("meta salva e listada local", len(metas) == 1 and origem == "local")
app.excluir_meta(metas[0]["id"])
ok("meta excluída some da lista", app.listar_metas()[0] == [])

# ---- sugestão de categoria / resumos ----
ok("sugestão pelo histórico",
   app.sugerir_categoria("mercado", DADOS) == "Alimentação")
semana = app.resumo_semanal(DADOS, hoje=date(2026, 12, 20))
ok("resumo semanal", semana["despesas"] == 76.90)
rel = app.relatorio_mensal(DADOS, 2026, 12, {})
ok("relatório mensal com números", "Receitas" in rel and "R$" in rel)

# ---- robustez: Supabase sem tabelas/colunas novas ----
app.USA_SUPABASE = True
app.AVISOS_DADOS.clear()


def erro_http(codigo):
    return urllib.error.HTTPError("url", codigo, "erro", {}, None)


def mock_sem_coluna(metodo, caminho, corpo=None, prefer=None):
    if ("select=id" in caminho or "select=chave" in caminho
            or "select=seletor" in caminho
            or "select=credential_id" in caminho):
        raise erro_http(404)
    if "excluido_em" in caminho:
        raise erro_http(400)
    return [{"id": 1, "data": "2026-12-01", "tipo": "despesa",
             "categoria": "Outros", "descricao": "Teste", "valor": 10,
             "pagamento": "Pix", "recorrente": 0, "pago": 1}]


app._supabase_request = mock_sem_coluna
lancs = app.listar_lancamentos()
ok("coluna ausente degrada para select=*", len(lancs) == 1)
ok("aviso de degradação registrado", len(app.AVISOS_DADOS) >= 1)
diag = app.diagnostico_banco()
ok("diagnóstico marca tabelas ausentes",
   all(d["estado"] == "ausente" for d in diag))
ok("diagnóstico sem valores", all("valor" not in d for d in diag))


def mock_fora_do_ar(metodo, caminho, corpo=None, prefer=None):
    raise urllib.error.URLError("sem rede")


app._supabase_request = mock_fora_do_ar
app.AVISOS_DADOS.clear()
lancs = app.listar_lancamentos()
ok("banco fora do ar degrada para local sem exceção",
   isinstance(lancs, list) and len(app.AVISOS_DADOS) >= 1)
metas, origem = app.listar_metas()
ok("metas sem tabela degradam para local", origem == "local-fallback")
app.USA_SUPABASE = False

# ---- tema ----
ok("css claro", "#F7FAF9" in app.css_tema(False))
ok("css escuro preto", "#000000" in app.css_tema(True) and "#0B1220" not in app.css_tema(True))
ok("fonte do sistema sem rede externa", "font-family:-apple-system" in app.css_tema(False) and "@import" not in app.css_tema(False))
ok("sql de atualização idempotente",
   "create table if not exists metas" in app.SQL_ATUALIZACAO_SUPABASE
   and "enable row level security" in app.SQL_ATUALIZACAO_SUPABASE)

print(f"\n{TOTAL} verificações OK")
