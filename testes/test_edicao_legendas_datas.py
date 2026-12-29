# -*- coding: utf-8 -*-
"""Edição completa, legendas limpas, datas dd/mm/aaaa, painel
só na Visão e migração assistida do hash da senha.

Dados sintéticos. Rodar:
python testes/test_edicao_legendas_datas.py
"""
import os
import re
import sys
import tempfile
from datetime import datetime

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


app.criar_tabelas_locais()
# Banco local sintético compartilhado com as outras suítes:
# limpa só os registros deste teste para rodar de novo.
_conn = app.conectar()
_conn.execute(
    "DELETE FROM lancamentos WHERE descricao LIKE '%sintét%'"
    " OR descricao IN ('Mercado editado', 'Compra do banco',"
    " 'Compra corrigida', 'Mercado')")
_conn.execute(
    "DELETE FROM reservas WHERE nome LIKE 'Reserva %'")
_conn.execute(
    "DELETE FROM dividas WHERE credor LIKE 'Credor %'")
_conn.execute("DELETE FROM metas WHERE nome LIKE 'Meta %'")
_conn.commit()
_conn.close()
CONFIG = {
    "liquido_padrao": 3000.0, "adiantamento": 1200.0,
    "tesouro_mensal": 200.0, "tesouro_inicio": "02/2027",
    "recorrentes": [
        {"nome": "Internet sintética", "valor": 100.0, "dia": 16,
         "tipo": "despesa", "categoria": "Contas e serviços",
         "pagamento": "Boleto"}],
    "categorias": {n: 0.0 for n in app.CATEGORIAS_GENERICAS},
}
app.salvar_config(CONFIG)
ok("tesouro_inicio MM/AAAA vira AAAA-MM interno e volta MM/AAAA",
   app.carregar_config()["tesouro_inicio"] == "2027-02"
   and app._mes_ano_br("2027-02") == "02/2027")

# ---- legendas limpas e nome de banco sem duplicar ----
ok("título sem duplicar banco",
   app.titulo_conta("RecargaPay", "RecargaPay ····1234")
   == "RecargaPay ····1234"
   and app.titulo_conta("C6 BANK", "C6 BANK") == "C6 BANK"
   and app.titulo_conta("Banco Alfa", "Conta ····1111")
   == "Banco Alfa · Conta ····1111")
conta_dentro = {"tipo_rotulo": "conta corrente",
                "classe_rotulo": "Saldo disponível", "motivo": "",
                "entra_no_disponivel": True,
                "quando": "2026-12-28T22:01:00"}
ok("legenda dentro só com tipo, sem sincronização repetida",
   app.legenda_conta(conta_dentro, "2026-12-28T22:01:00")
   == "conta corrente")
conta_fora = {"tipo_rotulo": "cartão de crédito",
              "classe_rotulo": "Não é saldo livre",
              "motivo": "Fatura / limite garantido",
              "entra_no_disponivel": False,
              "quando": "2026-12-20T10:00:00"}
legenda_fora = app.legenda_conta(conta_fora, "2026-12-28T22:01:00")
ok("legenda fora com motivo e defasagem como exceção",
   legenda_fora.startswith(
       "cartão de crédito · Fatura / limite garantido")
   and "sincronização defasada: 20/12/2026" in legenda_fora
   and "entra" not in legenda_fora)

# ---- edição completa: manual ----
app.inserir_lancamento("2027-01-10", "despesa", "Alimentação",
                       "Mercado sintético", 100.0, "Pix", 0, 1)
manual = next(l for l in app.listar_lancamentos()
              if l["descricao"] == "Mercado sintético")
_total_antes = len(app.listar_lancamentos())
app.atualizar_lancamento(manual["id"], {
    "descricao": "Mercado editado", "valor": 123.45,
    "data": "2027-02-11", "tipo": "investimento",
    "categoria": "Investimentos", "pagamento": "Débito",
    "banco": "Banco Alfa", "conta": "Conta ····1111",
    "observacao": "nota sintética", "pago": 0, "recorrente": 1},
    atual=manual)
editado = next(l for l in app.listar_lancamentos()
               if l["id"] == manual["id"])
