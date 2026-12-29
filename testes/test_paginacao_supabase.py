# -*- coding: utf-8 -*-
"""Paginação real do Supabase/PostgREST (teto de 1000 linhas).

Regressão do print "Dados de 16/05/2026 a 28/12/2026 (1000
lançamento(s))": a listagem pedia limit=5000 numa chamada só e o
PostgREST cortava a resposta em 1000 (max rows), sem aviso.
Mock simula esse corte; dados sintéticos, cópia isolada.
Rodar: python testes/test_paginacao_supabase.py
"""

import json
import os
import re
import shutil
import sys
import tempfile
import urllib.parse

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
copia = tempfile.mkdtemp()
shutil.copy(os.path.join(RAIZ, "app.py"), copia)
if os.path.exists(os.path.join(RAIZ, "icone.png")):
    shutil.copy(os.path.join(RAIZ, "icone.png"), copia)
sys.path.insert(0, copia)
os.chdir(copia)
import app  # noqa: E402

app.USA_SUPABASE = False
app.criar_tabelas_locais()

TOTAL = 0


def ok(nome, condicao):
    global TOTAL
    TOTAL += 1
    assert condicao, f"FALHOU: {nome}"
    print(f"ok {TOTAL:02d} - {nome}")


def lanc(i):
    return {"id": i, "data": "2026-01-01", "tipo": "despesa",
            "categoria": "Outros", "descricao": f"Sintético {i}",
            "valor": 1.0, "pagamento": "Pix", "recorrente": 0,
            "pago": 1, "origem_id": f"pluggy:{i}", "banco": "Banco X",
            "conta": "Conta ····1111", "transferencia_interna": 0,
            "transferencia_grupo": None, "categoria_manual": 0,
            "excluido_em": None}


class PostgrestMock:
    """Simula o PostgREST: cada resposta corta em 1000 linhas,
    mesmo com limit maior; count=exact devolve o total."""

    def __init__(self, tabelas):
        self.tabelas = tabelas
        self.chamadas = []

    def __call__(self, metodo, caminho, corpo=None, prefer=None,
                 com_total=False):
        tabela = caminho.split("?")[0]
        consulta = urllib.parse.parse_qs(
            caminho.split("?", 1)[1] if "?" in caminho else "")
        limite = int(consulta.get("limit", ["1000"])[0])
        offset = int(consulta.get("offset", ["0"])[0])
        self.chamadas.append((tabela, limite, offset, com_total))
        linhas = self.tabelas.get(tabela, [])
        pagina = linhas[offset:offset + min(limite, 1000)]
        if com_total:
            return pagina, len(linhas)
        return pagina


original = app._supabase_request
app.USA_SUPABASE = True

# ---- leitura completa acima de 1000 (o bug do print) ----
mock = PostgrestMock({"lancamentos": [lanc(i) for i in range(2500)]})
app._supabase_request = mock
app.AVISOS_DADOS.clear()
resultado = app.listar_lancamentos()
ok("2500 lançamentos lidos por completo (sem corte em 1000)",
   len(resultado) == 2500)
ok("paginou com offsets 0/1000/2000 pedindo total",
   [(lim, off) for _t, lim, off, _c in mock.chamadas]
   == [(1000, 0), (1000, 1000), (1000, 2000)]
   and all(c for _t, _l, _o, c in mock.chamadas))
ok("leitura completa não gera aviso de truncamento",
   not any("truncada" in a for a in app.AVISOS_DADOS))
ok("ids únicos, sem repetir página",
   len({l["id"] for l in resultado}) == 2500)

# ---- exatamente 1000: fim de verdade, sem aviso ----
mock = PostgrestMock({"lancamentos": [lanc(i) for i in range(1000)]})
app._supabase_request = mock
app.AVISOS_DADOS.clear()
ok("exatamente 1000 lê tudo sem aviso",
   len(app.listar_lancamentos()) == 1000
   and not any("truncada" in a for a in app.AVISOS_DADOS))

# ---- teto de segurança: truncamento declarado com quantos fora ----
mock = PostgrestMock({"lancamentos": [lanc(i) for i in range(2500)]})
app._supabase_request = mock
app.AVISOS_DADOS.clear()
resultado = app.listar_lancamentos(limite=1500)
ok("teto de segurança limita a leitura", len(resultado) == 1500)
ok("truncamento declarado: 1500 de 2500, 1000 fora",
   any("1500 de 2500" in a and "1000 ficaram de fora" in a
       for a in app.AVISOS_DADOS))

