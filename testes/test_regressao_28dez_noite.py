"""Regressão 28/12 noite: prints reais do dono.

1. StreamlitDuplicateElementKey ao abrir detalhe do mês com o
   resumo e a projeção completa abertos ao mesmo tempo.
2. Recorrente cadastrado como lançamento marcado "Recorrente"
   (aluguel, celular, internet, dentista) não descontava: maio a agosto
   mostravam o líquido cheio.
3. Toggle "Ativa nas projeções" estava no formulário errado e
   quebrava salvar recorrente e editar lançamento.
4. Textos explicativos, lista "Fora do disponível" e cartão
   "Saldo em 12 meses" removidos; métricas com fonte
   proporcional à caixa.
"""
import os
import sys
import tempfile
from datetime import date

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


CONFIG = {
    "liquido_padrao": 4321.09, "adiantamento": 1500.0,
    "dia_adiantamento": 15, "dia_corte_bolso": 20,
    "tesouro_mensal": 0.0, "tesouro_inicio": None,
    "recorrentes": [], "categorias": {},
}
# Só lançamentos marcados recorrentes, como o dono cadastrou.
LANC = [
    {"descricao": nome, "valor": valor, "data": data,
     "tipo": "despesa", "categoria": categoria, "pago": 1,
     "recorrente": 1}
    for nome, valor, data, categoria in [
        ("Aluguel", 900.0, "2026-12-05", "Moradia"),
        ("Celular", 95.0, "2026-12-21", "Contas e serviços"),
        ("Internet fibra", 79.90, "2026-12-16", "Contas e serviços"),
        ("Dentista", 210.0, "2026-12-20", "Saúde"),
    ]]
TOTAL_REC = 900.0 + 95.0 + 79.90 + 210.0
dados = app.progressao_meses(
    62.37, hoje=date(2026, 12, 28), meses=12, config=CONFIG,
    lancamentos=LANC, reservas=[], dividas=[])
for linha in dados["meses"][1:]:
    ok(f"{linha['rotulo']} desconta recorrentes",
       linha["comprometido"] == TOTAL_REC
       and linha["resultado"]
       == round(4321.09 - TOTAL_REC - linha["variavel"], 2)
       and linha["resultado"] < 4321.09)
maio = dados["meses"][5]
det = app.detalhe_mes_planejamento(maio, LANC)
nomes = sorted(i["nome"] for i in det["recorrentes_mes"])
ok("detalhe item a item dos recorrentes do lançamento",
   nomes == ["Aluguel", "Celular", "Dentista", "Internet fibra"]
   and det["fecha"])
bolsos = maio["ciclo"]["bolsos"]
ok("bolsos com recorrentes do lançamento",
   bolsos["adiantamento"]["comprometido"] == 289.90
   and bolsos["salario"]["comprometido"] == 995.0)

# Cadastro da configuração vence o derivado, sem duplicar;
# desligada no cadastro bloqueia o derivado.
config2 = dict(CONFIG, recorrentes=[
    {"nome": "Aluguel", "valor": 800.0, "dia": 5,
     "tipo": "despesa", "categoria": "Moradia", "ativo": True},
    {"nome": "Celular", "valor": 95.0, "dia": 21,
     "tipo": "despesa", "categoria": "Contas e serviços",
     "ativo": False}])
efetivas = app._recorrentes_efetivas(config2, LANC)
por_nome = {r["nome"]: r for r in efetivas}
ok("cadastro vence derivado sem duplicar",
   por_nome["Aluguel"]["valor"] == 800.0
   and len([r for r in efetivas if r["nome"] == "Aluguel"]) == 1)
ok("desligada no cadastro fica fora",
   "Celular" not in por_nome
   and {"Internet fibra", "Dentista"} <= set(por_nome))
# Config antiga sem o campo ativo conta como ativa.
config3 = dict(CONFIG, recorrentes=[
    {"nome": "Aluguel", "valor": 900.0, "dia": 5,
     "tipo": "despesa", "categoria": "Moradia"}])
ok("sem campo ativo conta como ativa",
   app.validar_config(config3)["recorrentes"][0]["ativo"] is True)
# Salário marcado recorrente não duplica a entrada.
lanc_salario = LANC + [{
    "descricao": "Salário mensal", "valor": 4321.09,
    "data": "2026-12-30", "tipo": "receita",
    "categoria": "Salário e renda", "pago": 1, "recorrente": 1}]
