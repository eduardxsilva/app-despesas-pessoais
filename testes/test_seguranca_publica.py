# -*- coding: utf-8 -*-
"""Segurança da distribuição pública (auditoria 2026-12-29).

Fail-closed sem credencial válida, mascaramento completo, CBOR e
base64url limitados, SQL de menor privilégio cobrindo todas as
tabelas, teto de upload e ausência de PAN/CVV.
Dados fictícios, sem rede. Rodar:
python testes/test_seguranca_publica.py
"""
import base64
import json
import os
import sys
import tempfile

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RAIZ)
import app  # noqa: E402
import gerar_jwt_supabase  # noqa: E402

app.DB_PATH = os.path.join(tempfile.mkdtemp(), "teste.db")
app.USA_SUPABASE = False
app._CONFIG_CACHE.update(config=None, origem=None)

TOTAL = 0


def ok(nome, condicao):
    global TOTAL
    TOTAL += 1
    assert condicao, f"FALHOU: {nome}"
    print(f"ok {TOTAL:02d} - {nome}")


def espera_erro(nome, funcao):
    try:
        funcao()
    except ValueError:
        ok(nome, True)
        return
    ok(nome, False)


# ---- PUB-HIGH-01: fail-closed sem credencial válida ----
segredos = {}
app._secret = lambda nome: segredos.get(nome)
ok("sem senha não abre", app.estado_senha_app() == "sem_senha"
   and not app.credencial_app_valida())
segredos["APP_PASSWORD_HASH"] = "gere-com-python-gerar_hash.py"
ok("hash de exemplo não preenchido não abre",
   app.estado_senha_app() == "hash_invalido"
   and not app.credencial_app_valida())
segredos["APP_PASSWORD_HASH"] = "pbkdf2-sha256$1000$AAAA$AAAA"
ok("hash fraco/curto não abre",
   app.estado_senha_app() == "hash_invalido"
   and not app.credencial_app_valida())
del segredos["APP_PASSWORD_HASH"]
segredos["APP_PASSWORD"] = "curta123"
ok("senha legada curta não abre",
   app.estado_senha_app() == "texto_claro_curto"
   and not app.credencial_app_valida())
segredos["APP_PASSWORD"] = "senha-legada-longa-ficticia"
ok("senha legada longa abre (compatibilidade)",
   app.estado_senha_app() == "texto_claro"
   and app.credencial_app_valida())
segredos.clear()
segredos["APP_PASSWORD_HASH"] = app.gerar_hash_senha(
    "senha-ficticia-longa-123", iteracoes=100_000)
ok("hash válido abre", app.estado_senha_app() == "hash"
   and app.credencial_app_valida()
   and app._hash_senha_valido(segredos["APP_PASSWORD_HASH"]))

fonte = open(os.path.join(RAIZ, "app.py"), encoding="utf-8").read()
trecho = fonte.split("def exigir_senha")[1].split("\ndef ")[0]
ok("exigir_senha é fail-closed, sem retorno aberto",
   "credencial_app_valida" in trecho
   and "if not senha_configurada():\n        return True"
   not in fonte)
ok("reautenticação não libera sem credencial",
   "if not credencial_app_valida():" in fonte
   .split("def exigir_reautenticacao")[1][:900])
ok("importar CSV pede reautenticação",
   'exigir_reautenticacao("importar CSV")' in fonte)
ok("sair limpa cache, backup pronto e linha de hash",
   all(chave in fonte.split("def _sair")[1].split("\ndef ")[0]
       for chave in ("_cache_dados", "backup_pronto",
                     "linha_hash_senha")))

# ---- Mascaramento em todos os nomes livres ----
doc = "123.456.789-09"  # sequencial fictício, só formato
divida = app.validar_divida(
    f"Credor {doc}", 100, 100, None, "em aberto", 0, 0, 0, None,
    "", banco=f"Banco {doc}", conta=f"Conta {doc}")
ok("credor, banco e conta da dívida mascarados",
   doc not in str(divida) and "123.456" not in str(divida))
