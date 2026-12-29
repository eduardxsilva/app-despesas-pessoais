# -*- coding: utf-8 -*-
"""Correção 28/12 noite: aluguel dia 05 no salário anterior,
pessoas expansíveis na Análise e sistema único de caixas.

Rodar: python testes/test_bolsos_aluguel_pessoas_layout.py
"""
import os
import shutil
import sys
import tempfile
from datetime import date, datetime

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

# --- fronteira dos bolsos -------------------------------------------
for dia, esperado in ((5, "salario"), (14, "salario"),
                      (15, "adiantamento"), (16, "adiantamento"),
                      (20, "adiantamento"), (21, "salario"),
                      (25, "salario")):
    ok(f"dia {dia:02d} cai em {esperado}",
       app.bolso_da_data(date(2027, 1, dia)) == esperado)
ok("ciclo que paga o começo do mês é o salário anterior",
   app._ciclo_do_vencimento(date(2027, 2, 5)) == (2027, 1, "salario")
   and app._ciclo_do_vencimento(date(2027, 1, 16))
   == (2027, 1, "adiantamento")
   and app._ciclo_do_vencimento(date(2027, 1, 25))
   == (2027, 1, "salario"))
ok("dias configuráveis mudam a fronteira",
   app.bolso_da_data(date(2027, 1, 9), corte=18,
                     dia_adiantamento=10) == "salario"
   and app.bolso_da_data(date(2027, 1, 10), corte=18,
                         dia_adiantamento=10) == "adiantamento"
   and app.bolso_da_data(date(2027, 1, 18), corte=18,
                         dia_adiantamento=10) == "adiantamento"
   and app.bolso_da_data(date(2027, 1, 19), corte=18,
                         dia_adiantamento=10) == "salario"
   and app._ciclo_do_vencimento(date(2027, 2, 9),
                                dia_adiantamento=10, corte=18)
   == (2027, 1, "salario"))

# --- aluguel dia 05: janeiro paga 05/02, fevereiro não duplica ------
cfg = app.validar_config({
    "liquido_padrao": 4000, "adiantamento": 1500,
    "recorrentes": [
        {"nome": "Aluguel", "valor": 900, "dia": 5,
         "tipo": "despesa", "categoria": "Moradia"},
        {"nome": "Internet", "valor": 100, "dia": 16,
         "tipo": "despesa", "categoria": "Contas e serviços"},
        {"nome": "Energia", "valor": 210, "dia": 25,
         "tipo": "despesa", "categoria": "Contas e serviços"}]})
jan = app.ciclo_bolsos(2027, 1, config=cfg)
fev = app.ciclo_bolsos(2027, 2, config=cfg)
adi_jan = jan["bolsos"]["adiantamento"]
sal_jan = jan["bolsos"]["salario"]
sal_fev = fev["bolsos"]["salario"]
ok("adiantamento de janeiro só com vencimento 15 a 20",
   [i["nome"] for i in adi_jan["itens_comprometidos"]]
   == ["Internet"]
   and adi_jan["itens_comprometidos"][0]["data"] == "2027-01-16"
   and adi_jan["comprometido"] == 100.0)
ok("segunda quinzena de janeiro desconta o aluguel de 05/02",
   {(i["nome"], i["data"]) for i in sal_jan["itens_comprometidos"]}
   == {("Energia", "2027-01-25"), ("Aluguel", "2027-02-05")}
   and sal_jan["comprometido"] == 1110.0
   and jan["janela_salario"] == ("2027-01-21", "2027-02-14"))
ok("fevereiro não duplica o aluguel de 05/02",
   {(i["nome"], i["data"]) for i in sal_fev["itens_comprometidos"]}
   == {("Energia", "2027-02-25"), ("Aluguel", "2027-03-05")})
ciclos = [app.ciclo_bolsos(2027, mes, config=cfg)
          for mes in range(1, 13)]
alugueis = [i["data"] for c in ciclos
            for b in c["bolsos"].values()
            for i in b["itens_comprometidos"]
            if i["nome"] == "Aluguel"]
ok("12 ciclos contam cada aluguel uma vez só",
   len(alugueis) == 12 and len(set(alugueis)) == 12
   and alugueis[0] == "2027-02-05" and alugueis[-1] == "2028-01-05")
ok("balanço do ciclo fecha entra menos saiu menos vai sair",
   all(c["agregado"]["fecha"] for c in ciclos)
   and jan["agregado"]["entra"] == 4000.0
   and jan["agregado"]["comprometido"] == 1210.0
   and jan["agregado"]["sobra"] == 2790.0)

# --- linha única: chevron pequeno, título escapado -------------------
html_linha = app._html_linha_compacta(
    "<b>Nome comprido</b>", "detalhe", "R$ 1.234,56",
    avatar="Nome", clicavel=True)
ok("linha clicável tem um chevron integrado e escapa o título",
   html_linha.count('class="chevron"') == 1
   and "com-avatar" in html_linha and "clicavel" in html_linha
   and "<b>Nome" not in html_linha
   and "&lt;b&gt;" in html_linha)
css = app.css_tema(False)
ok("CSS da grade única e do botão sobreposto",
   "grid-template-columns:40px minmax(0,1fr) auto 16px" in css
   and "height:56px" in css
   and "text-overflow:ellipsis" in css
   and "font-variant-numeric:tabular-nums" in css
   and 'st-key-linha_clicavel_' in css
   and "position:absolute" in css)
ok("CSS da navegação inteira e do cabeçalho sem colisão",
   "st-key-nav_principal" in css
   and "stElementToolbar" in css
   and "stHeaderActionElements" in css
   and "atalhos_inicio" not in css)