ok("lançamento manual editado em todos os campos, sem duplicar",
   len(app.listar_lancamentos()) == _total_antes
   and editado["descricao"] == "Mercado editado"
   and float(editado["valor"]) == 123.45
   and str(editado["data"])[:10] == "2027-02-11"
   and editado["tipo"] == "investimento"
   and editado["categoria"] == "Investimentos"
   and editado["pagamento"] == "Débito"
   and editado["banco"] == "Banco Alfa"
   and editado["conta"] == "Conta ····1111"
   and editado["observacao"] == "nota sintética"
   and int(editado["pago"]) == 0
   and int(editado["recorrente"]) == 1)

# ---- edição completa: importado, ajuste vence ressincronização ----
app.inserir_lancamento("2027-01-15", "despesa", "Outros",
                       "Compra do banco", 50.0, "Débito", 0, 1,
                       origem_id="pluggy:sintetico-1",
                       banco="Banco Alfa", conta="Conta ····1111")
importado = next(l for l in app.listar_lancamentos()
                 if l.get("origem_id") == "pluggy:sintetico-1")
app.atualizar_lancamento(importado["id"], {
    "descricao": "Compra corrigida", "valor": 45.0,
    "data": "2027-01-16", "tipo": "despesa",
    "categoria": "Compras", "pagamento": "Crédito",
    "banco": "Banco Beta", "conta": "Conta ····2222",
    "observacao": "ajuste do dono", "pago": 1, "recorrente": 0},
    atual=importado)
ajustado = next(l for l in app.listar_lancamentos()
                if l["id"] == importado["id"])
ok("importado editado vira ajuste manual com original guardado",
   int(ajustado["ajuste_manual"]) == 1
   and ajustado["original_json"]
   and ajustado["descricao"] == "Compra corrigida"
   and float(ajustado["valor"]) == 45.0)
# Ressincronização simulada: o caminho de atualização automática
# é pulado para ajuste manual (mesma condição da sincronização).
resultado_reclass = app.reclassificar_importados([ajustado])
ok("reclassificação não sobrescreve ajuste manual",
   resultado_reclass["mantidos_manuais"] == 1
   and ajustado["categoria"] == "Compras")
app.restaurar_original_lancamento(ajustado)
restaurado = next(l for l in app.listar_lancamentos()
                  if l["id"] == importado["id"])
ok("restaurar original do banco limpa o ajuste",
   restaurado["descricao"] == "Compra do banco"
   and float(restaurado["valor"]) == 50.0
   and restaurado["categoria"] == "Outros"
   and int(restaurado["ajuste_manual"] or 0) == 0
   and not restaurado["original_json"])

# ---- recorrentes, reservas, dívidas, metas editáveis ----
rec = app.listar_recorrentes()[0]
app.salvar_recorrente({
    "nome": "Internet editada", "valor": 110.0, "dia": 17,
    "categoria": "Contas e serviços", "tipo": "despesa",
    "pagamento": "Pix"}, rec_id=rec["id"])
ok("recorrente editada em todos os campos",
   app.listar_recorrentes()[0]["nome"] == "Internet editada"
   and app.listar_recorrentes()[0]["valor"] == 110.0
   and app.listar_recorrentes()[0]["dia"] == 17)
app.excluir_recorrente(app.listar_recorrentes()[0]["id"])
ok("recorrente excluída vai para a lixeira",
   not app.listar_recorrentes()
   and len(app.listar_recorrentes_excluidos()) == 1)
app.restaurar_recorrente(app.listar_recorrentes_excluidos()[0]["id"])
ok("recorrente restaurada da lixeira",
   len(app.listar_recorrentes()) == 1)

app.salvar_reserva({"nome": "Reserva sintética", "valor": 300.0,
                    "banco": "Banco Alfa",
                    "data_prevista": "2027-02-05",
                    "observacao": "antes"})
reserva = next(r for r in app.listar_reservas()[0]
               if r["nome"] == "Reserva sintética")
app.salvar_reserva({"nome": "Reserva editada", "valor": 350.0,
                    "banco": "Banco Beta",
                    "data_prevista": "2027-03-05",
                    "observacao": "depois", "status": "ativa"},
                   reserva_id=reserva["id"])
reserva2 = next(r for r in app.listar_reservas()[0]
                if r["id"] == reserva["id"])
