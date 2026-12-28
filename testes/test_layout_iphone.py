# -*- coding: utf-8 -*-
"""Layout mobile calculado para iPhone 13 (390x844 pontos CSS).

Confere o CSS por área nos dois temas (áreas seguras, navegação
fixa na base, alvos de toque, fonte de input sem zoom, sem
rolagem horizontal da página) e roda as 9 seções no AppTest.
Rodar: python testes/test_layout_iphone.py
"""

import os
import shutil
import sys
import tempfile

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

for escuro in (False, True):
    css = app.css_tema(escuro)
    tema = "escuro" if escuro else "claro"
    ok(f"áreas seguras notch/home indicator: {tema}",
       "env(safe-area-inset-top)" in css
       and "env(safe-area-inset-bottom)" in css
       and "env(safe-area-inset-left)" in css
       and "env(safe-area-inset-right)" in css)
    ok(f"sem rolagem horizontal da página: {tema}",
       "overflow-x:clip" in css and "max-width:880px" in css)
    ok(f"mobile cobre 390px do iPhone 13: {tema}",
       "@media (max-width:480px)" in css
       and "max-width:100%" in css)
    ok(f"navegação principal fixa na base no mobile: {tema}",
       ".st-key-nav_principal" in css
       and "position:fixed" in css and "bottom:0" in css
       and "backdrop-filter:blur(16px)" in css)
    ok(f"cabeçalho compacto fixo no topo: {tema}",
       ".st-key-cabecalho_app" in css
       and "position:sticky" in css)
    ok(f"alvos de toque de pelo menos 48px: {tema}",
       "min-height:52px" in css and "min-height:48px" in css)
    ok(f"input com 16px, sem zoom forçado: {tema}",
       "font-size:16px !important" in css)
    ok(f"números tabulares e escala tipográfica: {tema}",
       "tabular-nums" in css and "font-size:2.6rem" in css
       and "font-size:2.25rem" in css)
    ok(f"cartões com raio generoso e sombra suave: {tema}",
       "--raio-cartao:20px" in css and "border-radius:24px" in css
       and "box-shadow:var(--sombra)" in css)
    ok(f"colunas em grade de 2 no mobile: {tema}",
       "flex:1 1 calc(50% - 6px) !important" in css)
    ok(f"tabelas e gráficos contidos: {tema}",
       'div[data-testid="stDataFrame"]' in css
       and "overflow-x:auto" in css)
    ok(f"foco visível e movimento reduzido: {tema}",
       "focus-visible" in css
       and "prefers-reduced-motion" in css)
    ok(f"estado pressionado óbvio: {tema}",
       ":active" in css and "aria-checked" in css)
    ok(f"sem nome técnico de ícone no CSS: {tema}",
       ":material/" not in css)

fonte = open(os.path.join(copia, "app.py"), encoding="utf-8").read()
ok("navegação escopada em container próprio",
   'st.container(key="nav_principal")' in fonte
   and 'st.container(key="cabecalho_app")' in fonte)
ok("gráficos com altura adequada ao mobile",
   fonte.count("height=280") >= 3 and "height=300" in fonte)
ok("limitação da meta viewport declarada",
   "meta viewport" in fonte)

from streamlit.testing.v1 import AppTest  # noqa: E402

SECOES = ["Visão", "Lançamentos", "Análise", "Planejamento",
          "Metas", "Reservas", "Dívidas", "Banco", "Dados"]
for escuro in (False, True):
    for secao in SECOES:
        at = AppTest.from_file(os.path.join(copia, "app.py"),
                               default_timeout=60)
        at.session_state["tema_escuro"] = escuro
        at.session_state["navegacao_principal"] = secao
        at.run()
        ok(f"sem exceção: {secao} "
           f"{'escuro' if escuro else 'claro'}", not at.exception)

print(f"\n{TOTAL} verificações OK")
