# -*- coding: utf-8 -*-
"""Testes das correções da auditoria (28/12/2026) + regressões.

Dados fictícios, banco SQLite temporário, sem rede e sem produção.
Rodar:  python testes/test_correcoes.py
(precisa de streamlit, pandas e cryptography instalados)
"""

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

import app  # noqa: E402

# Banco temporário e sem Supabase/Pluggy reais.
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


# ---- HIGH-01/LOW-01: hash de senha ----
hash_guardado = app.gerar_hash_senha("senha-ficticia-longa-123",
                                     iteracoes=100_000)
ok("hash no formato versionado",
   hash_guardado.startswith("pbkdf2-sha256$100000$"))
ok("hash verifica a senha certa",
   app._verificar_hash_senha("senha-ficticia-longa-123", hash_guardado))
ok("hash rejeita senha errada",
   not app._verificar_hash_senha("outra-senha", hash_guardado))
ok("hash adulterado rejeitado",
   not app._verificar_hash_senha("senha-ficticia-longa-123",
                                 hash_guardado[:-4] + "AAAA"))
ok("hash com iterações baixas demais rejeitado",
   not app._verificar_hash_senha(
       "x", app.gerar_hash_senha("x", iteracoes=1000)))

# ---- MED-02: bloqueio progressivo global ----
app._registrar_sucesso_senha()
atrasos = [app._registrar_falha_senha(agora=1000.0) for _ in range(6)]
ok("atraso progressivo 1,2,4,8,300,600",
   atrasos == [1, 2, 4, 8, 300, 600])
ok("bloqueio ativo após falhas", app._segundos_bloqueio(1000.0) > 0)
app._registrar_sucesso_senha()
ok("sucesso zera o bloqueio", app._segundos_bloqueio(1000.0) == 0)

# ---- MED-05: mascaramento de documentos ----
ok("CPF formatado mascarado",
   app.mascarar_documentos("Pix para 123.456.789-09 teste")
   == "Pix para ***.***.***-** teste")
ok("CNPJ mascarado",
   "12.345.678/0001-90" not in app.mascarar_documentos(
       "Boleto 12.345.678/0001-90"))
ok("número longo mascarado mantendo 2 dígitos",
   app.mascarar_documentos("conta 12345678901") == "conta ***01")
ok("valor e data curtos intactos",
   app.mascarar_documentos("mercado 2026") == "mercado 2026")
lanc = app.mapear_transacao_pluggy({
    "id": "tx1", "amount": -50.0, "date": "2026-12-01",
    "description": "Pix enviado para Fulano 123.456.789-09"})
ok("importação Pluggy já mascara", "123.456" not in lanc["descricao"])

# ---- LOW-06: caminho Pluggy/Supabase ----
for caminho_ruim in ("//evil.com/x", "/../auth", "/auth/../items",
                     "https://evil.com", "/desconhecido", "/auth\\x"):
    espera_erro(f"pluggy rejeita {caminho_ruim}",
                lambda c=caminho_ruim: app._pluggy_request("GET", c))
for caminho_ruim in ("../lancamentos", "usuarios?select=*",
                     "/lancamentos", "lancamentos?x=.."):
    espera_erro(f"supabase rejeita {caminho_ruim}",
                lambda c=caminho_ruim: app._validar_caminho_api(
                    c, app._TABELAS_SUPABASE))
ok("caminho supabase válido aceito",
   app._validar_caminho_api("lancamentos?id=eq.1",
                            app._TABELAS_SUPABASE))

# ---- MED-01: configuração pessoal fora do código ----
app.criar_tabelas_locais()
config = app.carregar_config()
ok("configuração padrão zerada", config["liquido_padrao"] == 0
   and config["recorrentes"] == [])
espera_erro("configuração inválida rejeitada",
            lambda: app.validar_config({"liquido_padrao": -5}))
espera_erro("recorrente inválida rejeitada",
            lambda: app.validar_config(
                {"recorrentes": [{"nome": "X", "dia": 99, "valor": 1}]}))
ficticia = {
    "liquido_padrao": 3000.0,
    "liquido_especial": {"2027-01": 2800.0},
    "vr_mensal": 900.0, "adiantamento": 1200.0,
    "tesouro_mensal": 100.0, "tesouro_inicio": "2027-02",
    "categorias": {"Moradia": 700.0},
    "recorrentes": [{"nome": "Aluguel fictício", "categoria": "Moradia",
                     "valor": 700.0, "dia": 30, "tipo": "despesa",
                     "pagamento": "Pix"}],
    "pontuais": [{"data": "2027-01-10", "categoria": "Outros",
                  "descricao": "Pontual fictícia", "valor": 50.0,
                  "pagamento": "Pix"}],
    "dividas_iniciais": [],
}
ok("salvar configuração local", app.salvar_config(ficticia) == "local")
ok("líquido especial do mês", app.liquido_do_mes(2027, 1) == 2800.0)
ok("líquido padrão", app.liquido_do_mes(2027, 3) == 3000.0)
projecao = app.projecao_2027()
ok("projeção usa a configuração",
   projecao[0]["Receita"] == 2800.0
   and projecao[0]["Pontuais"] == -50.0
   and projecao[1]["Tesouro Direto"] == -100.0)