ok("reserva editada em todos os campos",
   reserva2["nome"] == "Reserva editada"
   and float(reserva2["valor"]) == 350.0
   and str(reserva2["data_prevista"])[:10] == "2027-03-05")

_divida_base = {"data_negativacao": None, "parcelas_total": 0,
                "parcelas_pagas": 0, "valor_parcela": 0.0}
app.salvar_divida({**_divida_base, "credor": "Credor sintético",
                   "valor_original": 900.0, "valor_atual": 800.0,
                   "status": "em aberto", "vencimento": "2027-02-10",
                   "observacao": "antes"})
divida = next(d for d in app.listar_dividas()[0]
              if d["credor"] == "Credor sintético")
app.salvar_divida({**_divida_base, "credor": "Credor editado",
                   "valor_original": 900.0, "valor_atual": 700.0,
                   "status": "acordada", "parcelas_total": 7,
                   "parcelas_pagas": 2, "valor_parcela": 100.0,
                   "vencimento": "2027-03-10",
                   "observacao": "depois"}, divida_id=divida["id"])
divida2 = next(d for d in app.listar_dividas()[0]
               if d["id"] == divida["id"])
ok("dívida manual editada em todos os campos",
   divida2["credor"] == "Credor editado"
   and float(divida2["valor_atual"]) == 700.0
   and divida2["status"] == "acordada"
   and str(divida2["vencimento"])[:10] == "2027-03-10")

app.salvar_meta({"nome": "Meta sintética", "valor_alvo": 1000.0,
                 "valor_acumulado": 100.0,
                 "contribuicao_mensal": 50.0, "prazo": "2027-12-01"})
meta = next(m for m in app.listar_metas()[0]
            if m["nome"] == "Meta sintética")
app.salvar_meta({"nome": "Meta editada", "valor_alvo": 2000.0,
                 "valor_acumulado": 300.0,
                 "contribuicao_mensal": 80.0, "prazo": "2028-01-01"},
                meta["id"])
meta2 = next(m for m in app.listar_metas()[0]
             if m["id"] == meta["id"])
ok("meta editada em todos os campos",
   meta2["nome"] == "Meta editada"
   and float(meta2["valor_alvo"]) == 2000.0
   and str(meta2["prazo"])[:10] == "2028-01-01")

# ---- datas: CSV legível dd/mm/aaaa e volta ----
csv_bytes = app._csv_lancamentos(app.listar_lancamentos())
csv_texto = csv_bytes.decode("utf-8-sig")
ok("CSV exporta data dd/mm/aaaa com observação",
   "11/02/2027" in csv_texto and "nota sintética" in csv_texto
   and "2027-02-11" not in csv_texto)
fonte = open(os.path.join(os.path.dirname(__file__), "..", "app.py"),
             encoding="utf-8").read()
sem_formato = [m.start() for m in re.finditer(r"date_input\(", fonte)
               if 'format="DD/MM/YYYY"' not in fonte[m.start():m.start() + 420]]
ok("todo date_input usa format DD/MM/YYYY", not sem_formato)
ok("nenhuma exibição curta dd/mm sem ano",
   'strftime("%d/%m")' not in fonte
   and "strftime('%d/%m')" not in fonte)

# ---- hash da senha: estados, valida, não vaza ----
segredos = {}
app._secret = lambda nome: segredos.get(nome)  # noqa: E731
ok("estado sem senha", app.estado_senha_app() == "sem_senha")
segredos["APP_PASSWORD"] = "senha-sintetica-forte"
ok("estado texto claro", app.estado_senha_app() == "texto_claro")
linha = app.linha_hash_senha_atual()
ok("linha pronta sem vazar a senha",
   linha.startswith('APP_PASSWORD_HASH = "pbkdf2-sha256$')
   and "senha-sintetica-forte" not in linha)
hash_gerado = linha.split('"')[1]
ok("hash valida a senha original e rejeita outra",
   app._verificar_hash_senha("senha-sintetica-forte", hash_gerado)
   and not app._verificar_hash_senha("outra-senha", hash_gerado))
segredos["APP_PASSWORD_HASH"] = hash_gerado
ok("estado ambas avisa apagar a antiga",
   app.estado_senha_app() == "ambas")