config = app.validar_config({"recorrentes": [{
    "nome": f"Assinatura {doc}", "categoria": "Assinaturas",
    "valor": 10, "dia": 5, "tipo": "despesa",
    "pagamento": "Pix"}]})
ok("nome de recorrente mascarado",
   doc not in str(config["recorrentes"]))
meta = app.validar_meta(f"Meta {doc}", 1000)
ok("nome de meta mascarado", doc not in meta["nome"])
rotulo = app._rotulo_conta(
    {"name": f"Conta {doc}", "number": "123456789"})
ok("rótulo de conta sem documento e só últimos 4",
   doc not in rotulo and rotulo.endswith("····6789")
   and "123456789" not in rotulo)
app.criar_tabelas_locais()
app.inserir_lancamento("2026-12-01", "despesa", "Outros",
                       "Compra fictícia", 10, "Pix",
                       banco=f"Banco {doc}",
                       conta=f"Conta {doc}")
gravado = app.listar_lancamentos()[0]
ok("banco/conta gravados mascarados",
   doc not in str(gravado["banco"])
   and doc not in str(gravado["conta"]))

# ---- CBOR/base64url limitados (passkey) ----
aninhado = b"\x81" * 40 + b"\x00"
espera_erro("CBOR aninhado demais recusado",
            lambda: app._cbor_decodificar(aninhado))
espera_erro("CBOR truncado recusado",
            lambda: app._cbor_decodificar(b"\x5a\xff\xff\xff\xff"))
espera_erro("base64url gigante recusado",
            lambda: app._b64url_decodificar("A" * 200_001))
ok("CBOR simples continua decodificando",
   app._cbor_decodificar(b"\xa1\x61a\x01")[0] == {"a": 1})

# ---- Menor privilégio cobre todas as tabelas atuais ----
sql = open(os.path.join(
    RAIZ, "docs", "supabase-menor-privilegio.sql"),
    encoding="utf-8").read()
tabelas = ("lancamentos", "dividas", "configuracao", "auditoria",
           "metas", "reservas", "sessoes_persistentes", "passkeys")
ok("menor privilégio cria e protege as 8 tabelas",
   all(f"create table if not exists {t}" in sql
       and f"alter table {t} enable row level security" in sql
       and f"create policy app_despesas_tudo on {t}" in sql
       for t in tabelas))
ok("menor privilégio sem grant para anon/authenticated",
   "to anon" not in sql and "to authenticated" not in sql
   and "revoke all on" in sql)
schema = open(os.path.join(RAIZ, "docs", "supabase-schema.sql"),
              encoding="utf-8").read()
ok("schema com RLS nas 8 tabelas, sem política pública",
   all(f"alter table {t} enable row level security" in schema
       for t in tabelas)
   and "create policy" not in schema)

# ---- JWT do papel restrito: vida curta ----
token = gerar_jwt_supabase.gerar_jwt("segredo-ficticio-de-teste-123")
corpo = json.loads(base64.urlsafe_b64decode(
    token.split(".")[1] + "=="))
ok("SUPABASE_JWT vale 90 dias e só o papel do app",
   corpo["exp"] - corpo["iat"] == 90 * 86400
   and corpo["role"] == "app_despesas")

# ---- Configuração da hospedagem e componente ----
config_toml = open(os.path.join(
    RAIZ, ".streamlit", "config.toml"), encoding="utf-8").read()
ok("upload limitado e erro sem detalhe",
   "maxUploadSize = 5" in config_toml
   and 'showErrorDetails = "none"' in config_toml
   and "enableXsrfProtection = true" in config_toml
   and "gatherUsageStats = false" in config_toml)
componente = open(os.path.join(
    RAIZ, "componente_passkey", "index.html"),
    encoding="utf-8").read()
ok("componente passkey só aceita mensagem da janela pai",
   "evento.source !== window.parent" in componente
   and "getUserMedia" not in componente)

# ---- PCI DSS N/A: nenhum campo de cartão no código ----
ok("sem PAN/CVV no código (só nome do banco Pan)",
   all(termo not in fonte.lower() for termo in
       ("cvv", "cvc", "card_number", "numero_cartao",
        "número do cartão")))

print(f"\n{TOTAL} verificações de segurança pública OK")
