"""Tema escuro lembrado ao sair e voltar.

Cookie md_tema (só "escuro"/"claro", preferência não sensível)
lido antes da tela de senha + cópia na configuração do banco
reaplicada após o login. Sair revoga a sessão, nunca o tema.
"""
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

# Banco isolado via APP_DB_PATH, como na subida do app:
# tabelas criadas antes de gravar/ler a preferência.
app.criar_tabelas_locais()
ok("sem escolha salva, preferência é None",
   app.carregar_tema_preferencia() is None)
app.gravar_tema_preferencia(True)
ok("escuro gravado e relido do banco",
   app.carregar_tema_preferencia() is True)
app.gravar_tema_preferencia(False)
ok("claro gravado e relido do banco",
   app.carregar_tema_preferencia() is False)

ok("cookie de tema é md_tema com 1 ano",
   app.COOKIE_TEMA == "md_tema"
   and app.TEMA_COOKIE_SEGUNDOS == 365 * 24 * 60 * 60)
ok("cookie só carrega escuro/claro, nada sensível",
   "'escuro' if escuro else 'claro'" in fonte
   and "SameSite=Lax; Secure" in fonte)
ok("cookie lido antes da tela de senha",
   fonte.index("_tema_cookie_ler()")
   < fonte.index("if not exigir_senha()"))
ok("preferência do banco reaplica após o login",
   "carregar_tema_preferencia()" in fonte.split(
       "if not exigir_senha()")[1].split("criar_tabelas")[0])
ok("toggle grava cookie e banco",
   "gravar_tema_preferencia(escuro)" in fonte
   and '_cookie_tema_pendente"] = escuro' in fonte)
trecho_sair = fonte.split("def _sair")[1].split("def ")[0]
ok("sair não apaga o tema",
   "tema" not in trecho_sair and "md_tema" not in trecho_sair)

print(f"\n{TOTAL} verificações OK")