# --- nome curto de banco e frase de idade ----------------------------
ok("nome curto de banco na linha",
   app.nome_curto_banco(
       "NU PAGAMENTOS S.A. - INSTITUIÇÃO DE PAGAMENTO") == "Nubank"
   and app.nome_curto_banco("Itaú Unibanco S.A.") == "Itaú"
   and app.nome_curto_banco("C6 BANK") == "C6"
   and app.titulo_curto_conta(
       "NU PAGAMENTOS S.A. - INSTITUIÇÃO DE PAGAMENTO",
       "Conta corrente ····4821") == "Nubank ····4821")
ok("idade dos dados em frase humana, fresca some",
   app._frase_idade_dados(None) == ""
   and app._frase_idade_dados(30) == ""
   and app._frase_idade_dados(60) == ""
   and app._frase_idade_dados(299) == ""
   and "5 min" in app._frase_idade_dados(300)
   and "17 min" in app._frase_idade_dados(1048)
   and "cache" not in app._frase_idade_dados(1048)
   and "1048" not in app._frase_idade_dados(1048))
ok("sistema de respiro: sem margem negativa de texto",
   '[data-testid="stCaptionContainer"]' in css
   and "margin-bottom:0 !important" in css
   and 'div[data-testid="stVerticalBlock"] { gap:16px; }' in css
   and "h3 { margin:16px 0 0 !important" in css)
ok("textos soltos centralizados, cartão e campo preservados",
   "h2, h3, h4, h5 { text-align:center !important; }" in css
   and '[data-testid="stCaptionContainer"] p' in css
   and "text-align:center !important" in css
   and ('div[data-testid="stMarkdownContainer"]'
        ':not(:has(div)) p') in css
   and ".linha-c .valor" in css
   and "text-align:right !important" in css
   and '[data-testid="stWidgetLabel"] p' in css
   and ".st-key-cabecalho_app p" in css)
css_escuro = app.css_tema(True)
ok("centralização vale também no tema escuro",
   "h2, h3, h4, h5 { text-align:center !important; }"
   in css_escuro)

# --- AppTest: pessoas expansíveis, sem atalhos, sem alerta repetido --
app.salvar_config(cfg)
app.salvar_saldos_bancos([{
    "indice": 0, "banco": "NU PAGAMENTOS S.A. - INSTITUIÇÃO "
    "DE PAGAMENTO", "banco_original": "", "item_hash": "b" * 16,
    "saldo_total": 5000.0,
    "saldos": [["Conta ····4821", 5000.0, "3" * 16, "BANK"]]}],
    quando=datetime(2026, 12, 28, 17, 5))
app.salvar_reserva({"nome": "Reserva teste", "valor": 1000.0,
                    "banco": "", "data_prevista": "2027-01-05"})
for i in range(12):
    app.inserir_lancamento(
        "2026-12-10", "despesa", "Transferências",
        f"Pix enviado - Pessoa Teste {i:02d}", 10.0 + i, "Pix",
        0, 1, origem_id=f"pluggy:pessoa{i}")

from streamlit.testing.v1 import AppTest  # noqa: E402


def textos(at):
    out = []
    for tipo in ("markdown", "caption", "metric", "info",
                 "warning", "error", "success", "text"):
        for el in getattr(at, tipo, []) or []:
            for attr in ("value", "body", "label"):
                v = getattr(el, attr, None)
                if v:
                    out.append(str(v))
    out += [b.label or "" for b in at.button]
    return "\n".join(out)


def abrir(secao):
    at = AppTest.from_file(os.path.join(copia, "app.py"),
                           default_timeout=60)
    # Fail-closed: credencial fictícia + sessão autenticada.
    at.secrets["APP_PASSWORD_HASH"] = "pbkdf2-sha256$100000$c2FsLWZpY3RpY2lvLTEyMw==$LCcODJhKM/P7EQU3wCt1q6MQXoTPJhccy2k8snC4Sc0="
    at.session_state["autenticado"] = True
    at.session_state["navegacao_principal"] = secao
    at.run()
    return at


at = abrir("Início")
texto = textos(at)
ok("Início sem atalhos duplicando a navegação",
   not at.exception
   and not [b for b in at.button
            if str(b.key or "").startswith("atalho_")])
ok("Início sem alerta repetindo a conta do cartão",
   "Saldo livre é disponível menos reservas" not in texto)

at = abrir("Análise")
texto = textos(at)
ok("pessoas visíveis na Análise com busca e contador",
   not at.exception
   and "Pessoas (Pix e transferências)" in texto
   and "Mostrando 5 de 12 pessoa(s)" in texto
   and any((b.label or "").startswith("Ver mais pessoas")
           for b in at.button)
   and any(t.label == "Buscar pessoa" for t in at.text_input))
botao = next(b for b in at.button
             if (b.label or "").startswith("Ver mais pessoas"))
botao.click().run()
texto = textos(at)
ok("Ver mais pessoas abre o restante",
   not at.exception
   and "Mostrando 12 de 12 pessoa(s)" in texto
   and any((b.label or "").startswith("Ver menos pessoas")
           for b in at.button))
busca = next(t for t in at.text_input if t.label == "Buscar pessoa")
busca.set_value("Pessoa Teste 03").run()
texto = textos(at)
ok("busca de pessoa filtra e reseta a expansão",
   not at.exception and "Mostrando 1 de 1 pessoa(s)" in texto)

print(f"\n{TOTAL} verificações OK")
