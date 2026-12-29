# -*- coding: utf-8 -*-
"""Desempenho do clique (dono: "lento pra clicar e carregar"):
CSS minificado sem fonte externa, páginas do Supabase em
paralelo, carga inicial em paralelo, recorrentes memoizadas,
busca indexada e pandas preguiçoso.
Rodar: python testes/test_desempenho_clique.py
"""
import os
import shutil
import sys
import tempfile
import threading
import time
import urllib.parse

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
shutil.copytree(os.path.join(RAIZ, "icones-bancos"),
                os.path.join(copia, "icones-bancos"))
sys.path.insert(0, copia)
os.chdir(copia)
import app  # noqa: E402
import streamlit as st  # noqa: E402

app.USA_SUPABASE = False
app.criar_tabelas_locais()

# --- CSS: minificado, sem fonte externa, cacheado ---
for escuro in (False, True):
    css = app.css_tema(escuro)
    tema = "escuro" if escuro else "claro"
    ok(f"CSS sem @import externo: {tema}",
       "@import" not in css and "fonts.googleapis" not in css)
    # Teto subiu de 47 para 53 KB em 29/12: camada de
    # responsividade/segmentados/fonte nativa.
    ok(f"CSS minificado abaixo de 53 KB: {tema}",
       len(css) < 53000)
    ok(f"CSS sem comentários nem indentação: {tema}",
       "/*" not in css and "\n  " not in css)
    ok(f"fonte do sistema primeiro: {tema}",
       "font-family:system-ui" in css)
ok("CSS cacheado por tema (mesmo objeto)",
   app.css_tema(False) is app.css_tema(False))

fonte = open(os.path.join(copia, "app.py"), encoding="utf-8").read()
ok("pandas não importa na partida",
   "\nimport pandas" not in fonte and "def _pd():" in fonte)
ok("busca usa índice normalizado por versão",
   "_indice_busca" in fonte)
ok("carga inicial paralela ligada no main",
   "_precarregar_dados()" in fonte)

# --- normalização/máscara/data com cache ---
app._normalizar_nome.cache_clear()
app._normalizar_nome("Aluguel")
antes = app._normalizar_nome.cache_info().hits
app._normalizar_nome("Aluguel")
ok("normalizar nome reaproveita cache",
   app._normalizar_nome.cache_info().hits == antes + 1)
ok("máscara continua mascarando",
   "123" not in app.mascarar_documentos("cpf 123.456.789-09"))
from datetime import date  # noqa: E402
ok("data parseada com cache e inválida vira None",
   app._data_bolso_ou_none("2026-12-05") == date(2026, 12, 5)
   and app._data_bolso_ou_none("lixo") is None
   and app._data_bolso_ou_none(None) is None)


# --- páginas do Supabase em paralelo, ordem preservada ---
class MockLento:
    def __init__(self, total=2500, atraso=0.15):
        self.total = total
        self.atraso = atraso
        self.simultaneas = 0
        self.max_simultaneas = 0
        self.lock = threading.Lock()

    def __call__(self, metodo, caminho, corpo=None, prefer=None,
                 com_total=False):
        with self.lock:
            self.simultaneas += 1
            self.max_simultaneas = max(self.max_simultaneas,
                                       self.simultaneas)
        try:
            time.sleep(self.atraso)
            consulta = urllib.parse.parse_qs(caminho.split("?", 1)[1])
            limite = int(consulta.get("limit", ["1000"])[0])
            offset = int(consulta.get("offset", ["0"])[0])
            linhas = [{"id": i} for i in range(
                offset, min(offset + limite, self.total))]
            return (linhas, self.total) if com_total else linhas
        finally:
            with self.lock:
                self.simultaneas -= 1


original = app._supabase_request
mock = MockLento()
app._supabase_request = mock
t0 = time.perf_counter()
linhas = app._supabase_listar_paginado(
    "lancamentos?select=id&order=id", 20000, "lançamentos")
duracao = time.perf_counter() - t0
ok("2500 linhas completas e em ordem",
   [l["id"] for l in linhas] == list(range(2500)))
ok("páginas 2+ em paralelo (não sequencial)",
   mock.max_simultaneas >= 2 and duracao < 0.42)

# --- carga inicial em paralelo popula o cache da sessão ---
st.session_state["_cache_forcar"] = True
app.invalidar_cache_dados()
mock2 = MockLento(total=3, atraso=0.15)
app._supabase_request = mock2
app.USA_SUPABASE = True
t0 = time.perf_counter()
fez = app._precarregar_dados()
duracao = time.perf_counter() - t0
ok("precarregar roda com Supabase e cache frio", fez)
ok("leituras iniciais em paralelo",
   mock2.max_simultaneas >= 3 and duracao < 0.9)
ok("cache da sessão populado pela thread principal",
   app._cache_obter("lancamentos:0:20000") is not None
   and app._cache_obter("reservas:0") is not None)
app._supabase_request = original
app.USA_SUPABASE = False
app.invalidar_cache_dados()

# --- recorrentes efetivas memoizadas na sessão ---
config = app.validar_config({
    "liquido_padrao": 4321.09, "adiantamento": 1500.0,
    "recorrentes": []})
lancs = [{"id": i, "data": "2026-12-05", "tipo": "despesa",
          "categoria": "Moradia", "descricao": "Aluguel",
          "valor": 900.0, "recorrente": 1, "pago": 1}
         for i in range(50)]
r1 = app._recorrentes_efetivas(config, lancs)
memo = st.session_state.get("_memo_computacoes", {})
ok("recorrente derivado entra uma vez",
   len([r for r in r1 if r["nome"] == "Aluguel"]) == 1)
ok("recorrentes efetivas memoizadas",
   any(k[0] == "recorrentes_efetivas" for k in memo))
r2 = app._recorrentes_efetivas(config, lancs)
ok("segunda chamada reutiliza sem duplicar",
   r1 == r2 and len(r2) == len(r1))

# --- bolsos: janela por texto não muda o resultado ---
app.salvar_config(config)
ciclo = app.ciclo_bolsos(2027, 1, config=config, lancamentos=[
    {"id": 1, "data": "2027-02-05", "tipo": "despesa",
     "categoria": "Moradia", "descricao": "Aluguel", "valor": 900.0,
     "recorrente": 1, "pago": 0},
    {"id": 2, "data": "2027-01-16", "tipo": "despesa",
     "categoria": "Contas e serviços", "descricao": "Internet fibra",
     "valor": 79.90, "recorrente": 1, "pago": 1},
    {"id": 3, "data": "2026-12-20", "tipo": "despesa",
     "categoria": "Saúde", "descricao": "Dentista", "valor": 210.0,
     "recorrente": 1, "pago": 1}])
ok("aluguel 05/02 no salário de janeiro, sem duplicar",
   ciclo["bolsos"]["salario"]["comprometido"] >= 900.0
   and ciclo["agregado"]["fecha"])

print(f"\n{TOTAL} verificações OK")