ok("salário marcado não vira receita recorrente",
   all(r["tipo"] != "receita"
       for r in app._recorrentes_efetivas(CONFIG, lanc_salario)))
# Saldo projetado também desconta o recorrente do lançamento.
proj = app.saldo_projetado(
    2000.0, hoje=date(2027, 1, 1), config=CONFIG,
    lancamentos=LANC, reservas=[], dividas=[],
    horizonte_dias=60)
nomes_proj = {i["nome"] for i in proj["descontos_aplicados"]}
nomes_proj |= {i["nome"] for g in proj["proximos_descontos"]
               for i in g["itens"]}
ok("saldo projetado inclui recorrentes do lançamento",
   {"Aluguel", "Celular", "Internet fibra", "Dentista"} <= nomes_proj)

# ---- Tela: detalhe nos dois painéis, textos e métricas ----
app.criar_tabelas_locais()
app.salvar_config(app.validar_config(dict(
    CONFIG, liquido_padrao=4321.09)))
for lanc in LANC:
    app.inserir_lancamento(
        lanc["data"], lanc["tipo"], lanc["categoria"],
        lanc["descricao"], lanc["valor"], recorrente=1, pago=1)
# Sem saldo bancário o painel de progressão mostra só o aviso
# de sincronizar e nenhum mês clicável: saldo fictício para o
# detalhe dos dois painéis existir na tela.
from datetime import datetime  # noqa: E402
app.salvar_saldos_bancos([{
    "indice": 0, "banco": "Banco Alfa", "banco_original": "",
    "item_hash": "a" * 16, "saldo_total": 2500.0,
    "saldos": [["Conta ····1111", 2500.0, "1" * 16, "BANK"]]}],
    quando=datetime(2026, 12, 28, 17, 5))
from streamlit.testing.v1 import AppTest  # noqa: E402

CAMINHO = os.path.join(os.path.dirname(__file__), "..", "app.py")


def abrir(secao, escuro=False):
    at = AppTest.from_file(CAMINHO, default_timeout=120)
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
    partes += [f"{m.label} {m.value}" for m in at.metric]
    partes += [b.label for b in at.button]
    return "\n".join(str(p) for p in partes)


for escuro in (False, True):
    tema = "escuro" if escuro else "claro"
    at = abrir("Planejamento", escuro)
    # Abre a projeção completa e o detalhe do mesmo mês nos
    # dois painéis: era o DuplicateElementKey do print.
    completa = [b for b in at.button
                if "Projeção completa" in str(b.label)]
    if completa:
        completa[0].click().run()
    for prefixo in ("prog_planejamento_resumo_",
                    "prog_planejamento_"):
        botoes = [b for b in at.button
                  if str(b.key or "").startswith(prefixo)
                  and str(b.key)[len(prefixo):].isdigit()]
        if botoes:
            botoes[1].click().run()
    ok(f"detalhe nos dois painéis sem erro ({tema})",
       not at.exception)
    texto = textos(at)
    ok(f"sem textos removidos no Planejamento ({tema})",
       "Saldo em 12 meses" not in texto
       and "Recorrentes ativos entram" not in texto
       and "Bolso Adiantamento cobre" not in texto)
    como = [b for b in at.button
            if str(b.key or "").startswith("como_funciona_btn_")]
    ok(f"botão Como funciona fechado ({tema})",
       len(como) >= 1 and "já tem destino" not in texto)
    como[0].click().run()
    ok(f"Como funciona abre o texto ({tema})",
       not at.exception
       and "Recorrentes ativos" in textos(at))
    voltar = [b for b in at.button
              if str(b.key or "").startswith("prog_voltar_")]
    ok(f"chaves de voltar únicas ({tema})",
       len(voltar) == len({b.key for b in voltar})
       and len(voltar) >= 1)
    # Log real: detalhe_mes_editar_recorrentes duplicada ao
    # abrir o mesmo mês no resumo e na completa. Todas as
    # chaves do detalhe levam o prefixo do painel.
    editar = [b for b in at.button
              if "_editar_" in str(b.key or "")]
    ok(f"atalhos editar únicos nos dois painéis ({tema})",
       len(editar) == 8
       and len(editar) == len({b.key for b in editar})
       and all("planejamento" in str(b.key) for b in editar))
    todas = [str(b.key) for b in at.button if b.key]
    ok(f"nenhuma chave de botão duplicada ({tema})",
       len(todas) == len(set(todas)))

