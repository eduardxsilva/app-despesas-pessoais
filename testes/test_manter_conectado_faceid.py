# -*- coding: utf-8 -*-
"""Manter conectado + Face ID/passkey: token, rotação, revogação,
expiração, hash no banco e verificação WebAuthn completa.
Rodar: python testes/test_manter_conectado_faceid.py"""
import hashlib, json, os, shutil, struct, sys, tempfile, time
RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOTAL = 0
def ok(nome, cond):
    global TOTAL; TOTAL += 1
    assert cond, f"FALHOU: {nome}"; print(f"ok {TOTAL:02d} - {nome}")

copia = tempfile.mkdtemp()
for nome in ("app.py", "icone.png"):
    if os.path.exists(os.path.join(RAIZ, nome)):
        shutil.copy(os.path.join(RAIZ, nome), copia)
shutil.copytree(os.path.join(RAIZ, "componente_passkey"),
                os.path.join(copia, "componente_passkey"))
sys.path.insert(0, copia); os.chdir(copia)
import app  # noqa

segredos = {"APP_PASSWORD_HASH": app.gerar_hash_senha(
    "senha-forte-de-teste", iteracoes=100_000)}
app._secret = lambda nome: segredos.get(nome)
app.USA_SUPABASE = False
app.criar_tabelas_locais()
agora = int(time.time())

# --- Token persistente ---
token, seletor = app.sessao_persistente_criar(agora)
ok("token criado seletor.verificador", bool(token) and "." in token)
linha = app._linha_sessao(seletor)
verificador = token.split(".", 1)[1]
ok("banco guarda hash, não o token",
   linha["token_hash"] != verificador
   and verificador not in str(linha)
   and linha["salt"])
ok("expiração de 30 dias",
   linha["expira_em"] - agora == 30 * 24 * 3600)
novo, sel2 = app.sessao_persistente_validar_e_rotacionar(token, agora + 10)
ok("token válido entra e rotaciona", bool(novo) and novo != token)
ok("rotação invalida o anterior",
   app.sessao_persistente_validar_e_rotacionar(token, agora + 11)[0]
   is None)
ok("token novo continua válido",
   app.sessao_persistente_validar_e_rotacionar(novo, agora + 12)[0]
   is not None)
ok("token adulterado não entra",
   app.sessao_persistente_validar_e_rotacionar(
       seletor + "." + "A" * 43, agora + 13)[0] is None)
ok("token malformado não entra",
   app.sessao_persistente_validar_e_rotacionar("lixo", agora)[0]
   is None)
# expirado
token_exp, _ = app.sessao_persistente_criar(
    agora - app.SESSAO_PERSISTENTE_SEGUNDOS - 10)
ok("expirado não entra",
   app.sessao_persistente_validar_e_rotacionar(token_exp, agora)[0]
   is None)
# revogado (sair)
token_sair, sel_sair = app.sessao_persistente_criar(agora)
app.sessao_persistente_revogar(sel_sair, agora)
ok("revogado ao sair não entra",
   app.sessao_persistente_validar_e_rotacionar(token_sair, agora)[0]
   is None)
ok("sessão revogada não está ativa",
   not app.sessao_persistente_ativa(sel_sair, agora))
# desconectar todos
t1, _ = app.sessao_persistente_criar(agora)
t2, _ = app.sessao_persistente_criar(agora)
app.sessoes_persistentes_revogar_todas(agora)
ok("desconectar todos revoga tudo",
   app.sessao_persistente_validar_e_rotacionar(t1, agora)[0] is None
   and app.sessao_persistente_validar_e_rotacionar(t2, agora)[0]
   is None)
# trocar a senha revoga
token_senha, _ = app.sessao_persistente_criar(agora)
segredos["APP_PASSWORD_HASH"] = app.gerar_hash_senha(
    "outra-senha-forte", iteracoes=100_000)
ok("trocar a senha revoga o token",
   app.sessao_persistente_validar_e_rotacionar(
       token_senha, agora)[0] is None)
segredos["APP_PASSWORD_HASH"] = app.gerar_hash_senha(
    "senha-forte-de-teste", iteracoes=100_000)

fonte = open(os.path.join(RAIZ, "app.py"), encoding="utf-8").read()
ok("caixa manter conectado desmarcada por padrão",
   '"Manter conectado neste aparelho", value=False' in fonte)
ok("cookie SameSite=Lax e Secure, sem URL",
   "SameSite=Lax; Secure" in fonte
   and "query_params" not in fonte.split("COOKIE_SESSAO")[1][:2000])
ok("limite HttpOnly na ajuda, fora da tela de entrada",
   "não oferece cookie HttpOnly" in fonte
   and "Manter conectado usa token revogável" not in fonte)
ok("ação sensível continua pedindo senha",
   "def exigir_reautenticacao" in fonte
   and "reautenticado_ate" in fonte)
ok("botão desconectar todos existe",
   '"Desconectar todos os aparelhos"' in fonte)
ok("SQL idempotente com RLS sem políticas",
   "create table if not exists sessoes_persistentes"
   in app.SQL_ATUALIZACAO_SUPABASE
   and "create table if not exists passkeys"
   in app.SQL_ATUALIZACAO_SUPABASE
   and "enable row level security" in app.SQL_ATUALIZACAO_SUPABASE)

