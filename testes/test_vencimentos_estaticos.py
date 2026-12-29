"""Regressão 29/12: vencimentos estáticos + erro do print.

1. "Vencimentos nao precisam ser clicaveis": lista do Início
   sem botão, sem chevron, sem detalhe ao clicar.
2. StreamlitWidgetAlreadyInstantiated cortado no print:
   clicar num vencimento/atalho escrevia em
   navegacao_principal depois de o widget já existir.
   Navegação do corpo do script agora é pendente e aplicada
   antes de o widget nascer.
3. Log com centenas de "missing ScriptRunContext": thread de
   leitura paralela tocava st.session_state sem contexto.
"""
import logging
import os
import sys
import tempfile
import threading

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
trecho = fonte.split('st.subheader("Próximos vencimentos")')[1]
trecho = trecho.split("_alertas_inicio")[0]
ok("título novo e nenhum título antigo",
   "Vencimentos pendentes" not in fonte)
ok("itens sem linha clicável (só o botão Ver todos)",
   "_linha_clicavel" not in trecho
   and trecho.count("st.button") == 1
   and "vencimento_" not in trecho)
ok("expansível Ver todos / Ver menos com contador coerente",
   '"Ver menos"' in trecho and "Ver todos (" in trecho
   and "exibidos_venc" in trecho
   and "vencimentos_todos" in trecho)
ok("vencimentos em lista compacta estática com data e valor",
   "_lista_compacta(linhas_venc)" in trecho
   and '"detalhe"' in trecho and '"valor"' in trecho)
ok("nenhuma navegação direta no corpo após o widget",
   '_ir_para_aba("Lançamentos")()' not in fonte
   and fonte.count("_ir_para_aba(destino)()") == 1
   and "_ir_para_aba(destino)()" in fonte.split(
       "def _aplicar_nav_pendente")[1].split("def ")[0])
ok("atalho do detalhe usa navegação pendente",
   "_navegar_para(destino)" in fonte)
ok("pendente aplicada antes do widget de navegação",
   fonte.index("_aplicar_nav_pendente()")
   < fonte.index('key="navegacao_principal"'))

# Navegação pendente: guarda e aplica uma vez só.
estado = {}
app.st.session_state.clear()
app._navegar_para("Dívidas")
ok("destino guardado sem tocar no widget",
   app.st.session_state.get("_nav_pendente") == "Dívidas"
   and "navegacao_principal" not in app.st.session_state)
app._aplicar_nav_pendente()
ok("aplicada: Mais/Dívidas e pendente limpo",
   app.st.session_state.get("navegacao_principal") == "Mais"
   and app.st.session_state.get("sub_mais") == "Dívidas"
   and "_nav_pendente" not in app.st.session_state)
app._aplicar_nav_pendente()
ok("segunda aplicação é no-op",
   app.st.session_state.get("navegacao_principal") == "Mais")

# Thread sem contexto: _cache_ativo não avisa nem quebra.
registros = []


class Coletor(logging.Handler):
    def emit(self, record):
        registros.append(record.getMessage())


raiz = logging.getLogger()
coletor = Coletor(level=logging.WARNING)
raiz.addHandler(coletor)
resultado = []
t = threading.Thread(
    target=lambda: resultado.append(app._cache_ativo()))
t.start()
t.join()
raiz.removeHandler(coletor)
ok("thread de leitura: cache inativo sem aviso de contexto",
   resultado == [False]
   and not any("ScriptRunContext" in r for r in registros))
ok("leitura paralela mantida (sem voltar a sequencial)",
   fonte.count("ThreadPoolExecutor") >= 3)

print(f"\n{TOTAL} verificações OK")