at = abrir("Planejamento")
sub = [s for s in at.segmented_control] if hasattr(
    at, "segmented_control") else []
# Reservas pela sub-aba do Planejamento, quando exposta.
for controle in sub:
    if "Reservas" in (controle.options or []):
        controle.set_value("Reservas").run()
        break
texto = textos(at)
ok("sem parágrafo nem lista fora do disponível",
   "Dinheiro que já tem destino" not in texto
   and "Fora do disponível:" not in texto)

# Formulários: toggle no lugar certo, sem NameError.
fonte = open(CAMINHO, encoding="utf-8").read()
trecho_editar = fonte.split("def _form_editar_lancamento")[1] \
    .split("\ndef ")[0]
trecho_rec = fonte.split("def _form_recorrente")[1] \
    .split("\ndef ")[0]
ok("toggle fora do editar lançamento",
   "Ativa nas projeções" not in trecho_editar
   and "rec.get" not in trecho_editar)
ok("toggle no formulário de recorrente",
   "Ativa nas projeções" in trecho_rec
   and '"ativo": bool(ativo)' in trecho_rec)
ok("métricas com fonte proporcional à caixa",
   "container-type:inline-size" in fonte
   and "11cqw" in fonte and "8.5cqw" in fonte)
ok("Bancos sem parágrafos de importação na tela",
   "Limite real: cada banco" not in fonte
   and "Confira as categorias dos lançamentos importados"
   not in fonte
   and "_como_funciona(" in fonte
   and "bancos_importacao" in fonte)
ok("seletor Importar desde em duas linhas sem truncar",
   ".st-key-importacao_periodo" in fonte
   and "flex-wrap:wrap !important" in fonte
   and 'if opcao_periodo == "Data livre":' in fonte)
ok("um só Ver detalhes no Início",
   fonte.count('_botao_detalhe(st, "Ver detalhes", "inicio")') == 1
   and "Ver detalhes do mês" not in fonte)
ok("escala única de tamanhos",
   "Escala única de tamanhos" in fonte
   and "min-height:64px !important" in fonte
   and "flex:1 1 0 !important" in fonte
   and "font-size:2.25rem !important" in fonte)
import os as _os
_raiz = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
ok("ativos sob limite de tamanho",
   _os.path.getsize(_os.path.join(_raiz, "icone.png")) <= 120000
   and all(_os.path.getsize(_os.path.join(
       _raiz, "icones-bancos", nome)) <= 8192
       for nome in _os.listdir(
           _os.path.join(_raiz, "icones-bancos"))))
ok("tokens, dvh, safe-area, foco e content-visibility",
   "--altura-nav:64px" in fonte and "100dvh" in fonte
   and "safe-area-inset-bottom" in fonte
   and "focus-visible" in fonte
   and "content-visibility:auto" in fonte
   and "aspect-ratio:1 / 1" in fonte)

for escuro in (False, True):
    css = app.css_tema(escuro)
    tema = "escuro" if escuro else "claro"
    ok(f"navegação acima do overlay Manage app ({tema})",
       "--respiro-overlay:64px" in css
       and css.count("var(--respiro-overlay)") >= 3
       and "padding-bottom:calc(8px" not in css)
    # A última regra de padding-bottom da navegação é a do
    # respiro do overlay, nenhuma camada posterior a rebaixa.
    ok(f"respiro do overlay é a camada final ({tema})",
       css.rfind("var(--respiro-overlay)")
       > css.rfind(".st-key-nav_principal {{ padding:6px 10px"))

# Log da hospedagem 29/12: config.toml, componente depreciado e
# widget com default + Session State.
import tomllib
with open(os.path.join(_raiz, ".streamlit", "config.toml"),
          "rb") as _f:
    _cfg = tomllib.load(_f)
ok("config.toml parseia e fonte é válida",
   _cfg["theme"]["font"] in ("sans serif", "serif", "monospace")
   and _cfg["runner"]["magicEnabled"] is False
   and _cfg["client"]["toolbarMode"] == "minimal")
ok("sem st.components.v1.html (aviso por clique)",
   "components.v1.html" not in fonte.replace(
       "Não é st.components.v1.html", "")
   and "components.html(" not in fonte)
ok("navegação sem default junto da chave",
   'default="Início", key="navegacao_principal"' not in fonte
   and 'default="Projeção", key="sub_planejamento"' not in fonte
   and 'setdefault("navegacao_principal", "Início")' in fonte)

print(f"\n{TOTAL} verificações OK")
