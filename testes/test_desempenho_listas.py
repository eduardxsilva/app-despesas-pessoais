# -*- coding: utf-8 -*-
"""Desempenho e listas compactas: cache de sessão com
invalidação em escrita, TTL/idade declarada, memoização,
painéis preguiçosos e padrão compacto agrupado.
Rodar: python testes/test_desempenho_listas.py
"""

import os
import shutil
import sys
import tempfile
import time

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
os.makedirs(os.path.join(copia, ".streamlit"), exist_ok=True)
shutil.copy(os.path.join(RAIZ, ".streamlit", "config.toml"),
            os.path.join(copia, ".streamlit", "config.toml"))
sys.path.insert(0, copia)
os.chdir(copia)
import app  # noqa: E402
import streamlit as st  # noqa: E402

app.USA_SUPABASE = False
app.criar_tabelas_locais()

config_toml = open(os.path.join(
    RAIZ, ".streamlit", "config.toml"), encoding="utf-8").read()
ok("magic desligado no config (AST não reprocessa por clique)",
   "magicEnabled = false" in config_toml)

# --- cache: leitura repetida não relê; escrita invalida ---
st.session_state["_cache_forcar"] = True
app.invalidar_cache_dados()
app.inserir_lancamento("2026-12-01", "despesa", "Mercado",
                       "Compra cache", 10.0, "Pix", 0, 1)
primeira = app.listar_lancamentos()
ok("primeira leitura traz o lançamento",
   any(l["descricao"] == "Compra cache" for l in primeira))
# escrita direta no SQLite por fora do app NÃO aparece no cache
# (é o comportamento declarado, com TTL e botão Atualizar)
conn = app.conectar()
conn.execute(
    "INSERT INTO lancamentos (data,tipo,categoria,descricao,"
    "valor,pagamento) VALUES ('2026-12-02','despesa','Mercado',"
    "'Fora do app',5,'Pix')")
# commit sem invalidar: simula outro processo escrevendo
import sqlite3  # noqa: E402
sqlite3.Connection.commit(conn)
conn.close()
segunda = app.listar_lancamentos()
ok("cache serve a leitura anterior dentro do TTL",
   not any(l["descricao"] == "Fora do app" for l in segunda))
idade = app.idade_cache_dados()
ok("idade do cache é mensurável para declarar na tela",
   idade is not None and idade >= 0)
app.invalidar_cache_dados()
terceira = app.listar_lancamentos()
ok("invalidar (botão Atualizar) relê e traz o novo",
   any(l["descricao"] == "Fora do app" for l in terceira))

# escrita pelo próprio app invalida na hora
app.inserir_lancamento("2026-12-03", "despesa", "Mercado",
                       "Escrita do app", 7.0, "Pix", 0, 1)
quarta = app.listar_lancamentos()
ok("escrita do app invalida o cache imediatamente",
   any(l["descricao"] == "Escrita do app" for l in quarta))

# TTL vencido relê
app.listar_lancamentos()
cache = st.session_state["_cache_dados"]
for chave in list(cache):
    quando, valor = cache[chave]
    cache[chave] = (quando - app.CACHE_TTL_SEGUNDOS - 5, valor)
ok("TTL vencido não serve dado velho",
   app._cache_obter("lancamentos:0:20000") is None)

# superconjunto: incluir_excluidos serve para a filtrada
app.invalidar_cache_dados()
completos = app.listar_lancamentos(incluir_excluidos=True)
filtrados = app.listar_lancamentos()
ok("leitura completa em cache serve para a filtrada",
   len(filtrados) <= len(completos))

# --- memoização por assinatura ---
lancamentos = app.listar_lancamentos()
from datetime import date  # noqa: E402
destinos1 = app.destinos_recorrentes(
    lancamentos, date(2026, 1, 1), date(2026, 12, 31), {})
memo_antes = len(st.session_state.get("_memo_computacoes", {}))
destinos2 = app.destinos_recorrentes(
    lancamentos, date(2026, 1, 1), date(2026, 12, 31), {})
ok("memoização reutiliza destinos com mesma assinatura",
   destinos1 == destinos2 and memo_antes >= 1)
versao_antes = app.versao_dados()
app.inserir_lancamento("2026-12-04", "despesa", "Mercado",
                       "Outra escrita", 3.0, "Pix", 0, 1)
ok("escrita sobe a versão e limpa a memoização",
   app.versao_dados() > versao_antes
   and not st.session_state.get("_memo_computacoes"))

# --- listas compactas ---
for escuro in (False, True):
    css = app.css_tema(escuro)
    tema = "escuro" if escuro else "claro"
    ok(f"lista compacta agrupada com divisórias: {tema}",
       ".lista-compacta" in css and ".linha-c" in css
       and "border-bottom:1px solid" in css)
    ok(f"valor à direita tabular e negativo em vermelho: {tema}",
       ".linha-c .valor" in css and "tabular-nums" in css
       and ".valor.negativo" in css)
    ok(f"linha clicável com chevron de 48px: {tema}",
       "st-key-linha_clicavel_" in css
       and "flex:0 0 48px" in css)
    # UX/UI 28/12: título quebra por palavra (máx. 2 linhas) e o
    # valor nunca quebra — anywhere no valor era o defeito do print.
    ok(f"nome longo quebra sem esconder o valor: {tema}",
       "overflow-wrap:break-word" in css
       and "-webkit-line-clamp:2" in css
       and "white-space:nowrap !important" in css)

html_linha = app._html_linha_compacta(
    "<b>Nome</b>", "detalhe <i>x</i>", "- R$ 10,00",
    classe_valor="negativo")
ok("linha compacta escapa HTML do título e do detalhe",
   "<b>Nome</b>" not in html_linha
   and "&lt;b&gt;" in html_linha
   and "valor negativo" in html_linha)

fonte = open(os.path.join(copia, "app.py"), encoding="utf-8").read()
ok("sem expander renderizando conteúdo fechado",
   "st.expander(" not in fonte and ".expander(" not in fonte)
ok("painéis preguiçosos no lugar dos expanders",
   fonte.count("_painel_preguicoso(") >= 15)
ok("botão Atualizar e idade dos dados em frase humana",
   "Atualizar" in fonte and "_frase_idade_dados" in fonte
   and "Dados em cache de" not in fonte)
ok("feedback de carregamento na primeira leitura",
   "Carregando seus dados" in fonte)

# --- AppTest: seções com listas, ocultar valores ---
from streamlit.testing.v1 import AppTest  # noqa: E402

for escuro in (False, True):
    for secao in ("Visão", "Lançamentos", "Análise",
                  "Planejamento", "Metas", "Reservas",
                  "Dívidas", "Banco", "Dados"):
        at = AppTest.from_file(os.path.join(copia, "app.py"),
                               default_timeout=60)
        at.session_state["tema_escuro"] = escuro
        at.session_state["ocultar_valores"] = True
        at.session_state["navegacao_principal"] = secao
        at.run()
        ok(f"sem exceção: {secao} "
           f"{'escuro' if escuro else 'claro'} ocultando",
           not at.exception)
        # clique repetido (rerun) também sem exceção
        at.run()
        ok(f"clique repetido sem exceção: {secao}",
           not at.exception)

# destinos demais não renderizam fechados
at = AppTest.from_file(os.path.join(copia, "app.py"),
                       default_timeout=60)
at.session_state["navegacao_principal"] = "Visão"
at.run()
texto = " ".join(str(m.value) for m in at.markdown)
ok("Visão renderiza sem exceção com listas compactas",
   not at.exception)

print(f"\n{TOTAL} verificações OK")
