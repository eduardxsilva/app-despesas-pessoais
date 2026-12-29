# -*- coding: utf-8 -*-
"""Regressão UX/UI 28/12: defeitos dos prints do dono.
Rodar: python testes/test_uxui_css.py"""
import os, shutil, sys, tempfile
RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOTAL = 0
def ok(nome, cond):
    global TOTAL; TOTAL += 1
    assert cond, f"FALHOU: {nome}"; print(f"ok {TOTAL:02d} - {nome}")
copia = tempfile.mkdtemp()
shutil.copy(os.path.join(RAIZ, "app.py"), copia)
if os.path.exists(os.path.join(RAIZ, "icone.png")):
    shutil.copy(os.path.join(RAIZ, "icone.png"), copia)
if os.path.isdir(os.path.join(RAIZ, "icones-bancos")):
    shutil.copytree(os.path.join(RAIZ, "icones-bancos"), os.path.join(copia, "icones-bancos"))
sys.path.insert(0, copia)
import app  # noqa
for escuro in (False, True):
    css = app.css_tema(escuro); tema = "escuro" if escuro else "claro"
    ok(f"{tema}: camada de correção presente (CSS minificado)", "/*" not in css and ".linha-analise" in css)
    ok(f"{tema}: valor nunca quebra", ".linha-analise > div:last-child" in css and "white-space:nowrap !important" in css)
    ok(f"{tema}: navegação uma linha", ".st-key-nav_principal div[data-testid=\"stSegmentedControl\"] button" in css and "flex:0 0 auto !important" in css)
    ok(f"{tema}: segmented sem quebra", "flex-wrap:nowrap !important" in css and "overflow-x:auto !important" in css)
    ok(f"{tema}: coluna sem min-width que estoura", "min-width:0 !important" in css)
    ok(f"{tema}: sem overflow clip mascarando", "overflow-x:visible" in css)
    ok(f"{tema}: cabeçalho compacto", ".st-key-cabecalho_app .stButton button" in css and "min-height:40px" in css)
    ok(f"{tema}: respiro fim de página mobile", "144px + env(safe-area-inset-bottom)" in css and "64px + env(safe-area-inset-bottom)" in css and "104px + env(safe-area-inset-bottom)" in css)
    ok(f"{tema}: título de conta 2 linhas", "-webkit-line-clamp:2" in css)
    # Início 28/12 noite: insight filho único não herda nowrap do valor
    ok(f"{tema}: insight quebra por palavra", ".linha-analise > div:only-child" in css and ".cartao-insight" in css and "overflow-wrap:break-word" in css)
    ok(f"{tema}: métricas em fileira única", ':has(' in css and '[data-testid="stMetric"]' in css and "flex-wrap:nowrap !important" in css)
    ok(f"{tema}: ver detalhes discreto", '[class*="st-key-detalhe_btn_"]' in css and "width:auto !important" in css)
fonte = open(os.path.join(RAIZ, "app.py"), encoding="utf-8").read()
ok("nav cabe inteira sem rolagem nem iframe JS",
   "_rolar_nav_para_ativa" not in fonte
   and "scrollIntoView" not in fonte
   and "setInterval" not in fonte
   and "st-key-nav_principal" in fonte)
ok("toolbar e âncora do Streamlit escondidas",
   "stElementToolbar" in fonte
   and "stHeaderActionElements" in fonte)
ok("descrição longa removida", "Isto é o valor de" not in fonte)
ok("insight usa cartão próprio", 'class="cartao-insight"' in fonte)

# Ícones de banco importados localmente
for nome, slug in [("Nubank","nubank"),("Itaú","itau"),("C6 Bank","c6bank"),
                   ("RecargaPay","recargapay"),("Mercado Pago","mercadopago")]:
    html_icone = app._avatar_html(nome)
    ok(f"ícone {nome}", "avatar-banco" in html_icone and "<svg" in html_icone)
    ok(f"arquivo {slug}.svg existe", os.path.exists(os.path.join(RAIZ,"icones-bancos",slug+".svg")))
ok("fallback inicial banco desconhecido", "avatar-banco" not in app._avatar_html("Banco Desconhecido XYZ"))
print(f"\n{TOTAL} verificações OK")