# --- Passkey/WebAuthn com chave real ES256 ---
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
chave = ec.generate_private_key(ec.SECP256R1())
nums = chave.public_key().public_numbers()
x = nums.x.to_bytes(32, "big"); y = nums.y.to_bytes(32, "big")
cred_id_bruto = os.urandom(32)
cred_id = app._b64url_codificar(cred_id_bruto)
ORIGEM = "https://minhas-despesas.exemplo.app"
RP = "minhas-despesas.exemplo.app"

def cbor(valor):
    if isinstance(valor, int):
        if valor >= 0:
            return _cbor_cabeca(0, valor)
        return _cbor_cabeca(1, -1 - valor)
    if isinstance(valor, bytes):
        return _cbor_cabeca(2, len(valor)) + valor
    if isinstance(valor, str):
        bruto = valor.encode()
        return _cbor_cabeca(3, len(bruto)) + bruto
    if isinstance(valor, dict):
        saida = _cbor_cabeca(5, len(valor))
        for k, v in valor.items():
            saida += cbor(k) + cbor(v)
        return saida
    raise TypeError(valor)

def _cbor_cabeca(maior, argumento):
    if argumento < 24:
        return bytes([(maior << 5) | argumento])
    if argumento < 256:
        return bytes([(maior << 5) | 24, argumento])
    return bytes([(maior << 5) | 25]) + struct.pack(">H", argumento)

def client_data(tipo, desafio, origem=ORIGEM):
    return json.dumps({
        "type": tipo, "challenge": desafio, "origin": origem,
        "crossOrigin": False}).encode()

def auth_data(contador, com_credencial=False, flags_extra=0):
    flags = 0x01 | 0x04 | flags_extra  # UP + UV (Face ID)
    base = (hashlib.sha256(RP.encode()).digest()
            + bytes([flags]) + struct.pack(">I", contador))
    if com_credencial:
        cose = cbor({1: 2, 3: -7, -1: 1, -2: x, -3: y})
        base += (b"\x00" * 16
                 + struct.pack(">H", len(cred_id_bruto))
                 + cred_id_bruto + cose)
    return base

desafio = app._b64url_codificar(os.urandom(32))
attestation = cbor({
    "fmt": "none", "attStmt": {},
    "authData": auth_data(1, com_credencial=True, flags_extra=0x40)})
resposta_cadastro = {"id": cred_id, "response": {
    "clientDataJSON": app._b64url_codificar(
        client_data("webauthn.create", desafio)),
    "attestationObject": app._b64url_codificar(attestation)}}
gravado = app.passkey_verificar_cadastro(
    resposta_cadastro, desafio, ORIGEM, RP, agora)
ok("cadastro passkey verificado e gravado", gravado == cred_id)
linha_pk = app._linha_passkey(cred_id)
ok("banco guarda só chave pública",
   linha_pk["chave_x"] == app._b64url_codificar(x)
   and "privada" not in str(linha_pk).lower())
ok("passkey ativa listada", len(app.passkeys_ativas()) == 1)

def resposta_login(desafio, contador, origem=ORIGEM, chave_assina=None):
    cd = client_data("webauthn.get", desafio, origem)
    ad = auth_data(contador)
    assinatura = (chave_assina or chave).sign(
        ad + hashlib.sha256(cd).digest(),
        ec.ECDSA(hashes.SHA256()))
    return {"id": cred_id, "response": {
        "clientDataJSON": app._b64url_codificar(cd),
        "authenticatorData": app._b64url_codificar(ad),
        "signature": app._b64url_codificar(assinatura)}}

d2 = app._b64url_codificar(os.urandom(32))
ok("login Face ID com assinatura válida entra",
   app.passkey_verificar_login(
       resposta_login(d2, 2), d2, ORIGEM, RP, agora))
ok("contador repetido (clone) recusado",
   not app.passkey_verificar_login(
       resposta_login(d2, 2), d2, ORIGEM, RP, agora))
d3 = app._b64url_codificar(os.urandom(32))
ok("desafio errado recusado",
   not app.passkey_verificar_login(
       resposta_login(d3, 3), desafio, ORIGEM, RP, agora))
ok("origem errada recusada",
   not app.passkey_verificar_login(
       resposta_login(d3, 3, origem="https://evil.example"),
       d3, ORIGEM, RP, agora))
outra = ec.generate_private_key(ec.SECP256R1())
ok("assinatura de outra chave recusada",
   not app.passkey_verificar_login(
       resposta_login(d3, 3, chave_assina=outra),
       d3, ORIGEM, RP, agora))
app.passkeys_revogar_todas(agora)
ok("passkey revogada não entra",
   not app.passkey_verificar_login(
       resposta_login(d3, 4), d3, ORIGEM, RP, agora)
   and app.passkeys_ativas() == [])
ok("componente sem biometria caseira",
   "getUserMedia" not in open(os.path.join(
       RAIZ, "componente_passkey", "index.html"),
       encoding="utf-8").read())
print(f"\n{TOTAL} verificações OK")
