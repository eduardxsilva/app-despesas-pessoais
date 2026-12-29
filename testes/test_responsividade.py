# -*- coding: utf-8 -*-
"""Responsividade automática por largura (29/12).

Confere nos dois temas: grade de 5 células iguais na
navegação com ativo quadrado arredondado, rótulos fluidos,
segmentados visíveis, placeholder legível, fonte nativa,
breakpoints de celular estreito/tablet e toque mínimo.
Rodar: python testes/test_responsividade.py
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

for escuro in (False, True):
    css = app.css_tema(escuro)
    tema = "escuro" if escuro else "claro"
    ok(f"navegação em 5 células iguais: {tema}",
       ".8fr 1.25fr .9fr 1.35fr .7fr" in css)
    ok(f"ativo quadrado arredondado na célula: {tema}",
       'button[aria-checked="true"]' in css
       and "border-radius:16px" in css)
    ok(f"rótulo da navegação fluido até 320px: {tema}",
       "clamp(.58rem, 2.9vw, .8rem)" in css
       and "@media (max-width:360px)" in css)
    ok(f"segmentados em trilho escuro, ativo cinza: {tema}",
       "background:#2B2F33 !important" in css
       and "background:#5A6068 !important" in css
       and "border-radius:14px !important" in css)
    ok(f"placeholder legível nos campos: {tema}",
       "input::placeholder" in css
       and "color:var(--suave)" in css)
    ok(f"fonte nativa do aparelho, sem download: {tema}",
       "font-family:system-ui" in css
       and "fonts.googleapis" not in css
       and "@import" not in css)
    ok(f"números tabulares mantidos: {tema}",
       "tabular-nums" in css)
    ok(f"tablet com largura de leitura: {tema}",
       "@media (min-width:481px) and (max-width:900px)" in css
       and "max-width:760px" in css)
    ok(f"toque mínimo e input sem zoom: {tema}",
       "min-height:44px" in css
       and "font-size:16px" in css)
    ok(f"respiro do overlay preservado: {tema}",
       "--respiro-overlay:64px" in css)

readme = open(os.path.join(RAIZ, "README.md"),
              encoding="utf-8").read()
ok("guia Android no README",
   "Android (Chrome)" in readme
   and "Adicionar à tela inicial" in readme
   and "não um" in readme and "Play Store" in readme)
ok("fonte documentada no README",
   "Fonte e responsividade" in readme
   and "nativa do aparelho" in readme)

print(f"\n{TOTAL} verificações OK")
