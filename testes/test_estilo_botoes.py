"""Estilo 29/12: barra inferior escura, ativo em quadrado
cinza adaptado ao tamanho da aba, métricas e saldo
centralizados, título do saldo sem pontinho."""
import os
import sys
import tempfile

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


fonte = open(os.path.join(os.path.dirname(__file__), "..",
                          "app.py"), encoding="utf-8").read()
for escuro in (False, True):
    css = app.css_tema(escuro)
    tema = "preto" if escuro else "claro"
    ok(f"barra escura arredondada ({tema})",
       "background:#2B2F33 !important" in css
       and "border-radius:24px !important" in css)
    ok(f"ativo em quadrado cinza adaptado ({tema})",
       '.st-key-nav_principal div[data-testid="stButtonGroup"] '
       'button[aria-checked="true"] { background:#5A6068 '
       '!important' in css
       and "border-radius:16px !important" in css)
    ok(f"segmentado em trilho escuro único ({tema})",
       'div[data-testid="stSegmentedControl"] > div { '
       'background:#2B2F33 !important' in css
       and "border-radius:20px !important" in css)
    ok(f"segmentado ativo quadrado cinza, sem pílula ({tema})",
       'div[data-testid="stSegmentedControl"] '
       'button[aria-checked="true"]' in css
       and "background:#5A6068 !important" in css
       and "border-radius:14px !important" in css)
    ok(f"ícones brancos 22px ({tema})",
       "width:22px" in css and "color:#FFFFFF" in css)
    ok(f"métricas centralizadas ({tema})",
       '[data-testid="stMetric"] { align-items:center' in css
       or "align-items:center !important" in css)
    ok(f"saldo centralizado ({tema})",
       ".cartao-saldo { text-align:center" in css
       or ".cartao-saldo{text-align:center" in css
       or "text-align:center !important" in css)
ok("título do saldo sem pontinho",
   "Saldo livre disponível menos reservas" in fonte
   and "Saldo livre ·" not in fonte
   and "Sobra do mês ·" not in fonte)
ok("respiro do overlay preservado",
   "--respiro-overlay:64px" in fonte)
print(f"\n{TOTAL} verificações OK")
