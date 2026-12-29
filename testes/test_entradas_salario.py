"""Entradas do salário: configuração, aliases, aviso sem zero
enganoso, meses especiais e evolução futura com salário."""
import os
import shutil
import sys
import tempfile
from datetime import date, datetime

# Cópia isolada: o banco local nasce vazio, sem configuração de
# testes anteriores vazando para este cenário.
_COPIA = tempfile.mkdtemp()
shutil.copy(os.path.join(os.path.dirname(__file__), "..", "app.py"),
            os.path.join(_COPIA, "app.py"))
sys.path.insert(0, _COPIA)
import app  # noqa: E402

TOTAL = 0


def ok(nome, condicao):
    global TOTAL
    assert condicao, f"FALHOU: {nome}"
    TOTAL += 1
    print(f"ok {TOTAL} - {nome}")


# Aliases e formatos antigos não viram zero
cfg = app.validar_config({
    "salario_liquido": "3.000,00", "valor_adiantamento": "1.200,00",
    "dia_do_adiantamento": 15,
    "meses_especiais": {"02/2027": "2.700,00"}})
ok("aliases de salário e adiantamento lidos",
   cfg["liquido_padrao"] == 3000.0 and cfg["adiantamento"] == 1200.0)
ok("mês especial em formato antigo normalizado",
   cfg["liquido_especial"] == {"2027-02": 2700.0})

HOJE = date(2026, 12, 28)
dados = app.progressao_meses(1000.0, hoje=HOJE, meses=4, config=cfg,
                             lancamentos=[], reservas=[], dividas=[])
fev = dados["meses"][2]
ok("progressão configurada tem entradas",
   dados["configurado"] and dados["entradas_configuradas"])
ok("mês especial entra na progressão",
   fev["mes"] == 2 and fev["entra_total"] == 2700.0
   and fev["adiantamento"] == 1200.0 and fev["salario"] == 1500.0)
ok("acumulado fecha com entradas",
   all(abs((dados["meses"][i-1]["saldo"]
            + dados["meses"][i]["resultado"])
           - dados["meses"][i]["saldo"]) < 0.01
       for i in range(1, len(dados["meses"]))))

vazia = app.progressao_meses(1000.0, hoje=HOJE, meses=4, config={},
                             lancamentos=[], reservas=[], dividas=[])
ok("sem configuração: status declara, não finge verdade",
   not vazia["configurado"]
   and not vazia["entradas_configuradas"])

# Evolução futura inclui salário projetado; sem config, marca
lanc = [{"id": 1, "descricao": "Assinatura", "valor": 50.0,
         "data": "2027-02-10", "tipo": "despesa",
         "categoria": "Assinaturas", "pago": 0}]
hist = app.analisar_historico(lanc, date(2027, 2, 1),
                              date(2027, 2, 28), config=cfg,
                              hoje=HOJE)
item = hist["evolucao"][0]
ok("evolução futura soma salário projetado do mês especial",
   item["entradas_projetadas"] == 2700.0
   and item["entradas"] == 2700.0 and item["saldo"] == 2650.0)
hist0 = app.analisar_historico(lanc, date(2027, 2, 1),
                               date(2027, 2, 28), config={},
                               hoje=HOJE)
ok("evolução futura sem config marca não configurado",
   hist0["evolucao"][0]["entradas_configuradas"] is False
   and hist0["evolucao"][0]["entradas_projetadas"] == 0.0)

# AppTest: sem configuração, aviso + botão, sem zero enganoso
from streamlit.testing.v1 import AppTest  # noqa: E402

app.criar_tabelas_locais()
app.salvar_saldos_bancos([{
    "indice": 0, "banco": "Banco Alfa", "banco_original": "",
    "item_hash": "a" * 16, "saldo_total": 1000.0,
    "saldos": [["Conta ····1111", 1000.0, "1" * 16, "BANK"]]}],
    quando=datetime(2026, 12, 28, 17, 5))


def abrir(secao, escuro=False):
    at = AppTest.from_file(
        os.path.join(_COPIA, "app.py"), default_timeout=60)
    # Fail-closed: credencial fictícia + sessão autenticada.
    at.secrets["APP_PASSWORD_HASH"] = "pbkdf2-sha256$100000$c2FsLWZpY3RpY2lvLTEyMw==$LCcODJhKM/P7EQU3wCt1q6MQXoTPJhccy2k8snC4Sc0="
    at.session_state["autenticado"] = True
    at.session_state["autenticado"] = True
    at.session_state["tema_escuro"] = escuro
    at.session_state["navegacao_principal"] = secao
    at.run()
    assert not at.exception, [str(e.value) for e in at.exception]
    return at


def textos(at):
    partes = [m.value for m in at.markdown]
    partes += [c.value for c in at.caption]
    partes += [w.value for w in at.warning]
    partes += [f"{m.label} {m.value}" for m in at.metric]
    partes += [str(b.label) for b in at.button]
    return "\n".join(str(p) for p in partes)


app.salvar_config({})
for escuro in (False, True):
    tema = "escuro" if escuro else "claro"
    at = abrir("Planejamento", escuro)
    texto = textos(at)
    ok(f"aviso de entradas não configuradas ({tema})",
       "Entradas não configuradas" in texto
       and "Configurar salário e adiantamento" in texto
       and "nenhuma entrada é inventada" in texto)
    ok(f"sem zero enganoso na progressão ({tema})",
       "entradas R$ 0,00" not in texto
       and "entra R$ 0,00" not in texto)

# Com configuração salva, entradas aparecem
app.salvar_config({"liquido_padrao": 3000.0,
                   "adiantamento": 1200.0})
at = abrir("Planejamento")
texto = textos(at)
ok("configurado: aviso some e entradas aparecem",
   "Entradas não configuradas" not in texto
   and "R$ 3.000,00" in texto)

print(f"\n{TOTAL} verificações OK")