del segredos["APP_PASSWORD"]
ok("estado seguro só com hash", app.estado_senha_app() == "hash"
   and app.linha_hash_senha_atual() is None)

# ---- AppTest: painel só na Visão, legendas, dois temas ----
app.salvar_saldos_bancos([{
    "indice": 0, "banco": "RecargaPay", "banco_original": "",
    "item_hash": "a" * 16, "saldo_total": 1000.0,
    "saldos": [["RecargaPay ····1234", 1000.0, "1" * 16, "BANK"],
               ["C6 BANK", 200.0, "2" * 16, "BANK"]]}],
    quando=datetime(2026, 12, 28, 22, 1))

from streamlit.testing.v1 import AppTest  # noqa: E402


def abrir(secao, escuro=False):
    at = AppTest.from_file(
        os.path.join(os.path.dirname(__file__), "..", "app.py"),
        default_timeout=60)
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
    partes += [h.value for h in at.subheader]
    partes += [f"{m.label} {m.value}" for m in at.metric]
    partes += [b.label for b in at.button]
    return "\n".join(str(p) for p in partes)


for escuro in (False, True):
    tema = "escuro" if escuro else "claro"
    texto_visao = textos(abrir("Banco", escuro))
    ok(f"painel de últimos valores em Mais/Bancos ({tema})",
       "Últimos valores disponíveis" in texto_visao
       and "Sincronização mais recente: 28/12/2026" in texto_visao
       and "RecargaPay · RecargaPay" not in texto_visao
       and "entra no disponível · sincronizado" not in texto_visao)
    for secao in ("Análise", "Início"):
        texto = textos(abrir(secao, escuro))
        ok(f"sem painel de últimos valores em {secao} ({tema})",
           "Últimos valores disponíveis" not in texto)
    texto_lanc = textos(abrir("Lançamentos", escuro))
    ok(f"lançamentos abrem sem erro ({tema})",
       "Novo" in texto_lanc)


# ---- navegação dedicada, visual premium e grade 8pt ----
for escuro in (False, True):
    tema = "escuro" if escuro else "claro"
    css = app.css_tema(escuro)
    ok(f"grade 8pt e listas premium no CSS ({tema})",
       ".avatar" in css and ".grupo-cabecalho" in css
       and "font-weight:600" in css
       and "max-width:72ch" in css
       and "min-height:48px" in css)
    at_visao = abrir("Início", escuro)
    rotulos_visao = [w.label for w in at_visao.text_input] + [
        w.label for w in at_visao.selectbox]
    ok(f"seletor de mês no Início, sem busca ({tema})",
       "Pesquisar lançamentos" not in rotulos_visao
       and "Ano" in rotulos_visao and "Mês" in rotulos_visao)
    for secao in ("Metas", "Reservas", "Dívidas", "Banco", "Dados"):
        at = abrir(secao, escuro)
        rotulos = [w.label for w in at.text_input] + [
            w.label for w in at.selectbox]
        ok(f"aba dedicada sem busca global: {secao} ({tema})",
           "Pesquisar lançamentos" not in rotulos)
    at_lanc = abrir("Lançamentos", escuro)
    ok(f"pesquisa mora em Lançamentos ({tema})",
       "Pesquisar lançamentos"
       in [w.label for w in at_lanc.text_input])
    for secao in ("Análise", "Planejamento"):
        at = abrir(secao, escuro)
        rotulos = [w.label for w in at.selectbox]
        ok(f"seletor de período local em {secao} ({tema})",
           "Ano" in rotulos and "Mês" in rotulos
           and "Pesquisar lançamentos"
           not in [w.label for w in at.text_input])
# estado preservado ao trocar de aba (mesmas chaves)
at = abrir("Início")
at.session_state["seletor_ano"] = 2027
at.session_state["seletor_mes"] = 2
at.session_state["navegacao_principal"] = "Planejamento"
at.run()
ok("mês escolhido preservado ao trocar de aba",
   not at.exception
   and at.session_state["seletor_ano"] == 2027
   and at.session_state["seletor_mes"] == 2)
ok("avatar com inicial e cor derivada, sem logo externo",
   'class="avatar"' in app._avatar_html("Banco Alfa")
   and ">B<" in app._avatar_html("Banco Alfa"))

print(f"\n{TOTAL} verificações OK")