ok("recorrentes vêm da configuração",
   app.listar_recorrentes()[0]["nome"] == "Aluguel fictício")
criados = app.gerar_lancamentos_do_mes(2027, 2)
ok("gerar mês cria salário+recorrente+investimento", criados == 3)
ok("gerar mês de novo não duplica",
   app.gerar_lancamentos_do_mes(2027, 2) == 0)

# ---- soft-delete / lixeira / auditoria ----
app.inserir_lancamento("2026-12-02", "despesa", "Outros",
                       "Teste lixeira", 10.0, "Pix",
                       origem_id="pluggy:tx-lixeira", banco="Banco X")
alvo = [l for l in app.listar_lancamentos()
        if l["descricao"] == "Teste lixeira"][0]
app.excluir_lancamento(alvo["id"])
ok("excluído some da listagem",
   all(l["id"] != alvo["id"] for l in app.listar_lancamentos()))
ok("excluído aparece na lixeira",
   any(l["id"] == alvo["id"]
       for l in app.listar_lancamentos(incluir_excluidos=True)
       if l.get("excluido_em")))
app.restaurar_lancamento(alvo["id"])
ok("restaurado volta", any(l["id"] == alvo["id"]
                           for l in app.listar_lancamentos()))
acoes = [r["acao"] for r in app.listar_auditoria()]
ok("auditoria registrou exclusão e restauração",
   "lancamento_excluido" in acoes and "lancamento_restaurado" in acoes)
ok("auditoria sem valores/descrições",
   all("Teste lixeira" not in (r["detalhe"] or "")
       for r in app.listar_auditoria()))

# ---- retenção: apagar importados ----
app.inserir_lancamento("2026-01-05", "despesa", "Banco", "Pix antigo",
                       20.0, "Pix", origem_id="pluggy:tx-antiga",
                       banco="Banco X")
app.inserir_lancamento("2026-01-06", "despesa", "Outros", "Manual antigo",
                       20.0, "Pix")
apagados = app.apagar_importados(banco="Banco X", ate="2026-06-30")
ok("retenção apaga só importado do banco/período", apagados == 1)
ok("manual antigo preservado",
   any(l["descricao"] == "Manual antigo"
       for l in app.listar_lancamentos()))

# ---- MED-03: backup criptografado ida e volta ----
app.salvar_divida({
    "credor": "Credor fictício", "valor_original": 100.0,
    "valor_atual": 80.0, "data_negativacao": "2026-12-01",
    "status": "negativada", "parcelas_total": 0, "parcelas_pagas": 0,
    "valor_parcela": 0.0, "vencimento": None, "observacao": ""})
envelope = app.criptografar_backup(app.montar_backup(),
                                   "senha-backup-ficticia")
ok("backup não contém texto claro",
   b"Credor fict" not in envelope and b"Teste lixeira" not in envelope)
dados = app.descriptografar_backup(envelope, "senha-backup-ficticia")
ok("backup abre com a senha certa", dados["dividas"]
   and dados["lancamentos"])
espera_erro("backup rejeita senha errada",
            lambda: app.descriptografar_backup(envelope, "senha-errada-123"))
adulterado = envelope.replace(b'"versao": 1', b'"versao": 2')
espera_erro("backup adulterado rejeitado",
            lambda: app.descriptografar_backup(
                adulterado, "senha-backup-ficticia"))
espera_erro("senha de backup curta rejeitada",
            lambda: app.criptografar_backup({}, "curta"))
resultado = app.restaurar_backup(dados, restaurar_config=True)
ok("restaurar no mesmo banco não duplica",
   resultado["importados"] == 0 and resultado["dividas_novas"] == 0
   and resultado["duplicados"] > 0)
ok("configuração restaurada", resultado["config_restaurada"])

# restauração em banco limpo
app.DB_PATH = os.path.join(tempfile.mkdtemp(), "limpo.db")
app._CONFIG_CACHE.update(config=None, origem=None)
app.criar_tabelas_locais()
resultado = app.restaurar_backup(dados, restaurar_config=True)
ok("restaurar em banco limpo importa tudo",
   resultado["importados"] >= 3 and resultado["dividas_novas"] == 1)
ok("configuração veio junto",
   app.carregar_config()["liquido_padrao"] == 3000.0)

# ---- dívidas: lixeira ----
dividas, origem = app.listar_dividas()
app.excluir_divida(dividas[0]["id"])
ok("dívida excluída some", app.listar_dividas()[0] == [])
excluidas, _ = app.listar_dividas(incluir_excluidas=True)
ok("dívida na lixeira", len(excluidas) == 1)
app.restaurar_divida(excluidas[0]["id"])
ok("dívida restaurada", len(app.listar_dividas()[0]) == 1)

# ---- regressões anteriores ----
ok("CSV formula injection neutralizada",
   app.celula_csv_segura("=1+1") == "'=1+1")
ok("XSS escapado", "<script>" not in app.texto_md("<script>"))
espera_erro("valor NaN rejeitado",
            lambda: app.validar_lancamento(
                "2026-12-01", "despesa", "Outros", "x",
                float("nan"), "Pix"))
ok("ícone presente ou fallback", isinstance(app.ICONE_PATH, str))

print(f"\n{TOTAL} verificações OK")