# ---- dívidas/reservas/metas também paginam (antes 500/500/200) ----
def registro(i):
    return {"id": i, "excluido_em": None, "nome": f"Item {i}",
            "credor": f"Credor {i}", "status": "aberta",
            "data_prevista": None, "valor_atual": 1.0}


mock = PostgrestMock({
    "dividas": [registro(i) for i in range(1200)],
    "reservas": [registro(i) for i in range(1100)],
    "metas": [registro(i) for i in range(1050)],
})
app._supabase_request = mock
app.AVISOS_DADOS.clear()
ok("dívidas acima de 1000 lidas por completo",
   len(app.listar_dividas()[0]) == 1200)
ok("reservas acima de 1000 lidas por completo",
   len(app.listar_reservas()[0]) == 1100)
ok("metas acima de 1000 lidas por completo",
   len(app.listar_metas()[0]) == 1050)

# ---- mock antigo sem com_total: sonda declara truncamento ----
def mock_antigo(metodo, caminho, corpo=None, prefer=None):
    consulta = urllib.parse.parse_qs(caminho.split("?", 1)[1])
    limite = int(consulta.get("limit", ["1000"])[0])
    offset = int(consulta.get("offset", ["0"])[0])
    linhas = [lanc(i) for i in range(2500)]
    return linhas[offset:offset + min(limite, 1000)]


app._supabase_request = mock_antigo
app.AVISOS_DADOS.clear()
resultado = app.listar_lancamentos(limite=1500)
ok("sem total do servidor, sonda além do teto avisa",
   len(resultado) == 1500
   and any("teto de segurança" in a for a in app.AVISOS_DADOS))

app._supabase_request = original
app.USA_SUPABASE = False

# ---- _supabase_request real: count=exact e Content-Range ----
app.SUPABASE_URL = "https://exemplo.supabase.co"
app.SUPABASE_KEY = "sb_secret_teste"
app.SUPABASE_JWT = ""
capturado = {}


class RespostaFalsa:
    headers = {"Content-Range": "0-999/2500"}

    def read(self, _n=-1):
        return json.dumps([{"id": 1}]).encode()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def urlopen_falso(req, timeout=None):
    capturado["prefer"] = req.get_header("Prefer")
    capturado["url"] = req.full_url
    return RespostaFalsa()


urlopen_original = app.urllib.request.urlopen
app.urllib.request.urlopen = urlopen_falso
try:
    dados, total = app._supabase_request(
        "GET", "lancamentos?select=id&order=id&limit=1000&offset=0",
        com_total=True)
finally:
    app.urllib.request.urlopen = urlopen_original
ok("count=exact vai no Prefer e total vem do Content-Range",
   "count=exact" in (capturado.get("prefer") or "")
   and total == 2500 and dados == [{"id": 1}])

# ---- leitura local também declara truncamento ----
for i in range(5):
    app.inserir_lancamento("2026-01-01", "despesa", "Outros",
                           f"Local {i}", 1.0)
app.AVISOS_DADOS.clear()
locais = app._lancamentos_locais(2)
ok("local truncado avisa quantos ficaram de fora",
   len(locais) == 2
   and any("2 de 5" in a and "3 ficaram de fora" in a
           for a in app.AVISOS_DADOS))

# ---- código: nenhum limit fixo silencioso nas listagens ----
codigo = open(os.path.join(RAIZ, "app.py"), encoding="utf-8").read()
ok("sem limit=500/200/5000 silencioso nas listagens",
   not re.search(r"(dividas|reservas|metas)\?select=\*&order=id"
                 r"&limit=(500|200)", codigo)
   and "&limit=5000" not in codigo
   and "_supabase_listar_paginado" in codigo)
ok("teto de leitura alto e declarado",
   app.LISTAGEM_MAXIMA >= 20000 and app.PAGINA_SUPABASE == 1000)

# ---- AppTest claro/escuro sem exceção ----
from streamlit.testing.v1 import AppTest  # noqa: E402

for escuro in (False, True):
    at = AppTest.from_file(os.path.join(copia, "app.py"),
                           default_timeout=60)
    at.session_state["tema_escuro"] = escuro
    at.session_state["navegacao_principal"] = "Análise"
    at.run()
    ok(f"AppTest Análise tema {'escuro' if escuro else 'claro'}",
       not at.exception)

print(f"\n{TOTAL} verificações OK")
