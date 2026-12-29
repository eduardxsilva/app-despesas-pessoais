# -*- coding: utf-8 -*-
"""Regressão: HTML cru nunca aparece como código na tela.

Causa do bug: HTML indentado em st.markdown com uma linha em
branco no meio (detalhe vazio) encerrava o bloco HTML e as
linhas seguintes, indentadas, viravam bloco de código
Markdown — "</div> <div><strong>R$ ...</strong></div>" visível
no agregado dos dois bolsos.

Dados sintéticos, cópia isolada, AppTest 9 seções x 2 temas.
Rodar: python testes/test_html_cru.py
"""

import os
import re
import shutil
import sys
import tempfile
from datetime import date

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

# --- unidade: linha de composição nunca quebra em bloco de código ---
for detalhe in ("", "detalhe qualquer"):
    linha = app._html_linha_composicao(
        "Comprometido nos dois bolsos", detalhe, "R$ 100,00",
        forte=True)
    ok(f"linha de composição em uma linha só (detalhe={detalhe!r})",
       "\n" not in linha
       and linha.startswith('<div class="linha-c')
       and linha.endswith("</div>")
       and 'class="valor' in linha
       and "R$ 100,00" in linha)

ok("escape continua valendo na linha de composição",
   "<script>" not in app._html_linha_composicao(
       "<script>x</script>", "<b>y</b>", "R$ 1,00"))

# --- unidade: o colapso de indentação elimina o bloco de código ---
cru = ('<div class="linha-analise">\n'
       '              <div><strong>Comprometido</strong>\n'
       '              \n'
       '              </div>\n'
       '              <div><strong>R$ 100,00</strong></div>\n'
       '            </div>')
colapsado = app._html_sem_indentacao(cru)
ok("HTML indentado com linha em branco colapsa para uma linha",
   "\n" not in colapsado
   and "    " not in colapsado
   and colapsado.startswith('<div class="linha-analise">')
   and "<strong>R$ 100,00</strong>" in colapsado)

# --- varredura de origem: HTML de conteúdo só pelo helper -----------
fonte = open(os.path.join(copia, "app.py"), encoding="utf-8").read()
ok("unsafe_allow_html só no helper e no CSS do tema",
   fonte.count("unsafe_allow_html=True") == 2
   and "_markdown_html(" in fonte)
ok("nenhum st.markdown de HTML multilinha fora do helper",
   not re.search(r'st\.markdown\(\s*\n?\s*f?"""<div', fonte)
   and not re.search(r'\.markdown\(\s*\n?\s*f?"""<div', fonte))

# --- números do agregado: fecha mesmo com já saiu > entra -----------
cfg = app.validar_config({
    "liquido_padrao": 3000, "adiantamento": 1200,
    "recorrentes": [
        {"nome": "Conta sintética", "categoria": "Contas e serviços",
         "valor": 250, "dia": 10, "tipo": "despesa",
         "pagamento": "Pix"}]})
hoje = date.today()
lancamentos = [{
    "data": hoje.isoformat(), "tipo": "despesa",
    "categoria": "Alimentação", "descricao": "Gasto sintético",
    "valor": 4500.0, "pago": 1, "transferencia_interna": 0}]
ciclo = app.ciclo_bolsos(hoje.year, hoje.month, config=cfg,
                         lancamentos=lancamentos)
ag = ciclo["agregado"]
ok("já saiu pode passar do líquido e a conta continua fechando",
   ag["saiu"] == 4500.0 and ag["entra"] == 3000.0
   and ag["fecha"]
   and round(ag["entra"] - ag["comprometido"] - ag["saiu"], 2)
   == ag["sobra"])

# --- AppTest: 9 seções x 2 temas, nenhuma tag como texto ------------
app.salvar_config(cfg)
app.inserir_lancamento(
    hoje.isoformat(), "despesa", "Alimentação",
    "Mercado sintético", 4500.0, "Pix", 0, 1,
    origem_id="pluggy:htmlcru1")
app.salvar_reserva({"nome": "Reserva sintética", "valor": 300.0,
                    "banco": "", "data_prevista":
                    hoje.isoformat()})

from streamlit.testing.v1 import AppTest  # noqa: E402

TAG_CRU = re.compile(r"</?(?:div|span|strong|br)\b")


def markdowns(at):
    return [str(m.value) for m in at.markdown if m.value]


def html_vazando(at):
    """Markdown que o navegador mostraria como código cru.

    HTML pretendido chega numa linha só; vazamento é markdown
    com tag em linha indentada (4+ espaços) ou depois de linha
    em branco — exatamente o bloco de código do bug.
    """
    vazamentos = []
    for texto in markdowns(at):
        if "<style>" in texto:
            continue
        linhas = texto.splitlines()
        for i, linha in enumerate(linhas):
            if TAG_CRU.search(linha) and (
                    linha.startswith("    ")
                    or (i > 0 and not linhas[i - 1].strip()
                        and linha[:1].isspace())):
                vazamentos.append(texto[:200])
                break
            if TAG_CRU.search(linha) and "\n\n" in texto:
                vazamentos.append(texto[:200])
                break
    return vazamentos


for escuro in (False, True):
    for secao in ("Visão", "Lançamentos", "Análise",
                  "Planejamento", "Metas", "Reservas",
                  "Dívidas", "Banco", "Dados"):
        at = AppTest.from_file(os.path.join(copia, "app.py"),
                               default_timeout=60)
        # Fail-closed: credencial fictícia + sessão autenticada.
        at.secrets["APP_PASSWORD_HASH"] = "pbkdf2-sha256$100000$c2FsLWZpY3RpY2lvLTEyMw==$LCcODJhKM/P7EQU3wCt1q6MQXoTPJhccy2k8snC4Sc0="
        at.session_state["autenticado"] = True
        at.session_state["tema_escuro"] = escuro
        at.session_state["navegacao_principal"] = secao
        at.run()
        rotulo = f"{secao} {'escuro' if escuro else 'claro'}"
        ok(f"sem exceção: {rotulo}", not at.exception)
        ok(f"nenhum HTML cru vazando: {rotulo}",
           not html_vazando(at))

# agregado dos bolsos: valores formatados e explicação do período
at = AppTest.from_file(os.path.join(copia, "app.py"),
                       default_timeout=60)
# Fail-closed: credencial fictícia + sessão autenticada.
at.secrets["APP_PASSWORD_HASH"] = "pbkdf2-sha256$100000$c2FsLWZpY3RpY2lvLTEyMw==$LCcODJhKM/P7EQU3wCt1q6MQXoTPJhccy2k8snC4Sc0="
at.session_state["autenticado"] = True
at.session_state["navegacao_principal"] = "Planejamento"
at.run()
next(b for b in at.button if b.key == "painel_plan_bolsos").click().run()
texto = "\n".join(markdowns(at)
                  + [str(c.value) for c in at.caption if c.value])
ok("agregado dos bolsos com detalhe de período e composição",
   "Agregado dos dois bolsos" in texto
   and "Comprometido nos dois bolsos" in texto
   and "item a item nos bolsos acima" in texto
   and "Já saiu nos dois bolsos" in texto
   and "lançamentos pagos de despesa e investimento" in texto
   and "Sobra do ciclo" in texto)
ok("já saiu maior que entra atrás de Como funciona",
   "Como funciona" in [str(b.label) for b in at.button]
   and "passa do que entra neste mês" not in texto)
ok("valor do agregado em linha HTML única, não em código",
   any("Comprometido nos dois bolsos" in m and "\n" not in m
       for m in markdowns(at)))

print(f"\n{TOTAL} verificações OK")
