# -*- coding: utf-8 -*-
"""
Minhas Despesas — controle financeiro pessoal (mobile-first, Streamlit).

Uso: iPhone via atalho na tela inicial (Safari > Compartilhar >
Adicionar à Tela de Início), hospedado no Streamlit Community Cloud.

Persistência:
- Sem secrets: SQLite local (despesas.db). No Streamlit Cloud o disco é
  efêmero: os dados podem se perder em reinicializações. Exporte o CSV.
- Com SUPABASE_URL e SUPABASE_KEY em st.secrets: os lançamentos vão para
  a tabela "lancamentos" do Supabase (REST), que é permanente.
  Recorrentes/categorias são recriadas a partir dos valores iniciais.
- APP_PASSWORD_HASH em st.secrets (obrigatório) ou APP_PASSWORD
  com 16+ caracteres (compatibilidade): sem credencial válida o
  app não abre (fail-closed) e mostra só a tela de configuração.
  Gere o hash com gerar_hash.py e nunca guarde a senha em si.
- Valores pessoais (salário, recorrentes, limites, pontuais, dívidas
  iniciais) NÃO vivem no código: vêm da configuração pessoal salva no
  banco (tabela configuracao/meta) ou do secret CONFIG_PESSOAL_JSON.
"""

import base64
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
import calendar
import csv
import hashlib
import inspect
import html
import math
import re
import secrets
import struct
import time
import hmac
import unicodedata
import io
import json
import os
import sqlite3
import urllib.request
import urllib.error
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
import urllib.parse

import streamlit as st

_PD = None


def _pd():
    """pandas só para gráfico, importado sob demanda: importar
    na partida custava o cold start inteiro de quem só abre o
    Início no celular."""
    global _PD
    if _PD is None:
        import pandas
        _PD = pandas
    return _PD

# --------------------------------------------------------------------------
# Constantes e dados iniciais (editáveis no próprio app)
# --------------------------------------------------------------------------

APP_DIR = os.path.dirname(os.path.abspath(__file__))
# APP_DB_PATH permite banco isolado (testes/ambiente próprio);
# sem a variável, o padrão continua despesas.db ao lado do app.
DB_PATH = os.environ.get("APP_DB_PATH") or os.path.join(
    APP_DIR, "despesas.db")
ICONE_PATH = os.path.join(APP_DIR, "icone.png")

# Valores pessoais NÃO ficam no código (MED-01 da auditoria): o
# histórico do Git é permanente. Eles vivem na configuração pessoal
# salva no banco (Supabase tabela "configuracao" ou meta local) ou,
# para migração, no secret CONFIG_PESSOAL_JSON. Abaixo só há
# estruturas genéricas zeradas e nomes de categorias comuns.
MESES_PT = ["janeiro", "fevereiro", "março", "abril", "maio", "junho",
            "julho", "agosto", "setembro", "outubro", "novembro",
            "dezembro"]

TIPOS = ["despesa", "receita", "investimento"]
PAGAMENTOS = ["Pix", "Débito", "Crédito", "Dinheiro", "Boleto",
              "Desconto em folha", "VR/VA", "Outro"]

CATEGORIAS_GENERICAS = [
    "Moradia", "Contas e serviços", "Saúde", "Transporte",
    "Alimentação", "Dívidas e parcelas", "Lazer", "Compras",
    "Pix e transferências", "Fatura e boleto", "Tarifas e juros",
    "Assinaturas", "Saque", "Outros", "Salário e renda",
    "Investimentos", "Banco",
]

STATUS_DIVIDA = ["negativada", "em negociação", "acordada", "quitada",
                 "em aberto"]
STATUS_RESERVA = ["ativa", "usada"]
# Classificação de contas sincronizadas: nem todo saldo que a API
# devolve é dinheiro livre (ex.: fatura com limite garantido aparece
# como "saldo" da conta). Só "disponivel" entra no saldo livre.
CLASSES_CONTA = {
    "disponivel": "Saldo disponível",
    "nao_livre": "Não é saldo livre",
    "cheque_especial": "Cheque especial",
    "ignorar": "Ignorar",
}
MOTIVOS_NAO_LIVRE = [
    "Fatura / limite garantido",
    "Dinheiro de terceiro",
    "Conta de garantia",
    "Outro",
]
CATEGORIAS_DISCRICIONARIAS = ["Lazer", "Compras", "Alimentação", "Outros",
                              "Banco"]

CONFIG_PADRAO = {
    "liquido_padrao": 0.0,        # salário líquido mensal
    "liquido_especial": {},       # {"2027-01": valor} meses diferentes
    "vr_mensal": 0.0,
    "adiantamento": 0.0,
    # Dois bolsos: adiantamento entra no dia_adiantamento e cobre
    # vencimentos do dia_adiantamento até o dia_corte_bolso; o
    # salário (líquido menos adiantamento) entra no último dia
    # útil e cobre depois do corte E o começo do mês seguinte,
    # até a véspera do próximo adiantamento.
    "dia_adiantamento": 15,
    "dia_corte_bolso": 20,
    # Saldo projetado: compromissos com vencimento até este dia
    # já descontam na abertura da janela do adiantamento (virada
    # anterior); exceções por período podem mover a data em que
    # um grupo de vencimentos passa a descontar. Sem exceção
    # pré-preenchida: é configuração do dono, na tela.
    "dia_limite_desconto_adiantamento": 16,
    "excecoes_desconto": [],  # {inicio,fim,inicio_desconto,descricao}
    "tesouro_mensal": 0.0,
    "tesouro_inicio": None,       # "2027-02" ou null
    "categorias": {nome: 0.0 for nome in CATEGORIAS_GENERICAS},
    "recorrentes": [],            # {nome,categoria,valor,dia,tipo,pagamento}
    "recorrentes_excluidos": [],  # lixeira das recorrentes
    "pontuais": [],               # {data,categoria,descricao,valor,pagamento}
    "dividas_iniciais": [],       # semeadas uma vez se a lista estiver vazia
}

# Limites de validação (defesa contra entrada maliciosa/quebrada)
VALOR_MAXIMO = 1_000_000.00
TEXTO_MAXIMO = 120
CSV_TAMANHO_MAXIMO = 1_000_000      # bytes
CSV_LINHAS_MAXIMAS = 5000
# Teto de segurança da leitura completa (em memória). O PostgREST do
# Supabase corta cada resposta em 1000 linhas por padrão (max rows),
# mesmo com limit maior: por isso toda listagem pagina de verdade
# (limit/offset em laço, páginas de PAGINA_SUPABASE) até esgotar.
# Se um teto destes for atingido, a tela declara o truncamento e
# quantos registros ficaram de fora; parcial nunca vira "total".
LISTAGEM_MAXIMA = 20000
PAGINA_SUPABASE = 1000
LEITURA_MAXIMA_SECUNDARIA = 5000  # dívidas, reservas, metas


def _texto_seguro(texto, maximo=TEXTO_MAXIMO):
    """Remove caracteres de controle, corta no tamanho máximo."""
    texto = re.sub(r"[\x00-\x1f\x7f]", " ", str(texto or "")).strip()
    return texto[:maximo]


_RE_CPF = re.compile(r"\b\d{3}[.\s]\d{3}[.\s]\d{3}[-\s]\d{2}\b")
_RE_CNPJ = re.compile(
    r"\b\d{2}[.\s]\d{3}[.\s]\d{3}[/\s]\d{4}[-\s]\d{2}\b")
# Sequências longas de dígitos (com separadores) são documento, conta
# ou protocolo: não precisam ficar gravadas em claro na descrição.
_RE_NUMERO_LONGO = re.compile(r"\b\d[\d.\-/ ]{7,}\d\b")
_RE_DIGITOS = re.compile(r"\b\d{9,}\b")


@lru_cache(maxsize=8192)
def _mascarar_documentos_cache(texto):
    """Mascara CPF/CNPJ e números longos em texto livre (MED-05).

    Aplicado ao importar/gravar e também ao exibir/exportar, para
    descrições antigas já gravadas não vazarem documento completo.
    """
    texto = str(texto or "")
    texto = _RE_CNPJ.sub("**.***.***/****-**", texto)
    texto = _RE_CPF.sub("***.***.***-**", texto)

    def _mascara_longo(achado):
        digitos = re.sub(r"\D", "", achado.group(0))
        if len(digitos) < 9:
            return achado.group(0)
        return "***" + digitos[-2:]

    texto = _RE_NUMERO_LONGO.sub(_mascara_longo, texto)
    texto = _RE_DIGITOS.sub(lambda m: "***" + m.group(0)[-2:], texto)
    return texto



def mascarar_documentos(texto):
    return _mascarar_documentos_cache(str(texto or ""))


def validar_lancamento(data_iso, tipo, categoria, descricao, valor,
                       pagamento):
    """Valida e normaliza um lançamento. Levanta ValueError se inválido."""
    if tipo not in TIPOS:
        raise ValueError("tipo inválido")
    data = date.fromisoformat(str(data_iso)[:10])  # ValueError se inválida
    if not (2020 <= data.year <= 2100):
        raise ValueError("data fora da faixa aceita")
    valor = float(valor)
    if not math.isfinite(valor) or valor <= 0 or valor > VALOR_MAXIMO:
        raise ValueError("valor inválido")
    descricao = mascarar_documentos(_texto_seguro(descricao))
    if not descricao:
        raise ValueError("descrição vazia")
    categoria = _texto_seguro(categoria, 60) or "Outros"
    pagamento = _texto_seguro(pagamento, 40) or "Pix"
    return data.isoformat(), tipo, categoria, descricao, round(valor, 2), pagamento


def _valor_opcional(valor, teto=VALOR_MAXIMO):
    """Valor monetário opcional: 0 = desconhecido. Rejeita NaN/infinito.

    Aceita também texto já salvo em formato brasileiro
    ("1.234,56", "R$ 1.600,00"), para configuração antiga não
    virar zero silencioso na leitura.
    """
    if isinstance(valor, str):
        texto = valor.strip().replace("R$", "").strip()
        if "," in texto:
            texto = texto.replace(".", "").replace(",", ".")
        valor = float(texto or 0)
    else:
        valor = float(valor or 0)
    if not math.isfinite(valor) or valor < 0 or valor > teto:
        raise ValueError("valor inválido")
    return round(valor, 2)


def validar_divida(credor, valor_original, valor_atual, data_negativacao,
                   status, parcelas_total, parcelas_pagas, valor_parcela,
                   vencimento, observacao, origem="manual",
                   origem_chave=None, banco="", conta="",
                   tipo_automatica="", oculta=0, atualizado_em=None):
    """Valida e normaliza uma dívida. Levanta ValueError se inválida."""
    credor = mascarar_documentos(_texto_seguro(credor, 80))
    if not credor:
        raise ValueError("credor vazio")
    if status not in STATUS_DIVIDA:
        raise ValueError("status inválido")
    def _data_opcional(valor):
        if not valor:
            return None
        d = date.fromisoformat(str(valor)[:10])
        if not (2020 <= d.year <= 2100):
            raise ValueError("data fora da faixa aceita")
        return d.isoformat()
    parcelas_total = int(parcelas_total or 0)
    parcelas_pagas = int(parcelas_pagas or 0)
    if not (0 <= parcelas_pagas <= parcelas_total <= 600):
        raise ValueError("parcelas inválidas")
    if origem not in ("manual", "automatica"):
        raise ValueError("origem inválida")
    if tipo_automatica not in ("", "saldo_negativo", "fatura",
                               "fatura_cartao"):
        raise ValueError("tipo automática inválido")
    return {
        "credor": credor,
        "valor_original": _valor_opcional(valor_original),
        "valor_atual": _valor_opcional(valor_atual),
        "data_negativacao": _data_opcional(data_negativacao),
        "status": status,
        "parcelas_total": parcelas_total,
        "parcelas_pagas": parcelas_pagas,
        "valor_parcela": _valor_opcional(valor_parcela),
        "vencimento": _data_opcional(vencimento),
        "observacao": mascarar_documentos(_texto_seguro(observacao, 300)),
        # Automáticas (saldo negativo/fatura vindos da sincronização):
        # origem_chave liga à conta mascarada e evita duplicar.
        "origem": origem,
        "origem_chave": (_texto_seguro(origem_chave, 160).lower()
                         or None),
        "banco": mascarar_documentos(_texto_seguro(banco, 60)),
        "conta": mascarar_documentos(_texto_seguro(conta, 80)),
        "tipo_automatica": tipo_automatica,
        "oculta": 1 if int(oculta or 0) else 0,
        "atualizado_em": _data_opcional(atualizado_em),
    }


def validar_reserva(nome, valor, banco="", data_prevista=None,
                    observacao="", status="ativa"):
    """Valida e normaliza uma reserva (dinheiro já comprometido).

    Reserva é dinheiro que existe nas contas mas já tem destino:
    não entra no saldo livre. Levanta ValueError se inválida.
    """
    nome = mascarar_documentos(_texto_seguro(nome, 80))
    if not nome:
        raise ValueError("dê um nome/destino à reserva")
    valor = _valor_opcional(valor)
    if valor <= 0:
        raise ValueError("o valor da reserva precisa ser maior que zero")
    if status not in STATUS_RESERVA:
        raise ValueError("status inválido")
    data_iso = None
    if data_prevista:
        d = date.fromisoformat(str(data_prevista)[:10])
        if not (2020 <= d.year <= 2100):
            raise ValueError("data fora da faixa aceita")
        data_iso = d.isoformat()
    return {
        "nome": nome,
        "valor": valor,
        "banco": mascarar_documentos(_texto_seguro(banco, 80)),
        "data_prevista": data_iso,
        "observacao": mascarar_documentos(_texto_seguro(observacao, 300)),
        "status": status,
    }


def celula_csv_segura(valor):
    """Neutraliza formula injection em CSV (OWASP): células de texto que
    começam com =, +, -, @, tab, CR, LF ou variantes full-width recebem
    apóstrofo na frente para a planilha ler como texto, não fórmula."""
    if not isinstance(valor, str):
        return valor
    if valor[:1] in ("=", "+", "-", "@", "\t", "\r", "\n",
                     "＝", "＋", "－", "＠"):
        return "'" + valor
    return valor


def texto_md(texto):
    """Escapa texto do usuário para exibição em Markdown sem injetar
    HTML, links ou imagens."""
    escapado = html.escape(str(texto or ""))
    for caractere in ("\\", "`", "*", "_", "[", "]"):
        escapado = escapado.replace(caractere, "\\" + caractere)
    return escapado


def brl(valor: float) -> str:
    """Formata em reais: R$ 1.234,56 (negativo: -R$ 1.234,56)."""
    sinal = "-" if valor < 0 else ""
    texto = f"{abs(valor):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{sinal}R$ {texto}"


def liquido_do_mes(ano: int, mes: int) -> float:
    config = carregar_config()
    especial = config["liquido_especial"].get(f"{ano:04d}-{mes:02d}")
    if especial is not None:
        return float(especial)
    return float(config["liquido_padrao"])


# --------------------------------------------------------------------------
# Camada de dados
# --------------------------------------------------------------------------

def _secret(nome):
    try:
        return st.secrets.get(nome)
    except Exception:
        return None


SUPABASE_URL = _secret("SUPABASE_URL")
SUPABASE_KEY = _secret("SUPABASE_KEY")
# Menor privilégio (HIGH-02): com SUPABASE_JWT (token assinado com o
# JWT secret do projeto, claim role=app_despesas) e SUPABASE_KEY sendo
# a chave publishable/anon, o PostgREST assume o papel restrito às
# tabelas do app. Sem SUPABASE_JWT, mantém o comportamento atual com
# a chave secreta (service_role). Passo a passo no README e SQL em
# SUPABASE-MENOR-PRIVILEGIO.sql.
SUPABASE_JWT = _secret("SUPABASE_JWT")
# Só envia a chave para o domínio oficial do Supabase, via https.
USA_SUPABASE = bool(
    SUPABASE_URL and SUPABASE_KEY
    and re.fullmatch(r"https://[a-z0-9-]+\.supabase\.co/?",
                     str(SUPABASE_URL).strip()))


class _ConexaoLocal(sqlite3.Connection):
    """Conexão local que invalida o cache de leitura ao gravar.

    Qualquer commit de escrita (lançamento, dívida, reserva,
    configuração, sincronização) limpa o cache de sessão na
    hora: a próxima leitura vem do banco, nunca dado velho
    depois de uma escrita do próprio app.
    """

    def commit(self):
        super().commit()
        if not _SUPRIMIR_INVALIDACAO[0]:
            invalidar_cache_dados()


_SUPRIMIR_INVALIDACAO = [False]


def conectar():
    conn = sqlite3.connect(DB_PATH, factory=_ConexaoLocal)
    conn.row_factory = sqlite3.Row
    return conn


def criar_tabelas_locais():
    conn = conectar()
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS lancamentos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            data TEXT NOT NULL,
            tipo TEXT NOT NULL,
            categoria TEXT NOT NULL,
            descricao TEXT NOT NULL,
            valor REAL NOT NULL,
            pagamento TEXT DEFAULT 'Pix',
            recorrente INTEGER DEFAULT 0,
            pago INTEGER DEFAULT 1
        );
        CREATE TABLE IF NOT EXISTS recorrentes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nome TEXT NOT NULL,
            categoria TEXT NOT NULL,
            valor REAL NOT NULL,
            dia INTEGER NOT NULL,
            tipo TEXT NOT NULL DEFAULT 'despesa',
            pagamento TEXT DEFAULT 'Pix',
            ativa INTEGER DEFAULT 1
        );
        CREATE TABLE IF NOT EXISTS categorias (
            nome TEXT PRIMARY KEY,
            limite REAL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS dividas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            credor TEXT NOT NULL,
            valor_original REAL DEFAULT 0,
            valor_atual REAL DEFAULT 0,
            data_negativacao TEXT,
            status TEXT NOT NULL DEFAULT 'negativada',
            parcelas_total INTEGER DEFAULT 0,
            parcelas_pagas INTEGER DEFAULT 0,
            valor_parcela REAL DEFAULT 0,
            vencimento TEXT,
            observacao TEXT DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS meta (
            chave TEXT PRIMARY KEY,
            valor TEXT
        );
        CREATE TABLE IF NOT EXISTS metas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nome TEXT NOT NULL,
            valor_alvo REAL NOT NULL DEFAULT 0,
            valor_acumulado REAL NOT NULL DEFAULT 0,
            contribuicao_mensal REAL NOT NULL DEFAULT 0,
            prazo TEXT,
            excluido_em TEXT
        );
        CREATE TABLE IF NOT EXISTS reservas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nome TEXT NOT NULL,
            valor REAL NOT NULL DEFAULT 0,
            banco TEXT DEFAULT '',
            data_prevista TEXT,
            observacao TEXT DEFAULT '',
            status TEXT NOT NULL DEFAULT 'ativa',
            excluido_em TEXT
        );
        CREATE TABLE IF NOT EXISTS auditoria (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            quando TEXT NOT NULL,
            acao TEXT NOT NULL,
            detalhe TEXT DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS sessoes_persistentes (
            seletor TEXT PRIMARY KEY,
            token_hash TEXT NOT NULL,
            salt TEXT NOT NULL,
            versao_senha TEXT NOT NULL,
            criado_em INTEGER NOT NULL,
            expira_em INTEGER NOT NULL,
            ultimo_uso INTEGER NOT NULL,
            revogado_em INTEGER
        );
        CREATE TABLE IF NOT EXISTS passkeys (
            credential_id TEXT PRIMARY KEY,
            chave_x TEXT NOT NULL,
            chave_y TEXT NOT NULL,
            contador INTEGER NOT NULL DEFAULT 0,
            versao_senha TEXT NOT NULL,
            criado_em INTEGER NOT NULL,
            ultimo_uso INTEGER,
            revogado_em INTEGER
        );
        """
    )
    colunas = [l[1] for l in conn.execute("PRAGMA table_info(lancamentos)")]
    # Migrações aditivas (compatíveis com dados existentes):
    # origem_id = deduplicação Pluggy/CSV; banco/conta = instituição e
    # conta mascarada de origem; transferencia_interna/grupo = par de
    # transferência entre contas do próprio dono, fora da análise.
    for coluna, tipo_sql in (("origem_id", "TEXT"), ("banco", "TEXT"),
                             ("conta", "TEXT"),
                             ("transferencia_interna", "INTEGER DEFAULT 0"),
                             ("transferencia_grupo", "TEXT"),
                             ("categoria_manual", "INTEGER DEFAULT 0"),
                             ("observacao", "TEXT DEFAULT ''"),
                             ("ajuste_manual", "INTEGER DEFAULT 0"),
                             ("original_json", "TEXT"),
                             ("excluido_em", "TEXT")):
        if coluna not in colunas:
            conn.execute(
                f"ALTER TABLE lancamentos ADD COLUMN {coluna} {tipo_sql}")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_lanc_origem"
                 " ON lancamentos(origem_id) WHERE origem_id IS NOT NULL")
    colunas_div = [l[1] for l in conn.execute("PRAGMA table_info(dividas)")]
    for coluna, tipo_sql in (("excluido_em", "TEXT"),
                             ("origem", "TEXT DEFAULT 'manual'"),
                             ("origem_chave", "TEXT"),
                             ("banco", "TEXT DEFAULT ''"),
                             ("conta", "TEXT DEFAULT ''"),
                             ("tipo_automatica", "TEXT DEFAULT ''"),
                             ("oculta", "INTEGER DEFAULT 0"),
                             ("atualizado_em", "TEXT")):
        if coluna not in colunas_div:
            conn.execute(
                f"ALTER TABLE dividas ADD COLUMN {coluna} {tipo_sql}")
    conn.commit()
    conn.close()
    # Sementes vêm da configuração pessoal (banco/secret), não do código.
    config = carregar_config()
    conn = conectar()
    if conn.execute("SELECT COUNT(*) FROM categorias").fetchone()[0] == 0:
        conn.executemany("INSERT INTO categorias (nome, limite) VALUES (?, ?)",
                         list(config["categorias"].items()))
    if conn.execute("SELECT COUNT(*) FROM recorrentes").fetchone()[0] == 0:
        conn.executemany(
            "INSERT INTO recorrentes (nome, categoria, valor, dia, tipo, pagamento)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            [(r["nome"], r["categoria"], r["valor"], r["dia"], r["tipo"],
              r["pagamento"]) for r in config["recorrentes"]])
    # Semeia as dívidas conhecidas uma única vez (flag em meta): se o
    # dono apagar todas, elas não voltam sozinhas.
    if not conn.execute("SELECT 1 FROM meta WHERE chave = 'dividas_semeadas'"
                        ).fetchone():
        for divida in config["dividas_iniciais"]:
            conn.execute(
                "INSERT INTO dividas (credor, valor_original, valor_atual,"
                " data_negativacao, status, observacao)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (divida["credor"], divida["valor_original"],
                 divida["valor_atual"], divida["data_negativacao"],
                 divida["status"], divida["observacao"]))
        conn.execute("INSERT INTO meta (chave, valor)"
                     " VALUES ('dividas_semeadas', '1')")
    conn.commit()
    conn.close()


# ---- Supabase REST (somente lançamentos) ----

RESPOSTA_MAXIMA = 5_000_000  # bytes; protege contra resposta gigante


def _ler_limitado(resp):
    bruto = resp.read(RESPOSTA_MAXIMA + 1)
    if len(bruto) > RESPOSTA_MAXIMA:
        raise ValueError("resposta grande demais")
    return bruto.decode("utf-8")


_RE_CAMINHO_API = re.compile(r"[A-Za-z0-9_\-./?=&%+,;:()*'!~@]+")
_TABELAS_SUPABASE = ("lancamentos", "dividas", "configuracao",
                     "auditoria", "metas", "reservas",
                     "sessoes_persistentes", "passkeys")
# Avisos de degradação (tabela/coluna opcional ausente, banco
# inacessível): a tela principal mostra e continua, nunca cai.
AVISOS_DADOS = []


def _avisar_dados(mensagem):
    if mensagem not in AVISOS_DADOS:
        AVISOS_DADOS.append(mensagem)


# ---- Cache de leitura da sessão (desempenho) ----
# O Streamlit reexecuta o script inteiro a cada clique. Sem
# cache, cada clique relia tudo do Supabase (lançamentos
# paginados de 1000 em 1000, dívidas, reservas, metas e cinco
# chaves de configuração, em requisições sequenciais) e
# recomputava análises sobre milhares de lançamentos.
# Agora: leitura fica em cache na sessão com TTL curto,
# invalidação imediata em qualquer escrita do próprio app
# (commit local ou requisição não-GET ao Supabase) e botão
# "Atualizar dados". Dado fresco não gera aviso; a idade só
# aparece na tela a partir de 5 minutos, quando já importa.
CACHE_TTL_SEGUNDOS = 600


def _cache_ativo():
    """Cache só dentro do runtime do Streamlit (ou forçado em
    teste): fora dele, cada chamada lê de verdade."""
    # Ordem importa: tocar em st.session_state numa thread de
    # leitura paralela (sem contexto de sessão) gerava centenas
    # de avisos "missing ScriptRunContext" no log da hospedagem.
    # Contexto primeiro; sessão só com contexto presente. A
    # thread lê direto e quem popula o cache da sessão é a
    # thread principal, ao receber o resultado.
    try:
        from streamlit.runtime.scriptrunner import (
            get_script_run_ctx)
        if get_script_run_ctx() is not None:
            return True
        # Sem contexto: thread de leitura paralela nunca toca na
        # sessão. Só a thread principal em modo de teste (bare)
        # pode forçar o cache via _cache_forcar.
        import threading
        if threading.current_thread() is not threading.main_thread():
            return False
        return bool(st.session_state.get("_cache_forcar"))
    except Exception:
        return False


def _cache_sessao():
    return st.session_state.setdefault("_cache_dados", {})


def versao_dados():
    try:
        return int(st.session_state.get("_versao_dados", 0))
    except Exception:
        return 0


def invalidar_cache_dados():
    """Limpa leituras e computações memoizadas e sobe a versão."""
    try:
        st.session_state["_cache_dados"] = {}
        st.session_state["_memo_computacoes"] = {}
        st.session_state["_fingerprints"] = {}
        st.session_state["_versao_dados"] = versao_dados() + 1
    except Exception:
        pass
    # Caches de módulo das chaves de configuração também caem:
    # dentro do mesmo rerun eles já foram lidos, no próximo
    # rerun o módulo renasce, mas escrita+leitura no mesmo
    # clique precisa enxergar o valor novo.
    for cache in (_CONFIG_CACHE, _REGRAS_CACHE, _NOMES_BANCOS_CACHE,
                  _CLASSIFICACAO_CACHE, _DESTINOS_CACHE):
        try:
            cache.update(dados=None, config=None, origem=None)
        except Exception:
            pass


def _cache_obter(chave):
    """(valor, idade_segundos) ou None se ausente/vencido."""
    if not _cache_ativo():
        return None
    entrada = _cache_sessao().get(chave)
    if not entrada:
        return None
    idade = time.time() - entrada[0]
    if idade > CACHE_TTL_SEGUNDOS:
        return None
    return entrada[1], idade


def _cache_guardar(chave, valor):
    if _cache_ativo():
        _cache_sessao()[chave] = (time.time(), valor)
    return valor


def _frase_idade_dados(idade_segundos):
    """Idade da leitura em frase humana curta, ou "" se fresca.

    Dado fresco não avisa nada: abaixo de 5 minutos a frase
    some, porque só polui a tela. A partir de 5 minutos, idade
    que já pode importar: "Dados de há X min. Toque em
    Atualizar para reler."
    """
    if idade_segundos is None or idade_segundos < 300:
        return ""
    minutos = int(idade_segundos // 60)
    if minutos < 60:
        quando = f"{minutos} min"
    else:
        horas = minutos // 60
        resto = minutos % 60
        quando = f"{horas}h" + (f"{resto:02d}" if resto else "")
    return (f"Dados de há {quando}. "
            "Toque em Atualizar para reler.")


def idade_cache_dados():
    """Idade (s) da leitura em cache mais antiga, ou None."""
    if not _cache_ativo():
        return None
    entradas = _cache_sessao()
    if not entradas:
        return None
    return max(0.0, time.time()
               - min(e[0] for e in entradas.values()))


def _fingerprint_lancamentos(lancamentos):
    """Assinatura barata da lista para memoizar computações.

    A mesma lista em cache (mesmo objeto, mesmo tamanho, mesma
    versão dos dados) reaproveita a assinatura sem varrer
    milhares de lançamentos a cada computação do clique.
    """
    lancamentos = lancamentos or []
    if _cache_ativo():
        guardadas = st.session_state.setdefault(
            "_fingerprints", {})
        chave_obj = (id(lancamentos), len(lancamentos),
                     versao_dados())
        if chave_obj in guardadas:
            return guardadas[chave_obj]
    else:
        guardadas = None
        chave_obj = None
    total_id = 0
    total_valor = 0.0
    for lanc in lancamentos:
        try:
            total_id += int(lanc.get("id") or 0)
        except (TypeError, ValueError):
            pass
        total_valor += float(lanc.get("valor") or 0)
    assinatura = (len(lancamentos), total_id,
                  round(total_valor, 2), versao_dados())
    if guardadas is not None:
        if len(guardadas) > 32:
            guardadas.clear()
        guardadas[chave_obj] = assinatura
    return assinatura


def _memo(chave, produtor, copiar=True):
    """Memoiza computação pesada por assinatura dos dados.

    Fora do runtime (testes unitários) computa direto. O
    resultado é devolvido como cópia profunda para quem chama
    não mutar o memoizado.
    """
    if not _cache_ativo():
        return produtor()
    memo = st.session_state.setdefault("_memo_computacoes", {})
    if chave not in memo:
        if len(memo) > 64:
            memo.clear()
        memo[chave] = produtor()
    return (_copia_profunda(memo[chave]) if copiar
            else memo[chave])


def _copia_profunda(valor):
    if isinstance(valor, dict):
        return {k: _copia_profunda(v) for k, v in valor.items()}
    if isinstance(valor, list):
        return [_copia_profunda(v) for v in valor]
    if isinstance(valor, tuple):
        return tuple(_copia_profunda(v) for v in valor)
    return valor



def _validar_caminho_api(caminho, tabelas=None):
    """Defesa em profundidade contra SSRF/path traversal (LOW-06).

    Só aceita caminho relativo simples, sem //, sem .., sem barra
    invertida, sem esquema/host e, no Supabase, só tabelas do app.
    """
    caminho = str(caminho or "")
    if (not caminho or caminho.startswith(("/", "\\"))
            or "://" in caminho or ".." in caminho or "\\" in caminho
            or not _RE_CAMINHO_API.fullmatch(caminho)):
        raise ValueError("caminho inválido")
    if tabelas is not None:
        tabela = caminho.split("?")[0].split("/")[0]
        if tabela not in tabelas:
            raise ValueError("tabela não permitida")
    return caminho


def _supabase_request(metodo, caminho, corpo=None, prefer=None,
                      com_total=False):
    """Chamada REST ao Supabase. Com com_total=True, pede
    count=exact e devolve (dados, total) com o total do
    Content-Range, para a paginação saber se algo ficou de fora."""
    caminho = _validar_caminho_api(caminho, _TABELAS_SUPABASE)
    url = SUPABASE_URL.rstrip("/") + "/rest/v1/" + caminho
    dados = json.dumps(corpo).encode("utf-8") if corpo is not None else None
    req = urllib.request.Request(url, data=dados, method=metodo)
    req.add_header("apikey", SUPABASE_KEY)
    # Chaves novas sb_publishable_/sb_secret_ não são JWT: vão só no
    # apikey. Mandá-las também como Bearer faz a plataforma rejeitar
    # com "Invalid JWT" (docs oficiais de migração de chaves).
    if SUPABASE_JWT:
        req.add_header("Authorization", f"Bearer {SUPABASE_JWT}")
    elif not str(SUPABASE_KEY).startswith(("sb_publishable_",
                                            "sb_secret_")):
        req.add_header("Authorization", f"Bearer {SUPABASE_KEY}")
    req.add_header("Content-Type", "application/json")
    req.add_header("User-Agent", "minhas-despesas/1.0")
    preferencia = prefer or "return=representation"
    if com_total and "count=" not in preferencia:
        preferencia += ",count=exact"
    req.add_header("Prefer", preferencia)
    if metodo.upper() != "GET":
        invalidar_cache_dados()
    with urllib.request.urlopen(req, timeout=15) as resp:
        texto = _ler_limitado(resp)
        dados = json.loads(texto) if texto else []
        if not com_total:
            return dados
        total = None
        faixa = resp.headers.get("Content-Range") or ""
        if "/" in faixa:
            bruto = faixa.rsplit("/", 1)[1].strip()
            if bruto.isdigit():
                total = int(bruto)
        return dados, total


def _avisar_truncamento(rotulo, lidos, total):
    if total is not None and total > lidos:
        _avisar_dados(
            f"Leitura de {rotulo} truncada pelo teto de segurança: "
            f"mostrando {lidos} de {total} registros; "
            f"{total - lidos} ficaram de fora e não entram nos "
            "totais desta tela.")
    elif total is None:
        _avisar_dados(
            f"Leitura de {rotulo} atingiu o teto de segurança de "
            f"{lidos} registros e pode haver mais no banco "
            "permanente; os totais desta tela podem estar "
            "incompletos.")


def _supabase_listar_paginado(caminho_base, teto, rotulo):
    """Lista completa paginando limit/offset até esgotar.

    caminho_base precisa de order estável e NÃO pode trazer
    limit/offset. Cada página pede no máximo PAGINA_SUPABASE
    linhas (o corte padrão do PostgREST) e count=exact, então o
    total real é conhecido: se o teto de segurança parar a
    leitura antes do fim, AVISOS_DADOS declara quantos registros
    ficaram de fora. Erros sobem para quem chama degradar.
    """
    teto = max(1, int(teto))
    separador = "&" if "?" in caminho_base else "?"
    aceita_total = "com_total" in inspect.signature(
        _supabase_request).parameters
    linhas = []
    total = None
    # Primeira página traz o total (count=exact): as demais vão
    # em paralelo (até 4), ordem preservada pelo offset. Cada
    # página sequencial era um RTT inteiro até o Supabase na
    # carga inicial; 1.552 lançamentos = 2 páginas.
    if aceita_total:
        tamanho = min(PAGINA_SUPABASE, teto)
        pagina, total = _supabase_request(
            "GET", f"{caminho_base}{separador}limit={tamanho}&offset=0",
            com_total=True)
        if not isinstance(pagina, list):
            pagina = []
        linhas.extend(pagina)
        if total is not None and len(pagina) >= tamanho:
            offsets = list(range(tamanho, min(total, teto),
                                 PAGINA_SUPABASE))
            if offsets:
                def _pagina(off):
                    tam = min(PAGINA_SUPABASE, teto - off)
                    dados, _t = _supabase_request(
                        "GET",
                        f"{caminho_base}{separador}limit={tam}"
                        f"&offset={off}", com_total=True)
                    return dados if isinstance(dados, list) else []
                with ThreadPoolExecutor(
                        max_workers=min(4, len(offsets))) as pool:
                    for dados in pool.map(_pagina, offsets):
                        linhas.extend(dados)
            linhas = linhas[:teto]
            if total > len(linhas):
                _avisar_truncamento(rotulo, len(linhas), total)
            return linhas
        if len(pagina) < tamanho:
            return linhas
        # Sem total do servidor: segue o laço sequencial abaixo
        # a partir da segunda página.
    while len(linhas) < teto:
        tamanho = min(PAGINA_SUPABASE, teto - len(linhas))
        caminho = (f"{caminho_base}{separador}limit={tamanho}"
                   f"&offset={len(linhas)}")
        if aceita_total:
            pagina, total_pagina = _supabase_request(
                "GET", caminho, com_total=True)
            if total_pagina is not None:
                total = total_pagina
        else:
            pagina = _supabase_request("GET", caminho)
        if not isinstance(pagina, list):
            pagina = []
        linhas.extend(pagina)
        if len(pagina) < tamanho:
            break
        if total is not None and len(linhas) >= total:
            break
    if total is not None:
        if total > len(linhas):
            _avisar_truncamento(rotulo, len(linhas), total)
    elif len(linhas) >= teto:
        # Sem total do servidor: sonda 1 registro além do teto
        # para não declarar truncamento quando era exatamente o fim.
        caminho = (f"{caminho_base}{separador}limit=1"
                   f"&offset={len(linhas)}")
        sonda = _supabase_request("GET", caminho)
        if isinstance(sonda, list) and sonda:
            _avisar_truncamento(rotulo, len(linhas), None)
    return linhas


# ---- Configuração pessoal (fora do código, MED-01) ----
# Prioridade: configuração salva (Supabase "configuracao" ou meta
# local) > secret CONFIG_PESSOAL_JSON (migração) > padrão genérico
# zerado. Assim os valores reais nunca precisam voltar ao Git.

_CONFIG_CACHE = {"config": None, "origem": None}


def validar_config(bruta):
    """Valida/normaliza a configuração pessoal. ValueError se inválida."""
    if not isinstance(bruta, dict):
        raise ValueError("configuração inválida")
    config = json.loads(json.dumps(CONFIG_PADRAO))

    def _numero(chave, aliases=()):
        # Chave canônica primeiro; aliases de versões/formulários
        # antigos são aceitos na leitura e regravados no nome
        # canônico ao salvar, sem perder o que já estava salvo.
        for nome in (chave,) + tuple(aliases):
            if nome in bruta and bruta.get(nome) not in (None, ""):
                valor = bruta.get(nome)
                if isinstance(valor, bool):
                    raise ValueError(chave)
                return _valor_opcional(valor)
        return 0.0

    config["liquido_padrao"] = _numero(
        "liquido_padrao",
        ("salario_liquido", "salario", "liquido",
         "salario_mensal", "salario_liquido_mensal"))
    config["vr_mensal"] = _numero("vr_mensal", ("vr", "vale_refeicao"))
    config["adiantamento"] = _numero(
        "adiantamento",
        ("valor_adiantamento", "adiantamento_valor",
         "adiantamento_salarial"))
    config["tesouro_mensal"] = _numero(
        "tesouro_mensal", ("investimento_mensal",))
    _aliases_dia = {
        "dia_adiantamento": ("dia_do_adiantamento",),
        "dia_corte_bolso": ("dia_corte", "corte_bolso"),
        "dia_limite_desconto_adiantamento": ("dia_limite_desconto",),
    }
    for chave, padrao, minimo, maximo in (
            ("dia_adiantamento", 15, 1, 28),
            ("dia_corte_bolso", 20, 1, 31),
            ("dia_limite_desconto_adiantamento", 16, 1, 31)):
        bruto_dia = next(
            (bruta[nome] for nome in (chave,) + _aliases_dia[chave]
             if bruta.get(nome) not in (None, "")), padrao)
        if isinstance(bruto_dia, bool):
            raise ValueError(chave)
        try:
            dia = int(bruto_dia)
        except (TypeError, ValueError):
            raise ValueError(chave)
        if not (minimo <= dia <= maximo):
            raise ValueError(chave)
        config[chave] = dia
    excecoes = bruta.get("excecoes_desconto") or []
    if not isinstance(excecoes, list) or len(excecoes) > 20:
        raise ValueError("excecoes_desconto")
    for excecao in excecoes:
        if not isinstance(excecao, dict):
            raise ValueError("excecoes_desconto")
        datas = {}
        for campo in ("inicio", "fim", "inicio_desconto"):
            try:
                datas[campo] = date.fromisoformat(
                    str(excecao.get(campo) or "")[:10])
            except ValueError:
                raise ValueError("excecoes_desconto")
            if not (2020 <= datas[campo].year <= 2100):
                raise ValueError("excecoes_desconto")
        if datas["inicio"] > datas["fim"]:
            raise ValueError("excecoes_desconto")
        config["excecoes_desconto"].append({
            "inicio": datas["inicio"].isoformat(),
            "fim": datas["fim"].isoformat(),
            "inicio_desconto": datas["inicio_desconto"].isoformat(),
            "descricao": _texto_seguro(
                excecao.get("descricao"), 80)})
    especial = next(
        (bruta[nome] for nome in (
            "liquido_especial", "meses_especiais",
            "salario_especial", "liquidos_especiais",
            "meses_liquido_especial")
         if isinstance(bruta.get(nome), dict)), {})
    if not isinstance(especial, dict) or len(especial) > 60:
        raise ValueError("liquido_especial")
    for mes, valor in especial.items():
        texto_mes = str(mes).strip()
        achado = re.fullmatch(r"(\d{4})[-/](0[1-9]|1[0-2])", texto_mes)
        if not achado:
            achado_inv = re.fullmatch(
                r"(0[1-9]|1[0-2])[-/](\d{4})", texto_mes)
            if not achado_inv:
                raise ValueError("liquido_especial")
            texto_mes = f"{achado_inv.group(2)}-{achado_inv.group(1)}"
        else:
            texto_mes = f"{achado.group(1)}-{achado.group(2)}"
        config["liquido_especial"][texto_mes] = _valor_opcional(valor)
    inicio = bruta.get("tesouro_inicio")
    if inicio:
        texto_inicio = str(inicio).strip()
        achado_br = re.fullmatch(r"(0[1-9]|1[0-2])/(\d{4})",
                                 texto_inicio)
        if achado_br:  # dono digita MM/AAAA; interno é AAAA-MM
            texto_inicio = f"{achado_br.group(2)}-{achado_br.group(1)}"
        if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", texto_inicio):
            raise ValueError("tesouro_inicio")
        config["tesouro_inicio"] = texto_inicio
    categorias = bruta.get("categorias") or {}
    if not isinstance(categorias, dict) or len(categorias) > 40:
        raise ValueError("categorias")
    for nome, limite in categorias.items():
        nome = _texto_seguro(nome, 60)
        if nome:
            config["categorias"][nome] = _valor_opcional(limite)
    def _lista_recorrentes(chave):
        itens = bruta.get(chave) or []
        if not isinstance(itens, list) or len(itens) > 50:
            raise ValueError(chave)
        resultado = []
        for rec in itens:
            if not isinstance(rec, dict):
                raise ValueError(chave)
            nome = mascarar_documentos(
                _texto_seguro(rec.get("nome"), 80))
            try:
                dia = int(rec.get("dia") or 0)
            except (TypeError, ValueError):
                raise ValueError(chave)
            tipo = rec.get("tipo") or "despesa"
            if not nome or not (1 <= dia <= 31) or tipo not in TIPOS:
                raise ValueError(chave)
            resultado.append({
                "nome": nome,
                "categoria": (_texto_seguro(rec.get("categoria"), 60)
                              or "Outros"),
                "valor": _valor_opcional(rec.get("valor")),
                "dia": dia, "tipo": tipo,
                # Sem o campo (config antiga) = ativa. Desligada
                # fica cadastrada, mas fora de projeção/balanço.
                "ativo": rec.get("ativo", True) is not False,
                "pagamento": (_texto_seguro(rec.get("pagamento"), 40)
                              or "Pix")})
        return resultado

    config["recorrentes"] = _lista_recorrentes("recorrentes")
    config["recorrentes_excluidos"] = _lista_recorrentes(
        "recorrentes_excluidos")
    pontuais = bruta.get("pontuais") or []
    if not isinstance(pontuais, list) or len(pontuais) > 200:
        raise ValueError("pontuais")
    for pontual in pontuais:
        if not isinstance(pontual, dict):
            raise ValueError("pontuais")
        (data_iso, _t, categoria, descricao, valor,
         pagamento) = validar_lancamento(
            pontual.get("data"), "despesa", pontual.get("categoria"),
            pontual.get("descricao"), pontual.get("valor"),
            pontual.get("pagamento") or "Pix")
        config["pontuais"].append({
            "data": data_iso, "categoria": categoria,
            "descricao": descricao, "valor": valor,
            "pagamento": pagamento})
    dividas = bruta.get("dividas_iniciais") or []
    if not isinstance(dividas, list) or len(dividas) > 50:
        raise ValueError("dividas_iniciais")
    for divida in dividas:
        if not isinstance(divida, dict):
            raise ValueError("dividas_iniciais")
        config["dividas_iniciais"].append(validar_divida(
            divida.get("credor"), divida.get("valor_original"),
            divida.get("valor_atual"), divida.get("data_negativacao"),
            divida.get("status") or "negativada",
            divida.get("parcelas_total"), divida.get("parcelas_pagas"),
            divida.get("valor_parcela"), divida.get("vencimento"),
            divida.get("observacao")))
    return config


def _config_do_secret():
    bruto = _secret("CONFIG_PESSOAL_JSON")
    if not bruto:
        return None
    try:
        return validar_config(json.loads(str(bruto)))
    except (ValueError, TypeError):
        return None


def carregar_config(forcar=False):
    if _CONFIG_CACHE["config"] is not None and not forcar:
        return _CONFIG_CACHE["config"]
    config, origem = None, "padrao"
    if USA_SUPABASE:
        try:
            linhas = _supabase_request(
                "GET", "configuracao?select=valor&chave=eq.config_pessoal"
                       "&limit=1")
            if linhas:
                config = validar_config(json.loads(linhas[0]["valor"]))
                origem = "supabase"
        except Exception:
            config = None  # tabela ainda não criada: cai para local
    if config is None:
        try:
            conn = conectar()
            linha = conn.execute(
                "SELECT valor FROM meta WHERE chave = 'config_pessoal'"
            ).fetchone()
            conn.close()
            if linha:
                config = validar_config(json.loads(linha[0]))
                origem = "local"
        except (sqlite3.Error, ValueError, TypeError):
            config = None
    if config is None:
        config = _config_do_secret()
        origem = "secret" if config else "padrao"
    if config is None:
        config = json.loads(json.dumps(CONFIG_PADRAO))
    _CONFIG_CACHE.update(config=config, origem=origem)
    return config


def origem_config():
    carregar_config()
    return _CONFIG_CACHE["origem"]


def salvar_config(config):
    """Salva a configuração pessoal. Retorna onde gravou."""
    config = validar_config(config)
    texto = json.dumps(config, ensure_ascii=False)
    onde = "local"
    if USA_SUPABASE:
        try:
            _supabase_request(
                "POST", "configuracao",
                {"chave": "config_pessoal", "valor": texto},
                prefer="resolution=merge-duplicates,return=minimal")
            onde = "supabase"
        except Exception:
            onde = "local"  # tabela ausente: local + aviso na tela
    conn = conectar()
    conn.execute(
        "INSERT INTO meta (chave, valor) VALUES ('config_pessoal', ?)"
        " ON CONFLICT(chave) DO UPDATE SET valor = excluded.valor",
        (texto,))
    # Mantém as tabelas locais de categorias/recorrentes em sincronia.
    conn.execute("DELETE FROM categorias")
    conn.executemany("INSERT INTO categorias (nome, limite) VALUES (?, ?)",
                     list(config["categorias"].items()))
    conn.execute("DELETE FROM recorrentes")
    conn.executemany(
        "INSERT INTO recorrentes (nome, categoria, valor, dia, tipo,"
        " pagamento) VALUES (?, ?, ?, ?, ?, ?)",
        [(r["nome"], r["categoria"], r["valor"], r["dia"], r["tipo"],
          r["pagamento"]) for r in config["recorrentes"]])
    conn.commit()
    conn.close()
    _CONFIG_CACHE.update(config=config, origem=onde)
    registrar_auditoria("config_salva", onde)
    return onde


# ---- Log mínimo de auditoria (MED-06) ----
# Só data, ação e contagem/origem. Nunca valores, descrições, nomes
# nem credenciais. Local: no Streamlit Cloud some em reinicialização
# (limite declarado); a tabela "auditoria" do Supabase, se criada,
# recebe uma cópia best-effort.

def registrar_auditoria(acao, detalhe=""):
    quando = datetime.now(timezone.utc).isoformat(timespec="seconds")
    acao = _texto_seguro(acao, 60)
    detalhe = _texto_seguro(detalhe, 120)
    try:
        conn = conectar()
        conn.execute(
            "INSERT INTO auditoria (quando, acao, detalhe)"
            " VALUES (?, ?, ?)", (quando, acao, detalhe))
        conn.commit()
        conn.close()
    except sqlite3.Error:
        pass
    if USA_SUPABASE:
        try:
            _supabase_request("POST", "auditoria",
                              {"quando": quando, "acao": acao,
                               "detalhe": detalhe},
                              prefer="return=minimal")
        except Exception:
            pass  # tabela opcional; log local já gravou


def listar_auditoria(limite=50):
    try:
        conn = conectar()
        linhas = conn.execute(
            "SELECT quando, acao, detalhe FROM auditoria"
            " ORDER BY id DESC LIMIT ?", (int(limite),)).fetchall()
        conn.close()
        return [dict(l) for l in linhas]
    except sqlite3.Error:
        return []


# ---- CRUD de lançamentos (SQLite ou Supabase) ----

_COLUNAS_LANCAMENTO = (
    "id,data,tipo,categoria,descricao,valor,pagamento,recorrente,pago,"
    "origem_id,banco,conta,transferencia_interna,transferencia_grupo,"
    "categoria_manual,observacao,ajuste_manual,original_json,"
    "excluido_em")


def _lancamentos_locais(limite):
    conn = conectar()
    total = conn.execute(
        "SELECT COUNT(*) FROM lancamentos").fetchone()[0]
    linhas = conn.execute(
        "SELECT * FROM lancamentos ORDER BY data DESC, id DESC"
        " LIMIT ?", (limite,)).fetchall()
    conn.close()
    if total > len(linhas):
        _avisar_truncamento("lançamentos", len(linhas), total)
    return [dict(l) for l in linhas]


def listar_lancamentos(incluir_excluidos=False, limite=LISTAGEM_MAXIMA):
    """Nunca derruba a tela: coluna nova ausente cai para select=*;
    tabela inacessível/erro de rede degrada para o banco local com
    aviso registrado em AVISOS_DADOS (a tela mostra e continua)."""
    limite = max(1, min(int(limite), LISTAGEM_MAXIMA))
    if USA_SUPABASE:
        try:
            linhas = _supabase_listar_paginado(
                f"lancamentos?select={_COLUNAS_LANCAMENTO}"
                "&order=data.desc,id.desc", limite, "lançamentos")
            resultado = [dict(l) for l in linhas]
        except urllib.error.HTTPError as erro:
            if erro.code in (400, 404):
                # Coluna opcional (excluido_em etc.) ainda não criada.
                try:
                    linhas = _supabase_listar_paginado(
                        "lancamentos?select=*"
                        "&order=data.desc,id.desc", limite,
                        "lançamentos")
                    resultado = [dict(l) for l in linhas]
                    _avisar_dados(
                        "O banco permanente ainda não tem todas as "
                        "colunas novas; alguns recursos (lixeira) ficam "
                        "limitados até rodar o SQL de atualização na "
                        "seção Dados.")
                except Exception:
                    _avisar_dados(
                        "Não foi possível ler os lançamentos do banco "
                        "permanente agora; mostrando os dados locais "
                        "desta sessão. Veja o diagnóstico na seção Dados.")
                    resultado = _lancamentos_locais(limite)
            else:
                _avisar_dados(
                    "O banco permanente recusou a leitura dos "
                    f"lançamentos (HTTP {erro.code}); mostrando os "
                    "dados locais desta sessão. Veja o diagnóstico "
                    "na seção Dados.")
                resultado = _lancamentos_locais(limite)
        except Exception:
            _avisar_dados(
                "Sem acesso ao banco permanente agora; mostrando os "
                "dados locais desta sessão. Veja o diagnóstico na "
                "seção Dados.")
            resultado = _lancamentos_locais(limite)
    else:
        resultado = _lancamentos_locais(limite)
    if not incluir_excluidos:
        resultado = [l for l in resultado if not l.get("excluido_em")]
    return aplicar_nomes_bancos_lancamentos(resultado)


def diagnostico_banco():
    """Quais tabelas respondem, sem valores nem credenciais.

    Retorna lista de dicts {tabela, estado, detalhe}. Estado:
    ok / ausente / erro / local (sem Supabase configurado).
    """
    tabelas = [("lancamentos", "id"), ("dividas", "id"),
               ("configuracao", "chave"), ("auditoria", "id"),
               ("metas", "id"), ("reservas", "id"),
               ("sessoes_persistentes", "seletor"),
               ("passkeys", "credential_id")]
    if not USA_SUPABASE:
        return [{"tabela": t, "estado": "local",
                 "detalhe": "Supabase não configurado; dados locais"}
                for t, _ in tabelas]
    resultado = []
    for tabela, coluna in tabelas:
        try:
            _supabase_request(
                "GET", f"{tabela}?select={coluna}&limit=1")
            resultado.append({"tabela": tabela, "estado": "ok",
                              "detalhe": "respondeu à leitura"})
        except urllib.error.HTTPError as erro:
            if erro.code in (400, 404):
                resultado.append({
                    "tabela": tabela, "estado": "ausente",
                    "detalhe": "tabela ou coluna ainda não criada; "
                               "rode o SQL de atualização abaixo"})
            else:
                resultado.append({
                    "tabela": tabela, "estado": "erro",
                    "detalhe": f"HTTP {erro.code} na leitura"})
        except Exception:
            resultado.append({"tabela": tabela, "estado": "erro",
                              "detalhe": "sem resposta da rede"})
    return resultado


# Colunas opcionais novas: tabela Supabase antiga pode não tê-las ainda.
_COLUNAS_OPCIONAIS = ("origem_id", "banco", "conta",
                      "transferencia_interna", "transferencia_grupo",
                      "categoria_manual", "observacao",
                      "ajuste_manual", "original_json")


def inserir_lancamento(data_iso, tipo, categoria, descricao, valor,
                       pagamento="Pix", recorrente=0, pago=1, origem_id=None,
                       banco=None, conta=None, transferencia_interna=0,
                       transferencia_grupo=None, observacao="",
                       ajuste_manual=0, original_json=None):
    (data_iso, tipo, categoria, descricao, valor,
     pagamento) = validar_lancamento(data_iso, tipo, categoria, descricao,
                                     valor, pagamento)
    registro = {
        "data": data_iso, "tipo": tipo, "categoria": categoria,
        "descricao": descricao, "valor": valor,
        "pagamento": pagamento, "recorrente": 1 if recorrente else 0,
        "pago": 1 if pago else 0,
    }
    if origem_id:
        registro["origem_id"] = _texto_seguro(origem_id, 200)
    if banco:
        registro["banco"] = mascarar_documentos(
            _texto_seguro(banco, 60))
    if conta:
        # Conta vem como nome + máx. últimos 4 dígitos; mascara
        # de novo aqui (defesa em profundidade): número longo no
        # nome da conta nunca é gravado em claro.
        registro["conta"] = mascarar_documentos(
            _texto_seguro(conta, 80))
    if transferencia_interna:
        registro["transferencia_interna"] = 1
    if transferencia_grupo:
        registro["transferencia_grupo"] = _texto_seguro(
            transferencia_grupo, 80)
    if observacao:
        registro["observacao"] = mascarar_documentos(
            _texto_seguro(observacao, 300))
    if ajuste_manual:
        registro["ajuste_manual"] = 1
        registro["categoria_manual"] = 1
    if original_json:
        registro["original_json"] = _texto_seguro(original_json, 2000)
    if USA_SUPABASE:
        try:
            _supabase_request("POST", "lancamentos", registro)
            return True
        except urllib.error.HTTPError as erro:
            if erro.code == 409:
                return False  # origem_id duplicado: já existia
            # Fallback SÓ para tabela antiga sem alguma coluna opcional
            # (HTTP 400 citando a coluna): remove só as colunas citadas.
            # Outros erros sobem: nada de mascarar falha de
            # autenticação/permissão regravando.
            corpo_erro = ""
            try:
                corpo_erro = erro.read(4096).decode("utf-8", "ignore")
            except Exception:
                pass
            citadas = [c for c in _COLUNAS_OPCIONAIS
                       if c in corpo_erro and c in registro]
            if erro.code != 400 or not citadas:
                raise
            for coluna in citadas:
                registro.pop(coluna)
            _supabase_request("POST", "lancamentos", registro)
            return True
    for coluna in _COLUNAS_OPCIONAIS:
        registro.setdefault(coluna, None)
    conn = conectar()
    try:
        for coluna in ("observacao", "ajuste_manual",
                       "original_json", "categoria_manual"):
            registro.setdefault(coluna, None)
        conn.execute(
            "INSERT INTO lancamentos (data, tipo, categoria, descricao,"
            " valor, pagamento, recorrente, pago, origem_id, banco, conta,"
            " transferencia_interna, transferencia_grupo, observacao,"
            " ajuste_manual, original_json, categoria_manual) VALUES"
            " (:data, :tipo, :categoria, :descricao, :valor, :pagamento,"
            "  :recorrente, :pago, :origem_id, :banco, :conta,"
            "  :transferencia_interna, :transferencia_grupo, :observacao,"
            "  :ajuste_manual, :original_json, :categoria_manual)",
            registro)
        conn.commit()
        return True
    except sqlite3.IntegrityError:
        return False  # origem_id duplicado: já existia
    finally:
        conn.close()


def excluir_lancamento(lanc_id):
    """Soft-delete (lixeira): marca excluido_em, dá para restaurar.

    Se a tabela do Supabase ainda não tem a coluna, cai para exclusão
    definitiva e registra isso na auditoria (limite declarado).
    """
    quando = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if USA_SUPABASE:
        try:
            _supabase_request("PATCH", f"lancamentos?id=eq.{int(lanc_id)}",
                              {"excluido_em": quando})
            registrar_auditoria("lancamento_excluido", "lixeira")
            return
        except urllib.error.HTTPError as erro:
            if erro.code != 400:
                raise
            _supabase_request("DELETE", f"lancamentos?id=eq.{int(lanc_id)}")
            registrar_auditoria("lancamento_excluido", "definitivo-sem-coluna")
            return
    conn = conectar()
    conn.execute("UPDATE lancamentos SET excluido_em = ? WHERE id = ?",
                 (quando, int(lanc_id)))
    conn.commit()
    conn.close()
    registrar_auditoria("lancamento_excluido", "lixeira")


def restaurar_lancamento(lanc_id):
    if USA_SUPABASE:
        _supabase_request("PATCH", f"lancamentos?id=eq.{int(lanc_id)}",
                          {"excluido_em": None})
    else:
        conn = conectar()
        conn.execute(
            "UPDATE lancamentos SET excluido_em = NULL WHERE id = ?",
            (int(lanc_id),))
        conn.commit()
        conn.close()
    registrar_auditoria("lancamento_restaurado", "")


def purgar_lancamento(lanc_id):
    """Exclusão definitiva da lixeira (exige reautenticação na tela)."""
    if USA_SUPABASE:
        _supabase_request("DELETE", f"lancamentos?id=eq.{int(lanc_id)}")
    else:
        conn = conectar()
        conn.execute("DELETE FROM lancamentos WHERE id = ?",
                     (int(lanc_id),))
        conn.commit()
        conn.close()
    registrar_auditoria("lancamento_purgado", "")


def apagar_importados(banco=None, ate=None):
    """Apaga definitivamente lançamentos importados do banco (Pluggy),
    opcionalmente só de um banco e/ou até uma data (retenção, MED-05).

    Retorna quantos foram apagados. A tela exige confirmação e
    reautenticação antes de chamar.
    """
    alvos = []
    for lanc in listar_lancamentos(incluir_excluidos=True):
        if not str(lanc.get("origem_id") or "").startswith("pluggy:"):
            continue
        if banco and lanc.get("banco") != banco:
            continue
        if ate and str(lanc["data"])[:10] > str(ate)[:10]:
            continue
        alvos.append(lanc["id"])
    for lanc_id in alvos:
        if USA_SUPABASE:
            _supabase_request("DELETE", f"lancamentos?id=eq.{int(lanc_id)}")
        else:
            conn = conectar()
            conn.execute("DELETE FROM lancamentos WHERE id = ?",
                         (int(lanc_id),))
            conn.commit()
            conn.close()
    registrar_auditoria("importados_apagados", f"quantidade={len(alvos)}")
    return len(alvos)


def atualizar_categoria(lanc_id, categoria, manual=True):
    """Correção de classificação. Manual=True marca categoria_manual:
    a reclassificação automática nunca sobrescreve ajuste do dono."""
    categoria = _texto_seguro(categoria, 60)
    if not categoria:
        raise ValueError("categoria vazia")
    if USA_SUPABASE:
        corpo = {"categoria": categoria}
        if manual:
            corpo["categoria_manual"] = 1
            corpo["ajuste_manual"] = 1
        try:
            _supabase_request("PATCH",
                              f"lancamentos?id=eq.{int(lanc_id)}", corpo)
        except urllib.error.HTTPError as erro:
            # Tabela antiga sem categoria_manual: grava só a categoria.
            if erro.code != 400 or not manual:
                raise
            _supabase_request("PATCH",
                              f"lancamentos?id=eq.{int(lanc_id)}",
                              {"categoria": categoria,
                               "categoria_manual": 1})
        return
    conn = conectar()
    if manual:
        conn.execute(
            "UPDATE lancamentos SET categoria = ?,"
            " categoria_manual = 1, ajuste_manual = 1"
            " WHERE id = ?",
            (categoria, int(lanc_id)))
    else:
        conn.execute("UPDATE lancamentos SET categoria = ? WHERE id = ?",
                     (categoria, int(lanc_id)))
    conn.commit()
    conn.close()


_CAMPOS_LANCAMENTO = ("data", "tipo", "categoria", "descricao",
                      "valor", "pagamento", "recorrente", "pago",
                      "banco", "conta", "observacao")


def _eh_importado(lanc):
    return bool(str((lanc or {}).get("origem_id") or "")
                .startswith("pluggy:"))


def _snapshot_lancamento(lanc):
    return {campo: (lanc or {}).get(campo)
            for campo in _CAMPOS_LANCAMENTO}


def _gravar_campos_lancamento(lanc_id, corpo):
    """PATCH/UPDATE com degradação segura em tabela antiga."""
    if USA_SUPABASE:
        try:
            _supabase_request(
                "PATCH", f"lancamentos?id=eq.{int(lanc_id)}", corpo)
        except urllib.error.HTTPError as erro:
            if erro.code != 400:
                raise
            corpo_erro = ""
            try:
                corpo_erro = erro.read(4096).decode("utf-8", "ignore")
            except Exception:
                pass
            citadas = [c for c in _COLUNAS_OPCIONAIS
                       if c in corpo_erro and c in corpo]
            if not citadas:
                raise
            reduzido = {k: v for k, v in corpo.items()
                        if k not in citadas}
            _supabase_request(
                "PATCH", f"lancamentos?id=eq.{int(lanc_id)}", reduzido)
            _avisar_dados(
                "O banco permanente ainda não tem as colunas de "
                "edição completa (observação/ajuste manual); rode "
                "o SQL de atualização na seção Dados para o ajuste "
                "manual ficar protegido na ressincronização.")
        return
    conn = conectar()
    atribuicoes = ", ".join(f"{campo} = ?" for campo in corpo)
    conn.execute(
        f"UPDATE lancamentos SET {atribuicoes} WHERE id = ?",
        (*corpo.values(), int(lanc_id)))
    conn.commit()
    conn.close()


def atualizar_lancamento(lanc_id, dados, atual=None):
    """Edição completa de um lançamento, sem duplicar.

    Nome, valor, data, categoria, tipo, pago/pendente,
    banco/conta e observação. Importado do banco: a edição do
    dono vence, fica marcada como ajuste manual, guarda o
    original do banco (primeira edição) e a ressincronização
    não sobrescreve. Retorna o corpo gravado.
    """
    dados = dict(dados or {})
    atual = dict(atual or {})
    (data_iso, tipo, categoria, descricao, valor,
     pagamento) = validar_lancamento(
        dados.get("data", atual.get("data")),
        dados.get("tipo", atual.get("tipo")),
        dados.get("categoria", atual.get("categoria")),
        dados.get("descricao", atual.get("descricao")),
        dados.get("valor", atual.get("valor")),
        dados.get("pagamento", atual.get("pagamento") or "Pix"))
    corpo = {
        "data": data_iso, "tipo": tipo, "categoria": categoria,
        "descricao": descricao, "valor": valor,
        "pagamento": pagamento,
        "recorrente": 1 if dados.get(
            "recorrente", atual.get("recorrente")) else 0,
        "pago": 1 if dados.get("pago", atual.get("pago", 1)) else 0,
        "banco": _texto_seguro(
            dados.get("banco", atual.get("banco")), 60) or None,
        "conta": mascarar_documentos(_texto_seguro(
            dados.get("conta", atual.get("conta")), 80)) or None,
        "observacao": mascarar_documentos(_texto_seguro(
            dados.get("observacao", atual.get("observacao")), 300)),
    }
    if _eh_importado(atual):
        mudou = any(str(corpo[campo] or "") != str(atual.get(campo)
                                                   or "")
                    if campo not in ("valor", "recorrente", "pago")
                    else float(corpo[campo] or 0)
                    != float(atual.get(campo) or 0)
                    for campo in _CAMPOS_LANCAMENTO)
        if mudou or int(atual.get("ajuste_manual") or 0):
            corpo["ajuste_manual"] = 1
            corpo["categoria_manual"] = 1
            if not atual.get("original_json"):
                corpo["original_json"] = json.dumps(
                    _snapshot_lancamento(atual), ensure_ascii=False)
    _gravar_campos_lancamento(lanc_id, corpo)
    registrar_auditoria(
        "lancamento_editado",
        "ajuste_manual" if corpo.get("ajuste_manual") else "manual")
    return corpo


def restaurar_original_lancamento(lanc):
    """Volta ao valor original do banco e limpa o ajuste manual."""
    bruto = (lanc or {}).get("original_json")
    if not bruto:
        raise ValueError("sem original guardado")
    original = json.loads(bruto)
    corpo = {}
    for campo in _CAMPOS_LANCAMENTO:
        if campo in original:
            corpo[campo] = original[campo]
    corpo["ajuste_manual"] = 0
    corpo["categoria_manual"] = 0
    corpo["original_json"] = None
    _gravar_campos_lancamento(lanc["id"], corpo)
    registrar_auditoria("lancamento_original_restaurado", "")
    return corpo


def atualizar_pago(lanc_id, pago):
    if USA_SUPABASE:
        _supabase_request("PATCH", f"lancamentos?id=eq.{int(lanc_id)}",
                          {"pago": int(pago)})
        return
    conn = conectar()
    conn.execute("UPDATE lancamentos SET pago = ? WHERE id = ?",
                 (int(pago), int(lanc_id)))
    conn.commit()
    conn.close()


def marcar_transferencia_interna(ids, grupo):
    """Marca o par (saída+entrada) como transferência entre contas
    próprias. Grupo liga os dois lados para desfazer juntos."""
    grupo = _texto_seguro(grupo, 80)
    for lanc_id in ids:
        if USA_SUPABASE:
            try:
                _supabase_request(
                    "PATCH", f"lancamentos?id=eq.{int(lanc_id)}",
                    {"transferencia_interna": 1,
                     "transferencia_grupo": grupo})
                continue
            except urllib.error.HTTPError as erro:
                if erro.code != 400:
                    raise
                return 0  # tabela antiga sem as colunas: não marca
        conn = conectar()
        conn.execute(
            "UPDATE lancamentos SET transferencia_interna = 1,"
            " transferencia_grupo = ? WHERE id = ?",
            (grupo, int(lanc_id)))
        conn.commit()
        conn.close()
    return len(ids)


def desfazer_transferencia_interna(grupo=None, lanc_id=None):
    """Desfaz a marcação do par inteiro (pelo grupo) ou de um lado."""
    if USA_SUPABASE:
        if grupo:
            filtro = ("transferencia_grupo=eq."
                      + urllib.parse.quote(_texto_seguro(grupo, 80),
                                           safe=""))
        else:
            filtro = f"id=eq.{int(lanc_id)}"
        _supabase_request("PATCH", f"lancamentos?{filtro}",
                          {"transferencia_interna": 0,
                           "transferencia_grupo": None})
        return
    conn = conectar()
    if grupo:
        conn.execute(
            "UPDATE lancamentos SET transferencia_interna = 0,"
            " transferencia_grupo = NULL WHERE transferencia_grupo = ?",
            (_texto_seguro(grupo, 80),))
    else:
        conn.execute(
            "UPDATE lancamentos SET transferencia_interna = 0,"
            " transferencia_grupo = NULL WHERE id = ?", (int(lanc_id),))
    conn.commit()
    conn.close()


def semear_pontuais_se_vazio():
    try:
        conn = conectar()
        ja_semeou = conn.execute(
            "SELECT valor FROM meta WHERE chave = 'pontuais_semeados'"
        ).fetchone()
        conn.close()
        if ja_semeou or listar_lancamentos(incluir_excluidos=True):
            return
        for pontual in carregar_config()["pontuais"]:
            inserir_lancamento(pontual["data"], "despesa",
                               pontual["categoria"],
                               pontual["descricao"], pontual["valor"],
                               pontual["pagamento"],
                               recorrente=0, pago=0)
        conn = conectar()
        conn.execute(
            "INSERT INTO meta (chave, valor)"
            " VALUES ('pontuais_semeados', '1')"
            " ON CONFLICT(chave) DO NOTHING")
        conn.commit()
        conn.close()
    except Exception:
        _avisar_dados("Não foi possível semear os lançamentos "
                      "pontuais agora; o restante do app continua "
                      "disponível.")


# ---- Recorrentes e categorias (locais) ----

def listar_recorrentes():
    recorrentes = sorted(carregar_config()["recorrentes"],
                         key=lambda r: (r["dia"], r["nome"]))
    return [dict(r, id=indice + 1)
            for indice, r in enumerate(recorrentes)]


def _recorrente_por_id(rec_id, excluidos=False):
    """(config, índice na lista da config) pelo id de exibição."""
    config = carregar_config()
    chave = "recorrentes_excluidos" if excluidos else "recorrentes"
    ordenados = sorted(enumerate(config[chave]),
                       key=lambda par: (par[1]["dia"], par[1]["nome"]))
    posicao = int(rec_id) - 1
    if not (0 <= posicao < len(ordenados)):
        raise ValueError("recorrente não encontrada")
    return config, chave, ordenados[posicao][0]


def salvar_recorrente(dados, rec_id=None):
    """Cria ou edita conta recorrente (todos os campos)."""
    config = carregar_config()
    if rec_id is None:
        config["recorrentes"].append(dict(dados or {}))
    else:
        _cfg, chave, indice = _recorrente_por_id(rec_id)
        config[chave][indice] = dict(dados or {})
    salvar_config(config)
    registrar_auditoria("recorrente_salva",
                        "editada" if rec_id else "nova")
    return True


def excluir_recorrente(rec_id):
    """Move para a lixeira de recorrentes (dá para restaurar)."""
    config, chave, indice = _recorrente_por_id(rec_id)
    config["recorrentes_excluidos"].append(
        config[chave].pop(indice))
    salvar_config(config)
    registrar_auditoria("recorrente_excluida", "lixeira")


def restaurar_recorrente(rec_id):
    config, chave, indice = _recorrente_por_id(rec_id, excluidos=True)
    config["recorrentes"].append(config[chave].pop(indice))
    salvar_config(config)
    registrar_auditoria("recorrente_restaurada", "")


def _recorrentes_ativas(config=None):
    """Recorrentes ligadas: só elas entram em projeção/balanço."""
    config = config if config is not None else carregar_config()
    return [r for r in config.get("recorrentes") or []
            if r.get("ativo", True) is not False]


def _recorrentes_efetivas_sem_memo(config=None, lancamentos=None):
    """Recorrentes que descontam todo mês, de onde vierem.

    Duas fontes, sem exigir recadastro: o cadastro de contas
    recorrentes da configuração e o lançamento marcado
    "Recorrente" na tela de Lançamentos (foi assim que o dono
    cadastrou aluguel, Vivo, Nio e dentista, e a projeção
    mostrava o líquido cheio porque só lia a configuração).
    Do lançamento vale a ocorrência mais recente de cada nome:
    valor, dia do vencimento, categoria e tipo dela. Cadastro
    da configuração vence o derivado de mesmo nome, e
    lançamento gerado a partir do cadastro não duplica.
    Salário/adiantamento marcados não viram receita recorrente:
    já entram como entrada configurada.
    """
    config = config if config is not None else carregar_config()
    efetivas = [dict(r) for r in _recorrentes_ativas(config)]
    nomes_cadastro = [_normalizar_nome(r.get("nome") or "")
                      for r in efetivas]
    # Recorrente desligada no cadastro também bloqueia o
    # derivado: desligar é decisão do dono.
    nomes_cadastro += [
        _normalizar_nome(r.get("nome") or "")
        for r in config.get("recorrentes") or []
        if r.get("ativo", True) is False]
    recentes = {}
    for lanc in lancamentos or []:
        if not int(lanc.get("recorrente") or 0):
            continue
        if int(lanc.get("transferencia_interna") or 0):
            continue
        if lanc.get("excluido_em"):
            continue
        tipo = lanc.get("tipo")
        if tipo not in TIPOS:
            continue
        nome = str(lanc.get("descricao") or "").strip()
        chave = _normalizar_nome(nome)
        if not chave:
            continue
        if tipo == "receita" and any(
                termo in chave for termo in
                ("SALARIO", "ADIANTAMENTO")):
            continue
        quando = _data_bolso_ou_none(lanc.get("data"))
        if quando is None:
            continue
        valor = round(float(lanc.get("valor") or 0), 2)
        if valor <= 0:
            continue
        atual = recentes.get((chave, tipo))
        if atual is None or quando > atual[0]:
            recentes[(chave, tipo)] = (quando, {
                "nome": nome, "valor": valor, "dia": quando.day,
                "tipo": tipo,
                "categoria": lanc.get("categoria") or "Outros",
                "ativo": True, "pagamento":
                lanc.get("pagamento") or "Pix",
                "origem_cadastro": "lancamento"})
    for (chave, _tipo), (_quando, rec) in sorted(
            recentes.items(), key=lambda par: par[1][1]["nome"].lower()):
        if any(cadastro and (cadastro in chave or chave in cadastro)
               for cadastro in nomes_cadastro):
            continue
        efetivas.append(rec)
    return efetivas


def _recorrentes_efetivas(config=None, lancamentos=None):
    """Memoizada por assinatura: bolsos/projeção/progressão
    chamam dezenas de vezes por clique varrendo os lançamentos
    marcados; com os mesmos dados, reutiliza."""
    config = config if config is not None else carregar_config()
    chave = ("recorrentes_efetivas",
             _fingerprint_lancamentos(lancamentos or []),
             _assinatura_extra(config.get("recorrentes") or []),
             versao_dados())
    return _memo(chave, lambda: _recorrentes_efetivas_sem_memo(
        config, lancamentos))


def listar_recorrentes_excluidos():
    excluidos = sorted(
        carregar_config().get("recorrentes_excluidos") or [],
        key=lambda r: (r["dia"], r["nome"]))
    return [dict(r, id=indice + 1)
            for indice, r in enumerate(excluidos)]


def listar_categorias():
    return [{"nome": nome, "limite": limite}
            for nome, limite in sorted(
                carregar_config()["categorias"].items())]


def salvar_limite_categoria(nome, limite):
    nome = _texto_seguro(nome, 60)
    limite = _valor_opcional(limite)
    if not nome:
        raise ValueError("categoria vazia")
    config = carregar_config()
    config["categorias"][nome] = limite
    salvar_config(config)


def gerar_lancamentos_do_mes(ano, mes):
    """Cria salário, recorrentes e Tesouro do mês, sem duplicar.

    Retorna quantos lançamentos foram criados.
    """
    existentes = listar_lancamentos(incluir_excluidos=True)
    prefixo = f"{ano:04d}-{mes:02d}"
    origens = {l.get("origem_id") for l in existentes}
    criados = 0

    def criar(data_iso, tipo, categoria, descricao, valor, pagamento):
        nonlocal criados
        # Valor zero/negativo na configuração não derruba a tela
        # nem cria lançamento inválido: só pula.
        if not valor or float(valor) <= 0:
            return
        # Origem determinística: excluir o gerado e gerar de novo
        # NÃO ressuscita; homônimo manual não bloqueia a
        # recorrente; duas recorrentes de mesmo nome no mês
        # geram uma só (origem igual), sem duplicar.
        origem = "gerado:" + hashlib.sha256(
            f"{prefixo}|{tipo}|{descricao}".encode("utf-8")
        ).hexdigest()[:32]
        if origem in origens:
            return
        try:
            criou = inserir_lancamento(
                data_iso, tipo, categoria, descricao, valor,
                pagamento, recorrente=1, pago=0, origem_id=origem)
        except ValueError:
            return
        origens.add(origem)
        if criou:
            criados += 1

    if liquido_do_mes(ano, mes) > 0:
        criar(f"{prefixo}-05", "receita", "Salário e renda",
              "Salário líquido", liquido_do_mes(ano, mes), "Débito")
    ultimo_dia = calendar.monthrange(ano, mes)[1]
    for indice_rec, rec in enumerate(listar_recorrentes()):
        if rec.get("ativo", True) is False:
            continue
        dia = min(max(int(rec["dia"]), 1), ultimo_dia)
        criar(f"{prefixo}-{dia:02d}", rec["tipo"], rec["categoria"],
              rec["nome"], rec["valor"], rec["pagamento"])
    config = carregar_config()
    inicio = config["tesouro_inicio"]
    if (config["tesouro_mensal"] > 0 and inicio
            and f"{ano:04d}-{mes:02d}" >= inicio):
        criar(f"{prefixo}-06", "investimento", "Investimentos",
              "Tesouro Direto", config["tesouro_mensal"], "Pix")
    return criados



# --------------------------------------------------------------------------
# Integração Pluggy (Open Finance) — leitura multi-banco
# --------------------------------------------------------------------------
# Credenciais só via st.secrets: PLUGGY_CLIENT_ID, PLUGGY_CLIENT_SECRET e
# os itens (um por banco conectado): PLUGGY_ITEM_IDS com a lista de
# itemIds separada por vírgula, ou o PLUGGY_ITEM_ID único (compatível).
# Autenticação: POST /auth -> apiKey (2h), enviada no header X-API-KEY.
# Instituição: GET /items/{id} (connector.name). Contas:
# GET /accounts?itemId=. Transações: GET /v2/transactions (paginação
# por cursor; o endpoint v1 foi descontinuado). Somente leitura: nada
# é movimentado nos bancos.

PLUGGY_BASE = "https://api.pluggy.ai"
PLUGGY_TIMEOUT = 20
PLUGGY_MAX_PAGINAS = 10          # por conta, por sincronização
PLUGGY_MAX_TRANSACOES = 2000     # por banco, por sincronização
PLUGGY_MAX_TRANSACOES_TOTAL = 6000   # todos os bancos juntos
PLUGGY_MAX_CONTAS = 10           # por banco
PLUGGY_MAX_ITENS = 10            # bancos conectados
PLUGGY_DIAS = 60
PLUGGY_ANOS_MAXIMOS = 5  # data livre mais antiga aceita na tela


def periodo_importacao(opcao, hoje=None, data_livre=None):
    """Data inicial da importação a partir do atalho escolhido.

    Opções da seção Banco: últimos 60 dias (padrão), 6 meses, 1 ano,
    desde 01/01 do ano atual ou data livre. Data livre futura vira
    hoje; mais antiga que PLUGGY_ANOS_MAXIMOS é limitada a esse
    teto (a tela declara o limite).
    """
    hoje = hoje or date.today()
    if opcao == "6 meses":
        return hoje - timedelta(days=183)
    if opcao == "1 ano":
        return hoje - timedelta(days=365)
    if opcao == "Desde 01/01":
        return date(hoje.year, 1, 1)
    if opcao == "Data livre" and data_livre is not None:
        escolhida = data_livre
        if isinstance(escolhida, datetime):
            escolhida = escolhida.date()
        piso = hoje - timedelta(days=365 * PLUGGY_ANOS_MAXIMOS)
        return min(max(escolhida, piso), hoje)
    return hoje - timedelta(days=PLUGGY_DIAS)


def _tetos_importacao(desde, hoje):
    """(páginas/conta, transações/banco, total) pelo período.

    Período longo precisa de mais páginas para a paginação ser
    completa; os tetos continuam existindo como trava de segurança
    e, se atingidos, o resultado marca truncado em vez de fingir
    que importou tudo.
    """
    dias = max((hoje - desde).days, 1)
    if dias <= 90:
        return PLUGGY_MAX_PAGINAS, PLUGGY_MAX_TRANSACOES, \
            PLUGGY_MAX_TRANSACOES_TOTAL
    fator = min(dias / 60, 20)
    return (int(PLUGGY_MAX_PAGINAS * fator),
            int(PLUGGY_MAX_TRANSACOES * fator),
            int(PLUGGY_MAX_TRANSACOES_TOTAL * fator))

# O conector MeuPluggy (Open Finance pessoal) devolve o nome do
# AGREGADOR em connector.name, não o do banco. Nome de agregador
# nunca é exibido como banco: vale instituição da API, código COMPE
# da conta, nome personalizado do dono ou "Banco conectado N".
NOMES_AGREGADORES = {"meupluggy", "pluggy", "meu pluggy"}

# Código COMPE (bankData.transferNumber = compe/agência/conta) ->
# instituição. Mapeamento público e genérico, só para nomear a
# conexão quando a API não traz a instituição; o nome personalizado
# do dono sempre vence. Sem dado pessoal aqui.
BANCOS_POR_COMPE = {
    "001": "Banco do Brasil", "033": "Santander", "041": "Banrisul",
    "070": "BRB", "077": "Inter", "085": "Ailos", "102": "XP",
    "104": "Caixa", "121": "Agibank", "133": "Cresol",
    "136": "Unicred", "197": "Stone", "208": "BTG Pactual",
    "212": "Banco Original", "218": "BS2", "237": "Bradesco",
    "246": "ABC Brasil", "260": "Nubank", "290": "PagBank",
    "301": "BPP", "318": "BMG", "323": "Mercado Pago",
    "332": "AcessoBank", "335": "Digio", "336": "C6 Bank",
    "341": "Itaú", "348": "Banco XP", "364": "Efí",
    "380": "PicPay", "389": "Mercantil", "403": "Cora",
    "422": "Safra", "461": "Asaas", "477": "Citibank",
    "623": "Pan", "633": "Rendimento", "637": "Sofisa",
    "643": "Pine", "655": "Neon", "707": "Daycoval",
    "735": "Neon", "746": "Modal", "748": "Sicredi",
    "756": "Sicoob", "818": "Mercado Pago",
}

# Apelidos públicos de instituições que costumam vir no nome da
# conta/cartão da API (ex.: cartão "Itau Uniclass..."). Só nomeia a
# conexão quando todas as contas apontam para a mesma instituição;
# instituição de pagamento sem COMPE entra por aqui. Mapeamento
# genérico, sem dado pessoal; o nome do dono sempre vence.
APELIDOS_INSTITUICAO = {
    "BANCO DO BRASIL": "Banco do Brasil", "SANTANDER": "Santander",
    "BANRISUL": "Banrisul", "BRB": "BRB", "INTER": "Inter",
    "AILOS": "Ailos", "CAIXA": "Caixa", "AGIBANK": "Agibank",
    "CRESOL": "Cresol", "UNICRED": "Unicred", "STONE": "Stone",
    "BTG": "BTG Pactual", "ORIGINAL": "Banco Original",
    "BS2": "BS2", "BRADESCO": "Bradesco", "NUBANK": "Nubank",
    "NU PAGAMENTOS": "Nubank", "PAGBANK": "PagBank",
    "PAGSEGURO": "PagBank", "MERCADO PAGO": "Mercado Pago",
    "DIGIO": "Digio", "C6": "C6 Bank", "ITAU": "Itaú",
    "PICPAY": "PicPay", "CORA": "Cora", "SAFRA": "Safra",
    "ASAAS": "Asaas", "PAN": "Pan", "SOFISA": "Sofisa",
    "NEON": "Neon", "DAYCOVAL": "Daycoval", "MODAL": "Modal",
    "SICREDI": "Sicredi", "SICOOB": "Sicoob", "XP": "XP",
    "RECARGAPAY": "RecargaPay", "WILL BANK": "Will Bank",
    "WILLBANK": "Will Bank", "NEXT": "Next", "99PAY": "99Pay",
    "AME DIGITAL": "Ame Digital", "SUPERDIGITAL": "Superdigital",
    "EFI": "Efí", "GERENCIANET": "Efí",
}

# itemId da Pluggy é UUID; aceita também ids alfanuméricos com hífen.
# Qualquer outra coisa é descartada antes de ir para a URL.
_RE_ITEM_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{7,63}")


def pluggy_item_ids():
    """Lista validada de itemIds (um por banco), sem duplicar.

    PLUGGY_ITEM_IDS (vírgula) tem prioridade; sem ele, usa o
    PLUGGY_ITEM_ID único. Teto de PLUGGY_MAX_ITENS bancos.
    """
    bruto = _secret("PLUGGY_ITEM_IDS") or _secret("PLUGGY_ITEM_ID") or ""
    ids = []
    for parte in str(bruto).split(","):
        item = parte.strip()
        if _RE_ITEM_ID.fullmatch(item) and item not in ids:
            ids.append(item)
        if len(ids) >= PLUGGY_MAX_ITENS:
            break
    return ids


def pluggy_configurado():
    return bool(_secret("PLUGGY_CLIENT_ID")
                and _secret("PLUGGY_CLIENT_SECRET")
                and pluggy_item_ids())


def _pluggy_request(metodo, caminho, api_key=None, corpo=None):
    """Chama a API da Pluggy. URL base fixa; nunca loga credenciais.

    LOW-06: rejeita //host, /../, barra invertida e qualquer caminho
    fora dos endpoints conhecidos, mesmo com a base fixa.
    """
    caminho = str(caminho or "")
    if (not caminho.startswith("/") or caminho.startswith("//")
            or ".." in caminho or "\\" in caminho or "://" in caminho
            or not re.fullmatch(
                r"/(auth|items/[A-Za-z0-9-]+|accounts|v2/transactions)"
                r"(\?[A-Za-z0-9\-._~!$&'()*+,;=:@%/?]+)?", caminho)):
        raise ValueError("caminho inválido")
    dados = json.dumps(corpo).encode("utf-8") if corpo is not None else None
    req = urllib.request.Request(PLUGGY_BASE + caminho, data=dados,
                                 method=metodo)
    req.add_header("Content-Type", "application/json")
    if api_key:
        req.add_header("X-API-KEY", api_key)
    with urllib.request.urlopen(req, timeout=PLUGGY_TIMEOUT) as resp:
        texto = _ler_limitado(resp)
        return json.loads(texto) if texto else {}


def pluggy_autenticar():
    resposta = _pluggy_request("POST", "/auth", corpo={
        "clientId": str(_secret("PLUGGY_CLIENT_ID")),
        "clientSecret": str(_secret("PLUGGY_CLIENT_SECRET")),
    })
    api_key = resposta.get("apiKey")
    if not api_key or not isinstance(api_key, str):
        raise ValueError("autenticação sem apiKey")
    return api_key


# ---- Categorização automática transparente ----
# Regras em ordem: a primeira que casa com a descrição decide, e o
# nome da regra é mostrado na tela. Regras do dono (editáveis na aba
# Análise) vêm antes de todas. "Banco" é só o último recurso, quando
# nenhuma regra reconhece a descrição. Ajuste manual de categoria
# (categoria_manual) nunca é sobrescrito pela reclassificação.

def _sem_acento(texto):
    texto = unicodedata.normalize("NFKD", str(texto or ""))
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", texto).upper().strip()


# (nome da regra, categoria, regex sobre descrição sem acento,
#  tipos em que vale; None = todos)
REGRAS_CATEGORIA = [
    ("Salário/adiantamento", "Salário e renda",
     r"SALARIO|ADIANTAMENTO|PROVENTO|REMUNERACAO|FOLHA DE PAGAMENTO|"
     r"PAGAMENTO DE SALARIO|13[Oº]? SALARIO|FERIAS|RESCISAO|"
     r"VALE REFEICAO|VALE ALIMENTACAO|\bVR\b|\bVA\b", ("receita",)),
    ("Aluguel e moradia", "Moradia",
     r"ALUGUEL|CONDOMINIO|\bIPTU\b|IMOBILIARIA|LOCACAO", None),
    ("Pagamento de fatura", "Fatura e boleto",
     r"PAGAMENTO.*FATURA|FATURA.*CARTAO|PAGTO FATURA|"
     r"PAGAMENTO CARTAO", None),
    ("Boleto", "Fatura e boleto",
     r"\bBOLETO\b|PAGAMENTO DE TITULO|PAGTO TITULO|CONVENIO", None),
    ("Tarifas e juros", "Tarifas e juros",
     r"\bTARIFA\b|\bTAXA\b|JUROS|\bIOF\b|ENCARGO|MULTA|"
     r"CESTA DE SERVICO|MANUTENCAO DE CONTA|ANUIDADE", None),
    ("Saque", "Saque",
     r"\bSAQUE\b|CAIXA ELETRONICO|BANCO24HORAS|BANCO 24 HORAS", None),
    ("Assinatura conhecida", "Assinaturas",
     r"NETFLIX|SPOTIFY|AMAZON PRIME|YOUTUBE|ICLOUD|GOOGLE ONE|"
     r"GOOGLE STORAGE|DISNEY|HBO|MAX\.COM|PARAMOUNT|GLOBOPLAY|"
     r"APPLE\.COM|MICROSOFT|ADOBE|ASSINATURA|MENSALIDADE", None),
    ("Pix/transferência", "Pix e transferências",
     r"\bPIX\b|TRANSFERENCIA|\bTED\b|\bDOC\b|ENVIO PARA|"
     r"RECEBIDO DE", None),
    ("Investimento", "Investimentos",
     r"TESOURO|\bCDB\b|APLICACAO|RESGATE|FUNDO DE INVESTIMENTO|"
     r"POUPANCA|CORRETORA|DIVIDENDO|RENDIMENTO", None),
    ("Parcela/empréstimo", "Dívidas e parcelas",
     r"EMPRESTIMO|FINANCIAMENTO|PARCELA|CONSIGNADO|"
     r"CREDITO PESSOAL", None),
    ("Compra online", "Compras",
     r"MERCADO LIVRE|MERCADOLIVRE|MERCADO PAGO", None),
    ("Mercado e comida", "Alimentação",
     r"SUPERMERCADO|MERCADO|ATACADAO|ASSAI|CARREFOUR|PAO DE ACUCAR|"
     r"IFOOD|RESTAURANTE|PADARIA|LANCHONETE|PIZZARIA|"
     r"MC DONALDS|MCDONALDS|BURGER|DELIVERY|FEIRA|ACOUGUE|"
     r"HORTIFRUTI", None),
    ("Saúde", "Saúde",
     r"FARMACIA|DROGARIA|DENTISTA|CLINICA|HOSPITAL|"
     r"PLANO DE SAUDE|LABORATORIO|MEDICO|PSICOLOG", None),
    ("Transporte", "Transporte",
     r"\bUBER\b|99APP|99 TECNOLOGIA|\bMETRO\b|ONIBUS|"
     r"BILHETE UNICO|COMBUSTIVEL|POSTO DE GASOLINA|ESTACIONAMENTO|"
     r"PEDAGIO|PASSAGEM|CPTM|RECARGA.*TRANSPORTE", None),
    ("Contas e serviços", "Contas e serviços",
     r"ENERGIA|ENEL|ELETROPAULO|SABESP|CONTA DE AGUA|"
     r"CONTA DE LUZ|INTERNET|FIBRA|\bVIVO\b|\bCLARO\b|\bTIM\b|"
     r"TELEFONE|CELULAR|GAS NATURAL|COMGAS", None),
    ("Lazer", "Lazer",
     r"CINEMA|\bSTEAM\b|PLAYSTATION|XBOX|INGRESSO|\bSHOW\b|"
     r"\bBAR\b|BALADA|VIAGEM|HOTEL|AIRBNB|BOOKING", None),
    ("Compra", "Compras",
     r"COMPRA|SHOPEE|MERCADO LIVRE|MERCADOLIVRE|AMAZON|"
     r"MAGAZINE|MAGALU|AMERICANAS|ALIEXPRESS|SHEIN|LOJA|"
     r"DEBITO.*CARTAO|CARTAO.*DEBITO", None),
]
_REGRAS_COMPILADAS = [(nome, categoria, re.compile(padrao), tipos)
                      for nome, categoria, padrao, tipos
                      in REGRAS_CATEGORIA]


def classificar_descricao(descricao, tipo="despesa", regras_usuario=None):
    """Retorna (categoria, nome_da_regra). Regras do dono primeiro;
    'Banco' só quando nenhuma regra reconhece a descrição."""
    texto = _sem_acento(descricao)
    for regra in regras_usuario or []:
        termo = _sem_acento(regra.get("termo"))
        categoria = _texto_seguro(regra.get("categoria"), 60)
        if termo and categoria and termo in texto:
            return categoria, f"Sua regra: “{regra['termo']}”"
    for nome, categoria, padrao, tipos in _REGRAS_COMPILADAS:
        if tipos and tipo not in tipos:
            continue
        if padrao.search(texto):
            return categoria, nome
    return "Banco", "Nenhuma regra reconheceu"


def _categoria_banco(descricao, tipo):
    regras, _origem = carregar_regras_categoria()
    return classificar_descricao(descricao, tipo, regras)[0]


# Regras do dono: lista [{termo, categoria}] na tabela configuracao
# (chave regras_categoria) com cópia local em meta, mesmo padrão da
# classificação de contas. Sem a tabela, degrada para local.
_REGRAS_CACHE = {"dados": None, "origem": None}


def validar_regras_categoria(bruta):
    if bruta is None:
        return []
    itens = bruta.get("regras", bruta) if isinstance(bruta, dict) \
        else bruta
    if not isinstance(itens, list) or len(itens) > 200:
        raise ValueError("regras inválidas")
    resultado = []
    for item in itens:
        if not isinstance(item, dict):
            continue
        termo = _texto_seguro(item.get("termo"), 60)
        categoria = _texto_seguro(item.get("categoria"), 60)
        if termo and categoria:
            resultado.append({"termo": termo, "categoria": categoria})
    return resultado


def carregar_regras_categoria(forcar=False):
    """Retorna (regras, origem). Nunca derruba a tela."""
    if _REGRAS_CACHE["dados"] is not None and not forcar:
        return _REGRAS_CACHE["dados"], _REGRAS_CACHE["origem"]
    dados, origem = None, "local"
    if USA_SUPABASE:
        try:
            linhas = _supabase_request(
                "GET", "configuracao?select=valor"
                       "&chave=eq.regras_categoria&limit=1")
            if linhas:
                dados = validar_regras_categoria(
                    json.loads(linhas[0]["valor"]))
                origem = "supabase"
        except Exception:
            dados = None
    if dados is None:
        try:
            conn = conectar()
            linha = conn.execute(
                "SELECT valor FROM meta"
                " WHERE chave = 'regras_categoria'").fetchone()
            conn.close()
            if linha:
                dados = validar_regras_categoria(json.loads(linha[0]))
                origem = "local-fallback" if USA_SUPABASE else "local"
        except (sqlite3.Error, ValueError, TypeError):
            dados = None
    if dados is None:
        dados = []
        origem = "local-fallback" if USA_SUPABASE else "local"
    _REGRAS_CACHE.update(dados=dados, origem=origem)
    return dados, origem


def salvar_regras_categoria(regras):
    """Persiste as regras do dono. Retorna onde gravou."""
    regras = validar_regras_categoria(regras)
    texto = json.dumps({"versao": 1, "regras": regras},
                       ensure_ascii=False)
    onde = "local"
    if USA_SUPABASE:
        try:
            _supabase_request(
                "POST", "configuracao",
                {"chave": "regras_categoria", "valor": texto},
                prefer="resolution=merge-duplicates,return=minimal")
            onde = "supabase"
        except Exception:
            onde = "local-fallback"
    conn = conectar()
    conn.execute(
        "INSERT INTO meta (chave, valor) VALUES ('regras_categoria', ?)"
        " ON CONFLICT(chave) DO UPDATE SET valor = excluded.valor",
        (texto,))
    conn.commit()
    conn.close()
    _REGRAS_CACHE.update(dados=regras, origem=onde)
    registrar_auditoria("regras_categoria", f"quantidade={len(regras)}")
    return onde


def reclassificar_importados(lancamentos):
    """Reaplica as regras aos lançamentos importados do banco.

    Manual vence: categoria ajustada pelo dono (categoria_manual)
    nunca muda. Lançamento manual (sem origem de banco) também não.
    Retorna {alterados, mantidos_manuais, sem_regra}."""
    regras, _origem = carregar_regras_categoria()
    alterados = mantidos = sem_regra = 0
    for lanc in lancamentos:
        importado = bool(lanc.get("banco")) or str(
            lanc.get("origem_id") or "").startswith("pluggy:")
        if not importado:
            continue
        if int(lanc.get("categoria_manual") or 0) or int(
                lanc.get("ajuste_manual") or 0):
            mantidos += 1
            continue
        categoria, _regra = classificar_descricao(
            lanc.get("descricao"), lanc.get("tipo") or "despesa", regras)
        if categoria == "Banco":
            sem_regra += 1
        if categoria != lanc.get("categoria"):
            atualizar_categoria(lanc["id"], categoria, manual=False)
            lanc["categoria"] = categoria
            alterados += 1
    registrar_auditoria("reclassificar_importados",
                        f"alterados={alterados}")
    return {"alterados": alterados, "mantidos_manuais": mantidos,
            "sem_regra": sem_regra}


def mapear_transacao_pluggy(transacao, tipo_conta="BANK"):
    """Converte uma transação da Pluggy em lançamento validado.

    Retorna dict pronto para inserir_lancamento ou None se inválida.
    Conta bancária: valor positivo = receita, negativo = despesa.
    Cartão de crédito (CREDIT): sinal invertido na API da Pluggy
    (positivo = compra/despesa, negativo = pagamento da fatura).
    """
    if not isinstance(transacao, dict):
        return None
    trans_id = _texto_seguro(transacao.get("id"), 200)
    if not trans_id:
        return None
    if isinstance(transacao.get("amount"), bool):
        return None
    try:
        valor_bruto = float(transacao.get("amount"))
    except (TypeError, ValueError):
        return None
    if not math.isfinite(valor_bruto) or valor_bruto == 0:
        return None
    if str(tipo_conta).upper() == "CREDIT":
        valor_bruto = -valor_bruto
    tipo = "receita" if valor_bruto > 0 else "despesa"
    descricao = _texto_seguro(transacao.get("description")
                              or transacao.get("descriptionRaw")
                              or "Transação bancária")
    data_iso = str(transacao.get("date") or "")[:10]
    try:
        (data_iso, tipo, categoria, descricao, valor,
         pagamento) = validar_lancamento(
            data_iso, tipo, _categoria_banco(descricao, tipo), descricao,
            abs(valor_bruto), "Pix" if "pix" in descricao.lower()
            else "Débito")
    except ValueError:
        return None
    return {"data": data_iso, "tipo": tipo, "categoria": categoria,
            "descricao": descricao, "valor": valor, "pagamento": pagamento,
            "origem_id": f"pluggy:{trans_id}"}


def _eh_nome_agregador(nome):
    limpo = re.sub(r"[^a-z ]", "", str(nome or "").lower()).strip()
    return limpo in NOMES_AGREGADORES


def _nome_instituicao_item(item):
    """Instituição real do item Pluggy, ou "" se só houver agregador.

    Ordem: institutionName (conector/item), institution.name e por
    fim connector.name quando ele é a instituição (conectores
    diretos). "MeuPluggy"/"Pluggy" são descartados sempre.
    """
    if not isinstance(item, dict):
        return ""
    conector = item.get("connector") or {}
    candidatos = [
        conector.get("institutionName"),
        item.get("institutionName"),
        (conector.get("institution") or {}).get("name")
        if isinstance(conector.get("institution"), dict) else None,
        (item.get("institution") or {}).get("name")
        if isinstance(item.get("institution"), dict) else None,
        conector.get("name"),
    ]
    for candidato in candidatos:
        nome = _texto_seguro(candidato, 60)
        if nome and not _eh_nome_agregador(nome):
            return nome
    return ""


def _nome_banco_por_contas(contas):
    """Instituição identificada pelas contas da conexão, ou "".

    Ordem por conta: código COMPE de bankData.transferNumber
    ("compe/agência/conta"), campo de instituição da conta quando
    a API traz, e apelido público no nome/marketingName da conta
    (cartão costuma vir "Itau Uniclass...", instituição de
    pagamento sem COMPE aparece no nome). Só aceita quando todas
    as contas identificadas apontam para a mesma instituição
    (conexão MeuPluggy pode juntar bancos): ambíguo devolve "",
    para o dono renomear em vez de o app inventar.
    """
    nomes = set()
    for conta in contas or []:
        if not isinstance(conta, dict):
            continue
        dados = conta.get("bankData") or {}
        transferencia = str(dados.get("transferNumber") or "")
        compe = transferencia.split("/")[0].strip().zfill(3)
        if compe in BANCOS_POR_COMPE:
            nomes.add(BANCOS_POR_COMPE[compe])
            continue
        candidatos = [
            conta.get("institutionName"),
            (conta.get("institution") or {}).get("name")
            if isinstance(conta.get("institution"), dict) else None,
            dados.get("institutionName"),
        ]
        identificado = ""
        for candidato in candidatos:
            nome = _texto_seguro(candidato, 60)
            if nome and not _eh_nome_agregador(nome):
                identificado = nome
                break
        if not identificado:
            texto_conta = _sem_acento(
                f"{conta.get('name') or ''} "
                f"{conta.get('marketingName') or ''}")
            achados = {
                instituicao
                for apelido, instituicao in APELIDOS_INSTITUICAO.items()
                if re.search(rf"\b{re.escape(apelido)}\b",
                             texto_conta)}
            if len(achados) == 1:
                identificado = achados.pop()
            elif len(achados) > 1:
                nomes.update(achados)
                continue
        if identificado:
            nomes.add(identificado)
    return nomes.pop() if len(nomes) == 1 else ""


def atualizar_lancamento_importado(lanc_id, descricao, categoria,
                                   banco, conta):
    """Atualiza descrição/categoria automática de um lançamento já
    importado. Categoria ajustada manualmente nunca é tocada
    (quem chama confere categoria_manual)."""
    corpo = {"descricao": mascarar_documentos(
                 _texto_seguro(descricao, TEXTO_MAXIMO)),
             "categoria": _texto_seguro(categoria, 60),
             "banco": mascarar_documentos(_texto_seguro(banco, 60)),
             "conta": mascarar_documentos(_texto_seguro(conta, 80))}
    if USA_SUPABASE:
        try:
            _supabase_request(
                "PATCH", f"lancamentos?id=eq.{int(lanc_id)}", corpo)
            return True
        except Exception:
            return False
    conn = conectar()
    conn.execute(
        "UPDATE lancamentos SET descricao = ?, categoria = ?,"
        " banco = ?, conta = ? WHERE id = ?",
        (corpo["descricao"], corpo["categoria"], corpo["banco"],
         corpo["conta"], int(lanc_id)))
    conn.commit()
    conn.close()
    return True


def _nome_instituicao(buscar, api_key, item_id, contas=None,
                      indice=None):
    """(nome de exibição, nome original da API) da conexão.

    Nome personalizado do dono vence; depois instituição da API;
    depois COMPE das contas; por fim "Banco conectado N" (nunca o
    nome do agregador). Falha aqui não derruba a sincronização.
    """
    original = ""
    try:
        item = buscar("GET", "/items/" + urllib.parse.quote(item_id,
                                                            safe=""),
                      api_key)
        original = _nome_instituicao_item(item)
        if not original:
            conector = item.get("connector") or {}
            bruto = _texto_seguro(conector.get("name"), 60)
            original = bruto  # pode ser o agregador; só p/ casar dados
    except Exception:
        original = ""
    personalizado = nome_personalizado_banco(
        indice=indice, item_id=item_id)
    if personalizado:
        return personalizado, original
    if original and not _eh_nome_agregador(original):
        return original, original
    por_compe = _nome_banco_por_contas(contas)
    if por_compe:
        return por_compe, original
    generico = (f"Banco conectado {indice + 1}"
                if indice is not None else "Banco conectado")
    return generico, original


def _rotulo_conta(conta):
    """Nome da conta + no máximo os últimos 4 dígitos do número."""
    numero = re.sub(r"\D", "", str(conta.get("number") or ""))
    rotulo = mascarar_documentos(
        _texto_seguro(conta.get("name") or "Conta", 60))
    if numero:
        rotulo += f" ····{numero[-4:]}"
    return rotulo


def _numero_ou_none(valor):
    if isinstance(valor, bool) or not isinstance(valor, (int, float)):
        return None
    valor = float(valor)
    return round(valor, 2) if math.isfinite(valor) else None


def _data_iso_ou_none(valor):
    try:
        return date.fromisoformat(str(valor)[:10]).isoformat()
    except (TypeError, ValueError):
        return None


def _extras_saldo(bruto):
    """Dados de cartão guardados junto do saldo (7º item).

    Só primitivos validados: vencimento/mínimo do creditData,
    fatura fechada mais recente do endpoint de faturas e o estado
    dessa leitura, para a tela declarar quando a API não trouxe
    a fatura em vez de ficar em silêncio.
    """
    if not isinstance(bruto, dict):
        return {}
    extras = {}
    for campo in ("vencimento_fatura", "fatura_fechada_vencimento"):
        data_iso = _data_iso_ou_none(bruto.get(campo))
        if data_iso:
            extras[campo] = data_iso
    for campo in ("pagamento_minimo", "fatura_fechada_valor"):
        numero = _numero_ou_none(bruto.get(campo))
        if numero is not None:
            extras[campo] = numero
    status = _texto_seguro(bruto.get("fatura_api_status"), 20)
    if status in ("ok", "sem_fatura", "erro", "indisponivel"):
        extras["fatura_api_status"] = status
    if bruto.get("saldo_api_ausente"):
        extras["saldo_api_ausente"] = True
    return extras


def _item_saldo(item):
    """Normaliza um saldo guardado.

    Retorna (rótulo, saldo, hash, tipo, limite, limite_disponível,
    extras). Formatos antigos [rótulo, saldo] e [rótulo, saldo,
    hash] convivem com os novos, que trazem tipo/subtipo do
    Pluggy (ex.: "CREDIT/CREDIT_CARD"), limite de crédito e
    limite disponível do creditData e, no 7º item, vencimento,
    pagamento mínimo e fatura fechada. Limite NUNCA é saldo:
    fica separado para a tela mostrar como limite, fora do
    disponível. Hash ausente vira "".
    """
    try:
        rotulo = _texto_seguro(item[0], 80) or "Conta"
        saldo = float(item[1])
        if not math.isfinite(saldo):
            saldo = 0.0
        conta_hash = (_texto_seguro(item[2], 32)
                      if len(item) > 2 else "")
        if not re.fullmatch(r"[0-9a-f]{0,32}", conta_hash):
            conta_hash = ""
        tipo = _texto_seguro(item[3], 60).upper() if len(item) > 3 else ""
        if not re.fullmatch(r"[A-Z0-9_/]{0,60}", tipo):
            tipo = ""
        limite = _numero_ou_none(item[4]) if len(item) > 4 else None
        limite_disp = (_numero_ou_none(item[5])
                       if len(item) > 5 else None)
        extras = _extras_saldo(item[6]) if len(item) > 6 else {}
        return (rotulo, round(saldo, 2), conta_hash, tipo,
                limite, limite_disp, extras)
    except (TypeError, ValueError, IndexError):
        return "Conta", 0.0, "", "", None, None, {}


def _eh_conta_cartao(tipo_conta="", rotulo="", extras=None,
                     limite=None):
    """Cartão de crédito, mesmo quando o tipo vem disfarçado.

    Além de CREDIT/CREDIT_CARD, conta com creditData (limite ou
    vencimento de fatura) é cartão: alguns conectores devolvem o
    cartão como conta de pagamento e ele sumia de Dívidas.
    """
    tipo = str(tipo_conta or "").upper()
    if "CREDIT" in tipo or "CARTAO" in tipo or "CARD" in tipo:
        return True
    extras = extras or {}
    if limite is not None or extras.get("vencimento_fatura") \
            or extras.get("pagamento_minimo") is not None:
        return True
    return "cartão de crédito" in str(rotulo or "").lower()


def fatura_do_cartao(saldo, limite=None, limite_disponivel=None,
                     extras=None):
    """Valor da fatura em aberto do cartão, ou None sem fatura.

    Pela documentação do Pluggy, em conta CREDIT o saldo é a
    fatura aberta ainda não paga. Duas exceções tratadas aqui:
    - saldo igual ao limite com limite todo disponível é só o
      limite exibido como saldo (não é dívida);
    - saldo zerado/ausente com limite usado (limite menos
      disponível) é fatura que o conector não pôs no saldo:
      vale o limite usado, declarado como fonte.
    Limite sem fatura retorna None: limite não vira dívida.
    Retorna (valor_ou_None, fonte).
    """
    extras = extras or {}
    saldo = round(float(saldo or 0), 2)
    usado = None
    if limite is not None and limite_disponivel is not None:
        usado = round(float(limite) - float(limite_disponivel), 2)
    if saldo > 0:
        if (limite is not None and limite_disponivel is not None
                and abs(saldo - float(limite)) < 0.01
                and float(limite_disponivel) >= float(limite) - 0.01):
            return None, "limite_sem_fatura"
        return saldo, "saldo_cartao"
    if usado is not None and usado > 0:
        return usado, "limite_usado"
    minimo = extras.get("pagamento_minimo")
    if minimo is not None and float(minimo) > 0:
        # Há pagamento mínimo sem saldo nem limite usado: existe
        # fatura, mas o total não veio. Não inventar o total.
        return None, "fatura_sem_total"
    return None, "sem_fatura"


def _fatura_fechada_pluggy(buscar, api_key, conta_id):
    """Fatura fechada mais recente do cartão, melhor esforço.

    GET /bills?accountId= devolve as faturas fechadas (total e
    vencimento) nas conexões que suportam o produto. Falha ou
    lista vazia não derruba a sincronização: o estado volta
    declarado para a tela mostrar por banco.
    Retorna (extras, status).
    """
    try:
        resposta = buscar(
            "GET", "/bills?accountId="
            + urllib.parse.quote(str(conta_id), safe=""), api_key)
    except Exception:
        return {}, "erro"
    faturas = []
    for fatura in (resposta or {}).get("results") or []:
        if not isinstance(fatura, dict):
            continue
        vencimento = _data_iso_ou_none(fatura.get("dueDate"))
        total = _numero_ou_none(fatura.get("totalAmount"))
        if vencimento and total is not None:
            faturas.append((vencimento, total, fatura))
    if not faturas:
        return {}, "sem_fatura"
    vencimento, total, fatura = max(faturas, key=lambda f: f[0])
    extras = {"fatura_fechada_vencimento": vencimento,
              "fatura_fechada_valor": total}
    minimo = _numero_ou_none(fatura.get("minimumPaymentAmount"))
    if minimo is not None:
        extras["pagamento_minimo"] = minimo
    return extras, "ok"


def _sincronizar_item(api_key, item_id, indice, hoje, desde, buscar,
                      existentes, orcamento, progresso=None,
                      existentes_por_origem=None):
    """Sincroniza um banco. Levanta exceção em erro (quem chama isola).

    orcamento: lista [restante] com o teto total compartilhado.
    """
    contas_resp = buscar(
        "GET", "/accounts?itemId=" + urllib.parse.quote(item_id, safe=""),
        api_key)
    contas = contas_resp.get("results") or []
    banco, banco_original = _nome_instituicao(
        buscar, api_key, item_id, contas=contas, indice=indice)
    novas = repetidas = ignoradas = atualizadas = 0
    saldos = []
    datas_vistas = []
    paginas_lidas = 0
    truncado = False
    max_paginas, max_transacoes, _max_total = _tetos_importacao(
        desde, hoje)
    existentes_por_origem = existentes_por_origem or {}
    if len(contas) > PLUGGY_MAX_CONTAS:
        truncado = True  # conta além do teto: tela declara
    for conta in contas[:PLUGGY_MAX_CONTAS]:
        if not isinstance(conta, dict) or not conta.get("id"):
            continue
        rotulo = _rotulo_conta(conta)
        # Toda conta entra no retrato, mesmo sem saldo numérico:
        # antes, cartão com balance ausente/nulo simplesmente
        # sumia da sincronização e a fatura nunca aparecia em
        # Dívidas. Saldo ausente vira 0 declarado, não some.
        saldo_api = conta.get("balance")
        tem_saldo = (isinstance(saldo_api, (int, float))
                     and not isinstance(saldo_api, bool)
                     and math.isfinite(float(saldo_api)))
        # Hash curto do id da conta: identificador estável para a
        # classificação, sem guardar id nem número completos.
        conta_hash = hashlib.sha256(
            str(conta["id"]).encode("utf-8")).hexdigest()[:16]
        tipo_conta = "/".join(
            _texto_seguro(conta.get(campo), 40).upper()
            for campo in ("type", "subtype")
            if conta.get(campo))
        # Cartão: o limite mora em creditData e nunca é saldo.
        # Guardado separado, com vencimento e pagamento mínimo,
        # para a fatura aparecer em Dívidas com vencimento.
        credito = conta.get("creditData") or {}
        if not isinstance(credito, dict):
            credito = {}
        limite = _numero_ou_none(credito.get("creditLimit"))
        limite_disp = _numero_ou_none(
            credito.get("availableCreditLimit"))
        extras = {}
        vencimento = _data_iso_ou_none(
            credito.get("balanceDueDate"))
        if vencimento:
            extras["vencimento_fatura"] = vencimento
        minimo = _numero_ou_none(credito.get("minimumPayment"))
        if minimo is not None:
            extras["pagamento_minimo"] = minimo
        if not tem_saldo:
            extras["saldo_api_ausente"] = True
        if _eh_conta_cartao(tipo_conta, rotulo, extras, limite):
            extras_fatura, status_fatura = _fatura_fechada_pluggy(
                buscar, api_key, conta["id"])
            extras.update(extras_fatura)
            extras["fatura_api_status"] = status_fatura
            if not extras.get("vencimento_fatura") and extras.get(
                    "fatura_fechada_vencimento"):
                extras["vencimento_fatura"] = extras[
                    "fatura_fechada_vencimento"]
        saldos.append((rotulo,
                       float(saldo_api) if tem_saldo else 0.0,
                       conta_hash, tipo_conta,
                       limite, limite_disp, extras))
        conta_id = urllib.parse.quote(str(conta["id"]), safe="")
        caminho = (f"/v2/transactions?accountId={conta_id}"
                   f"&dateFrom={desde.isoformat()}&dateTo={hoje.isoformat()}")
        for _pagina in range(max_paginas):
            if (novas + repetidas + ignoradas >= max_transacoes
                    or orcamento[0] <= 0):
                truncado = True
                break
            pagina = buscar("GET", caminho, api_key)
            paginas_lidas += 1
            if progresso:
                progresso({"indice": indice, "banco": banco,
                           "conta": rotulo,
                           "paginas": paginas_lidas,
                           "novas": novas, "repetidas": repetidas})
            for transacao in pagina.get("results") or []:
                if (novas + repetidas + ignoradas >= max_transacoes
                        or orcamento[0] <= 0):
                    truncado = True
                    break
                orcamento[0] -= 1
                lanc = mapear_transacao_pluggy(transacao,
                                               conta.get("type") or "BANK")
                if lanc is None:
                    ignoradas += 1
                    continue
                datas_vistas.append(lanc["data"])
                if lanc["origem_id"] in existentes:
                    repetidas += 1
                    # Já existia: atualiza descrição/categoria
                    # automática, sem sobrescrever ajuste manual.
                    antigo = existentes_por_origem.get(
                        lanc["origem_id"])
                    if antigo and not int(
                            antigo.get("categoria_manual") or 0) \
                            and not int(
                                antigo.get("ajuste_manual") or 0):
                        if (antigo.get("descricao")
                                != lanc["descricao"]
                                or antigo.get("categoria")
                                != lanc["categoria"]
                                or (antigo.get("banco") or "")
                                != banco
                                or (antigo.get("conta") or "")
                                != rotulo):
                            if atualizar_lancamento_importado(
                                    antigo["id"], lanc["descricao"],
                                    lanc["categoria"], banco,
                                    rotulo):
                                atualizadas += 1
                                antigo.update(
                                    descricao=lanc["descricao"],
                                    categoria=lanc["categoria"],
                                    banco=banco, conta=rotulo)
                else:
                    criou = inserir_lancamento(
                        lanc["data"], lanc["tipo"], lanc["categoria"],
                        lanc["descricao"], lanc["valor"], lanc["pagamento"],
                        recorrente=0, pago=1, origem_id=lanc["origem_id"],
                        banco=banco, conta=rotulo)
                    existentes.add(lanc["origem_id"])
                    if criou:
                        novas += 1
                    else:
                        repetidas += 1
            proxima = pagina.get("next")
            if not proxima or not isinstance(proxima, str):
                break
            if _pagina == max_paginas - 1:
                truncado = True
            # O cursor "next" vem como query string da Pluggy. Só aceita
            # caracteres de query: nada de trocar de caminho/host.
            consulta = proxima[1:] if proxima.startswith("?") else proxima
            if not re.fullmatch(r"[A-Za-z0-9\-._~!$&'()*+,;=:@%/?]+",
                                consulta) or ".." in consulta:
                break
            caminho = "/v2/transactions?" + consulta
    return {"indice": indice, "banco": banco,
            "banco_original": banco_original,
            "item_hash": _hash_item(item_id),
            "novas": novas, "atualizadas": atualizadas,
            "repetidas": repetidas, "ignoradas": ignoradas,
            "desde_solicitado": desde.isoformat(),
            "ate_solicitado": hoje.isoformat(),
            "data_mais_antiga": (min(datas_vistas)
                                 if datas_vistas else None),
            "data_mais_recente": (max(datas_vistas)
                                  if datas_vistas else None),
            "paginas": paginas_lidas, "truncado": truncado,
            "saldos": saldos,
            "saldo_total": round(
                sum(item[1] for item in saldos
                    if not _eh_conta_cartao(
                        item[3], item[0], item[6], item[4])), 2),
            "erro": False}


def sincronizar_pluggy(hoje=None, autenticar=None, buscar=None,
                       item_ids=None, apenas_indice=None,
                       desde=None, progresso=None):
    """Importa desde a data escolhida (padrão: últimos 60 dias).

    apenas_indice sincroniza só aquele banco (posição na lista de
    itemIds). Erro em um banco não derruba os outros: o resultado
    dele vem com erro=True e a interface mostra mensagem
    genérica. O período vai para a API (dateFrom/dateTo) com
    paginação completa até os tetos do período; cada banco devolve
    o período efetivamente entregue (data mais antiga/recente),
    porque cada instituição/Open Finance limita o histórico.
    """
    hoje = hoje or date.today()
    desde = desde or (hoje - timedelta(days=PLUGGY_DIAS))
    if isinstance(desde, datetime):
        desde = desde.date()
    desde = min(max(desde, hoje - timedelta(
        days=365 * PLUGGY_ANOS_MAXIMOS)), hoje)
    autenticar = autenticar or pluggy_autenticar
    buscar = buscar or _pluggy_request
    ids = item_ids if item_ids is not None else pluggy_item_ids()
    ids = [i for i in ids if _RE_ITEM_ID.fullmatch(str(i))]
    if len(ids) > PLUGGY_MAX_ITENS:
        _avisar_dados(
            f"Há {len(ids)} bancos conectados e o teto de "
            f"sincronização é {PLUGGY_MAX_ITENS}; "
            f"{len(ids) - PLUGGY_MAX_ITENS} banco(s) ficaram de "
            "fora desta sincronização.")
        ids = ids[:PLUGGY_MAX_ITENS]
    if apenas_indice is not None:
        alvos = [(apenas_indice, ids[apenas_indice])]
    else:
        alvos = list(enumerate(ids))
    ja_importados = [l for l in listar_lancamentos(
        incluir_excluidos=True, limite=LISTAGEM_MAXIMA)
        if l.get("origem_id")]
    existentes = {str(l["origem_id"]) for l in ja_importados}
    existentes_por_origem = {str(l["origem_id"]): l
                             for l in ja_importados}
    orcamento = [_tetos_importacao(desde, hoje)[2]]
    bancos = []
    try:
        api_key = autenticar()
    except Exception:
        api_key = None
    for indice, item_id in alvos:
        if api_key is None:
            bancos.append({"indice": indice,
                           "banco": (nome_personalizado_banco(
                               indice=indice, item_id=item_id)
                               or f"Banco conectado {indice + 1}"),
                           "banco_original": "",
                           "item_hash": _hash_item(item_id),
                           "novas": 0, "atualizadas": 0,
                           "repetidas": 0, "ignoradas": 0,
                           "desde_solicitado": desde.isoformat(),
                           "ate_solicitado": hoje.isoformat(),
                           "data_mais_antiga": None,
                           "data_mais_recente": None,
                           "paginas": 0, "truncado": False,
                           "saldos": [], "saldo_total": 0.0, "erro": True})
            continue
        try:
            if progresso:
                progresso({"indice": indice, "banco": "",
                           "conta": "", "paginas": 0, "novas": 0,
                           "repetidas": 0, "inicio_banco": True,
                           "total_bancos": len(alvos)})
            bancos.append(_sincronizar_item(
                api_key, str(item_id), indice, hoje, desde, buscar,
                existentes, orcamento, progresso=progresso,
                existentes_por_origem=existentes_por_origem))
        except Exception:
            # Erro isolado: consentimento vencido num banco não pode
            # impedir os outros de sincronizar. Sem detalhe interno.
            bancos.append({"indice": indice,
                           "banco": (nome_personalizado_banco(
                               indice=indice, item_id=item_id)
                               or f"Banco conectado {indice + 1}"),
                           "banco_original": "",
                           "item_hash": _hash_item(item_id),
                           "novas": 0, "atualizadas": 0,
                           "repetidas": 0, "ignoradas": 0,
                           "desde_solicitado": desde.isoformat(),
                           "ate_solicitado": hoje.isoformat(),
                           "data_mais_antiga": None,
                           "data_mais_recente": None,
                           "paginas": 0, "truncado": False,
                           "saldos": [], "saldo_total": 0.0, "erro": True})
    # Depois de importar, marca pares de transferência entre contas
    # próprias para não inflar receita/despesa na análise.
    internas = aplicar_transferencias_internas()
    registrar_auditoria(
        "sincronizacao",
        f"bancos={len(bancos)} novas={sum(b['novas'] for b in bancos)} "
        f"erros={sum(1 for b in bancos if b['erro'])}")
    return {
        "novas": sum(b["novas"] for b in bancos),
        "atualizadas": sum(b.get("atualizadas", 0) for b in bancos),
        "repetidas": sum(b["repetidas"] for b in bancos),
        "ignoradas": sum(b["ignoradas"] for b in bancos),
        "desde": desde.isoformat(), "ate": hoje.isoformat(),
        "saldos": [(titulo_conta(b["banco"], rotulo), saldo)
                   for b in bancos
                   for rotulo, saldo, _h, _t, _lim, _ld, _ex in map(_item_saldo,
                                                    b["saldos"])],
        "saldo_total": round(sum(b["saldo_total"] for b in bancos), 2),
        "bancos": bancos,
        "transferencias_internas": internas,
    }


# ---- Saldos consolidados da última sincronização (tabela meta) ----
# Guardados localmente para a Visão mostrar o saldo real sem chamar a
# API a cada abertura. No Supabase os lançamentos são permanentes, mas
# este retrato de saldos continua local: ressincronizar atualiza.

def _quando_iso(quando=None):
    """Data/hora da sincronização em ISO (aceita date/datetime/str)."""
    if quando is None:
        return datetime.now().isoformat(timespec="minutes")
    if isinstance(quando, datetime):
        return quando.isoformat(timespec="minutes")
    if isinstance(quando, date):
        return quando.isoformat()
    return str(quando)


def _formatar_quando(valor):
    """'28/12/2026 às 17:05', só a data, ou '—' sem registro."""
    texto = str(valor or "").strip()
    if not texto:
        return "—"
    try:
        momento = datetime.fromisoformat(texto)
    except ValueError:
        return "—"
    if "T" in texto or " " in texto:
        return momento.strftime("%d/%m/%Y às %H:%M")
    return momento.strftime("%d/%m/%Y")


def salvar_saldos_bancos(bancos, quando=None):
    """Mescla os saldos por posição do banco, preservando os demais.

    Cada banco guarda a própria data/hora de sincronização: o
    painel de últimos valores mostra quando cada conta foi lida,
    sem fingir que banco não ressincronizado está fresco.
    """
    quando_iso = _quando_iso(quando)
    atuais = carregar_saldos_bancos()
    por_indice = {b["indice"]: b for b in atuais["bancos"]}
    for banco in bancos:
        if banco.get("erro"):
            continue
        por_indice[banco["indice"]] = {
            "indice": banco["indice"], "banco": banco["banco"],
            "banco_original": banco.get("banco_original") or "",
            "item_hash": banco.get("item_hash") or "",
            "quando": quando_iso,
            "saldo_total": banco["saldo_total"],
            "saldos": [list(_item_saldo(item))
                       for item in banco["saldos"]],
        }
    registro = {
        "quando": quando_iso,
        "bancos": [por_indice[i] for i in sorted(por_indice)],
    }
    registro["saldo_total"] = round(
        sum(b["saldo_total"] for b in registro["bancos"]), 2)
    conn = conectar()
    conn.execute(
        "INSERT INTO meta (chave, valor) VALUES ('saldos_bancos', ?)"
        " ON CONFLICT(chave) DO UPDATE SET valor = excluded.valor",
        (json.dumps(registro),))
    conn.commit()
    conn.close()
    return registro


def carregar_saldos_bancos():
    try:
        registro = _carregar_saldos_brutos()
        # Banco removido dos secrets não vira fantasma somando no
        # disponível: só índices da lista atual de conexões.
        if pluggy_configurado():
            total = len(pluggy_item_ids())
            registro["bancos"] = [
                b for b in registro.get("bancos") or []
                if isinstance(b.get("indice"), int)
                and 0 <= b["indice"] < total]
        return registro
    except Exception:
        return {"quando": None, "bancos": [], "saldo_total": 0.0}


def _carregar_saldos_brutos():
    try:
        conn = conectar()
        linha = conn.execute(
            "SELECT valor FROM meta WHERE chave = 'saldos_bancos'"
        ).fetchone()
        conn.close()
        if linha:
            registro = json.loads(linha[0])
            if isinstance(registro, dict) and isinstance(
                    registro.get("bancos"), list):
                return _aplicar_nomes_bancos_saldos(registro)
    except (sqlite3.Error, ValueError, TypeError):
        pass
    return {"quando": None, "bancos": [], "saldo_total": 0.0}


# ---- Nome de cada banco (nunca o nome do agregador) ----
# Cada conexão tem nome próprio na tela: instituição da API, COMPE
# ou nome personalizado do dono (seção Banco), que vence sempre e
# persiste na tabela "configuracao" (chave nomes_bancos) com cópia
# local em meta, igual à classificação de contas. A chave da
# conexão é o hash curto do itemId (itemId completo nunca é
# guardado); conexões sincronizadas antes disso casam pelo índice.

_NOMES_BANCOS_CACHE = {"dados": None, "origem": None}


def _hash_item(item_id):
    if not item_id:
        return ""
    return hashlib.sha256(
        str(item_id).encode("utf-8")).hexdigest()[:16]


def _chave_conexao(indice=None, item_hash="", item_id=None):
    item_hash = item_hash or _hash_item(item_id)
    if item_hash:
        return f"item:{item_hash}"
    if indice is not None:
        return f"indice:{int(indice)}"
    return ""


def validar_nomes_bancos(bruta):
    """Valida/normaliza o mapa de nomes. ValueError se ruim."""
    if bruta is None:
        return {}
    if not isinstance(bruta, dict):
        raise ValueError("nomes de bancos inválidos")
    conexoes = bruta.get("conexoes", bruta)
    if not isinstance(conexoes, dict) or len(conexoes) > 50:
        raise ValueError("nomes de bancos inválidos")
    resultado = {}
    for chave, entrada in conexoes.items():
        if not isinstance(entrada, dict):
            continue
        nome = _texto_seguro(entrada.get("nome"), 60)
        if not nome or _eh_nome_agregador(nome):
            continue
        chave_limpa = _texto_seguro(chave, 80).lower()
        if not re.fullmatch(r"(item:[0-9a-f]{16}|indice:\d{1,2})",
                            chave_limpa):
            continue
        rotulos = entrada.get("rotulos") or []
        antigos = entrada.get("nomes_antigos") or []
        resultado[chave_limpa] = {
            "nome": nome,
            "nome_original": _texto_seguro(
                entrada.get("nome_original"), 60),
            "indice": entrada.get("indice"),
            "rotulos": [_texto_seguro(r, 80) for r in rotulos
                        if _texto_seguro(r, 80)][:20],
            # Nomes com que registros antigos foram gravados
            # (agregador, genérico, instituição anterior), para
            # a exibição casar sem ressincronizar.
            "nomes_antigos": [
                _texto_seguro(a, 60) for a in antigos
                if _texto_seguro(a, 60)][:10],
        }
    return resultado


def carregar_nomes_bancos(forcar=False):
    """Retorna (mapa chave->entrada, origem). Nunca derruba a tela."""
    if _NOMES_BANCOS_CACHE["dados"] is not None and not forcar:
        return (_NOMES_BANCOS_CACHE["dados"],
                _NOMES_BANCOS_CACHE["origem"])
    dados, origem = None, "local"
    if USA_SUPABASE:
        try:
            linhas = _supabase_request(
                "GET", "configuracao?select=valor"
                       "&chave=eq.nomes_bancos&limit=1")
            if linhas:
                dados = validar_nomes_bancos(
                    json.loads(linhas[0]["valor"]))
                origem = "supabase"
        except Exception:
            dados = None
    if dados is None:
        try:
            conn = conectar()
            linha = conn.execute(
                "SELECT valor FROM meta"
                " WHERE chave = 'nomes_bancos'").fetchone()
            conn.close()
            if linha:
                dados = validar_nomes_bancos(json.loads(linha[0]))
                origem = ("local-fallback" if USA_SUPABASE
                          else "local")
        except (sqlite3.Error, ValueError, TypeError):
            dados = None
    if dados is None:
        dados = {}
        origem = "local-fallback" if USA_SUPABASE else "local"
    _NOMES_BANCOS_CACHE.update(dados=dados, origem=origem)
    return dados, origem


def _gravar_nomes_bancos(dados):
    texto = json.dumps({"versao": 1, "conexoes": dados},
                       ensure_ascii=False)
    onde = "local"
    if USA_SUPABASE:
        try:
            _supabase_request(
                "POST", "configuracao",
                {"chave": "nomes_bancos", "valor": texto},
                prefer="resolution=merge-duplicates,return=minimal")
            onde = "supabase"
        except Exception:
            onde = "local-fallback"
    conn = conectar()
    conn.execute(
        "INSERT INTO meta (chave, valor) VALUES ('nomes_bancos', ?)"
        " ON CONFLICT(chave) DO UPDATE SET valor = excluded.valor",
        (texto,))
    conn.commit()
    conn.close()
    _NOMES_BANCOS_CACHE.update(dados=dados, origem=onde)
    return onde


def nome_personalizado_banco(indice=None, item_hash="",
                             item_id=None):
    """Nome que o dono deu à conexão, ou "" se não renomeou."""
    dados, _origem = carregar_nomes_bancos()
    for chave in (_chave_conexao(item_hash=item_hash,
                                 item_id=item_id),
                  _chave_conexao(indice=indice)):
        if chave and chave in dados:
            return dados[chave]["nome"]
    return ""


def _nome_exibicao_banco(banco):
    """Nome da conexão para a tela: personalizado vence; agregador
    vira "Banco conectado N" até o dono renomear."""
    personalizado = nome_personalizado_banco(
        indice=banco.get("indice"),
        item_hash=banco.get("item_hash") or "")
    if personalizado:
        return personalizado
    nome = _texto_seguro(banco.get("banco"), 60)
    if nome and not _eh_nome_agregador(nome):
        return nome
    indice = banco.get("indice")
    return (f"Banco conectado {int(indice) + 1}"
            if indice is not None else "Banco conectado")


def _aplicar_nomes_bancos_saldos(registro):
    for banco in registro.get("bancos") or []:
        if not isinstance(banco, dict):
            continue
        if not banco.get("banco_original"):
            banco["banco_original"] = banco.get("banco") or ""
        banco["banco"] = _nome_exibicao_banco(banco)
    return registro


def _eh_nome_generico_banco(nome):
    """True para "Banco conectado"/"Banco conectado N"."""
    return bool(re.fullmatch(
        r"Banco conectado( \d+)?", str(nome or "").strip()))


_TIPOS_CONTA_ROTULO = {
    "CHECKING_ACCOUNT": "conta corrente",
    "SAVINGS_ACCOUNT": "poupança",
    "CREDIT_CARD": "cartão de crédito",
    "PAYMENT_ACCOUNT": "conta de pagamento",
    "INVESTMENT": "investimento",
    "BANK": "conta bancária",
    "CREDIT": "cartão de crédito",
}


def _descricao_tipo_conta(tipo_conta):
    """Tipo da conta em português simples, para a tela dizer de
    onde o valor veio."""
    tipo = str(tipo_conta or "").upper()
    if "CREDIT" in tipo:
        return "cartão de crédito"
    if "INVESTMENT" in tipo or "INVESTIMENTO" in tipo:
        return "investimento"
    if "SAVINGS" in tipo or "POUPAN" in tipo:
        return "poupança"
    if "CHECKING" in tipo or "CORRENTE" in tipo:
        return "conta corrente"
    if "PAYMENT" in tipo or "PAGAMENTO" in tipo:
        return "conta de pagamento"
    if "BANK" in tipo:
        return "conta bancária"
    return "tipo não informado pela conexão"


def _rotulo_tipo_conta(tipo_conta):
    """Tipo da conta em português, ou "" se desconhecido."""
    partes = [p for p in str(tipo_conta or "").upper().split("/")
              if p]
    for parte in reversed(partes):
        if parte in _TIPOS_CONTA_ROTULO:
            return _TIPOS_CONTA_ROTULO[parte]
    return ""


def _pista_contas_banco(banco):
    """Pista identificável das contas de uma conexão, sem valor.

    Rótulo mascarado (no máximo últimos 4 dígitos) + tipo da
    conta, para o dono saber qual conexão é qual enquanto o
    banco ainda não tem nome. Nunca inclui saldo.
    """
    pistas = []
    for item in (banco or {}).get("saldos") or []:
        rotulo, _saldo, _hash, tipo_conta, _l, _ld, _ex = _item_saldo(item)
        tipo = _rotulo_tipo_conta(tipo_conta)
        pista = mascarar_documentos(rotulo)
        if tipo and tipo.lower() not in pista.lower():
            pista += f" ({tipo})"
        if pista and pista not in pistas:
            pistas.append(pista)
    if not pistas:
        return ""
    texto = "; ".join(pistas[:3])
    if len(pistas) > 3:
        texto += f"; +{len(pistas) - 3} conta(s)"
    return texto


def opcoes_bancos_conhecidos(saldos=None):
    """Opções de banco para seletores, com nome resolvido.

    Cada opção: {"valor", "rotulo", "generico", "indice",
    "pista"}. "valor" é o nome que se grava (personalizado do
    dono vence, depois instituição da sincronização/COMPE);
    "rotulo" é o que a tela mostra. Banco ainda genérico mostra
    a pista das contas junto ("Banco conectado 1 · Conta
    ····1111 (conta corrente)") para o dono identificar qual é
    qual sem esperar sincronizar; nome real repetido em duas
    conexões também ganha a pista para desambiguar.
    """
    if saldos is None:
        saldos = carregar_saldos_bancos()
    bancos = [b for b in (saldos or {}).get("bancos") or []
              if isinstance(b, dict)]
    nomes = [_nome_exibicao_banco(b) for b in bancos]
    opcoes = []
    for banco, nome in zip(bancos, nomes):
        generico = _eh_nome_generico_banco(nome)
        pista = _pista_contas_banco(banco)
        rotulo = nome
        if pista and (generico or nomes.count(nome) > 1):
            rotulo = f"{nome} · {pista}"
        opcoes.append({
            "valor": nome, "rotulo": rotulo,
            "generico": generico,
            "indice": banco.get("indice"), "pista": pista,
        })
    return opcoes


def bancos_sem_nome(saldos=None):
    """Conexões ainda com nome genérico (para avisar/renomear)."""
    return [o for o in opcoes_bancos_conhecidos(saldos)
            if o["generico"]]


def rotulos_filtro_bancos(nomes, lancamentos=None):
    """nome gravado -> rótulo de exibição em seletores/filtros.

    Nome resolvido da conexão quando existe; genérico ganha a
    pista das contas (dos saldos ou, sem saldo, das contas dos
    lançamentos daquele banco), sem valor.
    """
    rotulos = {}
    for opcao in opcoes_bancos_conhecidos():
        rotulos.setdefault(opcao["valor"], opcao["rotulo"])
    for nome in nomes or []:
        if nome in rotulos:
            continue
        rotulo = nome
        if _eh_nome_generico_banco(nome) and lancamentos:
            contas = []
            for lanc in lancamentos:
                conta = mascarar_documentos(
                    str(lanc.get("conta") or ""))
                if (lanc.get("banco") == nome and conta
                        and conta not in contas):
                    contas.append(conta)
            if contas:
                rotulo = f"{nome} · {'; '.join(contas[:3])}"
        rotulos[nome] = rotulo
    return rotulos


def _nomes_antigos_da_conexao(banco):
    """Nomes com que registros antigos podem ter sido gravados.

    Nome original da API (ex.: o agregador), nome gravado na
    última sincronização e o genérico numerado da posição
    ("Banco conectado N"): quando a instituição aparece numa
    sincronização nova ou o dono renomeia, registros gravados
    com qualquer um deles passam a mostrar o nome resolvido.
    """
    nomes = {banco.get("banco_original") or "",
             banco.get("banco") or ""}
    indice = banco.get("indice")
    if indice is not None:
        nomes.add(f"Banco conectado {int(indice) + 1}")
    # Nome personalizado guarda os nomes antigos da conexão.
    try:
        dados, _origem = carregar_nomes_bancos()
        for chave in (_chave_conexao(
                indice=indice,
                item_hash=banco.get("item_hash") or ""),
                _chave_conexao(indice=indice)):
            entrada = dados.get(chave) or {}
            nomes.add(entrada.get("nome_original") or "")
            nomes.update(entrada.get("nomes_antigos") or [])
    except Exception:
        pass
    return {n for n in nomes if n}


def _mapa_nome_original_para_exibicao():
    """nome antigo -> nome de exibição, só quando inequívoco.

    Usado para lançamentos/reservas gravados com o nome antigo
    (agregador, genérico numerado ou instituição antes de o dono
    renomear). Se duas conexões compartilham o mesmo nome
    antigo, o casamento é por conta, não por este mapa.
    """
    saldos = carregar_saldos_bancos()
    por_original = {}
    for banco in saldos["bancos"]:
        for antigo in _nomes_antigos_da_conexao(banco):
            por_original.setdefault(antigo, set()).add(
                banco["banco"])
    return {original: nomes.pop()
            for original, nomes in por_original.items()
            if len(nomes) == 1}


def _mapa_conta_para_exibicao():
    """(nome antigo, rótulo da conta) -> nome de exibição.

    A chave ("", rótulo) só entra quando o rótulo é de uma única
    conexão: rótulo repetido em bancos diferentes não casa no
    escuro.
    """
    saldos = carregar_saldos_bancos()
    candidatos = {}
    for banco in saldos["bancos"]:
        for item in banco.get("saldos") or []:
            rotulo, _saldo, _hash, _tipo, _l, _ld, _ex = _item_saldo(item)
            for antigo in _nomes_antigos_da_conexao(banco):
                candidatos.setdefault((antigo, rotulo), set()).add(
                    banco["banco"])
            candidatos.setdefault(("", rotulo), set()).add(
                banco["banco"])
    return {chave: nomes.pop()
            for chave, nomes in candidatos.items()
            if len(nomes) == 1}


def aplicar_nomes_bancos_lancamentos(lancamentos):
    """Exibição: lançamento gravado com nome antigo/agregador passa
    a mostrar o nome da conexão (personalizado vence)."""
    if not lancamentos:
        return lancamentos
    try:
        por_conta = _mapa_conta_para_exibicao()
        por_original = _mapa_nome_original_para_exibicao()
    except Exception:
        return lancamentos
    if not por_conta and not por_original:
        return lancamentos
    for lanc in lancamentos:
        banco = lanc.get("banco") or ""
        if not banco:
            continue
        novo = (por_conta.get((banco, lanc.get("conta") or ""))
                or por_original.get(banco))
        if novo and novo != banco:
            lanc["banco"] = novo
        elif _eh_nome_agregador(banco):
            # Sem casamento inequívoco, nunca mostrar o agregador.
            lanc["banco"] = "Banco conectado"
    return lancamentos


def aplicar_nomes_bancos_reservas(reservas):
    """Reserva gravada com nome antigo mostra o nome da conexão."""
    if not reservas:
        return reservas
    try:
        por_original = _mapa_nome_original_para_exibicao()
    except Exception:
        return reservas
    for reserva in reservas:
        banco = reserva.get("banco") or ""
        if banco in por_original:
            reserva["banco"] = por_original[banco]
        elif _eh_nome_agregador(banco):
            reserva["banco"] = "Banco conectado"
    return reservas


def aplicar_nomes_bancos_dividas(dividas):
    """Dívida automática gravada com nome antigo/agregador mostra
    o nome da conexão, casando pela conta."""
    if not dividas:
        return dividas
    try:
        por_conta = _mapa_conta_para_exibicao()
        por_original = _mapa_nome_original_para_exibicao()
    except Exception:
        return dividas
    for divida in dividas:
        if divida.get("origem") != "automatica":
            continue
        banco = divida.get("banco") or ""
        novo = (por_conta.get((banco, divida.get("conta") or ""))
                or por_original.get(banco))
        if not novo and _eh_nome_agregador(banco):
            novo = "Banco conectado"
        if novo and novo != banco:
            divida["banco"] = novo
            credor = str(divida.get("credor") or "")
            if banco and credor.startswith(banco):
                divida["credor"] = (novo + credor[len(banco):])[:80]
    return dividas


def renomear_banco(indice, novo_nome):
    """Renomeia a conexão (índice na lista de bancos) sem
    ressincronizar: persiste o nome, atualiza lançamentos e
    reservas gravados com o nome antigo e reflete nas dívidas
    automáticas sem duplicar. Retorna onde gravou."""
    novo_nome = _texto_seguro(novo_nome, 60)
    if not novo_nome:
        raise ValueError("Informe o nome do banco.")
    if _eh_nome_agregador(novo_nome):
        raise ValueError(
            "Esse é o nome do agregador, não do banco. "
            "Use o nome da instituição.")
    saldos = carregar_saldos_bancos()
    alvo = next((b for b in saldos["bancos"]
                 if b.get("indice") == indice), None) or {}
    original = alvo.get("banco_original") or alvo.get("banco") or ""
    rotulos = [_item_saldo(item)[0]
               for item in alvo.get("saldos") or []]
    dados, _origem = carregar_nomes_bancos()
    dados = dict(dados)
    chave = _chave_conexao(indice=indice,
                           item_hash=alvo.get("item_hash") or "")
    dados[chave] = {
        "nome": novo_nome, "nome_original": original,
        "indice": indice, "rotulos": rotulos,
        "nomes_antigos": sorted(
            _nomes_antigos_da_conexao(alvo) - {novo_nome})}
    # Espelha pelo índice para conexões antigas sem item_hash.
    dados[_chave_conexao(indice=indice)] = dados[chave]
    dados = validar_nomes_bancos({"conexoes": dados})
    onde = _gravar_nomes_bancos(dados)
    # Migra registros gravados com qualquer nome antigo da
    # conexão: original da API, nome exibido até agora
    # (instituição ou genérico numerado).
    for antigo in _nomes_antigos_da_conexao(alvo):
        if antigo != novo_nome:
            _atualizar_nome_banco_registros(
                antigo, novo_nome, rotulos, saldos)
    sincronizar_dividas_automaticas()
    registrar_auditoria("banco_renomeado", "")
    return onde


def _atualizar_nome_banco_registros(original, novo_nome, rotulos,
                                    saldos):
    """Migra o nome gravado em lançamentos e reservas.

    Lançamento casa por (nome antigo + conta da conexão), para não
    misturar conexões que compartilhavam o nome do agregador.
    Reserva guarda só o nome: migra apenas se o nome antigo era
    de uma única conexão.
    """
    if not original or original == novo_nome:
        return
    rotulos_set = set(rotulos)
    if USA_SUPABASE:
        try:
            linhas = _supabase_listar_paginado(
                "lancamentos?select=id,banco,conta&order=id"
                "&banco=eq." + urllib.parse.quote(
                    original, safe=""),
                LISTAGEM_MAXIMA, "lançamentos")
            for linha in linhas:
                if (linha.get("conta") or "") in rotulos_set:
                    _supabase_request(
                        "PATCH",
                        f"lancamentos?id=eq.{int(linha['id'])}",
                        {"banco": novo_nome})
        except Exception:
            pass  # exibição já corrige pelo mapa de nomes
    conn = conectar()
    for rotulo in rotulos_set:
        conn.execute(
            "UPDATE lancamentos SET banco = ?"
            " WHERE banco = ? AND conta = ?",
            (novo_nome, original, rotulo))
    conn.commit()
    conn.close()
    mesmas = [b for b in saldos["bancos"]
              if (b.get("banco_original") or "") == original]
    if len(mesmas) == 1:
        if USA_SUPABASE:
            try:
                _supabase_request(
                    "PATCH", "reservas?banco=eq."
                    + urllib.parse.quote(original, safe=""),
                    {"banco": novo_nome})
            except Exception:
                pass
        conn = conectar()
        conn.execute("UPDATE reservas SET banco = ? WHERE banco = ?",
                     (novo_nome, original))
        conn.commit()
        conn.close()


# ---- Classificação de contas sincronizadas ----
# Nem todo "saldo" que a API devolve é dinheiro do dono: fatura com
# limite garantido, dinheiro de terceiro e conta de garantia também
# aparecem como saldo. O dono marca cada conta na seção Banco; só
# "disponivel" entra no saldo livre. A marcação persiste na tabela
# "configuracao" do Supabase (chave classificacao_contas) com cópia
# local em meta; sem a tabela, degrada para local com aviso.
# Identificador: banco + rótulo mascarado (no máximo últimos 4
# dígitos) e, quando a sincronização traz, hash curto do id da
# conta. Número completo nunca é guardado.

_CLASSIFICACAO_CACHE = {"dados": None, "origem": None}


def chave_conta(banco, rotulo):
    """Chave estável e mascarada de uma conta sincronizada."""
    return (f"{_texto_seguro(banco, 60).lower()}|"
            f"{_texto_seguro(rotulo, 80).lower()}")


def validar_classificacao_contas(bruta):
    """Valida/normaliza o mapa de classificação. ValueError se ruim."""
    if bruta is None:
        return {}
    if not isinstance(bruta, dict):
        raise ValueError("classificação inválida")
    contas = bruta.get("contas", bruta)
    if not isinstance(contas, dict) or len(contas) > 100:
        raise ValueError("classificação inválida")
    resultado = {}
    for chave, entrada in contas.items():
        if not isinstance(entrada, dict):
            continue
        classe = entrada.get("classe")
        if classe not in CLASSES_CONTA:
            continue
        motivo = _texto_seguro(entrada.get("motivo"), 60)
        if classe == "nao_livre" and motivo not in MOTIVOS_NAO_LIVRE:
            motivo = "Outro"
        if classe != "nao_livre":
            motivo = ""
        conta_hash = _texto_seguro(entrada.get("hash"), 32)
        if not re.fullmatch(r"[0-9a-f]{0,32}", conta_hash):
            conta_hash = ""
        chave_limpa = _texto_seguro(chave, 160).lower()
        if not chave_limpa:
            continue
        resultado[chave_limpa] = {
            "classe": classe, "motivo": motivo,
            "banco": _texto_seguro(entrada.get("banco"), 60),
            "rotulo": mascarar_documentos(
                _texto_seguro(entrada.get("rotulo"), 80)),
            "hash": conta_hash,
            # Conta "não é saldo livre" aparece em Dívidas como
            # fatura, salvo se o dono desmarcar a exibição.
            "em_dividas": bool(entrada.get("em_dividas", True)),
        }
    return resultado


def carregar_classificacao_contas(forcar=False):
    """Retorna (mapa chave->entrada, origem). Nunca derruba a tela."""
    if _CLASSIFICACAO_CACHE["dados"] is not None and not forcar:
        return (_CLASSIFICACAO_CACHE["dados"],
                _CLASSIFICACAO_CACHE["origem"])
    dados, origem = None, "local"
    if USA_SUPABASE:
        try:
            linhas = _supabase_request(
                "GET", "configuracao?select=valor"
                       "&chave=eq.classificacao_contas&limit=1")
            if linhas:
                dados = validar_classificacao_contas(
                    json.loads(linhas[0]["valor"]))
                origem = "supabase"
        except Exception:
            dados = None  # tabela ausente/erro: cai para local
    if dados is None:
        try:
            conn = conectar()
            linha = conn.execute(
                "SELECT valor FROM meta"
                " WHERE chave = 'classificacao_contas'").fetchone()
            conn.close()
            if linha:
                dados = validar_classificacao_contas(
                    json.loads(linha[0]))
                origem = ("local-fallback" if USA_SUPABASE
                          else "local")
        except (sqlite3.Error, ValueError, TypeError):
            dados = None
    if dados is None:
        dados = {}
        origem = "local-fallback" if USA_SUPABASE else "local"
    _CLASSIFICACAO_CACHE.update(dados=dados, origem=origem)
    return dados, origem


def salvar_classificacao_conta(banco, rotulo, classe, motivo="",
                               conta_hash="", em_dividas=True):
    """Marca uma conta e persiste. Retorna onde gravou.

    A marcação do dono é sempre guardada, inclusive "disponivel":
    para conta de cartão/investimento o padrão automático é fora
    do disponível, então o "disponível" explícito precisa
    sobreviver à próxima sincronização.
    """
    if classe not in CLASSES_CONTA:
        raise ValueError("classe inválida")
    dados, _origem = carregar_classificacao_contas()
    dados = dict(dados)
    chave = chave_conta(banco, rotulo)
    if True:
        dados[chave] = {
            "classe": classe,
            "motivo": motivo if classe == "nao_livre" else "",
            "banco": _texto_seguro(banco, 60),
            "rotulo": mascarar_documentos(_texto_seguro(rotulo, 80)),
            "hash": conta_hash if re.fullmatch(
                r"[0-9a-f]{0,32}", conta_hash or "") else "",
            "em_dividas": bool(em_dividas),
        }
    dados = validar_classificacao_contas({"contas": dados})
    texto = json.dumps({"versao": 1, "contas": dados},
                       ensure_ascii=False)
    onde = "local"
    if USA_SUPABASE:
        try:
            _supabase_request(
                "POST", "configuracao",
                {"chave": "classificacao_contas", "valor": texto},
                prefer="resolution=merge-duplicates,return=minimal")
            onde = "supabase"
        except Exception:
            onde = "local-fallback"
    conn = conectar()
    conn.execute(
        "INSERT INTO meta (chave, valor)"
        " VALUES ('classificacao_contas', ?)"
        " ON CONFLICT(chave) DO UPDATE SET valor = excluded.valor",
        (texto,))
    conn.commit()
    conn.close()
    _CLASSIFICACAO_CACHE.update(dados=dados, origem=onde)
    registrar_auditoria("classificacao_conta", classe)
    return onde


def _padrao_classe_por_tipo(tipo_conta):
    """Classe padrão sem marcação do dono, pelo tipo da conta.

    Cartão de crédito: fora do disponível (saldo de cartão é
    fatura ou limite, nunca dinheiro guardado). Investimento e
    tipo desconhecido/ambíguo: fora até o dono classificar, para
    não somar silenciosamente valor que pode ser limite,
    garantia ou cofrinho. Conta corrente/poupança: disponível.
    Retorna (classe, motivo, em_dividas).
    """
    tipo = str(tipo_conta or "").upper()
    if "CREDIT" in tipo:
        return "nao_livre", "Fatura / limite garantido", True
    if "INVESTMENT" in tipo or "INVESTIMENTO" in tipo:
        return "nao_livre", "Outro", False
    if any(t in tipo for t in ("BANK", "CHECKING", "SAVINGS",
                               "CORRENTE", "POUPANCA", "POUPANÇA",
                               "PAYMENT", "PAGAMENTO")):
        return "disponivel", "", True
    if not tipo:
        # Saldo antigo sem tipo: mantém o comportamento anterior
        # para não esconder dinheiro real já sincronizado.
        return "disponivel", "", True
    return "nao_livre", "Outro", False


def classificacao_da_conta(classificacoes, banco, rotulo,
                           conta_hash="", banco_original="",
                           tipo_conta="", eh_cartao=False):
    """Entrada da conta ou o padrão pelo tipo (sem marcação).

    Casa pelo nome de exibição, pelo nome original da API (antes
    de renomear) e pelo hash da conta, nessa ordem. Sem marcação
    do dono, o padrão vem do tipo: cartão/investimento/ambíguo
    ficam fora do disponível até ele classificar.
    """
    entrada = (classificacoes or {}).get(chave_conta(banco, rotulo))
    if entrada is None and banco_original:
        entrada = (classificacoes or {}).get(
            chave_conta(banco_original, rotulo))
    if entrada is None and conta_hash:
        for candidata in (classificacoes or {}).values():
            if candidata.get("hash") == conta_hash:
                entrada = candidata
                break
    if entrada is None:
        if eh_cartao:
            # Cartão mesmo com tipo de conta de pagamento:
            # fora do disponível, fatura em Dívidas.
            classe, motivo, em_dividas = (
                "nao_livre", "Fatura / limite garantido", True)
        else:
            classe, motivo, em_dividas = _padrao_classe_por_tipo(
                tipo_conta)
        return {"classe": classe, "motivo": motivo,
                "banco": banco, "rotulo": rotulo,
                "hash": conta_hash or "", "em_dividas": em_dividas,
                "padrao_por_tipo": classe != "disponivel"}
    return dict(entrada, padrao_por_tipo=False)


def resumo_saldos_bancos(saldos, classificacoes=None):
    """Separa saldo disponível do que ficou fora (função pura).

    Só "disponivel" e "cheque_especial" somam em disponivel_total,
    base do saldo livre: cheque especial continua visível e o saldo
    real dele (negativo, quando usado) reduz o disponível, mas
    nunca vira dívida. "nao_livre" e "ignorar" aparecem em
    fora_lista com classe/motivo, sem sumir da tela.
    """
    if classificacoes is None:
        classificacoes, _origem = carregar_classificacao_contas()
    disponivel_total = 0.0
    fora_total = 0.0
    fora_lista = []
    por_banco = []
    for banco in (saldos or {}).get("bancos") or []:
        nome_banco = _nome_exibicao_banco(banco)
        nome_original = banco.get("banco_original") or (
            banco.get("banco") or "")
        contas = []
        disp_banco = 0.0
        fora_banco = 0.0
        for item in banco.get("saldos") or []:
            (rotulo, saldo, conta_hash, tipo_conta,
             limite, limite_disp, extras) = _item_saldo(item)
            eh_cartao = _eh_conta_cartao(
                tipo_conta, rotulo, extras, limite)
            entrada = classificacao_da_conta(
                classificacoes, nome_banco, rotulo, conta_hash,
                banco_original=nome_original,
                tipo_conta=tipo_conta, eh_cartao=eh_cartao)
            fatura_valor, fatura_fonte = (None, "")
            if eh_cartao:
                fatura_valor, fatura_fonte = fatura_do_cartao(
                    saldo, limite, limite_disp, extras)
            conta = {"banco": nome_banco,
                     "banco_original": nome_original,
                     "rotulo": rotulo,
                     "saldo": saldo, "hash": conta_hash,
                     "tipo_conta": tipo_conta,
                     "limite": limite,
                     "limite_disponivel": limite_disp,
                     "extras": extras,
                     "eh_cartao": eh_cartao,
                     "fatura_valor": fatura_valor,
                     "fatura_fonte": fatura_fonte,
                     "vencimento_fatura": extras.get(
                         "vencimento_fatura"),
                     "pagamento_minimo": extras.get(
                         "pagamento_minimo"),
                     "fatura_api_status": extras.get(
                         "fatura_api_status", ""),
                     "classe": entrada["classe"],
                     "motivo": entrada.get("motivo") or "",
                     "padrao_por_tipo": bool(
                         entrada.get("padrao_por_tipo")),
                     "em_dividas": bool(entrada.get("em_dividas", True))}
            contas.append(conta)
            if entrada["classe"] in ("disponivel",
                                     "cheque_especial"):
                disponivel_total += saldo
                disp_banco += saldo
            else:
                fora_total += saldo
                fora_banco += saldo
                fora_lista.append(conta)
        por_banco.append({
            "indice": banco.get("indice"), "banco": nome_banco,
            "banco_original": nome_original,
            "item_hash": banco.get("item_hash") or "",
            "quando": banco.get("quando")
            or (saldos or {}).get("quando"),
            "contas": contas,
            "disponivel": round(disp_banco, 2),
            "fora": round(fora_banco, 2),
            "saldo_total": round(disp_banco + fora_banco, 2),
        })
    return {
        "tem_saldos": bool(por_banco),
        "disponivel_total": round(disponivel_total, 2),
        "fora_total": round(fora_total, 2),
        "fora_lista": fora_lista,
        "por_banco": por_banco,
    }


def saldo_disponivel_bancos(saldos=None):
    """(disponível ou None sem sincronização, resumo completo)."""
    saldos = saldos if saldos is not None else carregar_saldos_bancos()
    resumo = resumo_saldos_bancos(saldos)
    if not resumo["tem_saldos"]:
        return None, resumo
    return resumo["disponivel_total"], resumo


# --------------------------------------------------------------------------
# Dívidas negativadas (área privada)
# --------------------------------------------------------------------------
# Persistência: tabela "dividas" no Supabase quando configurado (SQL no
# README, RLS ativado igual a lancamentos); sem Supabase ou sem a tabela,
# fica no SQLite local. Valores 0 = "a confirmar", nunca inventados.

def _dividas_locais(incluir_excluidas=False):
    conn = conectar()
    linhas = conn.execute(
        "SELECT * FROM dividas ORDER BY (status = 'quitada'),"
        " valor_atual DESC, credor").fetchall()
    conn.close()
    resultado = [dict(l) for l in linhas]
    if not incluir_excluidas:
        resultado = [d for d in resultado if not d.get("excluido_em")]
    return resultado


def listar_dividas(incluir_excluidas=False):
    """Retorna (dívidas, origem). Origem "local-fallback" significa:
    Supabase configurado mas tabela dividas ausente — a tela avisa em
    destaque para os dados não ficarem divididos sem o dono perceber
    (LOW-04). Erro de rede/servidor degrada para local com aviso,
    sem derrubar a seção com exceção técnica.
    """
    if USA_SUPABASE:
        try:
            linhas = _supabase_listar_paginado(
                "dividas?select=*&order=id",
                LEITURA_MAXIMA_SECUNDARIA, "dívidas")
            resultado = [dict(l) for l in linhas]
            if not incluir_excluidas:
                resultado = [d for d in resultado
                             if not d.get("excluido_em")]
            return aplicar_nomes_bancos_dividas(resultado), "supabase"
        except Exception:
            _avisar_dados(
                "Não foi possível ler as dívidas do banco "
                "permanente agora; mostrando a cópia local. "
                "Confira a conexão e recarregue.")
            return (aplicar_nomes_bancos_dividas(
                        _dividas_locais(incluir_excluidas)),
                    "local-fallback")
    return (aplicar_nomes_bancos_dividas(
                _dividas_locais(incluir_excluidas)), "local")


def salvar_divida(registro, divida_id=None):
    registro = validar_divida(**registro)
    if (registro["origem"] == "manual"
            and not registro["origem_chave"]
            and not registro.get("banco")):
        # Não manda colunas novas para um Supabase ainda sem o SQL
        # de atualização: dívida manual continua como sempre foi.
        for coluna in ("origem", "origem_chave", "banco", "conta",
                       "tipo_automatica", "oculta", "atualizado_em"):
            registro.pop(coluna, None)
    if USA_SUPABASE:
        try:
            if divida_id:
                _supabase_request("PATCH",
                                  f"dividas?id=eq.{int(divida_id)}", registro)
            else:
                _supabase_request("POST", "dividas", registro)
            return "supabase"
        except urllib.error.HTTPError as erro:
            if erro.code not in (400, 404):
                raise
            # Tabela dividas ainda não criada no Supabase: cai para
            # local e devolve "local-fallback" para a tela avisar.
    conn = conectar()
    colunas = list(registro)
    if divida_id:
        conn.execute(
            "UPDATE dividas SET " + ", ".join(f"{c} = ?" for c in colunas)
            + " WHERE id = ?",
            [registro[c] for c in colunas] + [int(divida_id)])
    else:
        conn.execute(
            f"INSERT INTO dividas ({', '.join(colunas)}) VALUES"
            f" ({', '.join('?' for _ in colunas)})",
            [registro[c] for c in colunas])
    conn.commit()
    conn.close()
    return "local-fallback" if USA_SUPABASE else "local"


def excluir_divida(divida_id):
    """Soft-delete (lixeira) igual aos lançamentos."""
    quando = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if USA_SUPABASE:
        try:
            _supabase_request("PATCH", f"dividas?id=eq.{int(divida_id)}",
                              {"excluido_em": quando})
            registrar_auditoria("divida_excluida", "lixeira")
            return
        except urllib.error.HTTPError as erro:
            if erro.code not in (400, 404):
                raise
            # Tabela ausente ou sem a coluna: tenta local; se a dívida
            # só existe no Supabase sem coluna, exclusão definitiva.
            try:
                _supabase_request("DELETE",
                                  f"dividas?id=eq.{int(divida_id)}")
                registrar_auditoria("divida_excluida",
                                    "definitivo-sem-coluna")
                return
            except urllib.error.HTTPError:
                pass
    conn = conectar()
    conn.execute("UPDATE dividas SET excluido_em = ? WHERE id = ?",
                 (quando, int(divida_id)))
    conn.commit()
    conn.close()
    registrar_auditoria("divida_excluida", "lixeira")


def restaurar_divida(divida_id):
    if USA_SUPABASE:
        try:
            _supabase_request("PATCH", f"dividas?id=eq.{int(divida_id)}",
                              {"excluido_em": None})
            registrar_auditoria("divida_restaurada", "")
            return
        except urllib.error.HTTPError as erro:
            if erro.code not in (400, 404):
                raise
    conn = conectar()
    conn.execute("UPDATE dividas SET excluido_em = NULL WHERE id = ?",
                 (int(divida_id),))
    conn.commit()
    conn.close()
    registrar_auditoria("divida_restaurada", "")


def resumo_dividas(dividas):
    """Totais descritivos das dívidas (função pura, testável).

    Total = manuais + automáticas ativas. Ocultas (dono escondeu)
    e quitadas ficam fora do total; cheque especial nunca entra
    aqui porque não gera dívida automática.
    """
    if not dividas:
        st.info("Nenhuma dívida cadastrada.")
    visiveis = [d for d in dividas if not int(d.get("oculta") or 0)]
    abertas = [d for d in visiveis if d.get("status") != "quitada"]
    total_atual = sum(float(d.get("valor_atual") or 0) for d in abertas)
    total_manual = sum(float(d.get("valor_atual") or 0)
                       for d in abertas
                       if d.get("origem") != "automatica")
    total_automatica = sum(float(d.get("valor_atual") or 0)
                           for d in abertas
                           if d.get("origem") == "automatica")
    # Quebra que fecha com o total: cartão (fatura automática),
    # saldo negativo (automática) e manual. Cheque especial
    # nunca gera dívida, então não entra em nenhuma parcela.
    total_cartao = sum(
        float(d.get("valor_atual") or 0) for d in abertas
        if d.get("origem") == "automatica"
        and d.get("tipo_automatica") in ("fatura", "fatura_cartao"))
    total_saldo_negativo = sum(
        float(d.get("valor_atual") or 0) for d in abertas
        if d.get("origem") == "automatica"
        and d.get("tipo_automatica") == "saldo_negativo")
    total_original = sum(float(d.get("valor_original") or 0)
                         for d in visiveis)
    quitadas = [d for d in visiveis if d.get("status") == "quitada"]
    ocultas = len(dividas) - len(visiveis)
    dividas = visiveis
    # Progresso: parcelas pagas sobre o total de parcelas dos acordos;
    # sem acordo, usa dívidas quitadas sobre o total de dívidas.
    parc_total = sum(int(d.get("parcelas_total") or 0) for d in dividas)
    parc_pagas = sum(int(d.get("parcelas_pagas") or 0) for d in dividas)
    if parc_total > 0:
        progresso = parc_pagas / parc_total
        base = f"{parc_pagas} de {parc_total} parcelas dos acordos"
    elif dividas:
        progresso = len(quitadas) / len(dividas)
        base = f"{len(quitadas)} de {len(dividas)} dívidas quitadas"
    else:
        progresso, base = 0.0, "nenhuma dívida cadastrada"
    return {"total_atual": round(total_atual, 2),
            "total_manual": round(total_manual, 2),
            "total_automatica": round(total_automatica, 2),
            "total_cartao": round(total_cartao, 2),
            "total_saldo_negativo": round(total_saldo_negativo, 2),
            "ocultas": ocultas,
            "total_original": round(total_original, 2),
            "abertas": len(abertas), "quitadas": len(quitadas),
            "sem_valor": sum(1 for d in abertas
                             if not float(d.get("valor_atual") or 0)),
            "progresso": progresso, "progresso_base": base}


# ---- Dívidas automáticas da sincronização ----
# Saldo negativo e fatura em aberto viram item em Dívidas, atualizado
# a cada sincronização sem duplicar (origem_chave = conta mascarada).
# Cheque especial NUNCA vira dívida: nem marcado pelo dono na
# classificação, nem detectado pelo tipo/subtipo do Pluggy.

def _eh_cheque_especial(conta):
    if conta.get("classe") == "cheque_especial":
        return True
    tipo = str(conta.get("tipo_conta") or "").upper()
    rotulo = str(conta.get("rotulo") or "").lower()
    return ("OVERDRAFT" in tipo or "CHEQUE_ESPECIAL" in tipo
            or "cheque especial" in rotulo)


def _eh_fatura(conta):
    """Conta de cartão de crédito (tipo, creditData ou rótulo)."""
    if conta.get("eh_cartao") is not None:
        return bool(conta.get("eh_cartao"))
    return _eh_conta_cartao(conta.get("tipo_conta"),
                            conta.get("rotulo"),
                            conta.get("extras"),
                            conta.get("limite"))


def _chave_divida_automatica(conta):
    """Chave estável da dívida automática: hash da conta quando
    existe (renomear o banco não muda a chave nem duplica);
    sem hash, nome original + rótulo."""
    if conta.get("hash"):
        return f"conta:{conta['hash']}"
    return chave_conta(
        conta.get("banco_original") or conta["banco"],
        conta["rotulo"])


def divida_automatica_da_conta(conta, hoje=None):
    """Registro de dívida automática da conta, ou None.

    conta: item de resumo_saldos_bancos. Regras:
    - cheque especial (marcado ou detectado): nunca;
    - conta ignorada: nunca;
    - cartão de crédito: toda fatura em aberto aparece, mesmo
      se a conta foi marcada como saldo disponível por engano;
      só sai se o dono desmarcou a exibição em Dívidas. Valor
      vem de fatura_do_cartao (saldo do cartão ou limite usado);
      limite sem fatura não vira dívida, fatura paga/zerada
      encerra. Vencimento vem do creditData/fatura fechada;
    - "não é saldo livre" fora de cartão: fatura pelo valor
      absoluto, salvo exibição desmarcada;
    - demais contas: saldo negativo vira dívida pelo absoluto.
    """
    hoje = hoje or date.today()
    saldo = round(float(conta.get("saldo") or 0), 2)
    if conta.get("classe") == "ignorar" or _eh_cheque_especial(conta):
        return None
    vencimento = None
    if _eh_fatura(conta):
        if conta.get("classe") == "nao_livre" and not conta.get(
                "em_dividas", True):
            return None
        valor = conta.get("fatura_valor")
        if valor is None and "fatura_valor" not in conta:
            valor, _fonte = fatura_do_cartao(
                saldo, conta.get("limite"),
                conta.get("limite_disponivel"), conta.get("extras"))
        if not valor or float(valor) <= 0:
            return None
        tipo_automatica, valor = "fatura_cartao", round(
            float(valor), 2)
        vencimento = (conta.get("vencimento_fatura")
                      or (conta.get("extras") or {}).get(
                          "vencimento_fatura"))
    elif conta.get("classe") == "nao_livre":
        if not conta.get("em_dividas", True) or saldo == 0:
            return None
        if conta.get("padrao_por_tipo"):
            # Fora do disponível só por ambiguidade de tipo:
            # não inventar dívida sem o dono classificar.
            return None
        tipo_automatica, valor = "fatura", abs(saldo)
    elif saldo < 0:
        tipo_automatica, valor = "saldo_negativo", abs(saldo)
    else:
        return None
    return {
        "credor": titulo_conta(conta["banco"],
                                       conta["rotulo"])[:80],
        "valor_original": valor,
        "valor_atual": valor,
        "data_negativacao": None,
        "status": "em aberto",
        "parcelas_total": 0, "parcelas_pagas": 0,
        "valor_parcela": 0.0,
        "vencimento": _data_iso_ou_none(vencimento),
        "observacao": "",
        "origem": "automatica",
        "origem_chave": _chave_divida_automatica(conta),
        "banco": conta["banco"], "conta": conta["rotulo"],
        "tipo_automatica": tipo_automatica,
        "oculta": 0,
        "atualizado_em": hoje.isoformat(),
    }


def bancos_sem_fatura_api(saldos=None, classificacoes=None):
    """Bancos conectados sem fatura de cartão lida da API.

    Para a tela declarar por banco em vez de silêncio: banco sem
    nenhuma conta de cartão na sincronização, cartão cuja
    leitura de faturas falhou/não trouxe fatura, ou fatura com
    pagamento mínimo mas sem total. Retorna lista de dicts
    {banco, motivo} sem valores.
    """
    resumo = resumo_saldos_bancos(
        saldos if saldos is not None else carregar_saldos_bancos(),
        classificacoes)
    resultado = []
    for banco in resumo["por_banco"]:
        cartoes = [c for c in banco["contas"] if c.get("eh_cartao")]
        if not cartoes:
            resultado.append({
                "banco": banco["banco"],
                "motivo": "nenhuma conta de cartão veio na "
                          "sincronização deste banco"})
            continue
        for conta in cartoes:
            if conta.get("classe") == "ignorar":
                continue
            status = conta.get("fatura_api_status") or ""
            if status == "erro":
                resultado.append({
                    "banco": banco["banco"],
                    "motivo": f"a leitura de faturas de "
                              f"{conta['rotulo']} falhou na "
                              "última sincronização"})
            elif conta.get("fatura_fonte") == "fatura_sem_total":
                resultado.append({
                    "banco": banco["banco"],
                    "motivo": f"{conta['rotulo']} tem pagamento "
                              "mínimo, mas o total da fatura não "
                              "veio da API"})
            elif status == "sem_fatura" and not conta.get(
                    "fatura_valor"):
                resultado.append({
                    "banco": banco["banco"],
                    "motivo": f"nenhuma fatura fechada de "
                              f"{conta['rotulo']} veio da API; se "
                              "há fatura em aberto, ela só aparece "
                              "pelo saldo do cartão"})
    return resultado


def sincronizar_dividas_automaticas(saldos=None, hoje=None):
    """Cria/atualiza/quita dívidas automáticas a partir dos saldos.

    Chamado após sincronizar os bancos e após mudar a classificação
    de uma conta. Preserva observação e ocultação do dono; valor é
    somente leitura (vem do banco). Retorna contagens.
    """
    hoje = hoje or date.today()
    resumo = resumo_saldos_bancos(
        saldos if saldos is not None else carregar_saldos_bancos())
    existentes, _origem = listar_dividas(incluir_excluidas=True)
    automaticas = [d for d in existentes
                   if d.get("origem") == "automatica"]
    por_chave = {d.get("origem_chave"): d for d in automaticas
                 if d.get("origem_chave")}
    contagens = {"criadas": 0, "atualizadas": 0, "quitadas": 0,
                 "ignoradas": 0}
    for banco in resumo["por_banco"]:
        for conta in banco["contas"]:
            chave = _chave_divida_automatica(conta)
            atual = por_chave.get(chave)
            if atual is None:
                # Chaves antigas: nome de exibição ou original.
                for antiga in (
                        chave_conta(conta["banco"], conta["rotulo"]),
                        chave_conta(
                            conta.get("banco_original") or "",
                            conta["rotulo"])):
                    atual = por_chave.get(antiga)
                    if atual is not None:
                        break
            if atual is None:
                # Último casamento: mesma conta, banco antigo.
                atual = next(
                    (d for d in automaticas
                     if (d.get("conta") or "") == conta["rotulo"]
                     and (d.get("banco") or "") in (
                         conta["banco"],
                         conta.get("banco_original") or "")),
                    None)
            if atual is not None and atual.get("excluido_em"):
                # Dono mandou para a lixeira: não recria por cima.
                contagens["ignoradas"] += 1
                continue
            registro = divida_automatica_da_conta(conta, hoje)
            if registro is None:
                if atual is not None and atual.get("status") != "quitada":
                    encerrada = dict(
                        registro_base_automatica(atual, conta, hoje),
                        status="quitada", valor_atual=0.0)
                    salvar_divida(encerrada, atual["id"])
                    contagens["quitadas"] += 1
                continue
            if atual is None:
                salvar_divida(registro)
                contagens["criadas"] += 1
            else:
                registro["valor_original"] = max(
                    float(atual.get("valor_original") or 0),
                    registro["valor_atual"])
                registro["observacao"] = atual.get("observacao") or ""
                # Ocultação do dono sobrevive à sincronização.
                registro["oculta"] = int(atual.get("oculta") or 0)
                salvar_divida(registro, atual["id"])
                contagens["atualizadas"] += 1
    # Conta que sumiu dos saldos (banco desconectado): a dívida
    # automática dela não fica aberta para sempre.
    chaves_presentes = {
        _chave_divida_automatica(conta)
        for banco in resumo["por_banco"] for conta in banco["contas"]}
    for automatica in automaticas:
        if (automatica.get("origem_chave")
                and automatica["origem_chave"] not in chaves_presentes
                and not automatica.get("excluido_em")
                and automatica.get("status") != "quitada"):
            encerrada = dict(
                registro_base_automatica(
                    automatica,
                    {"banco": automatica.get("banco") or "",
                     "rotulo": automatica.get("conta") or "",
                     "saldo": 0.0, "hash": "", "classe": "ignorar",
                     "motivo": "", "em_dividas": False,
                     "tipo_conta": ""}, hoje),
                status="quitada", valor_atual=0.0)
            salvar_divida(encerrada, automatica["id"])
            contagens["quitadas"] += 1
    if any(contagens.values()):
        registrar_auditoria(
            "dividas_automaticas",
            " ".join(f"{k}={v}" for k, v in contagens.items()))
    return contagens


def registro_base_automatica(atual, conta, hoje):
    """Registro completo para encerrar uma automática existente."""
    return {
        "credor": titulo_conta(conta["banco"],
                                       conta["rotulo"])[:80],
        "valor_original": float(atual.get("valor_original") or 0),
        "valor_atual": float(atual.get("valor_atual") or 0),
        "data_negativacao": atual.get("data_negativacao"),
        "status": atual.get("status") or "em aberto",
        "parcelas_total": int(atual.get("parcelas_total") or 0),
        "parcelas_pagas": int(atual.get("parcelas_pagas") or 0),
        "valor_parcela": float(atual.get("valor_parcela") or 0),
        "vencimento": atual.get("vencimento"),
        "observacao": atual.get("observacao") or "",
        "origem": "automatica",
        "origem_chave": (_chave_divida_automatica(conta)
                         if conta.get("hash")
                         else atual.get("origem_chave")
                         or _chave_divida_automatica(conta)),
        "banco": conta["banco"],
        "conta": atual.get("conta") or conta["rotulo"],
        "tipo_automatica": atual.get("tipo_automatica") or "",
        "oculta": int(atual.get("oculta") or 0),
        "atualizado_em": hoje.isoformat(),
    }


def alterar_oculta_divida(divida, oculta):
    """Oculta/mostra uma dívida automática sem mexer no valor."""
    registro = registro_base_automatica(
        divida,
        {"banco": divida.get("banco") or "",
         "rotulo": divida.get("conta") or ""},
        date.today())
    registro["oculta"] = 1 if oculta else 0
    # Ocultar não é leitura nova do banco: mantém a data da leitura.
    registro["atualizado_em"] = divida.get("atualizado_em")
    salvar_divida(registro, divida["id"])


def salvar_observacao_divida_automatica(divida, observacao):
    """Observação do dono numa automática; valor continua do banco."""
    registro = registro_base_automatica(
        divida,
        {"banco": divida.get("banco") or "",
         "rotulo": divida.get("conta") or ""},
        date.today())
    registro["observacao"] = observacao
    registro["atualizado_em"] = divida.get("atualizado_em")
    salvar_divida(registro, divida["id"])


# --------------------------------------------------------------------------
# Análises de gastos e transferências (estatística descritiva)
# --------------------------------------------------------------------------
# Tudo aqui é cálculo sobre os lançamentos do próprio dono, com premissas
# visíveis na tela. Sem recomendação automática: os números falam.

@lru_cache(maxsize=16384)
def _normalizar_nome(texto):
    texto = unicodedata.normalize("NFKD", str(texto or ""))
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    texto = re.sub(r"[^A-Za-z0-9 ]+", " ", texto).upper()
    return re.sub(r"\s+", " ", texto).strip()


# Padrões comuns nas descrições que o banco devolve para Pix/TED/DOC.
_PADROES_TRANSFERENCIA = [
    (re.compile(r"pix\s+(?:enviado|transferido|pagamento)\s*(?:para|a)?\s*[:\-]?\s*(.+)",
                re.IGNORECASE), "enviado"),
    (re.compile(r"pix\s+recebido\s*(?:de)?\s*[:\-]?\s*(.+)",
                re.IGNORECASE), "recebido"),
    (re.compile(r"transfer[êe]ncia\s+(?:enviada|realizada)\s*(?:para)?\s*[:\-]?\s*(.+)",
                re.IGNORECASE), "enviado"),
    (re.compile(r"transfer[êe]ncia\s+recebida\s*(?:de)?\s*[:\-]?\s*(.+)",
                re.IGNORECASE), "recebido"),
    (re.compile(r"\b(?:ted|doc)\s+(?:enviada|enviado)\s*(?:para)?\s*[:\-]?\s*(.+)",
                re.IGNORECASE), "enviado"),
    (re.compile(r"\b(?:ted|doc)\s+(?:recebida|recebido)\s*(?:de)?\s*[:\-]?\s*(.+)",
                re.IGNORECASE), "recebido"),
]


def extrair_contraparte(descricao):
    """Extrai (nome, direção) de descrição de transferência, ou None.

    Depende do texto que o banco devolve: sem nome na descrição, não há
    como identificar a contraparte.
    """
    texto = str(descricao or "")
    for padrao, direcao in _PADROES_TRANSFERENCIA:
        achado = padrao.search(texto)
        if achado:
            nome = _normalizar_nome(achado.group(1))
            # Corta ruído comum no fim (banco, agência, códigos viram
            # espaços na normalização; nomes muito curtos são ruído).
            if len(nome) >= 3:
                return nome, direcao
    return None


def analisar_transferencias(lancamentos):
    """Agrupa transferências por contraparte normalizada."""
    grupos = {}
    for lanc in sem_transferencias_internas(lancamentos):
        extraido = extrair_contraparte(lanc.get("descricao"))
        if not extraido:
            continue
        nome, direcao = extraido
        grupo = grupos.setdefault(nome, {
            "nome": nome.title(), "enviado": 0.0, "recebido": 0.0,
            "quantidade": 0, "ultima_data": ""})
        valor = float(lanc["valor"])
        # A direção do texto manda; o tipo do lançamento confirma.
        if direcao == "enviado":
            grupo["enviado"] += valor
        else:
            grupo["recebido"] += valor
        grupo["quantidade"] += 1
        grupo["ultima_data"] = max(grupo["ultima_data"],
                                   str(lanc["data"])[:10])
    resultado = sorted(grupos.values(),
                       key=lambda g: g["enviado"] + g["recebido"],
                       reverse=True)
    for grupo in resultado:
        grupo["enviado"] = round(grupo["enviado"], 2)
        grupo["recebido"] = round(grupo["recebido"], 2)
        grupo["liquido"] = round(grupo["recebido"] - grupo["enviado"], 2)
    return resultado


# Transferência entre contas do próprio dono: saída num banco e
# entrada em outro (ou outra conta) não é gasto nem renda. Regra
# conservadora e visível: mesmo valor, datas a no máximo 3 dias, os
# dois lados vindos de banco (origem conhecida), contas diferentes,
# descrição dos dois lados indicando transferência/Pix/TED/DOC e, se
# houver nome de contraparte nos dois, o mesmo nome. Fora disso, não
# marca: é preferível deixar na análise a esconder gasto real. A
# marcação pode ser desfeita na seção Banco/Lançamentos.
_RE_TRANSFERENCIA = re.compile(
    r"pix|transfer[êe]ncia|\bted\b|\bdoc\b", re.IGNORECASE)
JANELA_TRANSFERENCIA_DIAS = 3


def _eh_transferencia_interna(lanc):
    return bool(int(lanc.get("transferencia_interna") or 0))


def sem_transferencias_internas(lancamentos):
    return [l for l in lancamentos if not _eh_transferencia_interna(l)]


def detectar_transferencias_internas(lancamentos):
    """Pares (saída, entrada) candidatos, função pura e testável."""
    candidatos = [l for l in lancamentos
                  if l.get("banco") and not _eh_transferencia_interna(l)
                  and _RE_TRANSFERENCIA.search(str(l.get("descricao") or ""))
                  and l["tipo"] in ("despesa", "receita")]
    saidas = [l for l in candidatos if l["tipo"] == "despesa"]
    entradas = [l for l in candidatos if l["tipo"] == "receita"]
    pares = []
    usadas = set()
    for saida in sorted(saidas, key=lambda l: str(l["data"])):
        melhor = None
        for entrada in entradas:
            if entrada["id"] in usadas:
                continue
            if round(float(entrada["valor"]), 2) != round(
                    float(saida["valor"]), 2):
                continue
            # Contas diferentes: outro banco ou outra conta do mesmo.
            if (saida.get("banco"), saida.get("conta")) == (
                    entrada.get("banco"), entrada.get("conta")):
                continue
            try:
                distancia = abs((date.fromisoformat(str(entrada["data"])[:10])
                                 - date.fromisoformat(
                                     str(saida["data"])[:10])).days)
            except ValueError:
                continue
            if distancia > JANELA_TRANSFERENCIA_DIAS:
                continue
            nome_saida = extrair_contraparte(saida.get("descricao"))
            nome_entrada = extrair_contraparte(entrada.get("descricao"))
            if (nome_saida and nome_entrada
                    and nome_saida[0] != nome_entrada[0]):
                continue
            if melhor is None or distancia < melhor[0]:
                melhor = (distancia, entrada)
        if melhor:
            usadas.add(melhor[1]["id"])
            pares.append((saida, melhor[1]))
    return pares


def aplicar_transferencias_internas(lancamentos=None):
    """Detecta e marca os pares ainda não marcados. Retorna quantos."""
    if lancamentos is None:
        lancamentos = listar_lancamentos()
    pares = detectar_transferencias_internas(lancamentos)
    for saida, entrada in pares:
        base = "|".join(sorted(str(l.get("origem_id") or l["id"])
                               for l in (saida, entrada)))
        grupo = "interna:" + hashlib.sha256(
            base.encode("utf-8")).hexdigest()[:32]
        marcar_transferencia_interna([saida["id"], entrada["id"]], grupo)
    return len(pares)


def analisar_gastos(lancamentos, ano, mes, hoje=None):
    """Resumo descritivo dos gastos do mês (função pura, testável)."""
    hoje = hoje or date.today()
    despesas = [l for l in sem_transferencias_internas(lancamentos)
                if l["tipo"] == "despesa"]
    do_periodo = [l for l in despesas
                  if str(l["data"])[:7] == f"{ano:04d}-{mes:02d}"]
    total = round(sum(float(l["valor"]) for l in do_periodo), 2)

    por_categoria = defaultdict(float)
    por_descricao = defaultdict(float)
    for lanc in do_periodo:
        por_categoria[lanc["categoria"]] += float(lanc["valor"])
        por_descricao[_normalizar_nome(lanc["descricao"]).title()
                      or "Sem descrição"] += float(lanc["valor"])
    categorias = sorted(
        ({"nome": n, "valor": round(v, 2),
          "percentual": (v / total if total else 0.0)}
         for n, v in por_categoria.items()),
        key=lambda c: c["valor"], reverse=True)
    descricoes = sorted(
        ({"nome": n, "valor": round(v, 2),
          "percentual": (v / total if total else 0.0)}
         for n, v in por_descricao.items()),
        key=lambda c: c["valor"], reverse=True)[:10]
    maiores = sorted(do_periodo, key=lambda l: float(l["valor"]),
                     reverse=True)[:5]

    # Evolução: mês atual e 5 anteriores.
    evolucao = []
    ano_i, mes_i = ano, mes
    for _ in range(6):
        prefixo = f"{ano_i:04d}-{mes_i:02d}"
        valor_mes = round(sum(float(l["valor"]) for l in despesas
                              if str(l["data"])[:7] == prefixo), 2)
        evolucao.append({"ano": ano_i, "mes": mes_i,
                         "rotulo": f"{MESES_PT[mes_i-1][:3]}/{str(ano_i)[2:]}",
                         "valor": valor_mes})
        mes_i -= 1
        if mes_i == 0:
            ano_i, mes_i = ano_i - 1, 12
    evolucao.reverse()

    # Comparação com a média dos até 3 meses anteriores com gasto.
    anteriores = [e["valor"] for e in evolucao[:-1] if e["valor"] > 0][-3:]
    media_anterior = (round(sum(anteriores) / len(anteriores), 2)
                      if anteriores else None)
    variacao = (round((total - media_anterior) / media_anterior, 4)
                if media_anterior else None)

    # Projeção pelo ritmo: só faz sentido no mês corrente.
    projecao_ritmo = None
    if (ano, mes) == (hoje.year, hoje.month) and hoje.day > 0:
        dias_no_mes = calendar.monthrange(ano, mes)[1]
        projecao_ritmo = round(total / hoje.day * dias_no_mes, 2)

    # Maior categoria discricionária e economia hipotética de 10%/20%.
    discricionaria = next((c for c in categorias
                           if c["nome"] in CATEGORIAS_DISCRICIONARIAS), None)
    economias = []
    if discricionaria:
        for percentual in (0.10, 0.20):
            economias.append({
                "categoria": discricionaria["nome"],
                "percentual": percentual,
                "valor_mes": round(discricionaria["valor"] * percentual, 2),
                "valor_ano": round(discricionaria["valor"] * percentual * 12,
                                   2)})
    return {"total": total, "categorias": categorias,
            "descricoes": descricoes, "maiores": maiores,
            "evolucao": evolucao, "media_anterior": media_anterior,
            "variacao": variacao, "projecao_ritmo": projecao_ritmo,
            "economias": economias,
            "quantidade": len(do_periodo)}


# --------------------------------------------------------------------------
# Análise histórica (funções puras, testáveis)
# --------------------------------------------------------------------------
# Período livre (mês/trimestre/ano/tudo/personalizado), evolução mês
# a mês, comparação com o período anterior de mesmo tamanho, pessoas
# de Pix/TED e recorrências detectadas. Tudo só sobre lançamentos
# reais importados/lançados; transferência entre contas próprias fica
# fora, como no resto da análise.

def _data_lanc(lanc):
    try:
        return date.fromisoformat(str(lanc.get("data"))[:10])
    except ValueError:
        return None


def cobertura_dados(lancamentos):
    """Primeira e última data com lançamento (período coberto)."""
    datas = [d for d in (_data_lanc(l) for l in lancamentos) if d]
    if not datas:
        return None
    return min(datas), max(datas)


def periodo_analise(opcao, ano, mes, lancamentos, hoje=None,
                    personalizado=None):
    """Resolve o seletor para (inicio, fim, rotulo). Fim inclusivo."""
    hoje = hoje or date.today()
    if opcao == "Mês":
        inicio = date(ano, mes, 1)
        fim = date(ano, mes, calendar.monthrange(ano, mes)[1])
        return inicio, fim, f"{MESES_PT[mes-1]} de {ano}"
    if opcao == "Trimestre":
        mes_inicio = ((mes - 1) // 3) * 3 + 1
        inicio = date(ano, mes_inicio, 1)
        mes_fim = mes_inicio + 2
        fim = date(ano, mes_fim, calendar.monthrange(ano, mes_fim)[1])
        return inicio, fim, f"{(mes-1)//3+1}º trimestre de {ano}"
    if opcao == "Ano":
        return date(ano, 1, 1), date(ano, 12, 31), f"Ano de {ano}"
    if opcao == "Tudo":
        cobertura = cobertura_dados(lancamentos)
        if not cobertura:
            return hoje, hoje, "Sem dados"
        return cobertura[0], cobertura[1], "Todo o histórico"
    if opcao == "Personalizado" and personalizado:
        inicio, fim = personalizado
        if inicio > fim:
            inicio, fim = fim, inicio
        return (inicio, fim,
                f"{inicio.strftime('%d/%m/%Y')} a "
                f"{fim.strftime('%d/%m/%Y')}")
    return periodo_analise("Mês", ano, mes, lancamentos, hoje)


def no_periodo(lancamentos, inicio, fim):
    resultado = []
    for lanc in sem_transferencias_internas(lancamentos):
        data = _data_lanc(lanc)
        if data and inicio <= data <= fim:
            resultado.append(lanc)
    return resultado


def _totais(lancamentos):
    entradas = sum(float(l["valor"]) for l in lancamentos
                   if l["tipo"] == "receita")
    saidas = sum(float(l["valor"]) for l in lancamentos
                 if l["tipo"] == "despesa")
    investido = sum(float(l["valor"]) for l in lancamentos
                    if l["tipo"] == "investimento")
    return {"entradas": round(entradas, 2), "saidas": round(saidas, 2),
            "investido": round(investido, 2),
            "saldo": round(entradas - saidas, 2),
            "quantidade": len(lancamentos)}


def detectar_assinaturas(lancamentos, minimo_meses=2):
    chave = ("assinaturas", _fingerprint_lancamentos(lancamentos),
             minimo_meses)
    return _memo(chave, lambda: _detectar_assinaturas_sem_memo(
        lancamentos, minimo_meses))


def gastos_pequenos_recorrentes(lancamentos, ano, mes, teto=50.0):
    chave = ("pequenos", _fingerprint_lancamentos(lancamentos),
             ano, mes, teto)
    return _memo(chave, lambda: _gastos_pequenos_sem_memo(
        lancamentos, ano, mes, teto))


def resumo_semanal(lancamentos, hoje=None):
    chave = ("semanal", _fingerprint_lancamentos(lancamentos),
             str(hoje or date.today()))
    return _memo(chave, lambda: _resumo_semanal_sem_memo(
        lancamentos, hoje))


def detectar_recorrencias(lancamentos, inicio, fim, minimo=3):
    chave = ("recorrencias", _fingerprint_lancamentos(lancamentos),
             str(inicio), str(fim), minimo)
    return _memo(chave, lambda: _detectar_recorrencias_sem_memo(
        lancamentos, inicio, fim, minimo))


def analisar_historico(lancamentos, inicio, fim, config=None,
                       hoje=None):
    """Totais do período, evolução mês a mês, categorias, maiores
    gastos e comparação com o período anterior de mesmo tamanho."""
    do_periodo = no_periodo(lancamentos, inicio, fim)
    totais = _totais(do_periodo)
    dias = (fim - inicio).days + 1
    anterior_fim = inicio - timedelta(days=1)
    anterior_inicio = anterior_fim - timedelta(days=dias - 1)
    anterior = _totais(no_periodo(lancamentos, anterior_inicio,
                                  anterior_fim))
    # Evolução: todos os meses do período (teto de 60 para gráfico).
    # Mês futuro (e o que ainda falta entrar no mês atual) recebe
    # o salário projetado da configuração, descontando receita
    # futura já lançada para não contar duas vezes. Sem líquido
    # configurado, entradas_projetadas fica 0 e a tela marca
    # "entradas não configuradas" em vez de R$ 0,00 como verdade.
    hoje = hoje or date.today()
    config = config if config is not None else carregar_config()
    evolucao = []
    ano_i, mes_i = inicio.year, inicio.month
    while (ano_i, mes_i) <= (fim.year, fim.month) \
            and len(evolucao) < 60:
        prefixo = f"{ano_i:04d}-{mes_i:02d}"
        do_mes = [l for l in do_periodo
                  if str(l["data"])[:7] == prefixo]
        t = _totais(do_mes)
        status_mes = status_entradas_config(config, ano_i, mes_i)
        projetadas = 0.0
        if (ano_i, mes_i) > (hoje.year, hoje.month):
            projetadas = max(
                0.0, round(status_mes["liquido"]
                           - t["entradas"], 2))
        elif (ano_i, mes_i) == (hoje.year, hoje.month):
            dia_adiant = min(
                max(int(config.get("dia_adiantamento") or 15), 1),
                calendar.monthrange(ano_i, mes_i)[1])
            futuras = []
            if date(ano_i, mes_i, dia_adiant) > hoje:
                futuras.append(status_mes["adiantamento"])
            if ultimo_dia_util(ano_i, mes_i) > hoje:
                futuras.append(max(status_mes["salario"], 0.0))
            ja_lancadas = sum(
                float(l["valor"]) for l in do_mes
                if l["tipo"] == "receita"
                and (_data_lanc(l) or hoje) > hoje)
            projetadas = max(
                0.0, round(sum(futuras) - ja_lancadas, 2))
        entradas_total = round(t["entradas"] + projetadas, 2)
        evolucao.append({
            "ano": ano_i, "mes": mes_i,
            "rotulo": f"{MESES_PT[mes_i-1][:3]}/{str(ano_i)[2:]}",
            "entradas": entradas_total,
            "entradas_reais": t["entradas"],
            "entradas_projetadas": round(projetadas, 2),
            "entradas_configuradas":
                status_mes["entradas_configuradas"],
            "futuro": (ano_i, mes_i) >= (hoje.year, hoje.month),
            "saidas": t["saidas"],
            "saldo": round(entradas_total - t["saidas"], 2)})
        mes_i += 1
        if mes_i == 13:
            ano_i, mes_i = ano_i + 1, 1
    por_categoria = defaultdict(float)
    qtd_categoria = defaultdict(int)
    for lanc in do_periodo:
        if lanc["tipo"] == "despesa":
            por_categoria[lanc["categoria"]] += float(lanc["valor"])
            qtd_categoria[lanc["categoria"]] += 1
    total_saidas = totais["saidas"]
    categorias = sorted(
        ({"nome": n, "valor": round(v, 2),
          "quantidade": qtd_categoria[n],
          "percentual": (v / total_saidas if total_saidas else 0.0)}
         for n, v in por_categoria.items()),
        key=lambda c: c["valor"], reverse=True)
    maiores = sorted((l for l in do_periodo if l["tipo"] == "despesa"),
                     key=lambda l: float(l["valor"]), reverse=True)[:10]
    variacao = {}
    for chave in ("entradas", "saidas"):
        base = anterior[chave]
        variacao[chave] = (round((totais[chave] - base) / base, 4)
                           if base else None)
    return {"totais": totais, "anterior": anterior,
            "anterior_inicio": anterior_inicio,
            "anterior_fim": anterior_fim, "variacao": variacao,
            "evolucao": evolucao, "categorias": categorias,
            "maiores": maiores, "do_periodo": do_periodo}


def pessoas_periodo(lancamentos, inicio, fim, busca=""):
    """Ranking por pessoa (Pix/TED) no período: enviado, recebido,
    líquido, quantidade e última data. Busca por nome sem acento."""
    grupos = {}
    for lanc in no_periodo(lancamentos, inicio, fim):
        extraido = extrair_contraparte(lanc.get("descricao"))
        if not extraido:
            continue
        nome, direcao = extraido
        grupo = grupos.setdefault(nome, {
            "nome": nome.title(), "chave": nome, "enviado": 0.0,
            "recebido": 0.0, "quantidade": 0, "ultima_data": ""})
        if direcao == "enviado":
            grupo["enviado"] += float(lanc["valor"])
        else:
            grupo["recebido"] += float(lanc["valor"])
        grupo["quantidade"] += 1
        grupo["ultima_data"] = max(grupo["ultima_data"],
                                   str(lanc["data"])[:10])
    resultado = list(grupos.values())
    if busca.strip():
        termo = _sem_acento(busca)
        resultado = [g for g in resultado
                     if termo in _sem_acento(g["nome"])]
    for grupo in resultado:
        grupo["enviado"] = round(grupo["enviado"], 2)
        grupo["recebido"] = round(grupo["recebido"], 2)
        grupo["liquido"] = round(grupo["recebido"] - grupo["enviado"], 2)
    return sorted(resultado,
                  key=lambda g: g["enviado"] + g["recebido"],
                  reverse=True)


def _mediana(valores):
    ordenados = sorted(valores)
    meio = len(ordenados) // 2
    if len(ordenados) % 2:
        return ordenados[meio]
    return (ordenados[meio - 1] + ordenados[meio]) / 2


def detectar_recorrencias(lancamentos, inicio, fim, minimo=3):
    """Repetições para a mesma pessoa ou mesma descrição no período.

    Recorrência = pelo menos `minimo` ocorrências. Frequência pela
    mediana dos intervalos; próxima esperada = última + mediana
    (premissa declarada na tela, não é promessa)."""
    grupos = {}
    for lanc in no_periodo(lancamentos, inicio, fim):
        if lanc["tipo"] not in ("despesa", "receita"):
            continue
        extraido = extrair_contraparte(lanc.get("descricao"))
        if extraido:
            chave = ("pessoa", extraido[0], extraido[1])
            rotulo = extraido[0].title()
            tipo_rotulo = ("Pix/transferência enviada"
                           if extraido[1] == "enviado"
                           else "Pix/transferência recebida")
        else:
            chave_desc = _normalizar_nome(
                mascarar_documentos(lanc["descricao"]))
            if not chave_desc:
                continue
            chave = ("descricao", chave_desc, lanc["tipo"])
            rotulo = mascarar_documentos(lanc["descricao"])
            tipo_rotulo = ("Assinatura/pagamento repetido"
                           if lanc["tipo"] == "despesa"
                           else "Recebimento repetido")
        grupo = grupos.setdefault(chave, {
            "chave": chave, "rotulo": rotulo, "tipo_rotulo": tipo_rotulo,
            "categoria": lanc["categoria"], "itens": []})
        grupo["itens"].append(lanc)
    resultado = []
    for grupo in grupos.values():
        itens = sorted(grupo["itens"], key=lambda l: str(l["data"]))
        if len(itens) < minimo:
            continue
        datas = [d for d in (_data_lanc(l) for l in itens) if d]
        intervalos = [(b - a).days for a, b in zip(datas, datas[1:])
                      if (b - a).days > 0]
        if not intervalos:
            continue
        intervalo_mediano = _mediana(intervalos)
        valores = [float(l["valor"]) for l in itens]
        ultima = datas[-1]
        if intervalo_mediano <= 2:
            frequencia = "quase todo dia"
        elif intervalo_mediano <= 9:
            frequencia = "semanal"
        elif intervalo_mediano <= 18:
            frequencia = "quinzenal"
        elif intervalo_mediano <= 45:
            frequencia = "mensal"
        elif intervalo_mediano <= 100:
            frequencia = "trimestral"
        else:
            frequencia = f"a cada ~{round(intervalo_mediano)} dias"
        resultado.append({
            "chave": grupo["chave"], "rotulo": grupo["rotulo"],
            "tipo_rotulo": grupo["tipo_rotulo"],
            "categoria": grupo["categoria"],
            "ocorrencias": len(itens),
            "valor_tipico": round(_mediana(valores), 2),
            "total": round(sum(valores), 2),
            "ultima_data": ultima.isoformat(),
            "intervalo_mediano_dias": intervalo_mediano,
            "frequencia": frequencia,
            "proxima_esperada": (ultima + timedelta(
                days=round(intervalo_mediano))).isoformat(),
            "ids": [l["id"] for l in itens],
        })
    return sorted(resultado, key=lambda r: r["total"], reverse=True)


# ---- Destinos recorrentes em destaque (o que dá para economizar) ----
# Ranking por impacto anual projetado, não só frequência: pessoa,
# estabelecimento, assinatura ou descrição repetida. Essencial
# versus cortável é marcação do dono (nunca presumido); parar ou
# reduzir também, com acompanhamento posterior sem inventar
# economia: compara a média mensal depois da marcação com a base
# registrada quando ele marcou.

CLASSES_DESTINO = {
    "a_classificar": "A classificar",
    "cortavel": "Consumo cortável",
    "essencial": "Essencial",
}
METAS_DESTINO = {
    "": "Sem meta",
    "parar": "Quero parar",
    "reduzir": "Quero reduzir",
}
_DESTINOS_CACHE = {"dados": None, "origem": None}
# Pagamento de fatura não é destino de consumo: as compras do
# cartão já contam nos destinos delas; contar a fatura junto
# duplicaria o gasto na hora de decidir o que cortar.
_RE_PAGAMENTO_FATURA = re.compile(
    r"pagamento.*fatura|fatura.*cart[aã]o|pagto.*fatura",
    re.IGNORECASE)
_TOKENS_RUIDO_DESTINO = {
    "PARCELA", "PARC", "COMPRA", "DEBITO", "CREDITO", "CARTAO",
    "PIX", "ENVIADO", "TRANSFERENCIA", "PAGAMENTO", "PGTO",
}


def chave_destino(lanc):
    """(chave, rótulo, tipo) do destino de uma despesa, ou None."""
    if lanc.get("tipo") != "despesa":
        return None
    descricao = mascarar_documentos(str(lanc.get("descricao") or ""))
    if _RE_PAGAMENTO_FATURA.search(descricao):
        return None
    extraido = extrair_contraparte(descricao)
    if extraido and extraido[1] == "enviado":
        return (f"pessoa:{extraido[0]}", extraido[0].title(),
                "Pessoa (Pix/transferência)")
    tokens = [t for t in _normalizar_nome(descricao).split()
              if not t.isdigit() and t not in _TOKENS_RUIDO_DESTINO]
    chave_desc = " ".join(tokens)
    if len(chave_desc) < 3:
        return None
    categoria = str(lanc.get("categoria") or "")
    tipo = ("Assinatura" if categoria == "Assinaturas"
            else "Estabelecimento/descrição repetida")
    return (f"descricao:{chave_desc}", descricao.strip()[:60], tipo)


def validar_marcacoes_destinos(bruta):
    """Valida/normaliza marcações de destinos. ValueError se ruim."""
    if bruta is None:
        return {}
    if not isinstance(bruta, dict):
        raise ValueError("marcações inválidas")
    destinos = bruta.get("destinos", bruta)
    if not isinstance(destinos, dict) or len(destinos) > 500:
        raise ValueError("marcações inválidas")
    resultado = {}
    for chave, entrada in destinos.items():
        if not isinstance(entrada, dict):
            continue
        chave_limpa = _texto_seguro(chave, 160)
        if not chave_limpa:
            continue
        classe = entrada.get("classe")
        if classe not in CLASSES_DESTINO:
            classe = "a_classificar"
        meta = entrada.get("meta") or ""
        if meta not in METAS_DESTINO:
            meta = ""
        marcado_em = _data_iso_ou_none(entrada.get("marcado_em"))
        resultado[chave_limpa] = {
            "classe": classe, "meta": meta,
            "marcado_em": marcado_em if meta else None,
            "base_mensal": _valor_opcional(
                entrada.get("base_mensal")),
            "rotulo": mascarar_documentos(
                _texto_seguro(entrada.get("rotulo"), 60)),
        }
    return resultado


def carregar_marcacoes_destinos(forcar=False):
    """Retorna (mapa chave->marcação, origem). Nunca derruba."""
    if _DESTINOS_CACHE["dados"] is not None and not forcar:
        return _DESTINOS_CACHE["dados"], _DESTINOS_CACHE["origem"]
    dados, origem = None, "local"
    if USA_SUPABASE:
        try:
            linhas = _supabase_request(
                "GET", "configuracao?select=valor"
                       "&chave=eq.destinos_recorrentes&limit=1")
            if linhas:
                dados = validar_marcacoes_destinos(
                    json.loads(linhas[0]["valor"]))
                origem = "supabase"
        except Exception:
            dados = None
    if dados is None:
        try:
            conn = conectar()
            linha = conn.execute(
                "SELECT valor FROM meta"
                " WHERE chave = 'destinos_recorrentes'").fetchone()
            conn.close()
            if linha:
                dados = validar_marcacoes_destinos(
                    json.loads(linha[0]))
                origem = ("local-fallback" if USA_SUPABASE
                          else "local")
        except (sqlite3.Error, ValueError, TypeError):
            dados = None
    if dados is None:
        dados = {}
        origem = "local-fallback" if USA_SUPABASE else "local"
    _DESTINOS_CACHE.update(dados=dados, origem=origem)
    return dados, origem


def salvar_marcacao_destino(chave, classe="a_classificar", meta="",
                            rotulo="", base_mensal=0.0, hoje=None):
    """Grava classe/meta de um destino. Retorna onde gravou.

    A base mensal (média do destino quando a meta foi marcada)
    só é registrada ao marcar parar/reduzir: é contra ela que o
    acompanhamento compara depois, sem reescrever o passado.
    """
    hoje = hoje or date.today()
    dados, _origem = carregar_marcacoes_destinos()
    dados = dict(dados)
    anterior = dados.get(chave) or {}
    marcado_em = anterior.get("marcado_em")
    base = float(anterior.get("base_mensal") or 0)
    if meta and (not anterior.get("meta")
                 or anterior.get("meta") != meta):
        marcado_em = hoje.isoformat()
        base = round(float(base_mensal or 0), 2)
    if not meta:
        marcado_em, base = None, 0.0
    dados[chave] = {
        "classe": classe if classe in CLASSES_DESTINO
        else "a_classificar",
        "meta": meta if meta in METAS_DESTINO else "",
        "marcado_em": marcado_em, "base_mensal": base,
        "rotulo": rotulo or anterior.get("rotulo") or "",
    }
    dados = validar_marcacoes_destinos({"destinos": dados})
    texto = json.dumps({"versao": 1, "destinos": dados},
                       ensure_ascii=False)
    onde = "local"
    if USA_SUPABASE:
        try:
            _supabase_request(
                "POST", "configuracao",
                {"chave": "destinos_recorrentes", "valor": texto},
                prefer="resolution=merge-duplicates,return=minimal")
            onde = "supabase"
        except Exception:
            onde = "local-fallback"
    conn = conectar()
    conn.execute(
        "INSERT INTO meta (chave, valor)"
        " VALUES ('destinos_recorrentes', ?)"
        " ON CONFLICT(chave) DO UPDATE SET valor = excluded.valor",
        (texto,))
    conn.commit()
    conn.close()
    _DESTINOS_CACHE.update(dados=dados, origem=onde)
    registrar_auditoria("destino_recorrente",
                        f"classe={classe} meta={meta or '-'}")
    return onde


def destinos_recorrentes(lancamentos, inicio, fim, marcacoes=None,
                         hoje=None, minimo=3):
    """Ranking de destinos recorrentes pelo total real.

    Só valores lançados no período: total, ocorrências e
    última data. Nenhuma projeção de economia.
    """
    hoje = hoje or date.today()
    marcacoes = marcacoes or {}
    dias = max((fim - inicio).days + 1, 1)
    meio = inicio + timedelta(days=dias // 2)
    grupos = {}
    for lanc in sem_transferencias_internas(lancamentos):
        data_lanc = _data_lanc(lanc)
        if not data_lanc or not (inicio <= data_lanc <= fim):
            continue
        destino = chave_destino(lanc)
        if destino is None:
            continue
        chave, rotulo, tipo = destino
        grupo = grupos.setdefault(chave, {
            "chave": chave, "rotulo": rotulo, "tipo": tipo,
            "categoria": str(lanc.get("categoria") or ""),
            "itens": []})
        grupo["itens"].append(lanc)
    resultado = []
    for grupo in grupos.values():
        itens = sorted(grupo["itens"], key=lambda l: str(l["data"]))
        if len(itens) < minimo:
            continue
        datas = [d for d in (_data_lanc(l) for l in itens) if d]
        if len(datas) < minimo:
            continue
        valores = [float(l["valor"]) for l in itens]
        total = round(sum(valores), 2)
        mensal = round(total / max(len({str(l["data"])[:7]
                                        for l in itens}), 1), 2)
        total_mes = round(sum(
            float(l["valor"]) for l in itens
            if str(l["data"])[:7] == f"{hoje.year:04d}-{hoje.month:02d}"),
            2)
        intervalos = [(b - a).days
                      for a, b in zip(datas, datas[1:])
                      if (b - a).days > 0]
        intervalo = _mediana(intervalos) if intervalos else None
        if intervalo is None:
            frequencia = "irregular"
        elif intervalo <= 2:
            frequencia = "quase todo dia"
        elif intervalo <= 9:
            frequencia = "semanal"
        elif intervalo <= 18:
            frequencia = "quinzenal"
        elif intervalo <= 45:
            frequencia = "mensal"
        elif intervalo <= 100:
            frequencia = "trimestral"
        else:
            frequencia = f"a cada ~{round(intervalo)} dias"
        metade1 = sum(float(l["valor"]) for l in itens
                      if _data_lanc(l) < meio)
        metade2 = total - metade1
        dias1 = max((meio - inicio).days, 1)
        dias2 = max(dias - dias1, 1)
        ritmo1, ritmo2 = metade1 / dias1, metade2 / dias2
        if ritmo1 <= 0:
            tendencia = "subindo" if ritmo2 > 0 else "estável"
            variacao = None
        else:
            variacao = ritmo2 / ritmo1 - 1
            tendencia = ("subindo" if variacao > 0.15
                         else "caindo" if variacao < -0.15
                         else "estável")
        marcacao = marcacoes.get(grupo["chave"]) or {}
        resultado.append({
            "chave": grupo["chave"], "rotulo": grupo["rotulo"],
            "tipo": grupo["tipo"], "categoria": grupo["categoria"],
            "ocorrencias": len(itens),
            "meses_ativos": len({str(l["data"])[:7]
                                 for l in itens}),
            "valor_tipico": round(_mediana(valores), 2),
            "total_periodo": total, "total_mes": total_mes,
            "custo_mensal": mensal,
            "frequencia": frequencia,
            "intervalo_mediano_dias": intervalo,
            "primeira_data": datas[0].isoformat(),
            "ultima_data": datas[-1].isoformat(),
            "tendencia": tendencia,
            "variacao_tendencia": (round(variacao, 4)
                                   if variacao is not None
                                   else None),
            "classe": marcacao.get("classe", "a_classificar"),
            "meta": marcacao.get("meta", ""),
            "marcado_em": marcacao.get("marcado_em"),
            "base_mensal": float(marcacao.get("base_mensal") or 0),
            "ids": [l["id"] for l in itens],
        })
    return sorted(resultado,
                  key=lambda d: d["total_periodo"], reverse=True)


def acompanhamento_destino(chave, marcacao, lancamentos, hoje=None):
    """Gasto depois de marcar parar/reduzir, sem inventar economia.

    Compara a média mensal desde a marcação com a base mensal
    registrada ao marcar. Menos de 30 dias depois, declara que
    ainda não dá para concluir.
    """
    hoje = hoje or date.today()
    marcacao = marcacao or {}
    marcado = _data_iso_ou_none(marcacao.get("marcado_em"))
    if not marcacao.get("meta") or not marcado:
        return None
    inicio = date.fromisoformat(marcado)
    dias = max((hoje - inicio).days, 0)
    depois = [l for l in sem_transferencias_internas(lancamentos)
              if (chave_destino(l) or (None,))[0] == chave
              and _data_lanc(l) and inicio < _data_lanc(l) <= hoje]
    total_depois = round(sum(float(l["valor"]) for l in depois), 2)
    base = float(marcacao.get("base_mensal") or 0)
    media_depois = (round(total_depois * 30.44 / dias, 2)
                    if dias > 0 else 0.0)
    if dias < 30:
        status = "cedo"
    elif base <= 0:
        status = "sem_base"
    elif media_depois < base * 0.9:
        status = "caiu"
    elif media_depois > base * 1.1:
        status = "subiu"
    else:
        status = "igual"
    return {
        "meta": marcacao["meta"], "marcado_em": marcado,
        "dias": dias, "ocorrencias_depois": len(depois),
        "total_depois": total_depois,
        "media_mensal_depois": media_depois,
        "base_mensal": round(base, 2),
        "diferenca_mensal": round(media_depois - base, 2),
        "status": status,
    }


def filtrar_drilldown(lancamentos, filtro, inicio, fim):
    """Lançamentos de um clique: categoria, pessoa, recorrência,
    mês ou descrição. Retorna lista ordenada da mais recente."""
    # Drill de mês também respeita o período escolhido: em
    # Personalizado parcial, o histórico é a interseção, para o
    # total fechar com o item clicado.
    do_periodo = no_periodo(lancamentos, inicio, fim)
    tipo = filtro.get("tipo")
    if tipo == "categoria":
        selecionados = [l for l in do_periodo
                        if l["categoria"] == filtro["valor"]
                        and l["tipo"] == "despesa"]
    elif tipo == "pessoa":
        selecionados = []
        for lanc in do_periodo:
            extraido = extrair_contraparte(lanc.get("descricao"))
            if extraido and extraido[0] == filtro["valor"]:
                selecionados.append(lanc)
    elif tipo in ("recorrencia", "destino"):
        ids = set(filtro.get("ids") or [])
        selecionados = [l for l in do_periodo if l["id"] in ids]
    elif tipo == "mes":
        prefixo = f"{filtro['ano']:04d}-{filtro['mes']:02d}"
        selecionados = [l for l in do_periodo
                        if str(l["data"])[:7] == prefixo]
    elif tipo == "descricao":
        selecionados = [l for l in do_periodo
                        if _normalizar_nome(mascarar_documentos(
                            l["descricao"])) == filtro["valor"]]
    else:
        selecionados = list(do_periodo)
    return sorted(selecionados, key=lambda l: str(l["data"]),
                  reverse=True)


# --------------------------------------------------------------------------
# Projeção 2027 (função pura, testável)
# --------------------------------------------------------------------------

def projecao_2027(lancamentos=None):
    config = carregar_config()
    ativas = _recorrentes_efetivas(config, lancamentos)
    recorrentes = sum(r["valor"] for r in ativas
                      if r["tipo"] in ("despesa", "investimento"))
    recorrentes_receita = sum(r["valor"] for r in ativas
                              if r["tipo"] == "receita")
    pontuais = {}
    for pontual in config["pontuais"]:
        ano, mes = int(pontual["data"][:4]), int(pontual["data"][5:7])
        if ano == 2027:
            pontuais[mes] = pontuais.get(mes, 0.0) + pontual["valor"]
    linhas = []
    acumulado = 0.0
    tesouro_acumulado = 0.0
    for mes in range(1, 13):
        receita = liquido_do_mes(2027, mes) + recorrentes_receita
        pontual = pontuais.get(mes, 0.0)
        tesouro = (config["tesouro_mensal"]
                   if config["tesouro_inicio"]
                   and f"2027-{mes:02d}" >= config["tesouro_inicio"]
                   else 0.0)
        resultado = receita - recorrentes - pontual - tesouro
        acumulado += resultado
        tesouro_acumulado += tesouro
        linhas.append({
            "Mês": MESES_PT[mes - 1].capitalize(),
            "Receita": receita,
            "Recorrentes": -recorrentes,
            "Pontuais": -pontual,
            "Tesouro Direto": -tesouro,
            "Resultado": resultado,
            "Acumulado": acumulado,
            "Tesouro acumulado": tesouro_acumulado,
        })
    return linhas

# --------------------------------------------------------------------------
# Dois bolsos: adiantamento e salário
# --------------------------------------------------------------------------
# Regra do dono: o saldo é interpretado de duas formas. O
# adiantamento (valor e dia na configuração, padrão dia 15) cobre
# os vencimentos do dia do adiantamento até o dia de corte
# (padrão 20). O salário mensal (líquido menos adiantamento, no
# último dia útil) cobre os vencimentos depois do corte E os do
# começo do mês seguinte, até a véspera do próximo adiantamento:
# aluguel que vence dia 05 é pago pelo salário do mês anterior,
# então a segunda quinzena de janeiro desconta o aluguel de
# 05/02 e fevereiro não conta o mesmo aluguel de novo. Cada
# vencimento pertence a um ciclo só (o mês da entrada que o
# paga), sem dupla contagem entre meses e sem misturar com o
# saldo livre bancário (disponível menos reservas).

ROTULOS_BOLSO = {"adiantamento": "Bolso Adiantamento",
                 "salario": "Bolso Salário"}


def feriados_nacionais(ano):
    """Feriados nacionais fixos e móveis (Páscoa pelo computus).

    Não inclui feriados estaduais/municipais nem pontos
    facultativos: o último dia útil é aproximação declarada.
    """
    # Computus gregoriano (domingo de Páscoa).
    a, b, c = ano % 19, ano // 100, ano % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    mes_pascoa = (h + l - 7 * m + 114) // 31
    dia_pascoa = ((h + l - 7 * m + 114) % 31) + 1
    pascoa = date(ano, mes_pascoa, dia_pascoa)
    feriados = {
        date(ano, 1, 1),    # Confraternização Universal
        date(ano, 4, 21),   # Tiradentes
        date(ano, 5, 1),    # Dia do Trabalho
        date(ano, 9, 7),    # Independência
        date(ano, 10, 12),  # Nossa Senhora Aparecida
        date(ano, 11, 2),   # Finados
        date(ano, 11, 15),  # Proclamação da República
        date(ano, 11, 20),  # Consciência Negra (nacional)
        date(ano, 12, 25),  # Natal
        pascoa - timedelta(days=48),  # segunda de Carnaval
        pascoa - timedelta(days=47),  # terça de Carnaval
        pascoa - timedelta(days=2),   # Sexta-feira Santa
        pascoa + timedelta(days=60),  # Corpus Christi
    }
    return feriados


def ultimo_dia_util(ano, mes):
    """Último dia útil do mês (seg-sex, sem feriado nacional)."""
    dia = date(ano, mes, calendar.monthrange(ano, mes)[1])
    feriados = feriados_nacionais(ano)
    while dia.weekday() >= 5 or dia in feriados:
        dia -= timedelta(days=1)
    return dia


def bolso_da_data(data_ou_dia, corte=20, dia_adiantamento=15):
    """Bolso que paga um vencimento, pela fronteira do dono.

    Dia 1 até a véspera do adiantamento: salário do mês anterior.
    Do dia do adiantamento até o corte: adiantamento. Depois do
    corte: salário do próprio mês.
    """
    if isinstance(data_ou_dia, (date, datetime)):
        dia = data_ou_dia.day
    else:
        texto = str(data_ou_dia or "")
        try:
            dia = date.fromisoformat(texto[:10]).day
        except ValueError:
            dia = int(data_ou_dia)
    if dia < int(dia_adiantamento):
        return "salario"
    return "adiantamento" if dia <= int(corte) else "salario"


def _ciclo_do_vencimento(quando, dia_adiantamento=15, corte=20):
    """(ano, mês, bolso) do ciclo que paga este vencimento.

    Vencimento antes do dia do adiantamento pertence ao salário
    do mês anterior; os demais, ao ciclo do próprio mês.
    """
    if quando.day < int(dia_adiantamento):
        ano, mes = _mes_anterior(quando.year, quando.month)
        return ano, mes, "salario"
    bolso = ("adiantamento" if quando.day <= int(corte)
             else "salario")
    return quando.year, quando.month, bolso


@lru_cache(maxsize=8192)
def _data_iso_cache(texto):
    try:
        return date.fromisoformat(texto)
    except ValueError:
        return None


def _data_bolso_ou_none(valor):
    if not valor:
        return None
    if isinstance(valor, datetime):
        return valor.date()
    if isinstance(valor, date):
        return valor
    return _data_iso_cache(str(valor)[:10])


def _liquido_config(config, ano, mes):
    especial = (config.get("liquido_especial") or {}).get(
        f"{ano:04d}-{mes:02d}")
    if especial is not None:
        return float(especial)
    return float(config.get("liquido_padrao") or 0)


def status_entradas_config(config, ano=None, mes=None):
    """Entradas configuradas? Sem confundir zero com verdade.

    completo: líquido e adiantamento preenchidos e coerentes.
    parcial: só um dos dois (dá para projetar a entrada que
    existe, mas a divisão nos bolsos fica incompleta).
    """
    hoje = date.today()
    ano = ano or hoje.year
    mes = mes or hoje.month
    liquido = round(_liquido_config(config or {}, ano, mes), 2)
    adiantamento = round(
        float((config or {}).get("adiantamento") or 0), 2)
    completo = liquido > 0 and 0 < adiantamento <= liquido
    return {
        "liquido": liquido, "adiantamento": adiantamento,
        "salario": round(liquido - adiantamento, 2),
        "configurado": completo, "completo": completo,
        "entradas_configuradas": liquido > 0 or adiantamento > 0,
        "parcial": (liquido > 0) != (adiantamento > 0)
                   or adiantamento > liquido > 0,
    }


def ciclo_bolsos(ano, mes, config=None, lancamentos=None,
                 reservas=None, dividas=None):
    """Um ciclo mensal nos dois bolsos (função pura, testável).

    Entra: adiantamento no dia configurado e salário (líquido do
    mês menos adiantamento) no último dia útil. O ciclo é o mês
    da entrada que paga: adiantamento cobre vencimentos do dia
    do adiantamento até o corte; salário cobre depois do corte
    e o começo do mês seguinte até a véspera do próximo
    adiantamento (aluguel dia 05/02 sai do salário de janeiro,
    e fevereiro não o conta de novo). Comprometido:
    recorrentes de despesa, investimento mensal e dívidas
    abertas com vencimento na janela do ciclo, mais lançamentos
    pendentes da janela. Valor reservado NÃO entra no
    cálculo: já foi pago/separado e já saiu do saldo livre, então
    pesaria duas vezes; ele volta em reservas_fora_calculo, só
    para declaração na tela. Já saiu: lançamentos pagos de
    despesa/investimento com data na janela do ciclo. Balanço
    do ciclo = entra − já saiu − vai sair, cada vencimento em
    um ciclo só, sem dupla contagem entre meses.
    Compromisso que já virou lançamento pago (mesmo valor e nome
    correspondente) sai do comprometido e conta uma vez só, no
    já saiu. Sobra de cada bolso = entra − comprometido − saiu;
    bolso estourado é sobra negativa, mesmo se o outro sobrar.
    Itens sem data (reserva sem uso previsto, dívida sem
    vencimento) são listados à parte, sem inventar bolso.
    """
    config = config if config is not None else carregar_config()
    corte = int(config.get("dia_corte_bolso") or 20)
    dia_adiant = int(config.get("dia_adiantamento") or 15)
    ultimo_dia = calendar.monthrange(ano, mes)[1]
    liquido = round(_liquido_config(config, ano, mes), 2)
    adiantamento = round(float(config.get("adiantamento") or 0), 2)
    salario = round(liquido - adiantamento, 2)
    status_entradas = status_entradas_config(config, ano, mes)
    configurado = status_entradas["completo"]

    def data_do_dia(dia):
        return date(ano, mes, min(max(int(dia), 1), ultimo_dia))

    ano_seg, mes_seg = _mes_seguinte(ano, mes)

    def no_ciclo(quando):
        return _ciclo_do_vencimento(
            quando, dia_adiant, corte)[:2] == (ano, mes)

    def ocorrencia_no_ciclo(dia):
        """Data da ocorrência mensal que este ciclo paga, ou None.

        Dia antes do adiantamento: ocorrência do mês seguinte
        (salário deste ciclo). Dia do adiantamento em diante:
        ocorrência deste mês. Uma ocorrência por ciclo, sempre.
        """
        dia = int(dia or 1)
        if dia < dia_adiant:
            ultimo_seg = calendar.monthrange(ano_seg, mes_seg)[1]
            return date(ano_seg, mes_seg, min(dia, ultimo_seg))
        return data_do_dia(dia)

    compromissos = []

    def compromisso(nome, valor, quando, origem, detalhe="",
                    tipo="despesa"):
        valor = round(float(valor or 0), 2)
        if valor <= 0 or quando is None:
            return
        compromissos.append({
            "nome": str(nome or origem), "valor": valor,
            "data": quando.isoformat(), "origem": origem,
            "detalhe": detalhe, "tipo": tipo,
            "bolso": bolso_da_data(quando, corte, dia_adiant),
            "estado": "comprometido"})

    # Recorrentes ativos entram todo mês no vencimento: despesa
    # e investimento comprometem o bolso do dia; receita soma
    # na entrada do bolso do dia. Desligado fica fora.
    receitas_recorrentes = []
    for rec in _recorrentes_efetivas(config, lancamentos):
        quando_rec = ocorrencia_no_ciclo(rec.get("dia") or 1)
        if rec.get("tipo") in ("despesa", "investimento"):
            compromisso(rec.get("nome"), rec.get("valor"),
                        quando_rec, "Recorrente",
                        rec.get("categoria") or "",
                        tipo=rec.get("tipo"))
        elif rec.get("tipo") == "receita":
            valor_rec = round(float(rec.get("valor") or 0), 2)
            if valor_rec > 0:
                receitas_recorrentes.append({
                    "nome": str(rec.get("nome") or "Recorrente"),
                    "valor": valor_rec,
                    "data": quando_rec.isoformat(),
                    "origem": "Recorrente",
                    "detalhe": rec.get("categoria") or "",
                    "tipo": "receita",
                    "bolso": bolso_da_data(quando_rec, corte, dia_adiant),
                    "estado": "comprometido"})
    inicio_tesouro = config.get("tesouro_inicio")
    quando_tesouro = ocorrencia_no_ciclo(6)
    if (float(config.get("tesouro_mensal") or 0) > 0
            and inicio_tesouro
            and f"{quando_tesouro.year:04d}-"
                f"{quando_tesouro.month:02d}"
                >= str(inicio_tesouro)):
        compromisso("Investimento mensal",
                    config.get("tesouro_mensal"), quando_tesouro,
                    "Investimento")
    sem_data = []
    # Reservado já foi pago/separado: fora de comprometido,
    # bolsos, projeção e balanço. Só é listado, com a data de
    # uso quando cai neste mês (ou sem data), para a tela
    # declarar por que não pesa de novo.
    reservas_fora = []
    for reserva in reservas or []:
        if (reserva.get("status", "ativa") != "ativa"
                or reserva.get("excluido_em")):
            continue
        quando = _data_bolso_ou_none(reserva.get("data_prevista"))
        if quando is not None and not no_ciclo(quando):
            continue
        valor_res = round(float(reserva.get("valor") or 0), 2)
        if valor_res <= 0:
            continue
        reservas_fora.append({
            "nome": str(reserva.get("nome") or "Reserva"),
            "valor": valor_res,
            "data": quando.isoformat() if quando else None,
            "origem": "Reservado, fora do cálculo",
            "detalhe": reserva.get("banco") or "",
            "bolso": (bolso_da_data(quando, corte, dia_adiant)
                      if quando else None),
            "estado": "fora_do_calculo"})
    reservas_fora.sort(key=lambda i: (i["data"] or "9999-12-31",
                                      i["nome"].lower()))
    for divida in dividas or []:
        if (divida.get("status") == "quitada"
                or divida.get("excluido_em")
                or int(divida.get("oculta") or 0)):
            continue
        valor = float(divida.get("valor_parcela") or 0) or float(
            divida.get("valor_atual") or 0)
        quando = _data_bolso_ou_none(divida.get("vencimento"))
        if quando is None:
            if valor > 0:
                sem_data.append({
                    "nome": str(divida.get("credor") or "Dívida"),
                    "valor": round(valor, 2),
                    "origem": "Dívida sem vencimento"})
        elif no_ciclo(quando):
            compromisso(divida.get("credor"), valor, quando,
                        "Dívida", divida.get("banco") or "")

    # Janela do ciclo como intervalo de datas ISO: comparar o
    # texto da data dispensa parsear 1.552 lançamentos por ciclo
    # (a progressão chama 13 ciclos por clique). Só quem cai na
    # janela é parseado, uma passada coleta despesa e receita.
    if dia_adiant > 1:
        janela_inicio = date(ano, mes, min(dia_adiant, ultimo_dia))
        janela_fim = date(ano_seg, mes_seg, 1) + timedelta(
            days=dia_adiant - 2)
    else:
        janela_inicio = date(ano, mes, 1)
        janela_fim = date(ano, mes, ultimo_dia)
    ini_txt, fim_txt = janela_inicio.isoformat(), janela_fim.isoformat()
    do_mes_lanc = []
    receitas_reais_mes = []
    for lanc in lancamentos or []:
        data_txt = str(lanc.get("data") or "")[:10]
        if not (ini_txt <= data_txt <= fim_txt):
            continue
        if int(lanc.get("transferencia_interna") or 0):
            continue
        tipo_lanc = lanc.get("tipo")
        if tipo_lanc == "receita":
            if int(lanc.get("pago") or 0):
                receitas_reais_mes.append(lanc)
            continue
        if tipo_lanc not in ("despesa", "investimento"):
            continue
        quando = _data_bolso_ou_none(data_txt)
        if quando is None:
            continue
        do_mes_lanc.append((quando, lanc))
    receitas_recorrentes = [
        item for item in receitas_recorrentes
        if not any(
            _normalizar_nome(item["nome"])
            and (_normalizar_nome(item["nome"])
                 in _normalizar_nome(lanc.get("descricao") or "")
                 or _normalizar_nome(lanc.get("descricao") or "")
                 in _normalizar_nome(item["nome"]))
            and (round(float(lanc.get("valor") or 0), 2)
                 == item["valor"]
                 or int(lanc.get("recorrente") or 0))
            for lanc in receitas_reais_mes)]

    saiu = []
    for quando, lanc in do_mes_lanc:
        if not int(lanc.get("pago") or 0):
            continue
        saiu.append({
            "nome": str(lanc.get("descricao") or "Lançamento"),
            "valor": round(float(lanc.get("valor") or 0), 2),
            "data": quando.isoformat(), "origem": "Lançamento pago",
            "detalhe": lanc.get("categoria") or "",
            "bolso": bolso_da_data(quando, corte, dia_adiant),
            "estado": "saiu"})

    # Compromisso já pago não conta duas vezes: casa por valor
    # exato e nome contido (sem acento/caixa), no mesmo bolso.
    def _casa(item, outro):
        if item["valor"] != outro["valor"]:
            return False
        nome_a = _normalizar_nome(item["nome"])
        nome_b = _normalizar_nome(outro["nome"])
        return bool(nome_a and nome_b
                    and (nome_a in nome_b or nome_b in nome_a))

    # Lançamento gerado deste recorrente no mês (flag + nome),
    # pago ou pendente, mesmo com valor editado ou pago em
    # outro bolso: é o mesmo compromisso, conta uma vez só.
    for comp in compromissos:
        if comp["origem"] != "Recorrente":
            continue
        for quando_l, lanc in do_mes_lanc:
            if not int(lanc.get("recorrente") or 0):
                continue
            nome_l = _normalizar_nome(lanc.get("descricao") or "")
            nome_c = _normalizar_nome(comp["nome"])
            if not (nome_c and nome_l
                    and (nome_c in nome_l or nome_l in nome_c)):
                continue
            if int(lanc.get("pago") or 0):
                comp["estado"] = "ja_saiu"
            else:
                comp["valor"] = round(
                    float(lanc.get("valor") or comp["valor"]), 2)
                comp["data"] = quando_l.isoformat()
                comp["bolso"] = bolso_da_data(quando_l, corte, dia_adiant)
            break
    saiu_restante = list(saiu)
    for comp in compromissos:
        if comp["estado"] == "ja_saiu":
            continue
        for item in list(saiu_restante):
            if _casa(comp, item):
                comp["estado"] = "ja_saiu"
                saiu_restante.remove(item)
                break
    # Lançamento pendente que não é um compromisso já listado
    # também compromete o bolso do vencimento dele.
    for quando, lanc in do_mes_lanc:
        if int(lanc.get("pago") or 0):
            continue
        item = {
            "nome": str(lanc.get("descricao") or "Lançamento"),
            "valor": round(float(lanc.get("valor") or 0), 2),
            "data": quando.isoformat(),
            "origem": "Lançamento pendente",
            "detalhe": lanc.get("categoria") or "",
            "bolso": bolso_da_data(quando, corte, dia_adiant),
            "estado": "comprometido"}
        if item["valor"] <= 0:
            continue
        if any(c["bolso"] == item["bolso"] and _casa(c, item)
               for c in compromissos):
            continue
        compromissos.append(item)

    bolsos = {}
    entradas = {
        "adiantamento": (adiantamento, data_do_dia(dia_adiant)),
        "salario": (salario, ultimo_dia_util(ano, mes)),
    }
    for chave in ("adiantamento", "salario"):
        entra, data_entrada = entradas[chave]
        itens_entrada = sorted(
            (i for i in receitas_recorrentes
             if i["bolso"] == chave),
            key=lambda i: (i["data"], i["nome"].lower()))
        entra = round(entra + sum(i["valor"]
                                  for i in itens_entrada), 2)
        itens_comp = sorted(
            (c for c in compromissos
             if c["bolso"] == chave and c["estado"] == "comprometido"),
            key=lambda c: (c["data"], c["nome"].lower()))
        itens_ja = sorted(
            (c for c in compromissos
             if c["bolso"] == chave and c["estado"] == "ja_saiu"),
            key=lambda c: (c["data"], c["nome"].lower()))
        itens_saiu = sorted(
            (s for s in saiu if s["bolso"] == chave),
            key=lambda s: (s["data"], s["nome"].lower()))
        comprometido = round(sum(c["valor"] for c in itens_comp), 2)
        ja_saiu = round(sum(s["valor"] for s in itens_saiu), 2)
        sobra = round(entra - comprometido - ja_saiu, 2)
        bolsos[chave] = {
            "chave": chave, "rotulo": ROTULOS_BOLSO[chave],
            "entra": entra, "data_entrada": data_entrada.isoformat(),
            "comprometido": comprometido, "saiu": ja_saiu,
            "sobra": sobra, "estourado": sobra < 0,
            "itens_entrada": itens_entrada,
            "receitas_recorrentes": round(
                sum(i["valor"] for i in itens_entrada), 2),
            "itens_comprometidos": itens_comp,
            "itens_ja_saiu": itens_ja,
            "itens_saiu": itens_saiu,
            "itens": itens_comp + itens_saiu,
            "fecha": round(entra - comprometido - ja_saiu, 2)
            == sobra,
        }
    agregado = {
        "entra": round(sum(b["entra"] for b in bolsos.values()), 2),
        "comprometido": round(
            sum(b["comprometido"] for b in bolsos.values()), 2),
        "saiu": round(sum(b["saiu"] for b in bolsos.values()), 2),
        "sobra": round(sum(b["sobra"] for b in bolsos.values()), 2),
    }
    total_receitas_rec = round(
        sum(i["valor"] for i in receitas_recorrentes), 2)
    agregado["receitas_recorrentes"] = total_receitas_rec
    agregado["fecha"] = (
        round(agregado["entra"] - agregado["comprometido"]
              - agregado["saiu"], 2) == agregado["sobra"]
        and agregado["entra"]
        == round(liquido + total_receitas_rec, 2))
    return {
        "ano": ano, "mes": mes, "configurado": configurado,
        "entradas_configuradas":
            status_entradas["entradas_configuradas"],
        "config_parcial": status_entradas["parcial"],
        "liquido": liquido, "adiantamento": adiantamento,
        "salario": salario, "dia_adiantamento": dia_adiant,
        "dia_corte": corte, "bolsos": bolsos,
        "janela_adiantamento": (
            data_do_dia(dia_adiant).isoformat(),
            data_do_dia(corte).isoformat()),
        "janela_salario": (
            (data_do_dia(corte) + timedelta(days=1)).isoformat()
            if corte < ultimo_dia else
            date(ano_seg, mes_seg, 1).isoformat(),
            (date(ano_seg, mes_seg, 1)
             + timedelta(days=max(dia_adiant - 2, 0))).isoformat()
            if dia_adiant > 1 else
            data_do_dia(ultimo_dia).isoformat()),
        "receitas_recorrentes": receitas_recorrentes,
        "total_receitas_recorrentes": total_receitas_rec,
        "agregado": agregado, "sem_data": sem_data,
        "reservas_fora_calculo": reservas_fora,
        "total_reservado_fora_calculo": round(
            sum(i["valor"] for i in reservas_fora), 2),
        "algum_estourado": any(b["estourado"]
                               for b in bolsos.values()),
    }


# Progressão dos meses futuros: mês atual e seguintes, mês a mês
CATEGORIAS_FIXAS_VARIAVEL = {
    "Moradia", "Contas e serviços", "Fatura e boleto",
    "Tarifas e juros", "Investimento", "Assinaturas", "Saúde",
}


def _eh_gasto_variavel(lanc, nomes_recorrentes):
    """Despesa paga fora dos compromissos fixos conhecidos."""
    if lanc.get("tipo") != "despesa" or not int(lanc.get("pago") or 0):
        return False
    if int(lanc.get("transferencia_interna") or 0):
        return False
    if (lanc.get("categoria") or "") in CATEGORIAS_FIXAS_VARIAVEL:
        return False
    nome = _normalizar_nome(lanc.get("descricao") or "")
    return not any(rec and (rec in nome or nome in rec)
                   for rec in nomes_recorrentes)


def gasto_variavel_medio(lancamentos, hoje=None, meses_media=3,
                         config=None):
    """Média mensal do gasto variável nos meses completos recentes.

    Só meses completos anteriores ao atual, despesas pagas fora
    das categorias fixas e dos nomes recorrentes (esses já entram
    como compromisso). Sem histórico, zero declarado.
    """
    hoje = hoje or date.today()
    config = config if config is not None else carregar_config()
    nomes = [_normalizar_nome(r.get("nome") or "")
             for r in _recorrentes_efetivas(config, lancamentos)]
    meses_media = max(1, int(meses_media or 3))
    totais = {}
    for lanc in lancamentos or []:
        quando = _data_bolso_ou_none(lanc.get("data"))
        if quando is None or (quando.year, quando.month) >= (
                hoje.year, hoje.month):
            continue
        if not _eh_gasto_variavel(lanc, nomes):
            continue
        chave = (quando.year, quando.month)
        totais[chave] = totais.get(chave, 0.0) + float(
            lanc.get("valor") or 0)
    # Janela: os últimos meses_media meses completos, contando
    # zero nos meses sem gasto variável registrado.
    janela = []
    ano, mes = hoje.year, hoje.month
    for _ in range(meses_media):
        mes -= 1
        if mes == 0:
            ano, mes = ano - 1, 12
        janela.append((ano, mes))
    com_dado = [m for m in janela if m in totais]
    media = (round(sum(totais.get(m, 0.0) for m in janela) / meses_media, 2)
             if com_dado else 0.0)
    # Variável já gasto no mês atual (para o restante estimado).
    atual = 0.0
    for lanc in lancamentos or []:
        quando = _data_bolso_ou_none(lanc.get("data"))
        if (quando is not None
                and (quando.year, quando.month)
                == (hoje.year, hoje.month)
                and _eh_gasto_variavel(lanc, nomes)):
            atual += float(lanc.get("valor") or 0)
    atual = round(atual, 2)
    return {"media": media, "meses_media": meses_media,
            "meses_com_dado": len(com_dado),
            "variavel_mes_atual": atual,
            "totais": {f"{a:04d}-{m:02d}": round(v, 2)
                       for (a, m), v in sorted(totais.items())}}


def entradas_bolso(ciclo, chave):
    """Entrada do bolso sem receita recorrente (só salário)."""
    bolso = ciclo["bolsos"][chave]
    return round(bolso["entra"]
                 - bolso.get("receitas_recorrentes", 0.0), 2)


def _progressao_meses_sem_memo(saldo_inicial, hoje=None, meses=12,
                               config=None, lancamentos=None,
                               reservas=None, dividas=None,
                               incluir_variavel=True,
                               meses_media=3):
    """Progressão mês a mês a partir do saldo livre atual.

    Base: saldo livre de hoje, que já reflete tudo que entrou e
    saiu até hoje. Mês atual soma só o que ainda vai acontecer:
    entradas com data futura, menos compromissos não pagos do
    mês, menos o variável restante estimado (média menos o já
    gasto no mês, piso zero). Meses futuros: líquido cheio por
    bolso, menos compromissos, lançamentos já pagos lançados
    para o mês e o variável médio. Resultado de cada mês é a
    variação projetada do saldo; acumulado fecha mês a mês.
    Nenhuma receita nova é inventada: entradas são só o líquido
    configurado (com meses especiais), dividido nos bolsos.
    """
    hoje = hoje or date.today()
    config = config if config is not None else carregar_config()
    # Só valores reais/lançados: nenhum gasto estimado entra.
    variavel = {"media": 0.0, "meses_media": 0,
                "meses_com_dado": 0, "variavel_mes_atual": 0.0,
                "totais": {}}
    saldo = round(float(saldo_inicial or 0), 2)
    linhas = []
    ano, mes = hoje.year, hoje.month
    for indice in range(max(1, int(meses or 12))):
        ciclo = ciclo_bolsos(ano, mes, config=config,
                             lancamentos=lancamentos,
                             reservas=reservas, dividas=dividas)
        atual = indice == 0
        if atual:
            # Salário/adiantamento ainda a entrar + receita
            # recorrente com vencimento ainda a chegar.
            entra_considerado = round(
                sum(entradas_bolso(ciclo, chave)
                    for chave in ("adiantamento", "salario")
                    if date.fromisoformat(
                        ciclo["bolsos"][chave]["data_entrada"])
                    > hoje)
                + sum(i["valor"]
                      for i in ciclo["receitas_recorrentes"]
                      if date.fromisoformat(i["data"]) > hoje), 2)
            saiu_considerado = 0.0
            var_considerado = 0.0
        else:
            entra_considerado = ciclo["agregado"]["entra"]
            saiu_considerado = ciclo["agregado"]["saiu"]
            var_considerado = 0.0
        comprometido = ciclo["agregado"]["comprometido"]
        resultado = round(entra_considerado - comprometido
                          - saiu_considerado - var_considerado, 2)
        saldo = round(saldo + resultado, 2)
        itens = [i for b in ciclo["bolsos"].values()
                 for i in b["itens_comprometidos"]]
        def _soma_origem(origem):
            return round(sum(i["valor"] for i in itens
                             if i["origem"] == origem), 2)
        linhas.append({
            "ano": ano, "mes": mes, "atual": atual,
            "rotulo": f"{MESES_PT[mes - 1]} de {ano}",
            "rotulo_curto": f"{MESES_PT[mes - 1][:3]}/{str(ano)[2:]}",
            "liquido": ciclo["liquido"],
            "adiantamento": ciclo["adiantamento"],
            "salario": ciclo["salario"],
            "entra_total": ciclo["agregado"]["entra"],
            "entra_considerado": entra_considerado,
            "comprometido": comprometido,
            "recorrentes": round(sum(
                i["valor"] for i in itens
                if i["origem"] == "Recorrente"
                and i.get("tipo") == "despesa"), 2),
            "recorrentes_receita":
                ciclo["total_receitas_recorrentes"],
            "recorrentes_investimento": round(sum(
                i["valor"] for i in itens
                if i["origem"] == "Recorrente"
                and i.get("tipo") == "investimento"), 2),
            "investimento": round(
                _soma_origem("Investimento") + sum(
                    i["valor"] for i in itens
                    if i["origem"] == "Recorrente"
                    and i.get("tipo") == "investimento"), 2),
            # Reservado já foi pago: fora do cálculo, só declarado.
            "reservas": 0.0,
            "reservas_fora_calculo":
                ciclo["total_reservado_fora_calculo"],
            "despesas_comprometidas": round(
                comprometido - _soma_origem("Investimento")
                - sum(i["valor"] for i in itens
                      if i["origem"] == "Recorrente"
                      and i.get("tipo") == "investimento"), 2),
            "especial": bool(
                (config.get("liquido_especial") or {}).get(
                    f"{ano:04d}-{mes:02d}") is not None),
            "dividas": _soma_origem("Dívida"),
            "saiu": ciclo["agregado"]["saiu"],
            "saiu_considerado": saiu_considerado,
            "variavel": round(var_considerado, 2),
            "resultado": resultado, "saldo": saldo,
            "negativo": saldo < 0,
            "bolsos_estourados": [
                b["rotulo"] for b in ciclo["bolsos"].values()
                if b["estourado"]],
            "ciclo": ciclo,
            "fecha": True,
        })
        mes += 1
        if mes == 13:
            ano, mes = ano + 1, 1
    return {"saldo_inicial": round(float(saldo_inicial or 0), 2),
            "meses": linhas, "variavel": variavel,
            "incluir_variavel": False,
            "configurado": bool(linhas and linhas[0]["ciclo"]
                                ["configurado"]),
            "entradas_configuradas": bool(
                linhas and linhas[0]["ciclo"]
                ["entradas_configuradas"]),
            "config_parcial": bool(
                linhas and linhas[0]["ciclo"]["config_parcial"]),
            "saldo_final": linhas[-1]["saldo"] if linhas else saldo,
            "algum_negativo": any(l["negativo"] for l in linhas)}


def balanco_progressao(dados):
    """Balanço agregado da progressão (função pura, testável).

    Receitas, despesas, investimento, variável, resultado e
    acumulado dos meses projetados, fechando com o saldo
    inicial e o final. Valor reservado não aparece aqui: já
    foi pago/separado e já saiu do saldo livre inicial.
    """
    meses = (dados or {}).get("meses") or []
    receitas = round(sum(l["entra_considerado"] for l in meses), 2)
    despesas = round(sum(
        l.get("despesas_comprometidas",
              l["comprometido"] - l["investimento"])
        + l["saiu_considerado"] for l in meses), 2)
    investimento = round(sum(l["investimento"] for l in meses), 2)
    variavel = round(sum(l["variavel"] for l in meses), 2)
    resultado = round(sum(l["resultado"] for l in meses), 2)
    inicial = round(float((dados or {}).get("saldo_inicial") or 0), 2)
    final = round(float((dados or {}).get("saldo_final")
                        if (dados or {}).get("saldo_final")
                        is not None else inicial + resultado), 2)
    return {
        "receitas": receitas, "despesas": despesas,
        "investimento": investimento, "variavel": variavel,
        "resultado": resultado, "saldo_inicial": inicial,
        "saldo_final": final,
        "fecha": (round(receitas - despesas - investimento
                        - variavel, 2) == resultado
                  and round(inicial + resultado, 2) == final),
    }


def detalhe_mes_planejamento(linha, lancamentos=None):
    """Detalhe de um mês da projeção (função pura, testável).

    Junta balanço do mês, gastos por categoria, receitas e
    lançamentos reais do mês, dívidas do mês e o reservado
    fora do cálculo. Os balanços quinzenais são os bolsos do
    ciclo da linha. Reservado não pesa em nenhum total: já
    foi pago/separado.
    """
    ciclo = linha["ciclo"]
    ano, mes = linha["ano"], linha["mes"]
    reais = []
    for lanc in lancamentos or []:
        quando = _data_bolso_ou_none(lanc.get("data"))
        if quando is None or (quando.year, quando.month) != (ano, mes):
            continue
        if int(lanc.get("transferencia_interna") or 0):
            continue
        reais.append(lanc)
    reais.sort(key=lambda l: (str(l["data"]),
                              str(l.get("descricao") or "").lower()))

    def _total(tipo):
        return round(sum(float(l["valor"] or 0) for l in reais
                         if l.get("tipo") == tipo), 2)

    categorias = {}
    for bolso in ciclo["bolsos"].values():
        for item in (bolso["itens_comprometidos"]
                     + bolso["itens_saiu"]):
            categoria = (item.get("detalhe")
                         if item["origem"] in (
                             "Recorrente", "Lançamento pago",
                             "Lançamento pendente")
                         else item["origem"])
            categoria = str(categoria or item["origem"])
            categorias[categoria] = round(
                categorias.get(categoria, 0.0) + item["valor"], 2)
    recorrentes_mes = sorted(
        [item for bolso in ciclo["bolsos"].values()
         for item in (bolso["itens_comprometidos"]
                      + bolso["itens_ja_saiu"])
         if item["origem"] == "Recorrente"]
        + list(ciclo.get("receitas_recorrentes") or []),
        key=lambda i: (i["data"], i["nome"].lower()))
    dividas_mes = sorted(
        (item for bolso in ciclo["bolsos"].values()
         for item in bolso["itens_comprometidos"]
         if item["origem"] == "Dívida"),
        key=lambda i: (i["data"], i["nome"].lower()))
    return {
        "receitas_consideradas": linha["entra_considerado"],
        "despesas_comprometidas": linha.get(
            "despesas_comprometidas",
            round(linha["comprometido"] - linha["investimento"], 2)),
        "categorias": sorted(categorias.items(),
                              key=lambda par: -par[1]),
        "lancamentos_reais": reais,
        "receitas_reais": [l for l in reais
                           if l.get("tipo") == "receita"],
        "total_receitas_reais": _total("receita"),
        "total_despesas_reais": _total("despesa"),
        "total_investimento_real": _total("investimento"),
        "dividas_mes": dividas_mes,
        "recorrentes_mes": recorrentes_mes,
        "total_recorrentes_mes": round(sum(
            i["valor"] for i in recorrentes_mes
            if i.get("tipo") != "receita"
            and i["estado"] == "comprometido"), 2),
        "reservas_fora_calculo": ciclo.get(
            "reservas_fora_calculo") or [],
        "total_reservado_fora": ciclo.get(
            "total_reservado_fora_calculo") or 0.0,
        "sobra": linha["resultado"], "saldo": linha["saldo"],
        "fecha": round(
            linha["entra_considerado"]
            - linha.get("despesas_comprometidas",
                        linha["comprometido"]
                        - linha["investimento"])
            - linha["investimento"] - linha["variavel"]
            - linha["saiu_considerado"], 2) == linha["resultado"],
    }


def projecao_bolsos(meses=6, config=None, hoje=None,
                    reservas=None, dividas=None):
    """Próximos ciclos por bolso, só com compromissos conhecidos.

    Premissas declaradas: líquido e adiantamento da configuração
    todo mês (mês especial quando houver), recorrentes e
    investimento mensal repetindo, dívidas só no mês do
    vencimento delas. Valor reservado
    fica fora: já foi pago/separado. É planejamento,
    não promessa.
    """
    config = config if config is not None else carregar_config()
    hoje = hoje or date.today()
    linhas = []
    ano, mes = hoje.year, hoje.month
    for _ in range(max(int(meses), 1)):
        ciclo = ciclo_bolsos(ano, mes, config=config,
                             reservas=reservas, dividas=dividas)
        linhas.append(ciclo)
        mes += 1
        if mes > 12:
            mes, ano = 1, ano + 1
    return linhas


# --------------------------------------------------------------------------
# Saldo projetado: desconto por janela de vencimento
# --------------------------------------------------------------------------
# Refinamento da regra dos bolsos: compromisso futuro desconta do
# saldo projetado na ABERTURA da janela dele, não só no vencimento.
# - Vencimento até o dia limite do adiantamento (padrão 16): a
#   janela abre na virada anterior (dia seguinte ao corte do mês
#   anterior). Em 28/12, um vencimento de 10/01 já desconta.
# - Vencimento depois do limite e até o corte (17 a 20 no padrão):
#   desconta quando o adiantamento entra (dia configurado).
# - Vencimento depois do corte (depois do dia 20): a janela do
#   bolso salário abre no dia seguinte ao corte do próprio mês.
# Exceção por período (configuração do dono, editável/removível):
# vencimentos dentro do período só passam a descontar na data de
# início do desconto da exceção, mesmo que a janela geral abrisse
# antes (ou depois). É assim que um mês específico pode segurar
# os descontos até uma data combinada.
# Sem dupla contagem: reserva ativa já saiu do saldo livre, então
# não desconta de novo (e compromisso casado com reserva também
# não); lançamento pago já está no saldo bancário; dívida
# automática de saldo negativo já está refletida no saldo da
# conta; fatura automática fica fora do disponível, então
# desconta na janela dela. Cada tratamento é declarado na tela.

def _mes_anterior(ano, mes):
    return (ano - 1, 12) if mes == 1 else (ano, mes - 1)


def _mes_seguinte(ano, mes):
    return (ano + 1, 1) if mes == 12 else (ano, mes + 1)


def _data_do_dia(ano, mes, dia):
    ultimo = calendar.monthrange(ano, mes)[1]
    return date(ano, mes, min(max(int(dia), 1), ultimo))


def excecao_desconto_de(vencimento, config=None):
    """Exceção de desconto que cobre o vencimento, ou None."""
    config = config or {}
    for excecao in config.get("excecoes_desconto") or []:
        inicio = _data_bolso_ou_none(excecao.get("inicio"))
        fim = _data_bolso_ou_none(excecao.get("fim"))
        if inicio and fim and inicio <= vencimento <= fim:
            return excecao
    return None


def data_desconto_compromisso(vencimento, config=None):
    """(data em que passa a descontar, janela) de um vencimento."""
    config = config or {}
    excecao = excecao_desconto_de(vencimento, config)
    if excecao:
        inicio = _data_bolso_ou_none(excecao.get("inicio_desconto"))
        if inicio:
            return inicio, "exceção configurada"
    corte = int(config.get("dia_corte_bolso") or 20)
    limite = int(
        config.get("dia_limite_desconto_adiantamento") or 16)
    dia_adiant = int(config.get("dia_adiantamento") or 15)
    if vencimento.day <= limite:
        ano_ant, mes_ant = _mes_anterior(
            vencimento.year, vencimento.month)
        if vencimento.day < dia_adiant:
            return (_data_do_dia(ano_ant, mes_ant, corte + 1),
                    "janela do salário do mês anterior "
                    f"(vencimento antes do dia {dia_adiant})")
        return (_data_do_dia(ano_ant, mes_ant, corte + 1),
                f"janela do adiantamento (vencimento até o dia "
                f"{limite})")
    if vencimento.day <= corte:
        return (_data_do_dia(vencimento.year, vencimento.month,
                             dia_adiant),
                "janela do adiantamento (desconta quando o "
                "adiantamento entra)")
    return (_data_do_dia(vencimento.year, vencimento.month,
                         corte + 1),
            f"janela do salário (vencimento depois do dia "
            f"{corte})")


def _casa_nome_valor(nome_a, valor_a, nome_b, valor_b):
    if round(float(valor_a or 0), 2) != round(float(valor_b or 0), 2):
        return False
    a = _normalizar_nome(nome_a)
    b = _normalizar_nome(nome_b)
    return bool(a and b and (a in b or b in a))


def saldo_projetado(saldo_livre, hoje=None, config=None,
                    lancamentos=None, reservas=None, dividas=None,
                    horizonte_dias=120):
    """Saldo projetado com desconto por janela (função pura).

    saldo_atual é o saldo livre bancário (disponível menos
    reservas). Descontam os compromissos cuja janela já abriu
    até hoje; os demais viram linha do tempo de próximos
    descontos agrupados pela data em que passam a descontar.
    Compromissos considerados, dentro do horizonte: recorrentes
    e investimento mensal (ocorrências de hoje em diante),
    pontuais futuros, lançamentos pendentes, dívidas manuais e
    faturas automáticas com vencimento. Fora, declarados:
    reservas ativas (já subtraídas do saldo livre), compromisso
    casado com reserva, já pago, duplicado de outro compromisso,
    dívida automática de saldo negativo (já no saldo bancário)
    e compromisso sem data.
    """
    config = config if config is not None else carregar_config()
    hoje = hoje or date.today()
    saldo_atual = round(float(saldo_livre or 0), 2)
    limite_horizonte = hoje + timedelta(days=int(horizonte_dias))
    candidatos = []
    excluidos = []

    def candidato(nome, valor, vencimento, origem, detalhe="",
                  prioridade=3):
        valor = round(float(valor or 0), 2)
        if valor <= 0:
            return
        if vencimento is None:
            excluidos.append({
                "nome": str(nome or origem), "valor": valor,
                "origem": origem, "data": None,
                "motivo": "sem data de vencimento: não desconta "
                          "até ter data"})
            return
        if vencimento > limite_horizonte:
            return
        candidatos.append({
            "nome": str(nome or origem), "valor": valor,
            "data": vencimento.isoformat(), "origem": origem,
            "detalhe": detalhe, "prioridade": prioridade,
            "bolso": bolso_da_data(
                vencimento,
                int(config.get("dia_corte_bolso") or 20),
                int(config.get("dia_adiantamento") or 15))})

    # Recorrentes e investimento: ocorrências de hoje em diante
    # (ocorrência passada é do ciclo anterior, já refletida).
    ano, mes = hoje.year, hoje.month
    for _ in range(5):
        for rec in _recorrentes_efetivas(config, lancamentos):
            if rec.get("tipo") in ("despesa", "investimento"):
                quando = _data_do_dia(ano, mes, rec.get("dia") or 1)
                if quando >= hoje:
                    candidato(rec.get("nome"), rec.get("valor"),
                              quando, "Recorrente",
                              rec.get("categoria") or "",
                              prioridade=4)
        inicio_tesouro = config.get("tesouro_inicio")
        if (float(config.get("tesouro_mensal") or 0) > 0
                and inicio_tesouro
                and f"{ano:04d}-{mes:02d}" >= str(inicio_tesouro)):
            quando = _data_do_dia(ano, mes, 6)
            if quando >= hoje:
                candidato("Investimento mensal",
                          config.get("tesouro_mensal"), quando,
                          "Investimento", prioridade=4)
        ano, mes = _mes_seguinte(ano, mes)
    for pontual in config.get("pontuais") or []:
        quando = _data_bolso_ou_none(pontual.get("data"))
        if quando and quando >= hoje:
            candidato(pontual.get("descricao"),
                      pontual.get("valor"), quando, "Pontual",
                      pontual.get("categoria") or "", prioridade=3)
    pagos = []
    for lanc in lancamentos or []:
        if lanc.get("tipo") not in ("despesa", "investimento"):
            continue
        if int(lanc.get("transferencia_interna") or 0):
            continue
        quando = _data_bolso_ou_none(lanc.get("data"))
        if int(lanc.get("pago") or 0):
            if quando:
                pagos.append((quando, lanc))
            continue
        candidato(lanc.get("descricao"), lanc.get("valor"),
                  quando, "Lançamento pendente",
                  lanc.get("categoria") or "", prioridade=1)
    for divida in dividas or []:
        if (divida.get("status") == "quitada"
                or divida.get("excluido_em")
                or int(divida.get("oculta") or 0)):
            continue
        valor = float(divida.get("valor_parcela") or 0) or float(
            divida.get("valor_atual") or 0)
        if valor <= 0:
            continue
        if (divida.get("origem") == "automatica"
                and divida.get("tipo_automatica")
                == "saldo_negativo"):
            excluidos.append({
                "nome": str(divida.get("credor") or "Dívida"),
                "valor": round(valor, 2),
                "origem": "Dívida automática de saldo negativo",
                "data": divida.get("vencimento"),
                "motivo": "já está refletida no saldo bancário: "
                          "não desconta de novo"})
            continue
        origem = ("Fatura automática"
                  if divida.get("origem") == "automatica"
                  else "Dívida")
        candidato(divida.get("credor"), valor,
                  _data_bolso_ou_none(divida.get("vencimento")),
                  origem, divida.get("banco") or "", prioridade=2)
    reservas_ativas = [
        r for r in reservas or []
        if r.get("status", "ativa") == "ativa"
        and not r.get("excluido_em")]
    for reserva in reservas_ativas:
        excluidos.append({
            "nome": str(reserva.get("nome") or "Reserva"),
            "valor": round(float(reserva.get("valor") or 0), 2),
            "origem": "Reserva ativa",
            "data": reserva.get("data_prevista"),
            "motivo": "já subtraída do saldo livre: não "
                      "desconta de novo no projetado"})

    # Sem dupla contagem, nesta ordem: casado com reserva, já
    # pago (mesmo valor/nome, pago no mês do vencimento ou nos
    # 31 dias anteriores a ele) e duplicado de compromisso de
    # maior prioridade com vencimento próximo.
    mantidos = []
    for item in sorted(candidatos,
                       key=lambda c: (c["prioridade"], c["data"])):
        venc = date.fromisoformat(item["data"])
        reserva = next(
            (r for r in reservas_ativas
             if _casa_nome_valor(item["nome"], item["valor"],
                                 r.get("nome"), r.get("valor"))),
            None)
        if reserva:
            excluidos.append({**item, "motivo":
                              "coberto pela reserva "
                              f"“{reserva.get('nome')}”, já fora "
                              "do saldo livre"})
            continue
        if any((_casa_nome_valor(item["nome"], item["valor"],
                                 lanc.get("descricao"),
                                 lanc.get("valor"))
                or (item["origem"] == "Recorrente"
                    and int(lanc.get("recorrente") or 0)
                    and _normalizar_nome(item["nome"])
                    and (_normalizar_nome(item["nome"])
                         in _normalizar_nome(
                             lanc.get("descricao") or "")
                         or _normalizar_nome(
                             lanc.get("descricao") or "")
                         in _normalizar_nome(item["nome"]))))
               and (quando.year, quando.month)
               == (venc.year, venc.month)
               for quando, lanc in pagos):
            excluidos.append({**item, "motivo":
                              "já pago: o valor já saiu do "
                              "saldo bancário"})
            continue
        if any(_casa_nome_valor(item["nome"], item["valor"],
                                outro["nome"], outro["valor"])
               and abs((venc - date.fromisoformat(
                   outro["data"])).days) <= 10
               for outro in mantidos):
            excluidos.append({**item, "motivo":
                              "mesmo compromisso já contado por "
                              "outra origem"})
            continue
        mantidos.append(item)

    aplicados, futuros = [], []
    for item in mantidos:
        venc = date.fromisoformat(item["data"])
        desconto, janela = data_desconto_compromisso(venc, config)
        item = {**item, "data_desconto": desconto.isoformat(),
                "janela": janela}
        (aplicados if desconto <= hoje else futuros).append(item)
    aplicados.sort(key=lambda c: (c["data"], c["nome"].lower()))
    futuros.sort(key=lambda c: (c["data_desconto"], c["data"],
                                c["nome"].lower()))
    total_descontado = round(
        sum(c["valor"] for c in aplicados), 2)
    projetado = round(saldo_atual - total_descontado, 2)
    proximos = []
    for item in futuros:
        if proximos and proximos[-1]["data"] == item["data_desconto"]:
            grupo = proximos[-1]
        else:
            grupo = {"data": item["data_desconto"], "itens": [],
                     "total": 0.0}
            proximos.append(grupo)
        grupo["itens"].append(item)
        grupo["total"] = round(grupo["total"] + item["valor"], 2)
    # Entradas futuras entram na linha do tempo: projetar só os
    # descontos, sem adiantamento/salário que caem antes deles,
    # mostraria um saldo que nunca vai existir.
    entradas_futuras = []
    ano_e, mes_e = hoje.year, hoje.month
    while date(ano_e, mes_e, 1) <= limite_horizonte:
        liquido_mes = _liquido_config(config, ano_e, mes_e)
        adiant_mes = float(config.get("adiantamento") or 0)
        for rotulo, valor, quando in (
                ("Adiantamento", adiant_mes,
                 _data_do_dia(ano_e, mes_e,
                              int(config.get("dia_adiantamento")
                                  or 15))),
                ("Salário", liquido_mes - adiant_mes,
                 ultimo_dia_util(ano_e, mes_e))):
            if valor > 0 and hoje < quando <= limite_horizonte:
                entradas_futuras.append({
                    "nome": rotulo, "valor": round(valor, 2),
                    "data": quando.isoformat()})
        ano_e, mes_e = _mes_seguinte(ano_e, mes_e)
    entradas_futuras.sort(key=lambda e: e["data"])
    saldo_corrente = projetado
    entradas_restantes = list(entradas_futuras)
    for grupo in proximos:
        antes = [e for e in entradas_restantes
                 if e["data"] <= grupo["data"]]
        entradas_restantes = [e for e in entradas_restantes
                              if e["data"] > grupo["data"]]
        grupo["entradas_antes"] = antes
        grupo["total_entradas_antes"] = round(
            sum(e["valor"] for e in antes), 2)
        saldo_corrente = round(
            saldo_corrente + grupo["total_entradas_antes"]
            - grupo["total"], 2)
        grupo["saldo_projetado_apos"] = saldo_corrente
    return {
        "hoje": hoje.isoformat(),
        "saldo_atual": saldo_atual,
        "descontos_aplicados": aplicados,
        "total_descontado": total_descontado,
        "saldo_projetado": projetado,
        "proximos_descontos": proximos,
        "proximo_desconto": proximos[0] if proximos else None,
        "entradas_futuras": entradas_futuras,
        "excluidos": excluidos,
        "horizonte_dias": int(horizonte_dias),
        "dia_limite": int(
            config.get("dia_limite_desconto_adiantamento") or 16),
        "dia_corte": int(config.get("dia_corte_bolso") or 20),
        "excecoes": config.get("excecoes_desconto") or [],
        "fecha": round(saldo_atual - total_descontado, 2)
        == projetado,
    }



# --------------------------------------------------------------------------
# Senha do app: hash forte, bloqueio progressivo, sessão com expiração
# --------------------------------------------------------------------------
# APP_PASSWORD_HASH (obrigatório): pbkdf2-sha256$iteracoes$salt$hash
# em base64, gerado por gerar_hash.py. A senha em si nunca fica nos
# secrets (LOW-01). APP_PASSWORD com 16+ caracteres continua aceito
# por compatibilidade. Sem credencial válida (ausente, hash
# malformado ou senha legada curta), o app NÃO abre: fail-closed,
# para uma cópia publicada pública por engano não expor os dados
# na primeira abertura (auditoria 2026-12-29, PUB-HIGH-01).
# PBKDF2-HMAC-SHA256 com 600 mil iterações segue a recomendação atual
# da OWASP para PBKDF2; Argon2id exigiria dependência extra só para
# isto, desproporcional num app de usuário único.

PBKDF2_ITERACOES = 600_000
SESSAO_INATIVIDADE_SEGUNDOS = 30 * 60
SESSAO_MAXIMA_SEGUNDOS = 12 * 3600
REAUTENTICACAO_VALIDADE_SEGUNDOS = 5 * 60

# Contador de tentativas no processo (não na sessão): abrir aba nova
# não zera o bloqueio enquanto o processo viver. Limite honesto:
# reinicialização do Streamlit Cloud ou múltiplas instâncias zeram —
# a defesa principal continua sendo senha longa e única (MED-02).
_TENTATIVAS_SENHA = {"falhas": 0, "bloqueado_ate": 0.0}


def gerar_hash_senha(senha, iteracoes=PBKDF2_ITERACOES, salt=None):
    salt = salt or os.urandom(16)
    derivado = hashlib.pbkdf2_hmac("sha256", str(senha).encode("utf-8"),
                                   salt, int(iteracoes))
    return "pbkdf2-sha256${}${}${}".format(
        int(iteracoes),
        base64.b64encode(salt).decode("ascii"),
        base64.b64encode(derivado).decode("ascii"))


def _verificar_hash_senha(senha, guardado):
    try:
        algoritmo, iteracoes, salt_b64, hash_b64 = str(guardado).split("$")
        if algoritmo != "pbkdf2-sha256":
            return False
        iteracoes = int(iteracoes)
        if not (100_000 <= iteracoes <= 5_000_000):
            return False
        salt = base64.b64decode(salt_b64, validate=True)
        esperado = base64.b64decode(hash_b64, validate=True)
    except (ValueError, TypeError):
        return False
    derivado = hashlib.pbkdf2_hmac("sha256", str(senha).encode("utf-8"),
                                   salt, iteracoes)
    return hmac.compare_digest(derivado, esperado)


SENHA_MINIMA_CARACTERES = 16


def _hash_senha_valido(guardado):
    """Formato do hash conferido sem verificar senha: algoritmo,
    iterações na faixa, salt de 16+ bytes e derivado de 32 bytes.
    Hash malformado (ex.: exemplo do secrets.toml.example colado
    sem preencher) não é credencial: o app fica fechado."""
    try:
        algoritmo, iteracoes, salt_b64, hash_b64 = \
            str(guardado).split("$")
        if algoritmo != "pbkdf2-sha256":
            return False
        if not (100_000 <= int(iteracoes) <= 5_000_000):
            return False
        salt = base64.b64decode(salt_b64, validate=True)
        derivado = base64.b64decode(hash_b64, validate=True)
    except (ValueError, TypeError):
        return False
    return len(salt) >= 16 and len(derivado) == 32


def estado_senha_app():
    """hash / ambas / texto_claro / texto_claro_curto /
    hash_invalido / sem_senha, sem expor valor."""
    guardado = _secret("APP_PASSWORD_HASH")
    claro = _secret("APP_PASSWORD")
    if guardado:
        if not _hash_senha_valido(guardado):
            return "hash_invalido"
        return "ambas" if claro else "hash"
    if claro:
        if len(str(claro)) < SENHA_MINIMA_CARACTERES:
            return "texto_claro_curto"
        return "texto_claro"
    return "sem_senha"


def credencial_app_valida():
    """True só com hash válido ou senha legada longa o bastante.
    É a condição para o app abrir (fail-closed)."""
    return estado_senha_app() in ("hash", "ambas", "texto_claro")


def linha_hash_senha_atual():
    """Linha pronta APP_PASSWORD_HASH da senha atual, ou None.

    Lê o secret no servidor e devolve só a linha do hash: a
    senha em si nunca aparece na tela, em log ou no retorno.
    """
    atual = _secret("APP_PASSWORD")
    if not atual:
        return None
    return f'APP_PASSWORD_HASH = "{gerar_hash_senha(atual)}"'


def senha_configurada():
    return bool(_secret("APP_PASSWORD_HASH") or _secret("APP_PASSWORD"))


def verificar_senha(senha):
    """True se a senha confere com o hash (ou, legado, com APP_PASSWORD)."""
    guardado = _secret("APP_PASSWORD_HASH")
    if guardado:
        return _verificar_hash_senha(senha, guardado)
    legado = _secret("APP_PASSWORD")
    if not legado:
        return False
    return hmac.compare_digest(
        hashlib.sha256(str(senha).encode()).hexdigest(),
        hashlib.sha256(str(legado).encode()).hexdigest())


def _registrar_falha_senha(agora=None):
    """Atraso progressivo: 1,2,4,8s e, da 5ª falha, bloqueio que
    dobra a cada nova falha (5min, 10min, ... teto de 1h)."""
    agora = time.time() if agora is None else agora
    _TENTATIVAS_SENHA["falhas"] += 1
    falhas = _TENTATIVAS_SENHA["falhas"]
    if falhas >= 5:
        atraso = min(300 * (2 ** (falhas - 5)), 3600)
    else:
        atraso = 2 ** (falhas - 1)
    _TENTATIVAS_SENHA["bloqueado_ate"] = agora + atraso
    return atraso


def _registrar_sucesso_senha():
    _TENTATIVAS_SENHA.update(falhas=0, bloqueado_ate=0.0)


def _segundos_bloqueio(agora=None):
    agora = time.time() if agora is None else agora
    return max(0.0, _TENTATIVAS_SENHA["bloqueado_ate"] - agora)

# --------------------------------------------------------------------------
# Manter conectado + Face ID (passkey/WebAuthn)
# --------------------------------------------------------------------------
# Princípios (OWASP Session Management / Authentication):
# - Token persistente longo e aleatório (secrets, 256 bits de
#   verificador), guardado no servidor só como hash com salt.
#   Formato seletor.verificador: o seletor localiza a linha, o
#   verificador nunca é gravado em claro, nunca vai para URL/log.
# - Expiração absoluta de 30 dias, rotação a cada entrada
#   automática (o token anterior morre), revogação ao sair, ao
#   trocar a senha (versao_senha) e em "Desconectar todos".
# - Cookie SameSite=Lax; Secure; Path=/ gravado por script do
#   próprio app. Limite honesto da plataforma: o Streamlit não
#   oferece cookie HttpOnly para o app, então o cookie é legível
#   por script da própria página. Compensação: token opaco de
#   alta entropia, hash no servidor, expiração, rotação,
#   revogação e reautenticação por senha em ação sensível.
#   A senha em si nunca é salva no navegador.
# - Face ID: WebAuthn/passkey. O app nunca recebe rosto nem
#   biometria; o aparelho desbloqueia a chave privada e assina
#   um desafio aleatório do servidor. Verificação completa no
#   servidor: desafio de uso único com expiração, origem, hash
#   do RP ID, flags de presença e verificação do usuário
#   (Face ID), contador anti-clone e assinatura ES256.

SESSAO_PERSISTENTE_SEGUNDOS = 30 * 24 * 3600
COOKIE_SESSAO = "md_sessao"
DESAFIO_PASSKEY_SEGUNDOS = 5 * 60


def _b64url_codificar(bruto):
    return base64.urlsafe_b64encode(bruto).decode("ascii").rstrip("=")


def _b64url_decodificar(texto, maximo=200_000):
    texto = str(texto or "")
    if len(texto) > maximo:
        raise ValueError("base64url grande demais")
    if not re.fullmatch(r"[A-Za-z0-9_-]*", texto):
        raise ValueError("base64url inválido")
    return base64.urlsafe_b64decode(
        texto + "=" * (-len(texto) % 4))


def _versao_senha():
    """Impressão da credencial atual: trocar a senha (ou migrar
    para hash) muda a versão e revoga sessões e passkeys."""
    material = (_secret("APP_PASSWORD_HASH")
                or _secret("APP_PASSWORD") or "")
    return hashlib.sha256(str(material).encode()).hexdigest()


def _hash_token(salt_b64, verificador):
    salt = _b64url_decodificar(salt_b64)
    return _b64url_codificar(hashlib.sha256(
        salt + verificador.encode("ascii")).digest())


def _linha_sessao(seletor):
    if USA_SUPABASE:
        linhas = _supabase_request(
            "GET", "sessoes_persistentes?select=*&seletor=eq."
            + urllib.parse.quote(seletor, safe="") + "&limit=1")
        return dict(linhas[0]) if linhas else None
    conn = conectar()
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS sessoes_persistentes ("
            "seletor TEXT PRIMARY KEY, token_hash TEXT NOT NULL,"
            " salt TEXT NOT NULL, versao_senha TEXT NOT NULL,"
            " criado_em INTEGER NOT NULL, expira_em INTEGER NOT NULL,"
            " ultimo_uso INTEGER NOT NULL, revogado_em INTEGER)")
        linha = conn.execute(
            "SELECT * FROM sessoes_persistentes WHERE seletor=?",
            (seletor,)).fetchone()
        return dict(linha) if linha else None
    finally:
        conn.close()


def _gravar_sessao(linha):
    if USA_SUPABASE:
        _supabase_request("POST", "sessoes_persistentes", linha,
                          prefer="return=minimal")
        return
    conn = conectar()
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS sessoes_persistentes ("
            "seletor TEXT PRIMARY KEY, token_hash TEXT NOT NULL,"
            " salt TEXT NOT NULL, versao_senha TEXT NOT NULL,"
            " criado_em INTEGER NOT NULL, expira_em INTEGER NOT NULL,"
            " ultimo_uso INTEGER NOT NULL, revogado_em INTEGER)")
        conn.execute(
            "INSERT INTO sessoes_persistentes VALUES (?,?,?,?,?,?,?,?)",
            (linha["seletor"], linha["token_hash"], linha["salt"],
             linha["versao_senha"], linha["criado_em"],
             linha["expira_em"], linha["ultimo_uso"],
             linha["revogado_em"]))
        conn.commit()
    finally:
        conn.close()


def _atualizar_sessao(seletor, campos):
    if USA_SUPABASE:
        _supabase_request(
            "PATCH", "sessoes_persistentes?seletor=eq."
            + urllib.parse.quote(seletor, safe=""), campos,
            prefer="return=minimal")
        return
    conn = conectar()
    try:
        atribuicoes = ", ".join(f"{c}=?" for c in campos)
        conn.execute(
            f"UPDATE sessoes_persistentes SET {atribuicoes}"
            " WHERE seletor=?",
            (*campos.values(), seletor))
        conn.commit()
    finally:
        conn.close()


def sessao_persistente_criar(agora=None):
    """Cria token novo; devolve (token, seletor) ou (None, None)
    se o banco recusar (ex.: SQL de atualização não executado).
    Só deve ser chamado após senha ou passkey corretas."""
    agora = int(time.time() if agora is None else agora)
    seletor = _b64url_codificar(secrets.token_bytes(16))
    verificador = _b64url_codificar(secrets.token_bytes(32))
    salt = _b64url_codificar(secrets.token_bytes(16))
    linha = {
        "seletor": seletor,
        "token_hash": _hash_token(salt, verificador),
        "salt": salt,
        "versao_senha": _versao_senha(),
        "criado_em": agora,
        "expira_em": agora + SESSAO_PERSISTENTE_SEGUNDOS,
        "ultimo_uso": agora,
        "revogado_em": None,
    }
    try:
        _gravar_sessao(linha)
    except Exception:
        return None, None
    return f"{seletor}.{verificador}", seletor


def _sessao_valida(linha, agora):
    return bool(
        linha and not linha.get("revogado_em")
        and int(linha.get("expira_em") or 0) > agora
        and hmac.compare_digest(str(linha.get("versao_senha") or ""),
                                _versao_senha()))


def sessao_persistente_validar_e_rotacionar(token, agora=None):
    """Valida o token do cookie e rotaciona: devolve
    (novo_token, seletor) ou (None, None) sem vazar o motivo.
    O verificador anterior deixa de valer na hora."""
    agora = int(time.time() if agora is None else agora)
    try:
        seletor, verificador = str(token or "").split(".", 1)
        if not (16 <= len(seletor) <= 64
                and 32 <= len(verificador) <= 128):
            return None, None
        linha = _linha_sessao(seletor)
    except Exception:
        return None, None
    if not _sessao_valida(linha, agora):
        return None, None
    esperado = _hash_token(linha["salt"], verificador)
    if not hmac.compare_digest(esperado, str(linha["token_hash"])):
        return None, None
    novo_verificador = _b64url_codificar(secrets.token_bytes(32))
    novo_salt = _b64url_codificar(secrets.token_bytes(16))
    try:
        _atualizar_sessao(seletor, {
            "token_hash": _hash_token(novo_salt, novo_verificador),
            "salt": novo_salt,
            "ultimo_uso": agora,
        })
    except Exception:
        return None, None
    return f"{seletor}.{novo_verificador}", seletor


def sessao_persistente_ativa(seletor, agora=None):
    """Reconfere revogação/expiração de uma sessão já aberta."""
    agora = int(time.time() if agora is None else agora)
    try:
        return _sessao_valida(_linha_sessao(seletor), agora)
    except Exception:
        return False


def sessao_persistente_revogar(seletor, agora=None):
    if not seletor:
        return
    agora = int(time.time() if agora is None else agora)
    try:
        _atualizar_sessao(seletor, {"revogado_em": agora})
    except Exception:
        pass


def sessoes_persistentes_revogar_todas(agora=None):
    agora = int(time.time() if agora is None else agora)
    try:
        if USA_SUPABASE:
            _supabase_request(
                "PATCH",
                "sessoes_persistentes?revogado_em=is.null",
                {"revogado_em": agora}, prefer="return=minimal")
        else:
            conn = conectar()
            try:
                conn.execute(
                    "UPDATE sessoes_persistentes SET revogado_em=?"
                    " WHERE revogado_em IS NULL", (agora,))
                conn.commit()
            finally:
                conn.close()
    except Exception:
        pass


def _cookie_sessao_ler():
    try:
        return st.context.cookies.get(COOKIE_SESSAO)
    except Exception:
        return None


def _renderizar_cookie_sessao():
    """Grava ou apaga o cookie pendente (uma vez por rerun).
    SameSite=Lax e Secure; HttpOnly não é oferecido pelo
    Streamlit ao app (limite declarado na ajuda da caixa
    manter conectado)."""
    if "_cookie_sessao_pendente" not in st.session_state:
        return
    valor = st.session_state.pop("_cookie_sessao_pendente")
    if valor:
        atribuicao = (
            f"{COOKIE_SESSAO}={valor}; "
            f"Max-Age={SESSAO_PERSISTENTE_SEGUNDOS}; "
            "Path=/; SameSite=Lax; Secure")
    else:
        atribuicao = (f"{COOKIE_SESSAO}=; Max-Age=0; Path=/; "
                      "SameSite=Lax; Secure")
    script = ("<script>document.cookie="
              + json.dumps(atribuicao) + ";</script>")
    with st.container(key="cookie_sessao"):
        st.iframe(script, width=1, height=1)


# ---- Tema lembrado neste aparelho ----
# Preferência não sensível ("escuro"/"claro"): cookie de 1 ano
# lido antes da tela de senha (ela já abre no tema salvo) e
# cópia na tabela configuracao (chave tema_preferencia), que
# reaplica após o login se o cookie não persistir no ambiente.
# Sair NÃO apaga tema: só a sessão é revogada.
COOKIE_TEMA = "md_tema"
TEMA_COOKIE_SEGUNDOS = 365 * 24 * 60 * 60


def _tema_cookie_ler():
    try:
        valor = st.context.cookies.get(COOKIE_TEMA)
    except Exception:
        return None
    if valor == "escuro":
        return True
    if valor == "claro":
        return False
    return None


def _renderizar_cookie_tema():
    if "_cookie_tema_pendente" not in st.session_state:
        return
    escuro = bool(st.session_state.pop("_cookie_tema_pendente"))
    atribuicao = (
        f"{COOKIE_TEMA}={'escuro' if escuro else 'claro'}; "
        f"Max-Age={TEMA_COOKIE_SEGUNDOS}; "
        "Path=/; SameSite=Lax; Secure")
    script = ("<script>document.cookie="
              + json.dumps(atribuicao) + ";</script>")
    with st.container(key="cookie_tema"):
        st.iframe(script, width=1, height=1)


def carregar_tema_preferencia():
    """True/False salvo no banco, ou None se nunca escolheu."""
    texto = None
    if USA_SUPABASE:
        try:
            linhas = _supabase_request(
                "GET", "configuracao?select=valor"
                       "&chave=eq.tema_preferencia&limit=1")
            if linhas:
                texto = linhas[0].get("valor")
        except Exception:
            texto = None
    if texto is None:
        try:
            conn = conectar()
            linha = conn.execute(
                "SELECT valor FROM meta"
                " WHERE chave = 'tema_preferencia'").fetchone()
            conn.close()
            if linha:
                texto = linha[0]
        except Exception:
            texto = None
    try:
        dados = json.loads(texto) if texto else None
    except (ValueError, TypeError):
        dados = None
    if isinstance(dados, dict) and isinstance(
            dados.get("escuro"), bool):
        return dados["escuro"]
    return None


def gravar_tema_preferencia(escuro):
    texto = json.dumps({"escuro": bool(escuro)})
    if USA_SUPABASE:
        try:
            _supabase_request(
                "POST", "configuracao",
                {"chave": "tema_preferencia", "valor": texto},
                prefer="resolution=merge-duplicates,return=minimal")
        except Exception:
            pass
    try:
        conn = conectar()
        conn.execute(
            "INSERT INTO meta (chave, valor)"
            " VALUES ('tema_preferencia', ?)"
            " ON CONFLICT(chave) DO UPDATE"
            " SET valor = excluded.valor", (texto,))
        conn.commit()
        conn.close()
    except Exception:
        pass


# ---- Passkeys (WebAuthn) ----

def _linha_passkey(credential_id):
    if USA_SUPABASE:
        linhas = _supabase_request(
            "GET", "passkeys?select=*&credential_id=eq."
            + urllib.parse.quote(credential_id, safe="") + "&limit=1")
        return dict(linhas[0]) if linhas else None
    conn = conectar()
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS passkeys ("
            "credential_id TEXT PRIMARY KEY, chave_x TEXT NOT NULL,"
            " chave_y TEXT NOT NULL,"
            " contador INTEGER NOT NULL DEFAULT 0,"
            " versao_senha TEXT NOT NULL,"
            " criado_em INTEGER NOT NULL, ultimo_uso INTEGER,"
            " revogado_em INTEGER)")
        linha = conn.execute(
            "SELECT * FROM passkeys WHERE credential_id=?",
            (credential_id,)).fetchone()
        return dict(linha) if linha else None
    finally:
        conn.close()


def passkeys_ativas():
    """Passkeys não revogadas da versão atual da senha."""
    try:
        if USA_SUPABASE:
            linhas = _supabase_request(
                "GET", "passkeys?select=*&revogado_em=is.null"
                "&order=criado_em.asc&limit=20")
            linhas = [dict(l) for l in linhas]
        else:
            conn = conectar()
            try:
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS passkeys ("
                    "credential_id TEXT PRIMARY KEY,"
                    " chave_x TEXT NOT NULL, chave_y TEXT NOT NULL,"
                    " contador INTEGER NOT NULL DEFAULT 0,"
                    " versao_senha TEXT NOT NULL,"
                    " criado_em INTEGER NOT NULL, ultimo_uso INTEGER,"
                    " revogado_em INTEGER)")
                linhas = [dict(l) for l in conn.execute(
                    "SELECT * FROM passkeys"
                    " WHERE revogado_em IS NULL"
                    " ORDER BY criado_em").fetchall()]
            finally:
                conn.close()
    except Exception:
        return []
    versao = _versao_senha()
    return [l for l in linhas
            if hmac.compare_digest(str(l.get("versao_senha") or ""),
                                   versao)]


def _gravar_passkey(linha):
    if USA_SUPABASE:
        _supabase_request("POST", "passkeys", linha,
                          prefer="return=minimal")
        return
    conn = conectar()
    try:
        conn.execute(
            "INSERT INTO passkeys VALUES (?,?,?,?,?,?,?,?)",
            (linha["credential_id"], linha["chave_x"],
             linha["chave_y"], linha["contador"],
             linha["versao_senha"], linha["criado_em"],
             linha["ultimo_uso"], linha["revogado_em"]))
        conn.commit()
    finally:
        conn.close()


def _atualizar_passkey(credential_id, campos):
    if USA_SUPABASE:
        _supabase_request(
            "PATCH", "passkeys?credential_id=eq."
            + urllib.parse.quote(credential_id, safe=""), campos,
            prefer="return=minimal")
        return
    conn = conectar()
    try:
        atribuicoes = ", ".join(f"{c}=?" for c in campos)
        conn.execute(
            f"UPDATE passkeys SET {atribuicoes}"
            " WHERE credential_id=?",
            (*campos.values(), credential_id))
        conn.commit()
    finally:
        conn.close()


def passkeys_revogar_todas(agora=None):
    agora = int(time.time() if agora is None else agora)
    try:
        if USA_SUPABASE:
            _supabase_request(
                "PATCH", "passkeys?revogado_em=is.null",
                {"revogado_em": agora}, prefer="return=minimal")
        else:
            conn = conectar()
            try:
                conn.execute(
                    "UPDATE passkeys SET revogado_em=?"
                    " WHERE revogado_em IS NULL", (agora,))
                conn.commit()
            finally:
                conn.close()
    except Exception:
        pass


def _cbor_decodificar(dados, pos=0, profundidade=0):
    """CBOR mínimo (o subconjunto do attestationObject):
    inteiros, bytes, texto, lista, mapa, bool/null.
    Profundidade e tamanhos limitados: attestation malformado
    ou aninhado demais é recusado, nunca derruba o processo."""
    if profundidade > 16 or pos >= len(dados):
        raise ValueError("cbor inválido")
    inicial = dados[pos]
    pos += 1
    maior, menor = inicial >> 5, inicial & 0x1F
    if menor < 24:
        argumento = menor
    elif menor == 24:
        argumento = dados[pos]; pos += 1
    elif menor == 25:
        argumento = struct.unpack(">H", dados[pos:pos + 2])[0]
        pos += 2
    elif menor == 26:
        argumento = struct.unpack(">I", dados[pos:pos + 4])[0]
        pos += 4
    elif menor == 27:
        argumento = struct.unpack(">Q", dados[pos:pos + 8])[0]
        pos += 8
    else:
        raise ValueError("cbor não suportado")
    if maior == 0:
        return argumento, pos
    if maior == 1:
        return -1 - argumento, pos
    if maior in (2, 3) and pos + argumento > len(dados):
        raise ValueError("cbor truncado")
    if maior == 2:
        return dados[pos:pos + argumento], pos + argumento
    if maior == 3:
        return (dados[pos:pos + argumento].decode("utf-8"),
                pos + argumento)
    if maior == 4:
        if argumento > 10_000:
            raise ValueError("cbor grande demais")
        itens = []
        for _ in range(argumento):
            item, pos = _cbor_decodificar(
                dados, pos, profundidade + 1)
            itens.append(item)
        return itens, pos
    if maior == 5:
        if argumento > 10_000:
            raise ValueError("cbor grande demais")
        mapa = {}
        for _ in range(argumento):
            chave, pos = _cbor_decodificar(
                dados, pos, profundidade + 1)
            valor, pos = _cbor_decodificar(
                dados, pos, profundidade + 1)
            mapa[chave] = valor
        return mapa, pos
    if maior == 7:
        if menor == 20:
            return False, pos
        if menor == 21:
            return True, pos
        if menor == 22:
            return None, pos
    raise ValueError("cbor não suportado")


def _conferir_client_data(client_data_json, tipo, desafio_b64,
                          origem_esperada):
    dados = json.loads(client_data_json.decode("utf-8"))
    if dados.get("type") != tipo:
        raise ValueError("tipo de cerimônia inválido")
    if not hmac.compare_digest(str(dados.get("challenge") or ""),
                               desafio_b64):
        raise ValueError("desafio não confere")
    if dados.get("origin") != origem_esperada:
        raise ValueError("origem não confere")
    if dados.get("crossOrigin"):
        raise ValueError("origem cruzada recusada")


def _conferir_auth_data(auth_data, rp_id):
    """Devolve (flags, contador, resto) conferindo o hash do
    RP ID e exigindo presença + verificação do usuário
    (Face ID/biometria do aparelho, nunca foto ou câmera)."""
    if len(auth_data) < 37:
        raise ValueError("authenticatorData curto")
    if not hmac.compare_digest(
            auth_data[:32],
            hashlib.sha256(rp_id.encode()).digest()):
        raise ValueError("rpId não confere")
    flags = auth_data[32]
    if not flags & 0x01:
        raise ValueError("presença do usuário ausente")
    if not flags & 0x04:
        raise ValueError("verificação do usuário ausente")
    contador = struct.unpack(">I", auth_data[33:37])[0]
    return flags, contador, auth_data[37:]


def passkey_verificar_cadastro(resposta, desafio_b64, origem, rp_id,
                               agora=None):
    """Verifica o cadastro (attestation 'none', ES256) e grava
    só a chave pública. Devolve o credential_id ou levanta
    ValueError com motivo genérico para a tela."""
    agora = int(time.time() if agora is None else agora)
    try:
        client_data = _b64url_decodificar(
            resposta["response"]["clientDataJSON"])
        attestation = _b64url_decodificar(
            resposta["response"]["attestationObject"])
        credential_id = str(resposta["id"])
        _b64url_decodificar(credential_id)
    except Exception as erro:
        raise ValueError("resposta do aparelho inválida") from erro
    _conferir_client_data(client_data, "webauthn.create",
                          desafio_b64, origem)
    try:
        objeto, _ = _cbor_decodificar(attestation)
    except (ValueError, IndexError, RecursionError,
            UnicodeDecodeError) as erro:
        raise ValueError("resposta do aparelho inválida") from erro
    if not isinstance(objeto, dict) or objeto.get("fmt") != "none":
        raise ValueError("formato de attestation não aceito")
    auth_data = objeto.get("authData") or b""
    flags, contador, resto = _conferir_auth_data(auth_data, rp_id)
    if not flags & 0x40 or len(resto) < 18:
        raise ValueError("dados da credencial ausentes")
    tamanho_id = struct.unpack(">H", resto[16:18])[0]
    id_bruto = resto[18:18 + tamanho_id]
    if _b64url_codificar(id_bruto) != credential_id:
        raise ValueError("credential_id não confere")
    try:
        cose, _ = _cbor_decodificar(resto, 18 + tamanho_id)
    except (ValueError, IndexError, RecursionError,
            UnicodeDecodeError) as erro:
        raise ValueError("resposta do aparelho inválida") from erro
    if (not isinstance(cose, dict) or cose.get(1) != 2
            or cose.get(3) != -7 or cose.get(-1) != 1
            or len(cose.get(-2) or b"") != 32
            or len(cose.get(-3) or b"") != 32):
        raise ValueError("chave pública não suportada")
    existente = _linha_passkey(credential_id)
    if existente and not existente.get("revogado_em"):
        raise ValueError("esta passkey já está cadastrada")
    linha = {
        "credential_id": credential_id,
        "chave_x": _b64url_codificar(cose[-2]),
        "chave_y": _b64url_codificar(cose[-3]),
        "contador": int(contador),
        "versao_senha": _versao_senha(),
        "criado_em": agora,
        "ultimo_uso": None,
        "revogado_em": None,
    }
    if existente:
        _atualizar_passkey(credential_id, linha)
    else:
        _gravar_passkey(linha)
    return credential_id


def passkey_verificar_login(resposta, desafio_b64, origem, rp_id,
                            agora=None):
    """Verifica a assinatura do aparelho. Devolve True/False,
    sem vazar o motivo na tela de entrada."""
    agora = int(time.time() if agora is None else agora)
    try:
        credential_id = str(resposta["id"])
        linha = _linha_passkey(credential_id)
        if (not linha or linha.get("revogado_em")
                or not hmac.compare_digest(
                    str(linha.get("versao_senha") or ""),
                    _versao_senha())):
            return False
        client_data = _b64url_decodificar(
            resposta["response"]["clientDataJSON"])
        auth_data = _b64url_decodificar(
            resposta["response"]["authenticatorData"])
        assinatura = _b64url_decodificar(
            resposta["response"]["signature"])
        _conferir_client_data(client_data, "webauthn.get",
                              desafio_b64, origem)
        _flags, contador, _resto = _conferir_auth_data(
            auth_data, rp_id)
        guardado = int(linha.get("contador") or 0)
        if contador and guardado and contador <= guardado:
            return False  # possível clone da credencial
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.exceptions import InvalidSignature
        chave = ec.EllipticCurvePublicNumbers(
            int.from_bytes(_b64url_decodificar(linha["chave_x"]),
                           "big"),
            int.from_bytes(_b64url_decodificar(linha["chave_y"]),
                           "big"),
            ec.SECP256R1()).public_key()
        try:
            chave.verify(
                assinatura,
                auth_data + hashlib.sha256(client_data).digest(),
                ec.ECDSA(hashes.SHA256()))
        except InvalidSignature:
            return False
        _atualizar_passkey(credential_id, {
            "contador": int(contador), "ultimo_uso": agora})
        return True
    except Exception:
        return False


def _origem_e_rp():
    """Origem e RP ID da URL real do app. RP ID é o próprio
    host: passkey cadastrada aqui não serve em outro domínio."""
    try:
        url = str(st.context.url or "")
    except Exception:
        url = ""
    partes = urllib.parse.urlsplit(url)
    if partes.hostname and (partes.scheme == "https"
                            or partes.hostname in
                            ("localhost", "127.0.0.1")):
        return f"{partes.scheme}://{partes.netloc}", partes.hostname
    return None, None



# --------------------------------------------------------------------------
# Backup criptografado (MED-03): AES-256-GCM + PBKDF2-HMAC-SHA256
# --------------------------------------------------------------------------
# Envelope JSON versionado; a senha do backup é do dono e não é
# guardada em lugar nenhum. Sem a senha, o arquivo é inútil — e a
# restauração sem ela é impossível, por desenho.

BACKUP_FORMATO = "minhas-despesas-backup"
BACKUP_TAMANHO_MAXIMO = 5_000_000


def _aesgcm(chave):
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ImportError as erro:
        raise ValueError(
            "biblioteca cryptography não instalada") from erro
    return AESGCM(chave)


def _chave_backup(senha, salt, iteracoes):
    return hashlib.pbkdf2_hmac("sha256", str(senha).encode("utf-8"),
                               salt, int(iteracoes), dklen=32)


def criptografar_backup(dados, senha):
    """dados: dict serializável. Retorna bytes do envelope JSON."""
    if len(str(senha)) < 12:
        raise ValueError("senha do backup precisa de 12+ caracteres")
    salt, nonce = os.urandom(16), os.urandom(12)
    chave = _chave_backup(senha, salt, PBKDF2_ITERACOES)
    claro = json.dumps(dados, ensure_ascii=False).encode("utf-8")
    cifrado = _aesgcm(chave).encrypt(
        nonce, claro, BACKUP_FORMATO.encode("utf-8"))
    envelope = {
        "formato": BACKUP_FORMATO, "versao": 1,
        "kdf": "pbkdf2-sha256", "iteracoes": PBKDF2_ITERACOES,
        "salt": base64.b64encode(salt).decode("ascii"),
        "nonce": base64.b64encode(nonce).decode("ascii"),
        "dados": base64.b64encode(cifrado).decode("ascii"),
    }
    return json.dumps(envelope).encode("utf-8")


def descriptografar_backup(bruto, senha):
    """Valida envelope e devolve o dict. ValueError se algo não bater
    (senha errada e arquivo adulterado caem no mesmo erro genérico)."""
    if len(bruto) > BACKUP_TAMANHO_MAXIMO:
        raise ValueError("backup grande demais")
    try:
        envelope = json.loads(bruto.decode("utf-8"))
        if envelope.get("formato") != BACKUP_FORMATO:
            raise ValueError("formato")
        if int(envelope.get("versao")) != 1:
            raise ValueError("versao")
        if envelope.get("kdf") != "pbkdf2-sha256":
            raise ValueError("kdf")
        iteracoes = int(envelope["iteracoes"])
        if not (100_000 <= iteracoes <= 5_000_000):
            raise ValueError("iteracoes")
        salt = base64.b64decode(envelope["salt"], validate=True)
        nonce = base64.b64decode(envelope["nonce"], validate=True)
        cifrado = base64.b64decode(envelope["dados"], validate=True)
        if len(salt) != 16 or len(nonce) != 12:
            raise ValueError("tamanhos")
    except (ValueError, TypeError, KeyError, AttributeError,
            UnicodeDecodeError) as erro:
        raise ValueError("arquivo de backup inválido") from erro
    chave = _chave_backup(senha, salt, iteracoes)
    try:
        claro = _aesgcm(chave).decrypt(
            nonce, cifrado, BACKUP_FORMATO.encode("utf-8"))
    except Exception as erro:
        raise ValueError(
            "senha do backup incorreta ou arquivo adulterado") from erro
    dados = json.loads(claro.decode("utf-8"))
    if not isinstance(dados, dict):
        raise ValueError("arquivo de backup inválido")
    return dados


def montar_backup():
    dividas, _origem = listar_dividas()
    reservas, _origem_r = listar_reservas()
    metas, _origem_m = listar_metas()
    classificacoes, _oc = carregar_classificacao_contas()
    nomes_bancos, _on = carregar_nomes_bancos()
    marcacoes_destinos, _od = carregar_marcacoes_destinos()
    return {
        "nomes_bancos": {"versao": 1, "conexoes": nomes_bancos},
        "exportado_em": datetime.now(timezone.utc).isoformat(
            timespec="seconds"),
        "lancamentos": listar_lancamentos(),
        "dividas": dividas,
        "reservas": reservas,
        "metas": metas,
        "config": carregar_config(),
        "classificacao_contas": {"versao": 1,
                                 "contas": classificacoes},
        "destinos_recorrentes": {"versao": 1,
                                 "destinos": marcacoes_destinos},
    }


def _chave_conteudo(lanc):
    return "|".join(str(lanc.get(c) or "") for c in
                    ("data", "tipo", "categoria", "descricao",
                     "valor", "pagamento"))


def _pago_de(lanc):
    valor = lanc.get("pago")
    if valor is None or valor == "":
        return 1
    return 1 if int(valor) else 0


def restaurar_backup(dados, restaurar_config=False):
    """Importa lançamentos/dívidas do backup sem duplicar.

    Retorna contagens. Cada registro passa pela validação central.
    """
    if not isinstance(dados, dict):
        raise ValueError("backup inválido")
    lancamentos = dados.get("lancamentos") or []
    dividas = dados.get("dividas") or []
    reservas = dados.get("reservas") or []
    metas = dados.get("metas") or []
    if (len(lancamentos) > LISTAGEM_MAXIMA
            or len(dividas) > LEITURA_MAXIMA_SECUNDARIA
            or len(reservas) > LEITURA_MAXIMA_SECUNDARIA
            or len(metas) > LEITURA_MAXIMA_SECUNDARIA):
        raise ValueError("backup grande demais")
    importados = duplicados = rejeitados = 0
    conteudos_existentes = {
        _chave_conteudo(l)
        for l in listar_lancamentos(incluir_excluidos=True)}
    for lanc in lancamentos:
        if not isinstance(lanc, dict):
            rejeitados += 1
            continue
        try:
            if _chave_conteudo(lanc) in conteudos_existentes and not (
                    lanc.get("origem_id")):
                duplicados += 1
                continue
            origem = _texto_seguro(lanc.get("origem_id"), 200)
            if not origem:
                origem = "csv:" + hashlib.sha256(
                    _chave_conteudo(lanc).encode("utf-8")).hexdigest()[:40]
            criou = inserir_lancamento(
                lanc["data"], lanc["tipo"], lanc["categoria"],
                lanc["descricao"], float(lanc["valor"]),
                lanc.get("pagamento") or "Pix",
                int(lanc.get("recorrente") or 0),
                _pago_de(lanc), origem_id=origem,
                banco=_texto_seguro(lanc.get("banco"), 60) or None,
                conta=_texto_seguro(lanc.get("conta"), 80) or None,
                transferencia_interna=int(
                    lanc.get("transferencia_interna") or 0),
                transferencia_grupo=_texto_seguro(
                    lanc.get("transferencia_grupo"), 80) or None)
            if criou:
                importados += 1
                conteudos_existentes.add(_chave_conteudo(lanc))
            else:
                duplicados += 1
        except (KeyError, TypeError, ValueError):
            rejeitados += 1
    existentes, _origem = listar_dividas(incluir_excluidas=True)
    chaves = {(d["credor"], str(d.get("data_negativacao")),
               float(d.get("valor_original") or 0)) for d in existentes}
    chaves_auto = {d.get("origem_chave") for d in existentes
                   if d.get("origem_chave")}
    dividas_novas = 0
    for divida in dividas:
        if not isinstance(divida, dict):
            rejeitados += 1
            continue
        try:
            registro = validar_divida(
                divida.get("credor"), divida.get("valor_original"),
                divida.get("valor_atual"), divida.get("data_negativacao"),
                divida.get("status") or "negativada",
                divida.get("parcelas_total"), divida.get("parcelas_pagas"),
                divida.get("valor_parcela"), divida.get("vencimento"),
                divida.get("observacao"),
                origem=divida.get("origem") or "manual",
                origem_chave=divida.get("origem_chave"),
                banco=divida.get("banco") or "",
                conta=divida.get("conta") or "",
                tipo_automatica=divida.get("tipo_automatica") or "",
                oculta=divida.get("oculta") or 0,
                atualizado_em=divida.get("atualizado_em"))
        except ValueError:
            rejeitados += 1
            continue
        chave = (registro["credor"], str(registro["data_negativacao"]),
                 registro["valor_original"])
        if chave in chaves or (registro["origem_chave"]
                               and registro["origem_chave"]
                               in chaves_auto):
            duplicados += 1
            continue
        salvar_divida(registro)
        chaves.add(chave)
        if registro["origem_chave"]:
            chaves_auto.add(registro["origem_chave"])
        dividas_novas += 1
    existentes_r, _origem_r = listar_reservas(incluir_excluidas=True)
    chaves_r = {(r["nome"], str(r.get("data_prevista")),
                 float(r.get("valor") or 0)) for r in existentes_r}
    reservas_novas = 0
    for reserva in reservas:
        if not isinstance(reserva, dict):
            rejeitados += 1
            continue
        try:
            registro_r = validar_reserva(
                reserva.get("nome"), reserva.get("valor"),
                reserva.get("banco") or "",
                reserva.get("data_prevista"),
                reserva.get("observacao") or "",
                reserva.get("status") or "ativa")
        except ValueError:
            rejeitados += 1
            continue
        chave_r = (registro_r["nome"], str(registro_r["data_prevista"]),
                   registro_r["valor"])
        if chave_r in chaves_r:
            duplicados += 1
            continue
        salvar_reserva(registro_r)
        chaves_r.add(chave_r)
        reservas_novas += 1
    metas_novas = 0
    existentes_meta, _om = listar_metas(incluir_excluidas=True)
    chaves_meta = {(m["nome"], float(m.get("valor_alvo") or 0))
                   for m in existentes_meta}
    for meta in metas:
        if not isinstance(meta, dict):
            rejeitados += 1
            continue
        try:
            registro_m = validar_meta(
                meta.get("nome"), meta.get("valor_alvo"),
                meta.get("valor_acumulado") or 0,
                meta.get("contribuicao_mensal") or 0,
                meta.get("prazo"))
        except (ValueError, TypeError):
            rejeitados += 1
            continue
        chave_m = (registro_m["nome"], registro_m["valor_alvo"])
        if chave_m in chaves_meta:
            duplicados += 1
            continue
        salvar_meta(registro_m)
        chaves_meta.add(chave_m)
        metas_novas += 1
    if isinstance(dados.get("classificacao_contas"), dict):
        try:
            mapa = validar_classificacao_contas(
                dados["classificacao_contas"])
            for entrada in mapa.values():
                salvar_classificacao_conta(
                    entrada["banco"], entrada["rotulo"],
                    entrada["classe"], entrada["motivo"],
                    entrada["hash"],
                    em_dividas=entrada.get("em_dividas", True))
        except ValueError:
            rejeitados += 1
    if isinstance(dados.get("nomes_bancos"), dict):
        try:
            mapa_nomes = validar_nomes_bancos(dados["nomes_bancos"])
            atuais, _on = carregar_nomes_bancos()
            atuais = dict(atuais)
            atuais.update(mapa_nomes)
            _gravar_nomes_bancos(
                validar_nomes_bancos({"conexoes": atuais}))
        except ValueError:
            rejeitados += 1
    if isinstance(dados.get("destinos_recorrentes"), dict):
        try:
            mapa_destinos = validar_marcacoes_destinos(
                dados["destinos_recorrentes"])
            for chave_dest, entrada in mapa_destinos.items():
                salvar_marcacao_destino(
                    chave_dest, entrada["classe"], entrada["meta"],
                    rotulo=entrada.get("rotulo") or "",
                    base_mensal=entrada.get("base_mensal") or 0,
                    hoje=(date.fromisoformat(entrada["marcado_em"])
                          if entrada.get("marcado_em")
                          else None))
        except ValueError:
            rejeitados += 1
    config_restaurada = False
    if restaurar_config and isinstance(dados.get("config"), dict):
        salvar_config(dados["config"])
        config_restaurada = True
    registrar_auditoria(
        "backup_restaurado",
        f"lancamentos={importados} dividas={dividas_novas} "
        f"reservas={reservas_novas}")
    return {"importados": importados, "duplicados": duplicados,
            "rejeitados": rejeitados, "dividas_novas": dividas_novas,
            "reservas_novas": reservas_novas,
            "metas_novas": metas_novas,
            "config_restaurada": config_restaurada}


# --------------------------------------------------------------------------
# Interface
# --------------------------------------------------------------------------


def _css_tema_bruto(escuro=False):
    """Layout de aplicativo bancário calculado para iPhone 13
    (390x844 pontos CSS, Safari/atalho), desktop preservado.

    Áreas do CSS, nesta ordem: tokens, base e áreas seguras,
    tipografia, cabeçalho, navegação, cartões e saldo, botões,
    formulários, listas e tabelas, gráficos, alertas, mobile
    (<=480px, cobre os 390px do iPhone 13) e acessibilidade.
    Seletores preferem data-testid e classes próprias do app;
    classes internas geradas do Streamlit são evitadas.
    Limitação declarada: o Streamlit controla a meta viewport,
    então env(safe-area-inset-*) só rende o efeito completo se
    o viewport-fit=cover estiver ativo na página servida; os
    paddings mínimos garantem respiro de qualquer forma.
    """
    if escuro:
        # Preto de verdade (ordem do dono, 29/12): fundo preto,
        # superfícies cinza bem escuro com borda visível, texto
        # e sinais claros o bastante para WCAG 2.2 AA no preto.
        fundo, superficie, texto, suave, borda, trilho = (
            "#000000", "#101010", "#F5F5F5", "#BDBDBD", "#333333",
            "#1F1F1F")
        primaria, primaria_viva, cabecalho_b = (
            "#0F766E", "#2DD4BF", "#0B5A52")
        negativo, positivo, alerta = "#F87171", "#2DD4BF", "#FBBF24"
        sombra = "0 8px 24px rgba(0,0,0,.65)"
        vidro = "rgba(0,0,0,.9)"
    else:
        fundo, superficie, texto, suave, borda, trilho = (
            "#F7FAF9", "#FFFFFF", "#10201D", "#43554F", "#DCE7E3",
            "#E3EBE8")
        primaria, primaria_viva, cabecalho_b = (
            "#0B5A52", "#0F766E", "#0F766E")
        negativo, positivo, alerta = "#B91C1C", "#0F766E", "#B45309"
        sombra = "0 8px 24px rgba(8,63,59,.08)"
        vidro = "rgba(247,250,249,.88)"
    bloco_preto = '\n  /* Tema preto 29/12: widgets nativos acompanham. */\n  .stApp { background:#000 !important; }\n  div[data-testid="stTextInputRootElement"],\n  .react-aria-ComboBox>div, .react-aria-DateField>div,\n  div[data-baseweb="select"]>div, div[data-baseweb="textarea"] {\n    background:#101010 !important; border:1px solid #333 !important;\n    color:#F5F5F5 !important; }\n  div[data-testid="stTextInput"] input,\n  div[data-testid="stNumberInput"] input,\n  div[data-testid="stDateInput"] input,\n  div[data-testid="stSelectbox"] input,\n  div[data-testid="stSelectbox"] button,\n  div[data-baseweb="textarea"] textarea {\n    background:transparent !important; color:#F5F5F5 !important; }\n  div[data-testid="stCheckbox"] label>div:first-of-type,\n  div[data-testid="stToggle"] label>span:first-child {\n    background:#1F1F1F !important; border:1px solid #4D4D4D !important; }\n  div[data-testid="stAlert"]>div { background:#141414 !important;\n    color:#F5F5F5 !important; border:1px solid #333; }\n  div[data-testid="stExpander"] details { background:#101010 !important;\n    border:1px solid #333 !important; color:#F5F5F5 !important; }\n  ul[data-baseweb="menu"], li[role="option"],\n  .react-aria-ListBox { background:#141414 !important;\n    color:#F5F5F5 !important; }\n  div[data-testid="stVegaLiteChart"] svg text,\n  div[data-testid="stArrowVegaLiteChart"] svg text {\n    fill:#BDBDBD !important; }\n  .cartao-saldo { border:1px solid #14532D; } [class*=st-key-detalhe_btn_] .stButton button,a{color:#2DD4BF !important} button[aria-label$=\"password\"],button[aria-label^=\"Help for\"]{color:#BDBDBD !important} [data-testid=stTooltipHoverTarget] svg{fill:#BDBDBD !important;color:#BDBDBD !important}\n' if escuro else ""
    return f"""
<style>

  /* ===== Tokens ===== */
  :root {{ --fundo:{fundo}; --superficie:{superficie}; --texto:{texto};
    --suave:{suave}; --borda:{borda}; --trilho:{trilho};
    --primaria:{primaria}; --primaria-viva:{primaria_viva};
    --cabecalho-b:{cabecalho_b}; --negativo:{negativo};
    --positivo:{positivo}; --alerta:{alerta};
    --raio-cartao:20px; --raio-controle:14px;
    --sombra:{sombra}; --vidro:{vidro};
    --margem:max(16px, env(safe-area-inset-left));
    --margem-dir:max(16px, env(safe-area-inset-right)); }}

  /* ===== Base e áreas seguras ===== */
  html {{ -webkit-text-size-adjust:100%; }}
  body {{ overscroll-behavior-y:none; }}
  .stApp {{ background:var(--fundo); color:var(--texto); }}
  .block-container {{ max-width:880px; margin:0 auto;
    padding:calc(16px + env(safe-area-inset-top)) var(--margem-dir)
            calc(104px + env(safe-area-inset-bottom)) var(--margem);
    overflow-x:clip; }}
  header[data-testid="stHeader"] {{ background:transparent; }}
  footer {{ visibility:hidden; }}
  .st-key-cookie_sessao {{ display:none !important; }}

  /* ===== Tipografia (escala clara, números tabulares) ===== */
  html, body, [class*="css"], button, input, select, textarea {{
    font-family:-apple-system, BlinkMacSystemFont, Inter,
                 "Segoe UI", Roboto, Helvetica, Arial, sans-serif; }}
  body, p, li {{ font-size:1rem; line-height:1.55; }}
  h1 {{ font-size:1.55rem !important; font-weight:750;
    letter-spacing:-.02em; line-height:1.15;
    margin:0 0 4px !important; }}
  h2 {{ font-size:1.14rem !important; font-weight:700;
    letter-spacing:-.01em; margin:28px 0 10px !important; }}
  h3 {{ font-size:1rem !important; font-weight:650;
    letter-spacing:-.005em; margin:22px 0 8px !important; }}
  h4 {{ font-size:.92rem !important; font-weight:650;
    margin:18px 0 6px !important; }}
  [data-testid="stMetricValue"], .numero, .vencimento,
  .linha-analise {{ font-variant-numeric:tabular-nums;
    letter-spacing:-.01em; }}
  [data-testid="stCaptionContainer"] {{ opacity:.85;
    font-size:.88rem; line-height:1.5; }}

  /* ===== Cabeçalho compacto e fixo no topo ===== */
  .st-key-cabecalho_app {{ position:sticky;
    top:calc(0px + env(safe-area-inset-top)); z-index:60;
    background:var(--vidro); backdrop-filter:blur(14px);
    -webkit-backdrop-filter:blur(14px);
    border-bottom:1px solid var(--borda);
    margin:0 calc(-1 * var(--margem-dir)) 16px
           calc(-1 * var(--margem));
    padding:10px var(--margem-dir) 10px var(--margem); }}
  .st-key-cabecalho_app h1 {{ font-size:1.18rem !important;
    font-weight:700; }}
  .st-key-cabecalho_app [data-testid="stImage"] img {{
    border-radius:14px; }}

  /* ===== Navegação em pílulas (desktop: topo; mobile: base) ===== */
  div[data-testid="stSegmentedControl"] {{ margin:8px 0 16px; }}
  div[data-testid="stSegmentedControl"] > div {{
    display:flex; flex-wrap:nowrap; gap:8px; overflow-x:auto;
    padding:4px 2px 8px; scrollbar-width:none;
    -webkit-overflow-scrolling:touch; }}
  div[data-testid="stSegmentedControl"] > div::-webkit-scrollbar {{
    display:none; }}
  div[data-testid="stSegmentedControl"] button {{
    flex:0 0 auto; min-height:48px; padding:10px 18px;
    border-radius:999px !important;
    border:1px solid var(--borda) !important;
    background:var(--superficie) !important;
    color:var(--texto) !important; font-weight:700;
    font-size:.98rem; white-space:nowrap; cursor:pointer;
    transition:background .15s ease, color .15s ease,
               transform .1s ease; }}
  div[data-testid="stSegmentedControl"] button:active {{
    transform:scale(.97); }}
  div[data-testid="stSegmentedControl"] button[aria-checked="true"],
  div[data-testid="stSegmentedControl"] button[aria-pressed="true"] {{
    background:var(--primaria) !important;
    border-color:var(--primaria) !important;
    color:#FFFFFF !important; }}

  /* ===== Cartão de saldo e cartões de seção ===== */
  .cartao-saldo {{ background:linear-gradient(145deg,#0B5A52,#083F3B);
    color:#FFFFFF; border-radius:24px; padding:24px;
    margin:8px 0 16px; box-shadow:var(--sombra); }}
  .cartao-saldo .rotulo {{ font-size:.8rem; font-weight:700;
    text-transform:uppercase; letter-spacing:.08em;
    color:#BFE8E1; }}
  .cartao-saldo .valor {{ font-size:2.6rem; font-weight:800;
    line-height:1.12; font-variant-numeric:tabular-nums;
    margin:4px 0; overflow-wrap:anywhere; }}
  .cartao-saldo .detalhe {{ font-size:.92rem; color:#E6F4F1;
    line-height:1.5; }}
  .cartao-saldo.negativo {{ background:linear-gradient(145deg,#991B1B,#7F1D1D); }}
  .cartao-saldo.negativo .rotulo {{ color:#F5C6C6; }}
  .cartao-saldo.negativo .detalhe {{ color:#FBEAEA; }}
  [data-testid="stMetric"] {{ background:var(--superficie);
    border:1px solid var(--borda); border-radius:var(--raio-cartao);
    padding:16px; box-shadow:var(--sombra); height:100%; }}
  [data-testid="stMetricLabel"] {{ color:var(--suave);
    font-weight:600; font-size:.88rem; }}
  [data-testid="stMetricLabel"] p {{ overflow-wrap:break-word;
    white-space:normal; text-overflow:clip; }}
  [data-testid="stMetricValue"] {{
    font-size:clamp(.92rem,3.8vw,1.45rem); font-weight:700;
    overflow-wrap:break-word; white-space:normal;
    text-overflow:clip; overflow:visible; }}
  [data-testid="stMetricValue"] .stMarkdownEllipsis,
  [data-testid="stMetricLabel"] .stMarkdownEllipsis {{
    white-space:normal !important; text-overflow:clip !important;
    overflow:visible !important; }}
  [data-testid="stMetricValue"] p {{
    white-space:normal !important; overflow-wrap:break-word; }}
  div[data-testid="stVerticalBlockBorderWrapper"] {{
    border-radius:var(--raio-cartao) !important;
    border-color:var(--borda) !important;
    background:var(--superficie); box-shadow:var(--sombra); }}
  div[data-testid="stForm"], div[data-testid="stExpander"] {{
    border-radius:var(--raio-cartao); background:var(--superficie);
    border:1px solid var(--borda); }}
  div[data-testid="stExpander"] summary {{ min-height:48px;
    display:flex; align-items:center; padding:8px 16px; }}
  div[data-testid="stAlert"] {{ border-radius:16px;
    padding:14px 16px; }}

  /* ===== Botões: alvo grande, largura total, retorno imediato ===== */
  .stButton button, .stDownloadButton button,
  div[data-testid="stFormSubmitButton"] button {{
    width:100%; min-height:52px; border-radius:var(--raio-controle);
    font-weight:650; font-size:.97rem; white-space:normal;
    height:auto; line-height:1.35; padding:12px 16px;
    transition:filter .15s ease, transform .1s ease;
    -webkit-tap-highlight-color:transparent; }}
  .stButton button:hover,
  .stDownloadButton button:hover {{ filter:brightness(1.06); }}
  .stButton button:active,
  .stDownloadButton button:active,
  div[data-testid="stFormSubmitButton"] button:active {{
    transform:scale(.985); }}
  /* Linhas clicáveis: texto à esquerda, alvo confortável. */
  [class*="st-key-drill_"] .stButton button,
  div[class*="st-key-drill_"] button {{
    text-align:left; justify-content:flex-start;
    white-space:normal; height:auto; min-height:52px;
    padding:14px 16px; line-height:1.45;
    background:var(--superficie); border:1px solid var(--borda);
    border-radius:16px; box-shadow:var(--sombra); }}

  /* ===== Formulários: uma coluna, rótulo acima, sem zoom ===== */
  input, select, textarea {{ font-size:16px !important; }}
  div[data-testid="stTextInput"] input,
  div[data-testid="stNumberInput"] input,
  div[data-testid="stDateInput"] input,
  div[data-baseweb="select"] > div {{ min-height:52px;
    border-radius:var(--raio-controle) !important; }}
  div[data-baseweb="input"], div[data-baseweb="select"] > div,
  div[data-baseweb="textarea"] {{
    background:var(--superficie) !important;
    border-color:var(--borda) !important;
    border-radius:var(--raio-controle) !important; }}
  div[data-baseweb="input"] input,
  div[data-baseweb="textarea"] textarea,
  div[data-baseweb="select"] * {{ color:var(--texto) !important; }}
  label, [data-testid="stWidgetLabel"] p,
  [data-testid="stCaptionContainer"],
  [data-testid="stCaptionContainer"] p,
  div[data-testid="stExpander"] summary p {{
    color:var(--texto) !important; }}
  [data-testid="stWidgetLabel"] p {{ font-weight:600;
    font-size:.92rem; }}
  div[data-testid="stToggle"] label,
  div[data-testid="stCheckbox"] label,
  div[data-testid="stRadio"] label {{ min-height:48px;
    display:flex; align-items:center; }}
  div[data-testid="stSlider"] {{ padding:12px 4px; }}

  /* ===== Listas compactas agrupadas (padrão bancário) =====
     Um cartão só por lista, divisórias finas, nome à esquerda,
     valor à direita com números tabulares, detalhe em segunda
     linha legível. Linha de ~56px em vez de botão gigante +
     legenda (~110px): lê com precisão e ocupa metade. */
  .lista-compacta {{ background:var(--superficie);
    border:1px solid var(--borda); border-radius:18px;
    padding:4px 16px; margin:6px 0 14px;
    box-shadow:0 1px 2px rgba(8,63,59,.04),
               0 8px 24px rgba(8,63,59,.05); }}
  .linha-c {{ display:flex; justify-content:space-between;
    align-items:center; gap:12px; min-height:56px;
    padding:10px 0;
    border-bottom:1px solid
      color-mix(in srgb, var(--borda) 55%, transparent); }}
  .linha-c:last-child {{ border-bottom:none; }}
  .linha-c .info {{ min-width:0; flex:1 1 auto; }}
  .linha-c .titulo {{ font-weight:600; font-size:.95rem;
    line-height:1.32; white-space:normal; overflow-wrap:anywhere; }}
  .linha-c .detalhe {{ color:var(--suave); font-size:.8rem;
    line-height:1.42; margin-top:1px; white-space:normal;
    overflow-wrap:anywhere; }}
  .linha-c .valor {{ font-weight:650; font-size:.96rem;
    white-space:nowrap; text-align:right;
    font-variant-numeric:tabular-nums; }}
  .avatar {{ flex:0 0 40px; width:40px; height:40px;
    border-radius:50%; display:flex; align-items:center;
    justify-content:center; font-weight:700; font-size:.95rem;
    color:#10201D; letter-spacing:0; }}
  .grupo-cabecalho {{ display:flex; justify-content:space-between;
    align-items:baseline; gap:12px; margin:20px 2px 8px; }}
  .grupo-cabecalho .grupo-titulo {{ font-size:.86rem;
    font-weight:700; letter-spacing:.06em;
    text-transform:uppercase; color:var(--suave); }}
  .grupo-cabecalho .grupo-total {{ font-size:.92rem;
    font-weight:650; font-variant-numeric:tabular-nums;
    white-space:nowrap; }}
  .chip {{ display:inline-block; padding:2px 9px;
    border-radius:999px; font-size:.72rem; font-weight:650;
    background:var(--trilho); color:var(--texto);
    vertical-align:1px; }}
  .linha-c .valor.negativo {{ color:var(--negativo); }}
  .linha-c .valor.positivo {{ color:var(--positivo); }}
  .linha-c .valor.alerta {{ color:var(--alerta); }}
  .linha-c.forte .titulo {{ font-weight:650; }}
  .linha-c.forte .valor {{ font-weight:700; font-size:1rem; }}
  /* Linha clicável: HTML compacto + chevron de 48px. */
  [class*="st-key-linha_clicavel_"] {{ margin:0 0 8px;
    background:var(--superficie); border:1px solid var(--borda);
    border-radius:16px; padding:2px 8px 2px 16px;
    box-shadow:0 1px 2px rgba(8,63,59,.04); }}
  [class*="st-key-linha_clicavel_"]
    div[data-testid="stHorizontalBlock"] {{
    flex-wrap:nowrap !important; gap:4px !important;
    align-items:center; padding:2px 0; }}
  [class*="st-key-linha_clicavel_"] .linha-c {{
    border-bottom:none; min-height:52px; padding:6px 0; }}
  [class*="st-key-linha_clicavel_"]
    div[data-testid="stHorizontalBlock"]
    > div[data-testid="stColumn"]:first-child {{
    flex:1 1 auto !important; min-width:0 !important; }}
  [class*="st-key-linha_clicavel_"]
    div[data-testid="stHorizontalBlock"]
    > div[data-testid="stColumn"]:last-child {{
    flex:0 0 48px !important; min-width:48px !important; }}
  [class*="st-key-linha_clicavel_"] .stButton button {{
    min-height:48px; padding:4px 0; font-size:1.25rem;
    font-weight:400; background:transparent; border:none;
    color:var(--suave); box-shadow:none; }}
  .linha-analise strong {{ font-weight:650; }}
  .vencimento, .linha-analise {{ display:flex;
    justify-content:space-between; align-items:center; gap:12px;
    min-width:0; background:var(--superficie); color:var(--texto);
    border-bottom:1px solid var(--borda);
    padding:8px 2px; min-height:52px; }}
  .vencimento > div, .linha-analise > div {{ min-width:0;
    overflow-wrap:anywhere; }}
  .vencimento .quando, .linha-analise .quando {{
    color:var(--suave); font-size:.82rem; }}
  .barra-fundo {{ background:var(--trilho); border-radius:999px;
    height:10px; overflow:hidden; margin:8px 0 4px; }}
  .barra-preenchimento {{ height:100%; border-radius:999px;
    background:{"#2DD4BF" if escuro else "#0F766E"}; }}
  .barra-preenchimento.atencao {{ background:var(--alerta); }}
  .barra-preenchimento.estourado {{ background:var(--negativo); }}
  .selo {{ display:inline-block; padding:3px 10px;
    border-radius:999px; font-size:.78rem; font-weight:700; }}
  .selo-negativada {{ background:#FEE2E2; color:#7F1D1D; }}
  .selo-negociacao {{ background:#FEF3C7; color:#78350F; }}
  .selo-acordada {{ background:#DBEAFE; color:#1E3A8A; }}
  .selo-quitada {{ background:#DCFCE7; color:#14532D; }}

  /* ===== Tabelas e gráficos ===== */
  div[data-testid="stDataFrame"], div[data-testid="stTable"] {{
    overflow-x:auto; -webkit-overflow-scrolling:touch;
    border:1px solid var(--borda);
    border-radius:var(--raio-cartao); background:var(--superficie);
    font-size:.92rem; }}
  div[data-testid="stVegaLiteChart"],
  div[data-testid="stArrowVegaLiteChart"],
  div[data-testid="stPlotlyChart"] {{ max-width:100%;
    overflow-x:auto; }}

  /* ===== Mobile: iPhone 13, 390px de largura CSS ===== */
  @media (max-width:480px) {{
    .block-container {{ max-width:100%;
      padding:calc(10px + env(safe-area-inset-top)) var(--margem-dir)
              calc(112px + env(safe-area-inset-bottom)) var(--margem); }}
    h1 {{ font-size:1.3rem !important; }}
    h2 {{ font-size:1.1rem !important; margin-top:24px !important; }}
    .cartao-saldo {{ padding:22px 20px; border-radius:22px; }}
    .cartao-saldo .valor {{ font-size:2.25rem; }}
    /* Colunas viram grade de 2 no máximo: nunca espreme valor. */
    div[data-testid="stHorizontalBlock"] {{ flex-wrap:wrap;
      gap:12px; }}
    div[data-testid="stHorizontalBlock"]
      > div[data-testid="stColumn"] {{
      flex:1 1 calc(50% - 6px) !important;
      min-width:min(150px,100%); }}
    /* Navegação principal fixa na base, ao alcance do polegar,
       acima do home indicator, com vidro fosco. */
    .st-key-nav_principal {{ position:fixed; left:0; right:0;
      bottom:0; z-index:80; background:var(--vidro);
      backdrop-filter:blur(16px);
      -webkit-backdrop-filter:blur(16px);
      border-top:1px solid var(--borda);
      padding:8px var(--margem-dir)
              calc(8px + env(safe-area-inset-bottom)) var(--margem); }}
    .st-key-nav_principal div[data-testid="stSegmentedControl"] {{
      margin:0; }}
    .st-key-nav_principal div[data-testid="stSegmentedControl"]
      > div {{ padding:2px 2px 4px; }}
    div[data-testid="stSegmentedControl"] button {{
      padding:10px 16px; font-size:.95rem; }}
    [data-testid="stMetric"] {{ padding:14px; }} }}


  /* ===== Grade única de 8pt: tudo na mesma coluna visual =====
     Margens, cartões, controles e textos seguem a mesma escala
     (8/16/24/32), bordas esquerda/direita casando, sem caixa
     curta perdida nem px sobrando. Limite real do Streamlit:
     colunas são flex do framework; o respiro é controlado por
     gap e os pares de campos ocupam colunas iguais. */
  .block-container {{ padding-left:var(--margem);
    padding-right:var(--margem); }}
  div[data-testid="stVerticalBlock"] {{ gap:16px; }}
  div[data-testid="stElementContainer"] {{ margin:0; }}
  div[data-testid="stHorizontalBlock"] {{ gap:16px;
    align-items:stretch; }}
  div[data-testid="stHorizontalBlock"]
    > div[data-testid="stColumn"] {{ padding:0; }}
  div[data-testid="stMarkdownContainer"] p,
  [data-testid="stCaptionContainer"] p {{ margin:0;
    max-width:72ch; }}
  h2 {{ margin:32px 0 8px !important; }}
  h3 {{ margin:24px 0 8px !important; }}
  h4 {{ margin:16px 0 8px !important; }}
  [data-testid="stMetric"] {{ padding:16px; }}
  div[data-testid="stForm"] {{ padding:16px; }}
  div[data-testid="stAlert"] {{ margin:0; }}
  hr {{ margin:24px 0; border-color:var(--borda); }}
  .lista-compacta {{ margin:0 0 16px; }}
  .grupo-cabecalho {{ margin:24px 0 8px; }}
  .cartao-saldo {{ margin:0 0 16px; padding:24px; }}
  /* Controles preenchem o cartão; segmentados dividem a largura
     em partes iguais (a navegação de abas rola, por desenho). */
  div[data-testid="stTextInput"], div[data-testid="stNumberInput"],
  div[data-testid="stDateInput"], div[data-testid="stSelectbox"],
  div[data-testid="stTextArea"], div[data-testid="stSlider"],
  div[data-testid="stSegmentedControl"] {{ width:100%; }}
  div[data-testid="stSegmentedControl"] {{ margin:0 0 16px; }}
  div[data-testid="stSegmentedControl"] > div {{
    width:100%; gap:8px; padding:0; }}
  div[data-testid="stSegmentedControl"] button {{
    flex:1 1 0; justify-content:center; }}
  .st-key-nav_principal div[data-testid="stSegmentedControl"]
    > div {{ width:auto; overflow-x:auto; padding:2px 2px 4px; }}
  .st-key-nav_principal div[data-testid="stSegmentedControl"]
    button {{ flex:0 0 auto; }}
  div[data-testid="stExpander"] {{ margin:0; }}
  div[data-testid="stProgress"] {{ margin:8px 0; }}

  /* ===== Acessibilidade ===== */
  button:focus-visible, input:focus-visible,
  select:focus-visible, textarea:focus-visible,
  [tabindex]:focus-visible {{
    outline:3px solid var(--primaria-viva) !important;
    outline-offset:2px; }}

  /* ===== Correção UX/UI 28/12 (AUDITORIA-UXUI-CSS.md) =====
     Camada final, especificidade maior: valor nunca quebra,
     navegação de uma linha, cabeçalho compacto, nada cortado. */
  .block-container {{ overflow-x:visible; }}
  div[data-testid="stVerticalBlock"] {{ gap:12px; }}
  /* Colunas nunca estouram: min-width:0 em vez de 150px. */
  div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"] {{
    min-width:0 !important; }}
  /* Valor monetário é átomo: não quebra, não encolhe. */
  .linha-c .valor, .grupo-cabecalho .grupo-total,
  .linha-analise > div:last-child, .vencimento > div:last-child,
  [data-testid="stMetricValue"] {{
    white-space:nowrap !important; flex:0 0 auto !important;
    overflow-wrap:normal !important; word-break:normal !important;
    font-variant-numeric:tabular-nums; }}
  .linha-analise > div:first-child, .vencimento > div:first-child {{
    flex:1 1 auto; min-width:0; overflow-wrap:break-word; }}
  .linha-c .titulo {{ overflow-wrap:break-word;
    display:-webkit-box; -webkit-line-clamp:2;
    -webkit-box-orient:vertical; overflow:hidden; }}
  .linha-c .detalhe {{ overflow-wrap:break-word; }}
  .cartao-saldo .valor {{ overflow-wrap:normal; white-space:nowrap;
    font-size:clamp(1.7rem,8vw,2.6rem); }}
  /* Chevron integrado: sem caixa, alvo de 48px. */
  [class*="st-key-linha_clicavel_"] .stButton button {{
    background:transparent !important; border:none !important;
    box-shadow:none !important; width:48px; min-width:48px; }}
  /* Segmentados: uma linha, rolagem horizontal se não couber. */
  div[data-testid="stSegmentedControl"] div:has(> button) {{
    display:flex !important; flex-wrap:nowrap !important;
    overflow-x:auto !important; scrollbar-width:none;
    -webkit-overflow-scrolling:touch; max-width:100%; }}
  div[data-testid="stSegmentedControl"] div:has(> button)::-webkit-scrollbar {{
    display:none; }}
  div[data-testid="stSegmentedControl"] button {{
    flex:1 1 0; min-width:0; white-space:nowrap;
    overflow:hidden; text-overflow:ellipsis; }}
  /* Navegação principal: botões no tamanho do rótulo, uma linha. */
  .st-key-nav_principal div[data-testid="stSegmentedControl"] button {{
    flex:0 0 auto !important; min-height:44px; padding:8px 16px; }}
  /* Cabeçalho compacto: uma linha, controles em largura automática. */
  .st-key-cabecalho_app {{ padding-top:8px; padding-bottom:8px;
    margin-bottom:12px; }}
  .st-key-cabecalho_app div[data-testid="stHorizontalBlock"] {{
    flex-wrap:nowrap !important; gap:8px !important;
    align-items:center; }}
  .st-key-cabecalho_app div[data-testid="stColumn"] {{
    flex:0 1 auto !important; min-width:0 !important;
    width:auto !important; }}
  .st-key-cabecalho_app div[data-testid="stHorizontalBlock"]:first-of-type
    > div[data-testid="stColumn"]:last-child {{ flex:1 1 auto !important; }}
  .st-key-cabecalho_app .stButton button {{
    width:auto; min-height:40px; padding:6px 14px;
    white-space:nowrap; font-size:.9rem; }}
  .st-key-cabecalho_app div[data-testid="stToggle"] label {{
    min-height:40px; white-space:nowrap; font-size:.9rem; }}
  .st-key-cabecalho_app h1 {{ white-space:nowrap; overflow:hidden;
    text-overflow:ellipsis; }}
  @media (max-width:480px) {{
    .block-container {{ padding-bottom:calc(144px + env(safe-area-inset-bottom)); }}
    /* Botões acima do overlay "Manage app" do Streamlit Cloud
       (canto inferior direito, só p/ dono logado): a barra segue
       ancorada na base, os botões sobem 64px. */
    .st-key-nav_principal {{ padding:6px 12px
      calc(64px + env(safe-area-inset-bottom)); }}
    .st-key-cabecalho_app [data-testid="stImage"] img {{
      width:36px !important; height:36px !important; }}
    .st-key-cabecalho_app h1 {{ font-size:1.05rem !important; }}
    .st-key-cabecalho_app div[data-testid="stToggle"] label p {{
      font-size:.8rem; }}
    div[data-testid="stHorizontalBlock"]
      > div[data-testid="stColumn"] {{
      flex:1 1 calc(50% - 6px) !important; min-width:0 !important; }}
    [class*="st-key-linha_clicavel_"]
      div[data-testid="stHorizontalBlock"]
      > div[data-testid="stColumn"]:first-child {{
      flex:1 1 auto !important; }}
    [class*="st-key-linha_clicavel_"]
      div[data-testid="stHorizontalBlock"]
      > div[data-testid="stColumn"]:last-child {{
      flex:0 0 48px !important; }} }}

  .avatar-banco svg {{ width:22px; height:22px; display:block; }}
  .avatar-banco svg path {{ fill:#FFFFFF; }}
  .avatar-banco.claro svg path {{ fill:#10201D; }}

  /* Seletores reais do Streamlit 1.69: stButtonGroup/radiogroup. */
  div[data-testid="stButtonGroup"] [role="radiogroup"] {{
    display:flex !important; flex-wrap:nowrap !important;
    overflow-x:auto !important; scrollbar-width:none;
    -webkit-overflow-scrolling:touch; max-width:100%; gap:8px; }}
  div[data-testid="stButtonGroup"] [role="radiogroup"]::-webkit-scrollbar {{
    display:none; }}
  div[data-testid="stButtonGroup"] button {{
    flex:0 0 auto; min-width:0; min-height:44px; white-space:nowrap;
    border-radius:999px !important; }}
  .st-key-nav_principal div[data-testid="stButtonGroup"] button {{
    flex:0 0 auto !important; padding:8px 16px; }}
  .st-key-nav_principal {{ max-width:100%; }}
  /* Os cinco rótulos cabem inteiros (camada final); sem rolagem
     horizontal e sem JS para trazer a aba ativa. */
  .st-key-nav_principal div[data-testid="stButtonGroup"]
    [role="radiogroup"] {{ scroll-padding-inline:16px; }}
  @media (max-width:480px) {{
    .st-key-nav_principal div[data-testid="stButtonGroup"] button {{
      padding:8px 12px; font-size:.92rem; }} }}
  .st-key-seletor_periodo div[data-testid="stHorizontalBlock"] {{
    flex-wrap:nowrap !important; }}
  .st-key-seletor_periodo div[data-testid="stColumn"] {{
    flex:1 1 0 !important; min-width:0 !important; }}
  .st-key-cabecalho_app div[data-testid="stHorizontalBlock"]:first-of-type
    > div[data-testid="stColumn"]:first-child {{
    flex:0 0 48px !important; }}
  .st-key-cabecalho_app div[data-testid="stToggle"] {{
    flex:0 0 auto; }}
  .st-key-cabecalho_app div[data-testid="stToggle"] label p {{
    white-space:nowrap; overflow:visible; }}
  .st-key-cabecalho_app div[data-testid="stColumn"] {{
    flex:0 0 auto !important; }}
  .st-key-cabecalho_app div[data-testid="stToggle"] label {{
    width:auto !important; max-width:none !important; }}
  .st-key-cabecalho_app div[data-testid="stToggle"] label p {{
    max-width:none !important; }}
  .st-key-filtros_lancamentos {{
    flex-wrap:nowrap !important; gap:8px !important;
    align-items:center !important; }}
  .st-key-filtros_lancamentos > div {{
    flex:1 1 0 !important; min-width:0 !important; }}
  .st-key-filtros_lancamentos .stButton {{
    flex:0 0 auto !important; }}
  .st-key-cabecalho_titulo, .st-key-cabecalho_controles {{
    align-items:center !important; gap:12px !important;
    flex-wrap:nowrap !important; }}
  /* Botões seguem o tema (escuro não fica branco sobre branco). */
  .stButton button, .stDownloadButton button,
  div[data-testid="stButtonGroup"] button {{
    background:var(--superficie) !important;
    color:var(--texto) !important;
    border:1px solid var(--borda) !important; }}
  div[data-testid="stButtonGroup"] button[aria-checked="true"] {{
    background:var(--primaria) !important; color:#FFFFFF !important;
    border-color:var(--primaria) !important; }}
  [class*="st-key-linha_clicavel_"] .stButton button {{
    background:transparent !important; border:none !important;
    color:var(--suave) !important; }}
  [data-testid="stMetricValue"], [data-testid="stMetricLabel"],
  [data-testid="stMetricLabel"] p {{ color:var(--texto) !important; }}
  div[data-baseweb="input"], div[data-baseweb="select"] > div,
  div[data-baseweb="textarea"] {{
    background:var(--superficie) !important; }}
  div[data-baseweb="input"] input, div[data-baseweb="select"] input {{
    background:transparent !important; }}

  /* ===== Correção Início 28/12 noite: nada corta, nada vaza =====
     Causa do alerta cortado: o cartão de insight tem UM filho só,
     que é :first-child e :last-child ao mesmo tempo; a regra do
     valor (nowrap) caía no texto inteiro. Filho único quebra por
     palavra; valor continua átomo quando há dois filhos. */
  .linha-analise, .vencimento {{ max-width:100%;
    box-sizing:border-box; }}
  .linha-analise > div:only-child, .vencimento > div:only-child {{
    white-space:normal !important; flex:1 1 auto !important;
    min-width:0; overflow-wrap:break-word; word-break:normal; }}
  .cartao-insight {{ display:block; background:var(--superficie);
    border:1px solid var(--borda); border-radius:16px;
    padding:14px 16px; margin:0 0 12px; max-width:100%;
    box-sizing:border-box; box-shadow:var(--sombra); }}
  .cartao-insight strong {{ display:block; font-weight:650;
    line-height:1.35; overflow-wrap:break-word; }}
  .cartao-insight .quando {{ display:block; margin-top:2px;
    color:var(--suave); font-size:.88rem; line-height:1.5;
    white-space:normal; overflow-wrap:break-word; }}
  div[data-testid="stAlert"] {{ max-width:100%;
    box-sizing:border-box; overflow-wrap:break-word; }}
  div[data-testid="stMarkdownContainer"] {{ max-width:100%; }}
  /* Métricas em fileira única compacta: nunca empilham em
     cartões gigantes de largura total no celular. */
  div[data-testid="stHorizontalBlock"]:has(
      > div[data-testid="stColumn"] [data-testid="stMetric"]) {{
    flex-wrap:nowrap !important; gap:8px !important;
    align-items:stretch; }}
  div[data-testid="stHorizontalBlock"]:has(
      > div[data-testid="stColumn"] [data-testid="stMetric"])
    > div[data-testid="stColumn"] {{
    flex:1 1 0 !important; min-width:0 !important; }}
  [data-testid="stMetric"] {{ padding:12px; height:100%;
    box-sizing:border-box; }}
  [data-testid="stMetricLabel"] {{ font-size:.78rem;
    line-height:1.3; }}
  [data-testid="stMetricValue"] {{
    font-size:clamp(.84rem,3.7vw,1.3rem); line-height:1.25; }}
  /* "Ver detalhes" discreto: texto tocável, não botão gigante. */
  [class*="st-key-detalhe_btn_"] .stButton button {{
    width:auto !important; min-height:40px; padding:6px 10px;
    font-size:.9rem; font-weight:650;
    background:transparent !important; border:none !important;
    color:var(--primaria) !important; box-shadow:none !important; }}

  /* ===== Linguagem visual 28/12: cabeçalho forte, cartões
     brancos de raio grande, navegação com
     ícone e rótulo. Identidade própria (verde-petróleo),
     sem marca de banco. ===== */
  .st-key-cabecalho_app {{
    background:linear-gradient(135deg,var(--primaria),
      var(--cabecalho-b));
    border-radius:0 0 28px 28px; padding:18px 20px 20px;
    margin:-10px calc(-1 * var(--margem-dir)) 20px
           calc(-1 * var(--margem)); color:#FFFFFF; }}
  .st-key-cabecalho_app h1 {{ color:#FFFFFF !important; }}
  .st-key-cabecalho_app div[data-testid="stToggle"] label p,
  .st-key-cabecalho_app div[data-testid="stToggle"] label div {{
    color:#FFFFFF !important; }}
  .st-key-cabecalho_app .stButton button {{
    background:rgba(255,255,255,.16) !important;
    color:#FFFFFF !important;
    border:1px solid rgba(255,255,255,.45) !important;
    border-radius:999px !important; }}
  .cartao-saldo {{ border-radius:24px; padding:24px 22px; }}
  .lista-compacta, [data-testid="stMetric"],
  div[data-testid="stForm"],
  div[data-testid="stVerticalBlockBorderWrapper"] {{
    border-radius:20px !important; }}
  .linha-c {{ padding:14px 16px; }}
  /* Atalhos quadrados arredondados, ícone simples e rótulo. */
  /* Navegação inferior: ícone simples acima do rótulo. */
  .st-key-nav_principal div[data-testid="stButtonGroup"] button {{
    flex-direction:column !important; gap:3px;
    min-height:56px; padding:7px 14px; border-radius:18px !important;
    font-size:.82rem; }}
  .st-key-nav_principal div[data-testid="stButtonGroup"]
    button::before {{ content:""; width:20px; height:20px;
    background:currentColor;
    -webkit-mask:center/contain no-repeat;
    mask:center/contain no-repeat; }}
  .st-key-nav_principal div[data-testid="stButtonGroup"]
    button:nth-child(1)::before {{
    -webkit-mask-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='2'%3E%3Cpath d='M3 11l9-8 9 8v9a2 2 0 0 1-2 2h-4v-7h-6v7H5a2 2 0 0 1-2-2z'/%3E%3C/svg%3E");
    mask-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='2'%3E%3Cpath d='M3 11l9-8 9 8v9a2 2 0 0 1-2 2h-4v-7h-6v7H5a2 2 0 0 1-2-2z'/%3E%3C/svg%3E"); }}
  .st-key-nav_principal div[data-testid="stButtonGroup"]
    button:nth-child(2)::before {{
    -webkit-mask-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='2'%3E%3Cpath d='M8 6h13M8 12h13M8 18h13M3.5 6h.01M3.5 12h.01M3.5 18h.01'/%3E%3C/svg%3E");
    mask-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='2'%3E%3Cpath d='M8 6h13M8 12h13M8 18h13M3.5 6h.01M3.5 12h.01M3.5 18h.01'/%3E%3C/svg%3E"); }}
  .st-key-nav_principal div[data-testid="stButtonGroup"]
    button:nth-child(3)::before {{
    -webkit-mask-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='2'%3E%3Cpath d='M4 20V10M10 20V4M16 20v-8M22 20H2'/%3E%3C/svg%3E");
    mask-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='2'%3E%3Cpath d='M4 20V10M10 20V4M16 20v-8M22 20H2'/%3E%3C/svg%3E"); }}
  .st-key-nav_principal div[data-testid="stButtonGroup"]
    button:nth-child(4)::before {{
    -webkit-mask-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='2'%3E%3Crect x='3' y='5' width='18' height='16' rx='2'/%3E%3Cpath d='M3 10h18M8 3v4M16 3v4'/%3E%3C/svg%3E");
    mask-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='2'%3E%3Crect x='3' y='5' width='18' height='16' rx='2'/%3E%3Cpath d='M3 10h18M8 3v4M16 3v4'/%3E%3C/svg%3E"); }}
  .st-key-nav_principal div[data-testid="stButtonGroup"]
    button:nth-child(5)::before {{
    -webkit-mask-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='black'%3E%3Ccircle cx='5' cy='12' r='2'/%3E%3Ccircle cx='12' cy='12' r='2'/%3E%3Ccircle cx='19' cy='12' r='2'/%3E%3C/svg%3E");
    mask-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='black'%3E%3Ccircle cx='5' cy='12' r='2'/%3E%3Ccircle cx='12' cy='12' r='2'/%3E%3Ccircle cx='19' cy='12' r='2'/%3E%3C/svg%3E"); }}
  .st-key-cabecalho_app [data-testid="stToggle"] *,
  .st-key-cabecalho_app p {{ color:#FFFFFF !important; }}
  .st-key-filtros_lancamentos .stButton button {{
    background:var(--superficie) !important;
    color:var(--texto) !important; }}
  div[data-baseweb="input"] input,
  div[data-baseweb="select"] div,
  div[data-baseweb="textarea"] textarea {{
    color:var(--texto) !important; }}
  html, body, .stApp {{ overflow-x:clip !important;
    max-width:100vw; }}
  .block-container {{ box-sizing:border-box; }}

  /* ===== Sistema de caixas único 28/12 noite (medido em 390px)
     Grade fixa ícone 40 | título 1fr | valor auto | chevron 16.
     Título/detalhe uma linha com reticências, valor tabular à
     direita sem quebrar, altura uniforme por tipo, respiro e
     raio idênticos. Linha clicável: botão invisível sobreposto
     à linha inteira; chevron pequeno dentro da grade, sem
     caixa própria e sem caixa dentro de caixa. ===== */
  .lista-compacta {{ padding:0 !important; overflow:hidden;
    border-radius:16px !important; }}
  .linha-c {{ display:grid !important;
    grid-template-columns:minmax(0,1fr) auto;
    column-gap:12px; align-items:center; height:60px;
    min-height:60px; padding:0 16px !important;
    box-sizing:border-box; background:var(--superficie);
    border:1px solid var(--borda); border-radius:16px;
    margin:0 0 8px; }}
  .linha-c.com-avatar {{
    grid-template-columns:40px minmax(0,1fr) auto; }}
  .linha-c.clicavel {{
    grid-template-columns:minmax(0,1fr) auto 16px;
    height:56px; min-height:56px; }}
  .linha-c.clicavel.com-avatar {{
    grid-template-columns:40px minmax(0,1fr) auto 16px; }}
  .linha-c.com-barra {{ height:78px; min-height:78px; }}
  .lista-compacta .linha-c {{ border:none;
    border-bottom:1px solid
      color-mix(in srgb, var(--borda) 55%, transparent);
    border-radius:0; margin:0; background:transparent; }}
  .lista-compacta .linha-c:last-child {{ border-bottom:none; }}
  .linha-c .info {{ min-width:0; overflow:hidden;
    display:flex; flex-direction:column; justify-content:center;
    gap:2px; }}
  .linha-c .titulo {{ font-size:.95rem; line-height:1.25;
    white-space:nowrap !important; overflow:hidden !important;
    text-overflow:ellipsis !important;
    overflow-wrap:normal !important; display:block !important;
    -webkit-line-clamp:unset !important; }}
  .linha-c .detalhe {{ font-size:.8rem; line-height:1.3;
    white-space:nowrap; overflow:hidden;
    text-overflow:ellipsis; margin:0; }}
  .linha-c .valor {{ font-size:.95rem; line-height:1.25;
    white-space:nowrap !important; text-align:right;
    font-variant-numeric:tabular-nums; flex:none !important; }}
  .linha-c .chevron {{ width:16px; text-align:center;
    font-size:1.15rem; line-height:1; color:var(--suave);
    font-weight:400; }}
  .linha-c .avatar {{ width:40px; height:40px; flex:none; }}
  .linha-c .barra-fundo {{ margin:6px 0 0; height:8px; }}
  [class*="st-key-linha_clicavel_"] {{ position:relative;
    min-height:56px;
    margin:0 0 8px !important; padding:0 !important;
    background:var(--superficie); border:1px solid var(--borda);
    border-radius:16px; overflow:hidden;
    box-shadow:0 1px 2px rgba(8,63,59,.04); }}
  [class*="st-key-linha_clicavel_"]:has(.com-barra) {{
    min-height:78px; }}
  [class*="st-key-linha_clicavel_"]
    div[data-testid="stVerticalBlock"] {{ gap:0 !important; }}
  [class*="st-key-linha_clicavel_"]
    > div[data-testid="stElementContainer"] {{
    width:100% !important; height:auto !important; }}
  [class*="st-key-linha_clicavel_"] .stMarkdown,
  [class*="st-key-linha_clicavel_"]
    [data-testid="stMarkdownContainer"] {{
    height:auto !important; }}
  [class*="st-key-linha_clicavel_"] .linha-c {{ border:none;
    border-radius:0; margin:0; background:transparent;
    padding:0 12px 0 16px !important; }}
  [class*="st-key-linha_clicavel_"]
    > div[data-testid="stElementContainer"]:has(.stButton) {{
    position:absolute !important; inset:0; margin:0 !important;
    z-index:2; }}
  [class*="st-key-linha_clicavel_"] .stButton,
  [class*="st-key-linha_clicavel_"] .stButton > div,
  [class*="st-key-linha_clicavel_"] .stButton button {{
    width:100% !important; height:100% !important;
    min-height:0 !important; margin:0 !important; }}
  [class*="st-key-linha_clicavel_"] .stButton button {{
    background:transparent !important; border:none !important;
    box-shadow:none !important; color:transparent !important;
    padding:0 !important; cursor:pointer;
    -webkit-tap-highlight-color:transparent; }}
  [class*="st-key-linha_clicavel_"]:active {{
    background:var(--trilho); }}
  [class*="st-key-linha_clicavel_"]:has(
      .stButton button:focus-visible) {{
    outline:3px solid var(--primaria-viva); outline-offset:2px; }}
  /* Composição antiga na mesma grade, sem caixa dentro de caixa. */
  .linha-analise, .vencimento {{ display:grid !important;
    grid-template-columns:minmax(0,1fr) auto; column-gap:12px;
    align-items:center; height:60px; min-height:60px;
    padding:0 16px; box-sizing:border-box;
    background:var(--superficie); border:1px solid var(--borda);
    border-radius:16px; margin:0 0 8px; }}
  .linha-analise > div:first-child,
  .vencimento > div:first-child {{ min-width:0; overflow:hidden;
    white-space:nowrap; text-overflow:ellipsis; }}
  .linha-analise > div:last-child,
  .vencimento > div:last-child {{ white-space:nowrap !important;
    text-align:right; font-variant-numeric:tabular-nums; }}

  /* ===== Navegação inferior: os 5 rótulos inteiros em 390px.
     Conta: 390 - 20 de respiro - 24 de gaps = 346 para os
     botões; rótulos somam ~262px a .8rem + 4px de padding
     lateral por botão. Flex proporcional ao conteúdo, sem
     rolagem horizontal e sem cortar a ativa. ===== */
  /* Respiro inferior de 64px: o overlay "Manage app" do
     Streamlit Cloud (só para o dono logado) mora no canto
     inferior direito e cobriria o botão Mais. */
  .st-key-nav_principal {{ padding:6px 10px
    calc(var(--respiro-overlay)
      + env(safe-area-inset-bottom)) !important; }}
  .st-key-nav_principal
    > div[data-testid="stElementContainer"],
  .st-key-nav_principal div[data-testid="stButtonGroup"] {{
    width:100% !important; }}
  .st-key-nav_principal div[data-testid="stButtonGroup"]
    [role="radiogroup"] {{ display:flex !important;
    flex-wrap:nowrap !important; overflow:visible !important;
    gap:6px !important; width:100%; }}
  .st-key-nav_principal div[data-testid="stButtonGroup"] button {{
    flex:1 1 auto !important; min-width:0 !important;
    min-height:54px; padding:6px 2px !important;
    font-size:.8rem !important; border-radius:16px !important;
    white-space:nowrap; overflow:visible; }}
  .st-key-nav_principal div[data-testid="stButtonGroup"]
    button::before {{ width:18px; height:18px; }}
  .st-key-nav_principal div[data-testid="stButtonGroup"]
    button p {{ white-space:nowrap !important;
    overflow:visible !important; text-overflow:clip !important;
    font-size:.8rem !important; line-height:1.2; }}
  /* Segmentados internos: uma linha, largura pelo conteúdo. */
  div[data-testid="stButtonGroup"] [role="radiogroup"] {{
    display:flex !important; flex-wrap:nowrap !important;
    overflow:visible !important; gap:6px !important;
    width:100%; }}
  div[data-testid="stButtonGroup"] button {{
    flex:1 1 auto !important; min-width:0 !important;
    padding:8px 6px !important; font-size:.86rem;
    white-space:nowrap; }}
  div[data-testid="stButtonGroup"] button p {{
    white-space:nowrap !important; overflow:hidden !important;
    text-overflow:ellipsis !important; }}

  /* ===== Cabeçalho compacto. O "Share" e o lápis são do
     Streamlit Cloud (chrome da hospedagem, fora do app): não
     saem pelo código. O cabeçalho reserva a faixa superior
     (sticky abaixo dela e respiro à direita do título) para
     nada colidir; a toolbar da imagem e a âncora do título,
     que são do Streamlit e cortavam na borda, somem. ===== */
  [data-testid="stElementToolbar"],
  [data-testid="stHeaderActionElements"] {{
    display:none !important; }}
  .block-container {{ padding-top:calc(52px +
    env(safe-area-inset-top)) !important; }}
  .st-key-cabecalho_app {{ position:sticky;
    width:calc(100% + var(--margem) + var(--margem-dir))
      !important; max-width:none !important;
    top:calc(44px + env(safe-area-inset-top)) !important;
    padding:14px 16px 12px !important;
    margin:0 calc(-1 * var(--margem-dir)) 16px
           calc(-1 * var(--margem)) !important;
    border-radius:0 0 24px 24px; }}
  .st-key-cabecalho_app div[data-testid="stVerticalBlock"] {{
    gap:6px !important; }}
  .st-key-cabecalho_titulo {{ align-items:center !important;
    gap:12px !important; flex-wrap:nowrap !important;
    padding-right:104px; box-sizing:border-box; }}
  .st-key-cabecalho_app [data-testid="stImage"] img {{
    width:36px !important; height:36px !important;
    border-radius:10px; }}
  .st-key-cabecalho_app h1 {{ font-size:1.12rem !important;
    line-height:1.2; white-space:nowrap; overflow:hidden;
    text-overflow:ellipsis; margin:0 !important; }}
  .st-key-cabecalho_controles {{ align-items:center !important;
    justify-content:space-between !important; width:100%;
    flex-wrap:nowrap !important; gap:12px !important; }}
  .st-key-cabecalho_app div[data-testid="stToggle"] label {{
    min-height:40px !important; }}
  .st-key-cabecalho_app .stButton button {{
    min-height:40px !important; padding:6px 16px !important;
    font-size:.9rem; white-space:nowrap; width:auto !important; }}

  /* Métricas: valor é átomo, nunca quebra em duas linhas. */
  [data-testid="stMetric"] {{ padding:10px !important;
    height:100%; box-sizing:border-box; }}
  [data-testid="stMetricLabel"] {{ font-size:.78rem !important;
    line-height:1.3; white-space:nowrap; overflow:hidden;
    text-overflow:ellipsis; padding-right:20px;
    box-sizing:border-box; }}
  [data-testid="stMetricLabel"] p {{ white-space:nowrap !important;
    overflow:hidden !important; text-overflow:ellipsis !important; }}
  [data-testid="stMetricValue"] {{
    font-size:clamp(.72rem,3.1vw,.95rem) !important;
    line-height:1.25; white-space:nowrap !important;
    overflow:hidden !important; text-overflow:ellipsis !important; }}
  [data-testid="stMetricValue"] p {{ white-space:nowrap !important;
    overflow:hidden !important; text-overflow:ellipsis !important; }}
  .cartao-saldo .detalhe {{ white-space:normal; }}
  @media (max-width:480px) {{
    .block-container {{ padding-bottom:calc(150px +
      env(safe-area-inset-bottom)) !important; }} }}
  @media (prefers-reduced-motion:reduce) {{
    * {{ transition:none !important; animation:none !important; }} }}

  /* ===== Sistema de respiro 28/12 noite (medido em 390x844)
     Causa raiz do "muito junto": o Streamlit aplica
     margin-bottom:-16px nos contêineres de markdown e de
     legenda, cancelando o gap da coluna e colando contador,
     legenda e título no cartão abaixo (medido: -4px).
     Regra única, grade de 8pt: coluna com gap de 16px entre
     blocos; título de seção com 24/16/8px acima e nada abaixo
     (o gap dá os 16px até o conteúdo); contador/legenda a
     16px da lista; cartão sem margem própria (o gap separa,
     16px entre cartões); texto interno a 16px da borda.
     Sem margem negativa em nenhum texto. ===== */
  div[data-testid="stVerticalBlock"] {{ gap:16px; }}
  [data-testid="stMarkdownContainer"],
  [data-testid="stCaptionContainer"] {{
    margin-bottom:0 !important; }}
  div[data-testid="stMarkdownContainer"] p,
  [data-testid="stCaptionContainer"] p {{ margin:0 !important; }}
  h2 {{ margin:24px 0 0 !important; padding:0 !important;
    line-height:1.3; }}
  h3 {{ margin:16px 0 0 !important; padding:0 !important;
    line-height:1.3; }}
  h4 {{ margin:8px 0 0 !important; padding:0 !important;
    line-height:1.35; }}
  .grupo-cabecalho {{ margin:8px 0 0; }}
  [class*="st-key-linha_clicavel_"] {{ margin:0 !important; }}
  .linha-c, .linha-analise, .vencimento {{ margin:0; }}
  .lista-compacta .linha-c {{ margin:0; }}
  .lista-compacta, .cartao-saldo, .cartao-insight {{
    margin:0; }}
  .cartao-insight {{ padding:16px; }}
  div[data-testid="stSegmentedControl"],
  div[data-testid="stButtonGroup"] {{ margin:0; }}
  /* Alerta alinhado à grade: o respiro fica dentro da caixa
     colorida, não fora dela recuando o bloco. */
  div[data-testid="stAlert"] {{ margin:0; padding:0;
    width:100%; box-sizing:border-box; }}
  div[data-testid="stAlert"] > div {{ padding:16px;
    border-radius:16px; box-sizing:border-box; }}
  div[data-testid="stExpander"] summary {{ padding:12px 16px; }}
  div[data-testid="stProgress"] {{ margin:0; }}
  hr {{ margin:8px 0; }}
  /* Exceções densas por desenho: dentro da linha clicável e
     do cabeçalho o respiro é interno, não entre blocos. */
  [class*="st-key-linha_clicavel_"]
    div[data-testid="stVerticalBlock"] {{ gap:0 !important; }}
  .st-key-cabecalho_app div[data-testid="stVerticalBlock"] {{
    gap:8px !important; }}
  .st-key-cabecalho_app div[data-testid="stElementContainer"] {{
    margin:0 !important; padding:0 !important; }}

  /* ===== Textos soltos centralizados 28/12 noite (ordem do dono)
     Título de seção, contador "Mostrando X de Y",
     legenda/comparativo e frase curta de contexto ficam
     centralizados em todas as abas. Dentro de cartão/linha o
     título segue à esquerda e o valor à direita; botão, campo
     e rótulo de campo mantêm o alinhamento próprio. ===== */
  h2, h3, h4, h5 {{ text-align:center !important; }}
  [data-testid="stCaptionContainer"],
  [data-testid="stCaptionContainer"] p {{
    text-align:center !important; }}
  /* Parágrafo solto de markdown (sem cartão dentro): o
     comparativo "vs. período anterior", "Quanto entra" e
     afins. Cartão HTML tem div dentro e fica fora da regra. */
  div[data-testid="stMarkdownContainer"]:not(:has(div)) p {{
    text-align:center !important; }}
  /* Exceções: o que mora dentro de cartão, métrica,
     formulário ou cabeçalho mantém a leitura própria. */
  .cartao-saldo, .cartao-insight, .linha-c, .linha-analise,
  .vencimento, .grupo-cabecalho,
  [data-testid="stMetric"] p,
  div[data-testid="stForm"] p,
  [data-testid="stWidgetLabel"] p,
  div[data-testid="stExpander"] summary p,
  .st-key-cabecalho_app p,
  .st-key-cabecalho_app h1 {{
    text-align:left !important; }}
  .linha-c .valor, .linha-analise > div:last-child,
  .vencimento > div:last-child,
  .grupo-cabecalho .grupo-total {{
    text-align:right !important; }}
  .stButton button p, div[data-testid="stButtonGroup"] button p,
  div[data-testid="stAlert"] p {{
    text-align:center !important; }}

  /* ===== Métricas preenchidas 28/12 noite (ordem do dono)
     Fonte pequena perdida em caixa grande não orna: escala
     tipográfica proporcional à largura da própria caixa
     (container query), rótulo legível e valor em destaque,
     mesma hierarquia em Receitas/Despesas/Investimento,
     Disponível/Reservado/Saldo livre e demais resumos.
     Valor grande encolhe pela caixa, nunca quebra nem some;
     título longo corta com reticências sem empurrar o valor;
     ícone de ajuda em fluxo, sem sobrepor o rótulo. ===== */
  [data-testid="stMetric"] {{ container-type:inline-size;
    padding:14px 8px !important; height:100%;
    display:flex; flex-direction:column; justify-content:center;
    gap:4px; box-sizing:border-box; }}
  [data-testid="stMetricLabel"] {{
    font-size:clamp(.78rem,8.5cqw,.98rem) !important;
    line-height:1.3; font-weight:600; white-space:nowrap;
    overflow:hidden; text-overflow:ellipsis;
    padding-right:0 !important; box-sizing:border-box;
    display:flex; align-items:center; gap:4px; min-width:0; }}
  [data-testid="stMetricLabel"] p {{ white-space:nowrap !important;
    overflow:hidden !important; text-overflow:ellipsis !important;
    min-width:0; }}
  [data-testid="stMetricLabel"] [data-testid="stTooltipIcon"],
  [data-testid="stMetricLabel"] svg {{ flex:0 0 auto; }}
  [data-testid="stMetricValue"] {{
    font-size:clamp(.62rem,11cqw,1.65rem) !important;
    line-height:1.2; font-weight:750; letter-spacing:-.01em;
    font-variant-numeric:tabular-nums;
    white-space:nowrap !important; overflow:hidden !important;
    text-overflow:ellipsis !important; }}
  [data-testid="stMetricValue"] p {{ white-space:nowrap !important;
    overflow:hidden !important; text-overflow:ellipsis !important; }}
  [data-testid="stMetricDelta"] {{
    font-size:clamp(.8rem,8cqw,.95rem) !important; }}

  /* Seletor "Importar desde" (Bancos): rótulos inteiros em
     390px, duas linhas de opções, nada truncado. */
  .st-key-importacao_periodo div[data-testid="stButtonGroup"]
    [role="radiogroup"],
  .st-key-importacao_periodo div[data-testid="stSegmentedControl"]
    > div {{
    flex-wrap:wrap !important; overflow-x:visible !important;
    gap:8px; }}
  .st-key-importacao_periodo div[data-testid="stButtonGroup"] button,
  .st-key-importacao_periodo
    div[data-testid="stSegmentedControl"] button {{
    flex:1 1 30% !important; min-height:48px;
    white-space:normal !important; overflow:visible !important;
    text-overflow:clip !important; line-height:1.25;
    padding:8px 6px; }}
  .st-key-importacao_periodo button p {{
    white-space:normal !important; overflow:visible !important;
    text-overflow:clip !important; }}

  /* Botão "Como funciona": discreto, texto só ao clicar. */
  [class*="st-key-como_funciona_btn_"] .stButton button {{
    width:auto !important; min-height:40px; padding:6px 14px;
    font-size:.88rem; font-weight:650; border-radius:999px !important;
    background:transparent !important;
    color:var(--primaria) !important; box-shadow:none !important; }}

  /* ===== Escala única de tamanhos 29/12 (ordem do dono)
     Um sistema só, grade de 8pt, aplicado na origem:
     cabeçalho ~100px (título 40 + controles 36 + respiros),
     campo/botão/seletor 48px, linha de lista 56px,
     navegação 64px com cinco itens de largura igual,
     cartão raio 20px e respiro interno 16px, métrica 88px.
     Fontes por hierarquia: título do app 20px, seção 20/18/16,
     valor principal 36px, valor de métrica proporcional à
     caixa, rótulo 14px, texto 15px, legenda 13,5px. ===== */
  .st-key-cabecalho_app {{ padding:12px 20px !important;
    border-radius:0 0 24px 24px !important; }}
  .st-key-cabecalho_app div[data-testid="stVerticalBlock"] {{
    gap:8px !important; }}
  .st-key-cabecalho_app div[data-testid="stElementContainer"] {{
    margin:0 !important; padding:0 !important; }}
  .st-key-cabecalho_titulo {{ min-height:40px;
    align-items:center !important; }}
  .st-key-cabecalho_app [data-testid="stImage"] img {{
    width:28px !important; height:28px !important;
    border-radius:8px !important; }}
  .st-key-cabecalho_app h1 {{ font-size:1.25rem !important;
    line-height:1.2 !important; font-weight:750 !important; }}
  .st-key-cabecalho_controles {{ min-height:36px;
    align-items:center !important; }}
  .st-key-cabecalho_app .stButton button {{
    min-height:36px !important; height:36px;
    font-size:.9rem !important; padding:0 16px !important; }}
  .st-key-cabecalho_app div[data-testid="stToggle"] label {{
    min-height:40px !important; font-size:.95rem !important; }}

  h2 {{ font-size:1.25rem !important; line-height:1.3 !important; }}
  h3 {{ font-size:1.125rem !important; line-height:1.3 !important; }}
  h4, h5 {{ font-size:1rem !important; line-height:1.35 !important; }}
  div[data-testid="stMarkdownContainer"] p {{ font-size:.95rem;
    line-height:1.5; }}
  [data-testid="stCaptionContainer"] p {{ font-size:.85rem !important;
    line-height:1.45 !important; }}
  [data-testid="stWidgetLabel"] p {{ font-size:.85rem !important;
    font-weight:600; }}

  .stButton button, .stDownloadButton button {{
    min-height:48px; font-size:.95rem; border-radius:16px !important; }}
  div[data-baseweb="input"], div[data-baseweb="select"] > div,
  div[data-baseweb="textarea"] {{ min-height:48px;
    border-radius:16px !important; font-size:1rem; }}
  div[data-baseweb="input"] input,
  div[data-baseweb="select"] input {{ font-size:1rem !important;
    min-height:48px; }}
  div[data-testid="stButtonGroup"] button {{
    min-height:48px; font-size:.92rem; }}
  .st-key-seletor_periodo div[data-testid="stHorizontalBlock"] {{
    gap:8px !important; flex-wrap:nowrap !important; }}
  .st-key-seletor_periodo div[data-testid="stColumn"] {{
    flex:1 1 0 !important; min-width:0 !important; }}

  .cartao-saldo {{ padding:20px !important;
    border-radius:24px !important; }}
  .cartao-saldo .rotulo {{ font-size:.8rem !important;
    line-height:1.35; white-space:nowrap; overflow:hidden;
    text-overflow:ellipsis; letter-spacing:.04em; }}
  .cartao-saldo .valor {{ font-size:2.25rem !important;
    line-height:1.15 !important; font-weight:800;
    font-variant-numeric:tabular-nums; white-space:nowrap;
    overflow:hidden; text-overflow:ellipsis; }}
  .cartao-saldo .detalhe {{ font-size:.9rem !important;
    line-height:1.45; }}
  [data-testid="stMetric"] {{ min-height:88px;
    border-radius:20px !important; }}
  .lista-compacta, .cartao-insight,
  div[data-testid="stForm"],
  div[data-testid="stVerticalBlockBorderWrapper"] {{
    border-radius:20px !important; }}
  .linha-c {{ min-height:56px; padding:8px 16px !important;
    box-sizing:border-box; }}

  /* Navegação: cinco itens, largura igual, rótulo inteiro. */
  .st-key-nav_principal div[data-testid="stButtonGroup"]
    [role="radiogroup"] {{
    display:flex !important; flex-wrap:nowrap !important;
    overflow-x:visible !important; gap:4px !important;
    width:100%; }}
  .st-key-nav_principal div[data-testid="stButtonGroup"] button {{
    flex:1 1 0 !important; min-width:0 !important;
    min-height:64px !important; height:64px;
    padding:8px 2px !important; border-radius:16px !important;
    font-size:.68rem !important; line-height:1.2;
    white-space:nowrap !important; overflow:hidden;
    text-overflow:clip !important; }}
  .st-key-nav_principal div[data-testid="stButtonGroup"] button p {{
    font-size:.68rem !important; white-space:nowrap !important;
    overflow:hidden !important; text-overflow:clip !important; }}

  /* ===== Tokens e refinamentos 29/12 (análise externa adaptada)
     Custom properties alimentam a escala única; dimensões
     explícitas contra salto de layout; content-visibility em
     blocos de lista fora da dobra; 100dvh e safe-area;
     foco visível; alvo de toque mínimo de 44px. ===== */
  :root {{
    --esp-1:8px; --esp-2:16px; --esp-3:24px;
    --raio-cartao:20px; --raio-campo:16px;
    --altura-campo:48px; --altura-linha:56px;
    --altura-nav:64px; --altura-metrica:88px;
    --respiro-overlay:64px;
    --fonte-titulo:1.25rem; --fonte-secao:1.125rem;
    --fonte-texto:.95rem; --fonte-rotulo:.85rem;
    --fonte-legenda:.85rem; --fonte-valor-principal:2.25rem;
  }}
  .stApp {{ min-height:100dvh; }}
  .avatar, .avatar-banco, .avatar-banco svg,
  .st-key-cabecalho_app [data-testid="stImage"] img {{
    aspect-ratio:1 / 1; }}
  .avatar {{ width:40px; height:40px; flex:0 0 40px; }}
  .cartao-saldo {{ min-height:128px; }}
  [data-testid="stMetric"] {{ min-height:var(--altura-metrica); }}
  .linha-c {{ min-height:var(--altura-linha); }}
  .lista-compacta {{ content-visibility:auto;
    contain-intrinsic-size:auto 320px; }}
  .stButton button, .stDownloadButton button,
  div[data-testid="stButtonGroup"] button,
  div[data-testid="stCheckbox"] label,
  div[data-testid="stToggle"] label {{
    min-height:44px; }}
  div[data-baseweb="input"] input,
  div[data-baseweb="textarea"] textarea,
  div[data-baseweb="select"] input {{
    font-size:16px !important; }}
  .valor, .valor-c, .grupo-total, .cartao-saldo .valor,
  [data-testid="stMetricValue"], .linha-c .valor {{
    font-variant-numeric:tabular-nums; }}
  button:focus-visible, a:focus-visible,
  input:focus-visible, select:focus-visible,
  textarea:focus-visible, [tabindex]:focus-visible {{
    outline:3px solid var(--primaria) !important;
    outline-offset:2px !important; }}
  @media (max-width:480px) {{
    /* Navegação inteira acima do overlay "Manage app" do
       Streamlit Cloud (só para o dono logado, canto inferior
       direito): os botões terminam --respiro-overlay acima da
       base, nunca sob o overlay. Esta é a camada final; não
       rebaixar este respiro em camada posterior. */
    .st-key-nav_principal {{
      padding-bottom:calc(var(--respiro-overlay)
        + env(safe-area-inset-bottom)) !important;
      bottom:0 !important; }}
    .block-container {{
      padding-bottom:calc(var(--altura-nav)
        + var(--respiro-overlay) + 22px
        + env(safe-area-inset-bottom)) !important; }}
  }}

  /* Refinamentos 29/12, segunda análise: color-scheme por tema,
     quebra de texto equilibrada, gutter estável no desktop e
     tokens de z-index. overflow-x efetivo, validado no DOM:
     html/body clip (sem rolagem horizontal da página),
     .block-container e navegação visible (sticky e rótulos). */
  :root {{ color-scheme:{'dark' if escuro else 'light'};
    --z-cabecalho:50; --z-nav:60; --z-overlay:100; }}
  h1, h2, h3, h4 {{ text-wrap:balance; }}
  p, .cartao-insight span {{ text-wrap:pretty; }}
  @media (min-width:481px) {{
    html {{ scrollbar-gutter:stable; }} }}
  .st-key-cabecalho_app {{ z-index:var(--z-cabecalho); }}
  .st-key-nav_principal {{ z-index:var(--z-nav); }}

  /* Botões principais e segmentados internos em pílula. */
  .stButton button, .stDownloadButton button {{
    border-radius:999px !important; }}
  div[data-testid="stButtonGroup"] button {{
    border-radius:999px !important; }}
  /* Métricas centralizadas: título e valor no centro da caixa. */
  [data-testid="stMetric"] {{ align-items:center !important;
    text-align:center !important; }}
  [data-testid="stMetricLabel"] {{ justify-content:center !important;
    text-align:center !important; width:100%; }}
  [data-testid="stMetricLabel"] p,
  [data-testid="stMetricValue"],
  [data-testid="stMetricValue"] p,
  [data-testid="stMetricDelta"] {{
    text-align:center !important; width:100%; }}
  /* Cartão de saldo centralizado, título sem separador. */
  .cartao-saldo {{ text-align:center !important; }}
  .cartao-saldo .rotulo, .cartao-saldo .valor,
  .cartao-saldo .detalhe {{ text-align:center !important; }}

  /* ===== Responsividade automática 29/12 =====
     Por largura da tela, não por modelo: 320 a 430px de
     celular, tablet e desktop com largura de leitura máxima.
     Fonte nativa do aparelho (SF no iPhone, Roboto no
     Android): legível, diacríticos pt-BR, números tabulares
     via font-variant-numeric, zero rede e zero rastreio —
     melhor que baixar Inter/Manrope para este aplicativo. */
  html, body, [class*="css"], button, input, select, textarea,
  [data-testid="stMarkdownContainer"] p {{
    font-family:system-ui, -apple-system, BlinkMacSystemFont,
      "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif
      !important;
    -webkit-font-smoothing:antialiased;
    text-rendering:optimizeLegibility; }}
  body, p, li {{ letter-spacing:0; }}
  .st-key-cabecalho_app h1 {{
    font-size:clamp(1rem, 5.2vw, 1.25rem) !important;
    white-space:nowrap; overflow:visible; text-overflow:clip; }}
  /* Navegação: 5 células iguais; ativo é quadrado de cantos
     arredondados que preenche a célula com respiro interno,
     acompanhando ícone e rótulo, sem cobrir vizinhos. */
  .st-key-nav_principal {{ background:transparent !important;
    border-top:none !important; backdrop-filter:none !important;
    -webkit-backdrop-filter:none !important; }}
  .st-key-nav_principal div[data-testid="stButtonGroup"]
    [role="radiogroup"] {{ display:grid !important;
    grid-template-columns:.8fr 1.25fr .9fr 1.35fr .7fr !important;
    background:#2B2F33 !important;
    border-radius:24px !important; padding:6px !important;
    gap:4px !important; width:100%; box-sizing:border-box;
    box-shadow:0 8px 24px rgba(0,0,0,.28); }}
  .st-key-nav_principal div[data-testid="stButtonGroup"] button {{
    background:transparent !important; color:#FFFFFF !important;
    border:none !important;
    border-radius:16px !important; width:100% !important;
    min-width:0 !important; padding:6px 2px !important;
    align-items:center !important; justify-content:center !important;
    box-shadow:none !important;
    box-sizing:border-box; overflow:hidden; }}
  .st-key-nav_principal div[data-testid="stButtonGroup"]
    button::before {{ width:22px !important; height:22px !important;
    color:#FFFFFF; }}
  .st-key-nav_principal div[data-testid="stButtonGroup"]
    button[aria-checked="true"] {{ background:#5A6068 !important;
    color:#FFFFFF !important; border:none !important;
    border-radius:16px !important; }}
  .st-key-nav_principal div[data-testid="stButtonGroup"] button p {{
    color:#FFFFFF !important; text-align:center !important;
    font-size:clamp(.58rem, 2.9vw, .8rem) !important;
    line-height:1.15 !important; white-space:nowrap !important;
    overflow:visible !important; text-overflow:clip !important;
    letter-spacing:-.01em; }}
  /* Segmentados no estilo da barra de navegação (ordem do
     dono 29/12): nada de pílulas separadas — um trilho escuro
     único arredondado contendo todos os itens, ativo em
     quadrado cinza de cantos arredondados adaptado ao tamanho
     do item, inativos sem caixa própria, texto branco
     legível nos dois temas. Quando não cabe, o trilho rola
     na horizontal sem truncar rótulo. */
  div[data-testid="stButtonGroup"]:not(.st-key-nav_principal *)
    [role="radiogroup"],
  div[data-testid="stSegmentedControl"] > div {{
    background:#2B2F33 !important;
    border:none !important;
    border-radius:20px !important; padding:5px !important;
    gap:4px !important; box-sizing:border-box;
    box-shadow:0 8px 24px rgba(0,0,0,.28);
    overflow-x:auto !important; scrollbar-width:none;
    max-width:100%; }}
  div[data-testid="stButtonGroup"] button,
  div[data-testid="stSegmentedControl"] button {{
    background:transparent !important;
    color:#FFFFFF !important;
    border:none !important;
    border-radius:14px !important; min-height:44px !important;
    padding:8px clamp(7px, 2.2vw, 14px) !important;
    font-size:clamp(.8rem, 3.6vw, .92rem) !important;
    font-weight:650 !important; box-shadow:none !important;
    align-items:center !important; justify-content:center !important;
    flex:1 0 auto !important; width:auto !important; }}
  div[data-testid="stButtonGroup"] button[aria-checked="true"],
  div[data-testid="stButtonGroup"] button[aria-pressed="true"],
  div[data-testid="stSegmentedControl"]
    button[aria-checked="true"],
  div[data-testid="stSegmentedControl"]
    button[aria-pressed="true"] {{
    background:#5A6068 !important;
    border:none !important;
    border-radius:14px !important;
    color:#FFFFFF !important; }}
  div[data-testid="stButtonGroup"] button p,
  div[data-testid="stSegmentedControl"] button p {{
    color:inherit !important; text-align:center !important;
    white-space:nowrap !important; }}
  /* Campos, seletores e busca visíveis nos dois temas:
     fundo, borda, texto e placeholder com contraste AA. */
  div[data-testid="stTextInputRootElement"],
  .react-aria-ComboBox > div, .react-aria-DateField > div,
  div[data-baseweb="select"] > div,
  div[data-baseweb="textarea"],
  div[data-baseweb="input"] {{
    background:var(--superficie) !important;
    border:1px solid var(--suave) !important;
    border-radius:14px !important; color:var(--texto) !important;
    min-height:48px; box-sizing:border-box; }}
  div[data-testid="stTextInput"] input,
  div[data-testid="stNumberInput"] input,
  div[data-testid="stDateInput"] input,
  div[data-testid="stSelectbox"] input,
  div[data-baseweb="textarea"] textarea {{
    color:var(--texto) !important; background:transparent
    !important; }}
  input::placeholder, textarea::placeholder {{
    color:var(--suave) !important; opacity:1 !important; }}
  div[data-testid="stSelectbox"] svg,
  div[data-baseweb="select"] svg {{ fill:var(--texto) !important;
    color:var(--texto) !important; }}
  /* Grade fluida: métricas e colunas refluiem sem espremer. */
  [data-testid="stMetric"] {{ min-width:0 !important; }}
  [data-testid="stMetricValue"] {{
    font-size:clamp(.95rem, 4.6vw, 1.35rem) !important;
    white-space:nowrap; }}
  [data-testid="stMetricLabel"] p {{
    font-size:clamp(.78rem, 3.6vw, .95rem) !important;
    white-space:nowrap; }}
  .cartao-saldo .valor {{
    font-size:clamp(1.7rem, 9vw, 2.6rem) !important; }}
  @media (max-width:360px) {{
    :root {{ --margem:max(12px, env(safe-area-inset-left));
      --margem-dir:max(12px, env(safe-area-inset-right)); }}
    .st-key-nav_principal div[data-testid="stButtonGroup"]
      button p {{ font-size:.6rem !important;
      letter-spacing:-.03em; }}
    .st-key-nav_principal div[data-testid="stButtonGroup"]
      button::before {{ width:20px !important;
      height:20px !important; }}
    [data-testid="stMetricValue"] {{
      font-size:.92rem !important; }}
    .cartao-saldo {{ padding:20px 14px !important; }}
  }}
  @media (min-width:481px) and (max-width:900px) {{
    .block-container {{ max-width:760px !important; }}
  }}
{bloco_preto}
</style>
"""





@lru_cache(maxsize=2)
def css_tema(escuro=False):
    """CSS minificado e cacheado por tema.

    O bloco de estilo é reenviado e reaplicado a cada clique
    (o Streamlit reconstrói a árvore): comentários e indentação
    eram ~21% de 57 KB por rerun no celular. Sem fonte externa:
    @import do Google Fonts custava rede e troca de fonte na
    carga; a pilha do sistema é a fonte nativa do iPhone."""
    bruto = _css_tema_bruto(bool(escuro))
    sem_comentarios = re.sub(r"/\*.*?\*/", "", bruto, flags=re.S)
    return re.sub(r"\s+", " ", sem_comentarios).strip()


CSS = css_tema(False)


def flash(mensagem):
    """Guarda feedback para exibir após o rerun (não some na tela)."""
    st.session_state["flash"] = mensagem


def _mostrar_icone(largura=72):
    if os.path.exists(ICONE_PATH):
        st.image(ICONE_PATH, width=largura)


_COMPONENTE_PASSKEY = None


def _componente_passkey():
    """Componente customizado do Face ID.

    Não é st.components.v1.html (depreciado, aviso a cada
    clique no log): declare_component é a API de componente
    com retorno de valor, e é ela que traz a assinatura do
    aparelho de volta ao servidor. st.iframe renderiza HTML,
    mas não devolve valor, então não serve para WebAuthn.
    O cookie do manter conectado já usa st.iframe.
    """
    global _COMPONENTE_PASSKEY
    if _COMPONENTE_PASSKEY is None:
        import streamlit.components.v1 as componentes
        _COMPONENTE_PASSKEY = componentes.declare_component(
            "passkey_face_id",
            path=os.path.join(APP_DIR, "componente_passkey"))
    return _COMPONENTE_PASSKEY


def _novo_desafio_passkey():
    desafio = _b64url_codificar(secrets.token_bytes(32))
    st.session_state["desafio_passkey"] = {
        "valor": desafio,
        "expira": time.time() + DESAFIO_PASSKEY_SEGUNDOS,
    }
    return desafio


def _desafio_passkey_valido(valor):
    guardado = st.session_state.get("desafio_passkey") or {}
    return bool(
        valor and guardado.get("valor") == valor
        and time.time() < float(guardado.get("expira") or 0))


def _entrar(agora, seletor_persistente=None, manter=False):
    st.session_state["autenticado"] = True
    st.session_state["autenticado_em"] = agora
    st.session_state["ultima_atividade"] = agora
    if seletor_persistente:
        st.session_state["sessao_persistente_seletor"] = (
            seletor_persistente)
        st.session_state["sessao_persistente_reconferir"] = (
            agora + 600)
    elif manter:
        token, seletor = sessao_persistente_criar(agora)
        if token:
            st.session_state["_cookie_sessao_pendente"] = token
            st.session_state["sessao_persistente_seletor"] = seletor
            st.session_state["sessao_persistente_reconferir"] = (
                agora + 600)
        else:
            flash("Você entrou, mas não foi possível manter "
                  "conectado: execute o SQL de atualização em "
                  "Mais, Dados, Diagnóstico e tente de novo.")
    registrar_auditoria("login_sucesso", "")


def _sair(revogar=True):
    seletor = st.session_state.get("sessao_persistente_seletor")
    if revogar and seletor:
        sessao_persistente_revogar(seletor)
    for chave in ("autenticado", "autenticado_em",
                  "ultima_atividade", "reautenticado_ate",
                  "sessao_persistente_seletor",
                  "sessao_persistente_reconferir",
                  "desafio_passkey",
                  # Nada sensível sobrevive ao sair/expirar na
                  # mesma sessão do navegador: cache de dados,
                  # computações, backup pronto e linha de hash.
                  "_cache_dados", "_memo_computacoes",
                  "_fingerprints", "backup_pronto",
                  "linha_hash_senha", "flash"):
        st.session_state.pop(chave, None)
    st.session_state["_cookie_sessao_pendente"] = ""


def exigir_senha():
    """Porta de entrada: senha com hash forte e bloqueio
    progressivo, manter conectado por token rotativo ou Face ID
    por passkey. Sessão comum expira por inatividade (30min) e
    teto de 12h; sessão mantida vale até o token expirar ou ser
    revogado, e ação sensível continua pedindo a senha."""
    if not credencial_app_valida():
        # Fail-closed (PUB-HIGH-01): sem credencial válida não há
        # dado, ação nem sincronização — só a instrução de
        # configuração. Vale mesmo com o app privado: a senha é
        # a segunda camada e a primeira abertura não pode ser
        # aberta por padrão numa cópia pública.
        st.session_state["_cookie_sessao_pendente"] = ""
        _renderizar_cookie_sessao()
        _mostrar_icone(96)
        st.title("Minhas Despesas")
        estado = estado_senha_app()
        if estado == "hash_invalido":
            st.error(
                "O APP_PASSWORD_HASH nos secrets está malformado "
                "(exemplo não preenchido ou valor cortado). Gere "
                "um hash novo com gerar_hash.py, cole a linha "
                "inteira nos secrets e reinicie o aplicativo.")
        elif estado == "texto_claro_curto":
            st.error(
                "A senha em APP_PASSWORD é curta demais (mínimo "
                "de 16 caracteres). Gere uma senha longa e única, "
                "crie o hash com gerar_hash.py, cole "
                "APP_PASSWORD_HASH nos secrets, apague "
                "APP_PASSWORD e reinicie o aplicativo.")
        else:
            st.error(
                "Este aplicativo ainda não tem senha configurada "
                "e por isso não abre. Gere o hash com "
                "gerar_hash.py, cole APP_PASSWORD_HASH nos "
                "secrets da hospedagem e reinicie o aplicativo. "
                "Mantenha também o aplicativo privado, só você "
                "como visualizador.")
        st.caption(
            "Nenhum dado é mostrado ou alterado nesta tela. "
            "Passo a passo no README, seção Instalação.")
        return False
    agora = time.time()
    if st.session_state.get("autenticado"):
        seletor = st.session_state.get(
            "sessao_persistente_seletor")
        if seletor:
            if agora >= float(st.session_state.get(
                    "sessao_persistente_reconferir") or 0):
                if not sessao_persistente_ativa(seletor, agora):
                    _sair(revogar=False)
                    st.info("Sessão encerrada. Entre de novo.")
                    return exigir_senha()
                st.session_state[
                    "sessao_persistente_reconferir"] = agora + 600
            st.session_state["ultima_atividade"] = agora
            _renderizar_cookie_sessao()
            return True
        inicio = st.session_state.get("autenticado_em", agora)
        ultima = st.session_state.get("ultima_atividade", agora)
        if (agora - ultima <= SESSAO_INATIVIDADE_SEGUNDOS
                and agora - inicio <= SESSAO_MAXIMA_SEGUNDOS):
            st.session_state["ultima_atividade"] = agora
            _renderizar_cookie_sessao()
            return True
        _sair(revogar=False)
        st.info("Sessão expirada por inatividade. Entre de novo.")
    # Entrada automática pelo token mantido (rotação a cada uso).
    token_cookie = _cookie_sessao_ler()
    if token_cookie and not st.session_state.get(
            "_cookie_tentado"):
        st.session_state["_cookie_tentado"] = True
        novo_token, seletor = (
            sessao_persistente_validar_e_rotacionar(
                token_cookie, agora))
        if novo_token:
            st.session_state["_cookie_sessao_pendente"] = novo_token
            _entrar(agora, seletor_persistente=seletor)
            registrar_auditoria("login_persistente", "")
            _renderizar_cookie_sessao()
            return True
        # Token inválido/expirado/revogado: apaga sem vazar motivo.
        st.session_state["_cookie_sessao_pendente"] = ""
    _renderizar_cookie_sessao()
    _mostrar_icone(96)
    st.title("Minhas Despesas")
    espera = _segundos_bloqueio(agora)
    if espera > 0:
        st.error(f"Muitas tentativas. Aguarde {int(espera) + 1} segundo(s) "
                 "e tente de novo.")
        return False
    with st.form("form_login"):
        entrada = st.text_input("Senha de acesso", type="password")
        manter = st.checkbox(
            "Manter conectado neste aparelho", value=False,
            help="Vale por 30 dias neste aparelho, com token "
                 "rotativo revogável. Não salva sua senha. "
                 "Ação sensível continua pedindo a senha. "
                 "O Streamlit não oferece cookie HttpOnly ao "
                 "app, então use só em aparelho seu. "
                 "Sair revoga na hora.")
        entrar = st.form_submit_button("Entrar", type="primary",
                                       width="stretch")
    if entrar:
        if verificar_senha(entrada):
            _registrar_sucesso_senha()
            _entrar(agora, manter=manter)
            st.rerun()
        else:
            atraso = _registrar_falha_senha(agora)
            registrar_auditoria("login_falha",
                                f"falhas={_TENTATIVAS_SENHA['falhas']}")
            st.error("Senha incorreta."
                     + (f" Aguarde {int(atraso)} segundo(s) para tentar "
                        "de novo." if atraso >= 2 else ""))
            return False
    # Face ID (passkey): só aparece se houver passkey cadastrada.
    origem, rp_id = _origem_e_rp()
    ativas = passkeys_ativas() if origem else []
    if ativas:
        manter_face = st.checkbox(
            "Manter conectado ao entrar com Face ID", value=False,
            key="manter_face_id")
        guardado = st.session_state.get("desafio_passkey") or {}
        if not _desafio_passkey_valido(guardado.get("valor")):
            desafio = _novo_desafio_passkey()
        else:
            desafio = guardado["valor"]
        valor = _componente_passkey()(
            acao="entrar", desafio=desafio,
            rotulo="Entrar com Face ID",
            opcoes={
                "challenge": desafio,
                "rpId": rp_id,
                "allowCredentials": [
                    {"type": "public-key",
                     "id": p["credential_id"],
                     "transports": ["internal", "hybrid"]}
                    for p in ativas],
                "userVerification": "required",
                "timeout": 60000,
            },
            key="passkey_entrar")
        if isinstance(valor, dict) and valor.get("acao") == "entrar":
            if valor.get("erro"):
                if _desafio_passkey_valido(valor.get("desafio")):
                    st.session_state.pop("desafio_passkey", None)
                    registrar_auditoria("passkey_falha",
                                        str(valor["erro"])[:40])
            elif _desafio_passkey_valido(valor.get("desafio")):
                st.session_state.pop("desafio_passkey", None)
                if passkey_verificar_login(
                        valor.get("dados") or {}, desafio,
                        origem, rp_id, agora):
                    _registrar_sucesso_senha()
                    _entrar(agora, manter=manter_face)
                    registrar_auditoria("login_passkey", "")
                    st.rerun()
                registrar_auditoria("passkey_falha", "assinatura")
                st.error("Não foi possível entrar com Face ID. "
                         "Use a senha.")
    return False


def exigir_reautenticacao(acao, sufixo=""):
    """Reautenticação para ação sensível (exportar, apagar em massa,
    excluir dívida, purgar lixeira). Vale por 5 minutos.

    Sem credencial válida a ação fica bloqueada (fail-closed,
    PUB-HIGH-01): a tela principal já não abre nesse estado, e
    esta função não libera por outro caminho.
    """
    if not credencial_app_valida():
        st.caption("Sem credencial válida configurada, esta ação "
                   "fica bloqueada. Configure APP_PASSWORD_HASH "
                   "nos secrets (gerar_hash.py) e reinicie.")
        return False
    if time.time() < st.session_state.get("reautenticado_ate", 0):
        return True
    st.caption(f"Confirme sua senha para: {acao}.")
    entrada = st.text_input("Senha de acesso", type="password",
                            key=f"reauth_{acao}_{sufixo}")
    if st.button("Confirmar senha", key=f"reauth_btn_{acao}_{sufixo}",
                 width="stretch"):
        if _segundos_bloqueio() > 0:
            st.error("Muitas tentativas. Aguarde e tente de novo.")
        elif verificar_senha(entrada):
            _registrar_sucesso_senha()
            st.session_state["reautenticado_ate"] = (
                time.time() + REAUTENTICACAO_VALIDADE_SEGUNDOS)
            registrar_auditoria("reautenticacao", acao)
            st.rerun()
        else:
            _registrar_falha_senha()
            registrar_auditoria("login_falha", "reautenticacao")
            st.error("Senha incorreta.")
    return False


def _ano_mes_atual():
    hoje = date.today()
    return (int(st.session_state.get("seletor_ano") or hoje.year),
            int(st.session_state.get("seletor_mes") or hoje.month))


def seletor_mes():
    hoje = date.today()
    # Histórico importado pode começar anos atrás (ex.: 2025):
    # a faixa acompanha a data atual, sem prender em 2026-2030.
    anos = list(range(hoje.year - 6, hoje.year + 6))
    with st.container(key="seletor_periodo"):
        col_ano, col_mes = st.columns(2)
        ano = col_ano.selectbox("Ano", anos,
                                index=anos.index(hoje.year),
                                key="seletor_ano")
        mes = col_mes.selectbox(
            "Mês", list(range(1, 13)),
            index=hoje.month - 1, key="seletor_mes",
            format_func=lambda m: MESES_PT[m - 1].capitalize())
    return ano, mes


def do_mes(lancamentos, ano, mes):
    prefixo = f"{ano:04d}-{mes:02d}"
    return [l for l in lancamentos if str(l["data"])[:7] == prefixo]


def soma(lancamentos, tipo):
    return sum(float(l["valor"]) for l in lancamentos if l["tipo"] == tipo)



# ---- "Ver de onde vem": composição clicável dos cartões ----

def _botao_detalhe(coluna, rotulo, chave):
    """Botão que abre/fecha o detalhamento de um cartão."""
    aberto = st.session_state.get("detalhe_dashboard") == chave
    if coluna.button("Fechar detalhe" if aberto else rotulo,
                     key=f"detalhe_btn_{chave}", width="stretch"):
        st.session_state["detalhe_dashboard"] = (
            None if aberto else chave)
        st.rerun()


def _html_sem_indentacao(html_txt):
    """HTML de conteúdo em uma linha só, sem indentação.

    HTML indentado dentro de st.markdown vira bloco de código
    Markdown quando uma linha em branco (ex.: detalhe vazio)
    interrompe o bloco HTML: as linhas seguintes, indentadas
    com 4+ espaços, aparecem como código cru na tela. Juntar
    tudo numa linha elimina a classe inteira do bug.
    """
    return " ".join(
        linha.strip() for linha in str(html_txt).splitlines()
        if linha.strip())


def _markdown_html(html_txt, destino=None):
    """st.markdown de HTML de conteúdo, sempre sem indentação."""
    (destino or st).markdown(
        _html_sem_indentacao(html_txt), unsafe_allow_html=True)


def _html_linha_composicao(titulo, detalhe, valor_txt, forte=False):
    """Linha de composição na mesma grade das listas (testável).

    Título em uma linha com reticências, detalhe em uma linha,
    valor à direita sem quebrar: a mesma caixa de todas as
    listas, sem caixa dentro de caixa.
    """
    return _html_linha_compacta(titulo, detalhe, valor_txt,
                                forte=forte)


def _linha_composicao(titulo, detalhe, valor_txt, forte=False):
    _markdown_html(
        _html_linha_composicao(titulo, detalhe, valor_txt, forte))


_CORES_AVATAR = ("#CDEBDD", "#D7E6F7", "#F3E2C7", "#EADCF5",
                 "#F7D9D9", "#D9F0EE", "#E8E4C9", "#DCE8D4")



# Ícones de banco importados localmente (icones-bancos/*.svg):
# reais do Simple Icons (CC0) onde existem; símbolo simplificado
# próprio na cor oficial onde não existem. Sem hotlink.
_ICONES_BANCO = {
    "NUBANK": ("nubank", "#820AD1"), "NU PAGAMENTOS": ("nubank", "#820AD1"),
    "ITAU": ("itau", "#EC7000"), "C6": ("c6bank", "#111111"),
    "RECARGAPAY": ("recargapay", "#0B2160"),
    "MERCADO PAGO": ("mercadopago", "#00B1EA"),
    "BANCO DO BRASIL": ("bancodobrasil", "#0038A8"),
    "BRADESCO": ("bradesco", "#CC092F"),
    "SANTANDER": ("santander", "#EC0000"),
    "CAIXA": ("caixa", "#005CA9"), "INTER": ("inter", "#FF7A00"),
    "PICPAY": ("picpay", "#11C76F"), "PAGBANK": ("pagseguro", "#FFC801"),
    "PAGSEGURO": ("pagseguro", "#FFC801"), "NEON": ("neon", "#00E5C0"),
    "CORA": ("cora", "#FE3E6D"), "MODAL": ("modal", "#111111"),
    "STONE": ("stone", "#00A868"), "XP": ("xp", "#111111"),
    "BTG": ("btgpactual", "#0B1F4A"), "SAFRA": ("safra", "#0A2A5E"),
    "SICREDI": ("sicredi", "#3FA110"), "SICOOB": ("sicoob", "#003641"),
    "PAN": ("pan", "#00A3E0"), "CITIBANK": ("citibank", "#2557D6"),
    "CITI": ("citibank", "#2557D6"), "BANRISUL": ("banrisul", "#005CA9"),
    "ORIGINAL": ("original", "#00A859"), "AGIBANK": ("agibank", "#6C2BD9"),
    "DIGIO": ("digio", "#0B5A52"), "EFI": ("efi", "#F26D21"),
    "ASAAS": ("asaas", "#0030B8"),
}
_ICONES_CLAROS = {"pagseguro", "neon"}
_CACHE_ICONE_BANCO = {}


def _icone_banco_html(nome):
    """SVG local do banco conhecido, ou None (fallback inicial)."""
    normalizado = _normalizar_nome(str(nome or ""))
    achado = None
    for chave in sorted(_ICONES_BANCO, key=len, reverse=True):
        if chave in normalizado:
            achado = _ICONES_BANCO[chave]
            break
    if not achado:
        return None
    slug, cor = achado
    if slug not in _CACHE_ICONE_BANCO:
        caminho = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            "icones-bancos", f"{slug}.svg")
        try:
            with open(caminho, encoding="utf-8") as arq:
                svg = arq.read()
        except OSError:
            svg = ""
        svg = re.sub(r"<title>.*?</title>", "", svg, flags=re.S)
        _CACHE_ICONE_BANCO[slug] = svg
    svg = _CACHE_ICONE_BANCO[slug]
    if not svg:
        return None
    classe = "avatar avatar-banco claro" if slug in _ICONES_CLAROS \
        else "avatar avatar-banco"
    return (f'<div class="{classe}" style="background:{cor}" '
            f'aria-hidden="true">{svg}</div>')

@lru_cache(maxsize=512)
def _avatar_html(nome):
    """Círculo discreto com a inicial, cor derivada do nome."""
    texto = str(nome or "").strip()
    if not texto:
        return ""
    icone = _icone_banco_html(texto)
    if icone:
        return icone
    inicial = html.escape(texto[0].upper())
    cor = _CORES_AVATAR[
        sum(texto.lower().encode("utf-8")) % len(_CORES_AVATAR)]
    return (f'<div class="avatar" style="background:{cor}" '
            f'aria-hidden="true">{inicial}</div>')


def _html_linha_compacta(titulo, detalhe, valor_txt, forte=False,
                         classe_valor="", barra=None, avatar=None,
                         clicavel=False):
    """Uma linha do sistema de caixas único (grade medida).

    Colunas fixas: ícone 40px (quando há) | título 1fr |
    valor auto | chevron 16px (quando clicável). Título e
    detalhe em uma linha com reticências, valor tabular à
    direita sem quebrar, altura uniforme por tipo no CSS.
    """
    classes = ["linha-c"]
    if forte:
        classes.append("forte")
    if avatar:
        classes.append("com-avatar")
    if clicavel:
        classes.append("clicavel")
    if barra is not None:
        classes.append("com-barra")
    classe = " ".join(classes)
    detalhe_html = (f'<div class="detalhe">'
                    f'{html.escape(str(detalhe))}</div>'
                    if detalhe else "")
    barra_html = ""
    if barra is not None:
        pct = max(0.0, min(float(barra), 1.0)) * 100
        cor = ("estourado" if float(barra) > 1 else
               "atencao" if float(barra) >= 0.8 else "")
        barra_html = (
            '<div class="barra-fundo"><div class="barra-'
            f'preenchimento {cor}" style="width:{pct:.0f}%">'
            "</div></div>")
    chevron_html = ('<span class="chevron" aria-hidden="true">'
                    "›</span>" if clicavel else "")
    return (
        f'<div class="{classe}">{_avatar_html(avatar)}'
        f'<div class="info">'
        f'<div class="titulo">{html.escape(str(titulo))}</div>'
        f'{detalhe_html}{barra_html}</div>'
        f'<div class="valor {classe_valor}">'
        f'{html.escape(str(valor_txt))}</div>{chevron_html}</div>')


def _lista_compacta(linhas):
    """Lista inteira num bloco só: cartão agrupado, divisórias.

    linhas: dicts {titulo, detalhe, valor, forte, classe_valor}.
    Um único elemento HTML em vez de um cartão por item:
    metade da altura e bem menos custo de renderização.
    """
    if not linhas:
        return
    corpo = "".join(
        _html_linha_compacta(l["titulo"], l.get("detalhe", ""),
                             l["valor"], l.get("forte", False),
                             l.get("classe_valor", ""),
                             l.get("barra"), l.get("avatar"))
        for l in linhas)
    _markdown_html(f'<div class="lista-compacta">{corpo}</div>')


def _linha_clicavel(titulo, detalhe, valor_txt, key,
                    classe_valor="", avatar=None, barra=None):
    """Linha clicável enxuta: só título, valor e chevron.

    Regra do dono: cartão/linha mostra só o título e o número
    principal; todo o resto aparece ao clicar, no detalhe.
    O parâmetro detalhe fica para compatibilidade dos
    chamadores, mas não é renderizado na lista.
    """
    chave_limpa = re.sub(r"[^A-Za-z0-9_]", "_", str(key))[:80]
    with st.container(key=f"linha_clicavel_{chave_limpa}"):
        _markdown_html(
            _html_linha_compacta(titulo, "", valor_txt,
                                 classe_valor=classe_valor,
                                 avatar=avatar, clicavel=True,
                                 barra=barra))
        # Botão invisível sobreposto à linha inteira (CSS):
        # o chevron pequeno já está na grade, sem caixa própria.
        return st.button(
            "›", key=key, width="stretch",
            help=f"Abrir detalhe de {titulo}")


def _painel_preguicoso(rotulo, chave):
    """Botão que abre/fecha um painel só renderizando aberto.

    Expander do Streamlit renderiza o conteúdo mesmo fechado:
    com dezenas de cartões/formulários, cada clique pagava por
    tudo. Aqui o conteúdo só existe quando aberto.
    """
    aberto = bool(st.session_state.get(chave))
    if st.button(("Fechar · " if aberto else "") + rotulo,
                 key=f"painel_{chave}", width="stretch"):
        st.session_state[chave] = not aberto
        st.rerun()
    return aberto


def _como_funciona(chave, texto):
    """Explicação sob demanda: botão discreto, texto só aberto.

    Ordem do dono: em vez de texto imenso na tela, botão que ao
    clicar abre o texto. Fechado fica só título, número e
    controle; aberto mostra a explicação e fecha no mesmo botão.
    """
    estado = f"como_funciona_{chave}"
    aberto = bool(st.session_state.get(estado))
    if st.button("Fechar" if aberto else "Como funciona",
                 key=f"como_funciona_btn_{chave}"):
        st.session_state[estado] = not aberto
        st.rerun()
    if aberto:
        st.caption(texto)
    return aberto


# Mapa das abas antigas para a navegação de 5 abas:
# nome -> (aba principal, sub-aba ou None).
_MAPA_ABAS = {
    "Visão": ("Início", None), "Início": ("Início", None),
    "Lançamentos": ("Lançamentos", None),
    "Análise": ("Análise", None),
    "Planejamento": ("Planejamento", "Projeção"),
    "Metas": ("Planejamento", "Metas"),
    "Reservas": ("Planejamento", "Reservas"),
    "Banco": ("Mais", "Bancos"), "Bancos": ("Mais", "Bancos"),
    "Dívidas": ("Mais", "Dívidas"),
    "Dados": ("Mais", "Dados"),
    "Diagnóstico": ("Mais", "Diagnóstico"),
    "Mais": ("Mais", None)}


def _ir_para_aba(nome):
    """Callback de botão: roda antes do rerun, pode escrever
    nas chaves de navegação direto."""
    def _ir():
        principal, sub = _MAPA_ABAS.get(nome, (nome, None))
        st.session_state["navegacao_principal"] = principal
        if sub:
            chave = ("sub_planejamento" if principal ==
                     "Planejamento" else "sub_mais")
            st.session_state[chave] = sub
    return _ir


def _navegar_para(nome):
    """Navegação pedida no corpo do script (depois de o widget
    de navegação já existir na tela): escrever direto em
    navegacao_principal derruba a tela com
    StreamlitWidgetAlreadyInstantiated (erro real do print).
    Guarda o destino e quem aplica é o início do próximo
    rerun, antes de o widget nascer."""
    st.session_state["_nav_pendente"] = nome


def _aplicar_nav_pendente():
    destino = st.session_state.pop("_nav_pendente", None)
    if destino:
        _ir_para_aba(destino)()


def _resumo_uma_linha(texto, rotulo_botao, aba, chave):
    """Bloco repetido vira uma linha + botão para a casa dele."""
    st.caption(texto)
    st.button(rotulo_botao, key=chave, on_click=_ir_para_aba(aba),
              width="stretch")


def _ir_para_aba_banco():
    """Callback: leva direto para renomear na seção Banco."""
    _ir_para_aba("Bancos")()


def _ir_para_config_entradas():
    """Callback: Dados, já com o editor de configuração aberto."""
    _ir_para_aba("Dados")()
    st.session_state["editar_config"] = True


def _aviso_entradas_config(config, prefixo, contexto=""):
    """Aviso acionável quando salário/adiantamento faltam.

    Retorna True se está completo. Sem configuração, a tela
    nunca apresenta entrada zero como se fosse verdade.
    """
    status = status_entradas_config(config)
    if status["completo"]:
        return True
    if not status["entradas_configuradas"]:
        texto = (
            "Entradas não configuradas: informe o salário "
            "líquido mensal e o adiantamento para "
            + (contexto or "a progressão e os bolsos")
            + " mostrarem as entradas do salário. Sem isso, "
              "nenhuma entrada é inventada e o zero não é "
              "apresentado como verdade.")
    elif status["liquido"] <= 0:
        texto = (
            "Configuração de entradas incompleta: falta o "
            "salário líquido mensal. Só o adiantamento está "
            "preenchido, então o salário do último dia útil "
            "ainda não entra na conta.")
    elif status["adiantamento"] <= 0:
        texto = (
            "Configuração de entradas incompleta: falta o "
            "adiantamento. O salário líquido já entra na "
            "conta, mas a divisão nos dois bolsos precisa do "
            "valor e do dia do adiantamento.")
    else:
        texto = (
            "Configuração de entradas incoerente: o "
            "adiantamento está maior que o salário líquido. "
            "Confira os dois valores.")
    st.warning(texto)
    st.button(
        "Configurar salário e adiantamento",
        key=f"config_entradas_{prefixo}", width="stretch",
        on_click=_ir_para_config_entradas)
    return False


def _aviso_bancos_sem_nome(saldos=None, chave="geral"):
    """Aviso + caminho direto para nomear banco ainda genérico.

    Mostra a pista das contas (rótulo mascarado e tipo, sem
    valor) para o dono saber qual conexão é qual, e botão que
    abre a seção Banco, onde "Nome deste banco" renomeia uma vez
    e vale em todas as telas, sem ressincronizar.
    """
    sem_nome = bancos_sem_nome(saldos)
    if not sem_nome:
        return False
    linhas = "; ".join(
        texto_md(o["rotulo"]) for o in sem_nome)
    st.warning(f"Banco ainda sem nome: {linhas}.")
    st.button("Nomear bancos",
              key=f"nomear_bancos_{chave}",
              on_click=_ir_para_aba_banco, width="stretch")
    return True


def _composicao_disponivel(comp, mostra):
    st.markdown("#### Contas que somam o disponível")
    if not comp["dentro"]:
        st.info("Nenhuma conta marcada como saldo disponível. "
                "Confira a classificação na seção Banco.")
    for linha in comp["dentro"]:
        detalhe = linha["classe_rotulo"]
        if linha["cheque_especial"]:
            detalhe += (" · o saldo real já entra na conta "
                        "(negativo reduz o disponível) e não "
                        "vira dívida")
        _linha_composicao(
            titulo_curto_conta(linha["banco"], linha["rotulo"]),
            detalhe, mostra(linha["saldo"]))
    _linha_composicao("Disponível nos bancos", "soma das contas "
                      "acima", mostra(comp["disponivel"]),
                      forte=True)
    if comp["fora"]:
        st.markdown("#### Fora do saldo livre (não soma)")
        for linha in comp["fora"]:
            motivo = linha["motivo"] or linha["classe_rotulo"]
            _linha_composicao(
                titulo_conta(linha["banco"], linha["rotulo"]),
                f"{linha['classe_rotulo']} · {motivo}",
                mostra(linha["saldo"]))


def _composicao_reservado(comp, mostra):
    st.markdown("#### Reservas ativas que somam o reservado")
    if not comp["reservas"]:
        st.info("Nenhuma reserva ativa. Cadastre na seção Reservas "
                "o dinheiro que já tem destino.")
    for linha in comp["reservas"]:
        detalhes = []
        if linha["banco"]:
            detalhes.append(f"guardado em {linha['banco']}")
        if linha["data_prevista"]:
            detalhes.append(
                "uso previsto em " + date.fromisoformat(
                    str(linha["data_prevista"])[:10]
                ).strftime("%d/%m/%Y"))
        _linha_composicao(
            mascarar_documentos(str(linha["nome"])),
            " · ".join(detalhes), mostra(linha["valor"]))
    _linha_composicao("Reservado (já tem destino)",
                      "soma das reservas ativas acima",
                      mostra(comp["reservado"]), forte=True)


def _painel_detalhe_saldo(chave, comp, mostra, quando):
    """Painel abaixo dos cartões com a composição pedida."""
    with st.container(border=True):
        if chave == "disponivel":
            st.markdown("### De onde vem o disponível")
            _composicao_disponivel(comp, mostra)
        elif chave == "reservado":
            st.markdown("### De onde vem o reservado")
            _composicao_reservado(comp, mostra)
        elif chave == "livre":
            st.markdown("### De onde vem o saldo livre")
            _linha_composicao(
                "Disponível nos bancos", "",
                mostra(comp["disponivel"]))
            _linha_composicao(
                "Menos: reservado (já tem destino)", "",
                "− " + mostra(comp["reservado"]))
            _linha_composicao(
                "Saldo livre", "disponível − reservado = livre",
                mostra(comp["livre"]), forte=True)
            st.caption("É este número que pode ser gasto sem "
                       "mexer no dinheiro que já tem destino.")
            _composicao_disponivel(comp, mostra)
            _composicao_reservado(comp, mostra)
        if any(_eh_nome_generico_banco(linha.get("banco"))
               for linha in comp["dentro"] + comp["fora"]) or any(
                _eh_nome_generico_banco(linha.get("banco"))
                for linha in comp["reservas"]):
            _como_funciona(
                "banco_sem_nome_inicio",
                "Banco sem nome aparece com a conta ao lado. "
                "Nomeie uma vez em Nome deste banco, na seção "
                "Bancos, e vale em todas as telas.")
        st.caption(f"Saldos da última sincronização ({quando}). "
                   "Os valores acima fecham com os cartões.")
        if st.button("Fechar", key=f"detalhe_fechar_{chave}",
                     width="stretch"):
            st.session_state["detalhe_dashboard"] = None
            st.rerun()


def _mes_ano_br(iso):
    """'2027-02' interno -> '02/2027' para o dono; vazio -> ''."""
    achado = re.fullmatch(r"(\d{4})-(0[1-9]|1[0-2])", str(iso or ""))
    return f"{achado.group(2)}/{achado.group(1)}" if achado else ""


_NOMES_CURTOS_BANCO = (
    ("NU PAGAMENTOS", "Nubank"), ("NUBANK", "Nubank"),
    ("ITAU UNIBANCO", "Itaú"), ("ITAU", "Itaú"),
    ("C6 BANK", "C6"), ("C6", "C6"),
    ("MERCADO PAGO", "Mercado Pago"),
    ("BANCO DO BRASIL", "Banco do Brasil"),
    ("CAIXA ECONOMICA", "Caixa"), ("CAIXA", "Caixa"),
    ("BRADESCO", "Bradesco"), ("SANTANDER", "Santander"),
    ("RECARGAPAY", "RecargaPay"), ("PICPAY", "PicPay"),
    ("PAGSEGURO", "PagBank"), ("PAGBANK", "PagBank"),
    ("BANCO INTER", "Inter"), ("INTER", "Inter"),
    ("BTG PACTUAL", "BTG"), ("XP INVESTIMENTOS", "XP"),
    ("BANCO ORIGINAL", "Original"), ("ORIGINAL", "Original"),
    ("SAFRA", "Safra"), ("SICOOB", "Sicoob"),
    ("SICREDI", "Sicredi"), ("BANRISUL", "Banrisul"),
    ("CITIBANK", "Citi"), ("STONE", "Stone"),
    ("NEON", "Neon"), ("CORA", "Cora"), ("AGIBANK", "Agibank"),
    ("DIGIO", "Digio"), ("EFI", "Efí"), ("ASAAS", "Asaas"),
    ("MODAL", "Modal"), ("PAN", "Pan"),
)


def nome_curto_banco(nome):
    """Nome curto da instituição para a linha da lista.

    "NU PAGAMENTOS S.A. - INSTITUIÇÃO DE PAGAMENTO" vira
    "Nubank"; nome personalizado pelo dono (curto) passa
    intacto; desconhecido perde só o sufixo societário.
    O nome completo fica no detalhe da conta.
    """
    texto = str(nome or "").strip()
    if not texto:
        return texto
    normalizado = _normalizar_nome(texto)
    for chave, curto in _NOMES_CURTOS_BANCO:
        if normalizado == chave or normalizado.startswith(
                chave + " "):
            # Nome personalizado que só começa igual mas é
            # outra coisa (ex.: "Interlagos") não casa: a
            # fronteira de palavra acima já garante isso.
            return curto
    limpo = re.sub(
        r"\s+(S\.?A\.?|LTDA\.?|INSTITUIÇÃO DE PAGAMENTO|"
        r"INSTITUICAO DE PAGAMENTO|BANCO MÚLTIPLO|"
        r"BCO MÚLTIPLO)\.?\s*$", "", texto,
        flags=re.IGNORECASE).strip(" -·")
    return limpo or texto


def titulo_curto_conta(banco, rotulo):
    """Título da linha: banco curto + final mascarado da conta.

    "Nubank ····4821", "Itaú ····9134". Sem final mascarado,
    só o banco curto (o rótulo completo está no detalhe).
    """
    curto = nome_curto_banco(banco)
    rotulo = str(rotulo or "").strip()
    achado = re.search(r"(·{2,}\s*\d{2,}|\*{2,}\s*\d{2,})",
                       rotulo)
    if achado:
        final = re.sub(r"\s+", "", achado.group(1))
        return f"{curto} {final}" if curto else final
    if curto:
        return curto
    return rotulo


def titulo_conta(banco, rotulo):
    """Banco + conta sem repetir o nome do banco.

    'RecargaPay' + 'RecargaPay ····1234' vira só o rótulo;
    'C6 BANK' + 'C6 BANK' vira uma ocorrência; sem repetição,
    'Banco · conta mascarada'.
    """
    banco = str(banco or "").strip()
    rotulo = str(rotulo or "").strip()
    if not banco:
        return rotulo
    if not rotulo:
        return banco
    nb = _normalizar_nome(banco)
    nr = _normalizar_nome(rotulo)
    if nr == nb or nr.startswith(nb + " "):
        return rotulo
    if nb.startswith(nr + " "):
        return banco
    return f"{banco} · {rotulo}"


def legenda_conta(conta, sincronizacao_recente=None):
    """Legenda enxuta: só o que título/grupo/valor não deram.

    Tipo da conta, motivo de estar fora (quando fora) e, como
    exceção, sincronização defasada das demais. Nada de repetir
    classificação óbvia, entra/não entra do grupo nem a data de
    sincronização em cada linha.
    """
    partes = [str(conta.get("tipo_rotulo") or "").strip()]
    if not conta.get("entra_no_disponivel"):
        motivo = (str(conta.get("motivo") or "").strip()
                  or str(conta.get("classe_rotulo") or "").strip())
        if motivo and _normalizar_nome(motivo) not in (
                "SALDO DISPONIVEL",):
            partes.append(motivo)
    quando = str(conta.get("quando") or "")
    recente = str(sincronizacao_recente or "")
    if quando and recente and quando < recente:
        partes.append("sincronização defasada: "
                      + _formatar_quando(quando))
    return " · ".join(x for x in partes if x)


def _chave_conta_detalhe(conta):
    return hashlib.sha1(
        f"{conta.get('indice')}|{conta['banco']}|{conta['rotulo']}"
        f"|{conta.get('hash') or ''}".encode("utf-8")
    ).hexdigest()[:16]


def _lancamentos_da_conta(lancamentos, conta):
    """Lançamentos da conta pelo banco (nome atual ou original)."""
    nomes = {conta["banco"], conta.get("banco_original") or ""}
    itens = [l for l in (lancamentos or [])
             if (l.get("conta") or "") == conta["rotulo"]
             and (l.get("banco") or "") in nomes]
    return sorted(itens, key=lambda l: str(l["data"]),
                  reverse=True)


def _detalhe_conta_ultimos(conta, lancamentos, mostra, prefixo):
    """Detalhe de uma conta: classificação e lançamentos dela."""
    with st.container(border=True):
        st.markdown(
            "### " + texto_md(titulo_conta(conta["banco"],
                                          conta["rotulo"])))
        if nome_curto_banco(conta["banco"]) != str(
                conta["banco"] or "").strip():
            st.caption("Instituição: "
                       + texto_md(str(conta["banco"])))
        _linha_composicao(
            "Saldo mais recente",
            legenda_conta(conta)
            + (f" · sincronizado em "
               f"{_formatar_quando(conta.get('quando'))}"
               if conta.get("quando") else ""),
            mostra(conta["saldo"]), forte=True)
        if conta.get("limite") is not None:
            st.caption(
                f"Limite do cartão: {mostra(conta['limite'])}"
                + (f" · limite disponível "
                   f"{mostra(conta['limite_disponivel'])}"
                   if conta.get("limite_disponivel") is not None
                   else "")
                + ". Limite não é dinheiro guardado.")
        if prefixo == "banco":
            st.caption("Para mudar a classificação, use “Esta "
                       "conta é” no cartão deste banco, abaixo "
                       "nesta seção.")
        else:
            st.button("Ver classificação na seção Banco",
                      key=f"ultimos_ir_banco_{prefixo}",
                      on_click=_ir_para_aba_banco,
                      width="stretch")
        itens = _lancamentos_da_conta(lancamentos, conta)
        st.markdown("#### Lançamentos desta conta")
        if not itens:
            st.info("Nenhum lançamento importado desta conta "
                    "ainda. Sincronize na seção Banco.")
        else:
            entradas = sum(float(l["valor"]) for l in itens
                           if l["tipo"] == "receita")
            saidas = sum(float(l["valor"]) for l in itens
                         if l["tipo"] == "despesa")
            st.caption(
                f"{len(itens)} lançamento(s) importado(s) · "
                f"entradas {mostra(entradas)} · saídas "
                f"{mostra(saidas)}. Mostrando os mais recentes.")
            for lanc in itens[:50]:
                data_fmt = date.fromisoformat(
                    str(lanc["data"])[:10]).strftime("%d/%m/%Y")
                sinal = "+" if lanc["tipo"] == "receita" else "-"
                _linha_composicao(
                    mascarar_documentos(str(lanc["descricao"])),
                    f"{data_fmt} · {lanc['categoria']}",
                    f"{sinal} {mostra(float(lanc['valor']))}")
            if len(itens) > 50:
                st.caption(f"Mostrando 50 de {len(itens)} "
                           "lançamentos desta conta.")
        if st.button("Voltar para os últimos valores",
                     key=f"ultimos_voltar_{prefixo}",
                     width="stretch"):
            st.session_state.pop(f"conta_detalhe_{prefixo}", None)
            st.rerun()


def _painel_ultimos_valores(lancamentos, mostra, prefixo,
                            banco_filtro=None, titulo=None):
    """Individuais primeiro, agregados depois, sem clicar antes.

    Saldo mais recente de cada conta (última sincronização) e,
    em seguida, os agregados fechando com os cartões. Cada
    conta é clicável para o detalhe dela.
    """
    saldos = carregar_saldos_bancos()
    reservas, _origem = listar_reservas()
    dados = ultimos_valores_disponiveis(
        saldos, reservas=reservas, banco_filtro=banco_filtro)
    st.markdown(f"### {titulo or 'Últimos valores disponíveis'}")
    if not dados["tem_saldos"]:
        st.info("Nenhum saldo sincronizado ainda. Sincronize os "
                "bancos na seção Banco para ver o último valor "
                "de cada conta aqui.")
        return dados
    recente = max((str(c.get("quando") or "")
                   for c in dados["individuais"]), default="")
    st.caption(
        (f"Sincronização mais recente: "
         f"{_formatar_quando(recente)}. " if recente else "")
        + "Toque numa conta para ver os lançamentos dela.")
    chave_estado = f"conta_detalhe_{prefixo}"
    aberta = st.session_state.get(chave_estado)
    for grupo, contas in (("Entram no disponível", dados["dentro"]),
                          ("Fora do disponível", dados["fora"])):
        if not contas:
            continue
        total_grupo = round(sum(c["saldo"] for c in contas), 2)
        _markdown_html(
            '<div class="grupo-cabecalho">'
            f'<span class="grupo-titulo">{html.escape(grupo)}</span>'
            f'<span class="grupo-total">'
            f'{html.escape(mostra(total_grupo))}</span></div>')
        for indice, conta in enumerate(contas):
            chave = _chave_conta_detalhe(conta)
            detalhe = legenda_conta(conta, recente)
            if _linha_clicavel(
                    titulo_curto_conta(conta["banco"],
                                       conta["rotulo"]),
                    detalhe, mostra(conta["saldo"]),
                    key=f"ultimos_{prefixo}_{indice}_{chave}",
                    classe_valor=("negativo"
                                  if conta["saldo"] < 0 else ""),
                    avatar=conta["banco"]):
                st.session_state[chave_estado] = (
                    None if aberta == chave else chave)
                st.rerun()
            if aberta == chave:
                _detalhe_conta_ultimos(conta, lancamentos,
                                       mostra, prefixo)
    agregados = dados["agregados"]
    st.markdown("#### Agregados")
    rotulo_disp = ("Total disponível neste banco"
                   if banco_filtro
                   else "Total disponível nos bancos")
    linhas_agregados = [{
        "titulo": rotulo_disp,
        "detalhe": "",
        "valor": mostra(agregados["disponivel"]), "forte": True,
        "classe_valor": ("negativo"
                         if agregados["disponivel"] < 0 else "")}]
    if dados["fora"]:
        linhas_agregados.append({
            "titulo": "Total fora do disponível",
            "detalhe": "; ".join(agregados["motivos_fora"]),
            "valor": mostra(agregados["fora_total"]),
            "forte": True})
    if agregados["reservado"] is not None:
        sufixo = " (todos os bancos)" if banco_filtro else ""
        linhas_agregados.append({
            "titulo": f"Reservado (já tem destino){sufixo}",
            "detalhe": "",
            "valor": mostra(agregados["reservado"]),
            "forte": True})
        if agregados["livre"] is not None:
            linhas_agregados.append({
                "titulo": f"Saldo livre{sufixo}",
                "detalhe": "",
                "valor": mostra(agregados["livre"]),
                "forte": True,
                "classe_valor": ("negativo"
                                 if agregados["livre"] < 0
                                 else "positivo")})
    _lista_compacta(linhas_agregados)
    return dados


def _painel_detalhe_mes(chave, do_periodo, mostra, ano, mes):
    """Composição de Receitas/Despesas/Investimento do mês."""
    tipos = {"receitas": "receita", "despesas": "despesa",
             "investimento": "investimento"}
    rotulos = {"receitas": "Receitas", "despesas": "Despesas",
               "investimento": "Investimento"}
    tipo = tipos[chave]
    itens = sorted(
        (l for l in do_periodo if l["tipo"] == tipo),
        key=lambda l: str(l["data"]))
    total = round(sum(float(l["valor"]) for l in itens), 2)
    with st.container(border=True):
        st.markdown(f"### De onde vêm: {rotulos[chave]} de "
                    f"{MESES_PT[mes-1]} de {ano}")
        if not itens:
            st.info("Nenhum lançamento deste tipo no mês.")
        for lanc in itens[:100]:
            data_fmt = date.fromisoformat(
                str(lanc["data"])[:10]).strftime("%d/%m/%Y")
            origem = " · ".join(x for x in (
                str(lanc.get("banco") or ""),
                str(lanc.get("conta") or "")) if x)
            _linha_composicao(
                mascarar_documentos(str(lanc["descricao"])),
                f"{data_fmt} · {lanc['categoria']}"
                + (f" · {origem}" if origem else ""),
                mostra(float(lanc["valor"])))
        if len(itens) > 100:
            st.caption(f"Mostrando 100 de {len(itens)} "
                       "lançamentos; o total abaixo é de todos.")
        _linha_composicao(rotulos[chave] + " do mês",
                          f"soma de {len(itens)} lançamento(s)",
                          mostra(total), forte=True)
        st.caption("Transferências entre suas contas ficam fora, "
                   "como no cartão.")
        if st.button("Fechar", key=f"detalhe_fechar_{chave}",
                     width="stretch"):
            st.session_state["detalhe_dashboard"] = None
            st.rerun()


def _detalhe_bolso(ciclo, bolso, mostra, prefixo):
    """Lista clicável de um bolso: compromissos e já saiu."""
    chave_estado = f"bolso_aberto_{prefixo}"
    with st.container(border=True):
        st.markdown(
            f"### {bolso['rotulo']} · {MESES_PT[ciclo['mes']-1]} "
            f"de {ciclo['ano']}")
        for titulo, itens in (
                ("Comprometido (ainda vai sair)",
                 bolso["itens_comprometidos"]),
                ("Já saiu (lançamentos pagos)",
                 bolso["itens_saiu"])):
            st.markdown(f"#### {titulo}")
            if not itens:
                st.info("Nada aqui neste bolso e ciclo.")
            for item in itens[:100]:
                data_fmt = date.fromisoformat(
                    item["data"]).strftime("%d/%m/%Y")
                detalhe = " · ".join(x for x in (
                    data_fmt, item["origem"], item.get("detalhe"),
                    f"sai do {bolso['rotulo']}") if x)
                _linha_composicao(
                    mascarar_documentos(item["nome"]), detalhe,
                    mostra(item["valor"]))
            if len(itens) > 100:
                st.caption(f"Mostrando 100 de {len(itens)} itens; "
                           "o total abaixo é de todos.")
        if bolso["itens_ja_saiu"]:
            st.caption(
                "Compromissos já pagos neste bolso: "
                + "; ".join(
                    f"{mascarar_documentos(c['nome'])} "
                    f"({mostra(c['valor'])})"
                    for c in bolso["itens_ja_saiu"])
                + ". Contam no já saiu, não de novo no "
                  "comprometido.")
        _linha_composicao(
            "Sobra do bolso",
            f"entra {mostra(bolso['entra'])} − comprometido "
            f"{mostra(bolso['comprometido'])} − já saiu "
            f"{mostra(bolso['saiu'])}",
            mostra(bolso["sobra"]), forte=True)
        if st.button("Voltar para os dois bolsos",
                     key=f"bolso_voltar_{prefixo}_"
                         f"{ciclo['ano']}_{ciclo['mes']}_"
                         f"{bolso['chave']}",
                     width="stretch"):
            st.session_state.pop(chave_estado, None)
            st.rerun()


def _painel_bolsos(lancamentos, ano, mes, mostra, prefixo,
                   com_projecao=False):
    """Dois bolsos: individuais primeiro, agregado depois.

    Ciclo do mês selecionado e o próximo. Sem líquido e
    adiantamento configurados, ensina a configurar em vez de
    inventar número. Não mexe no saldo livre bancário.
    """
    config = carregar_config()
    reservas, _o = listar_reservas()
    dividas, _od = listar_dividas()
    st.markdown("### Dois bolsos: adiantamento e salário")
    ciclo_base = ciclo_bolsos(ano, mes, config=config,
                              lancamentos=lancamentos,
                              reservas=reservas, dividas=dividas)
    if not ciclo_base["entradas_configuradas"]:
        _aviso_entradas_config(config, f"bolsos_{prefixo}",
                               "os dois bolsos")
        st.caption(
            "A regra: o adiantamento cobre vencimentos do dia "
            f"{ciclo_base['dia_adiantamento']} até o dia "
            f"{ciclo_base['dia_corte']}; o salário, que entra no "
            "último dia útil, cobre depois do corte e o começo "
            "do mês seguinte, até a véspera do próximo "
            "adiantamento.")
        return ciclo_base
    if not ciclo_base["configurado"]:
        _aviso_entradas_config(config, f"bolsos_{prefixo}",
                               "os dois bolsos")
    st.caption(
        f"Regra dos bolsos: adiantamento de "
        f"{mostra(ciclo_base['adiantamento'])} no dia "
        f"{ciclo_base['dia_adiantamento']} cobre vencimentos do "
        f"dia {ciclo_base['dia_adiantamento']} até o dia "
        f"{ciclo_base['dia_corte']}; salário de "
        f"{mostra(ciclo_base['salario'])} (líquido menos "
        "adiantamento) entra no último dia útil e cobre os "
        "vencimentos depois do corte e os do começo do mês "
        "seguinte, até a véspera do próximo adiantamento — "
        "aluguel que vence no começo do mês sai do salário do "
        "mês anterior, sem contar duas vezes. Isto é "
        "planejamento: o "
        "saldo livre bancário (disponível menos reservas) "
        "continua sendo outra conta.")
    chave_estado = f"bolso_aberto_{prefixo}"
    ciclos = [ciclo_base]
    ano2, mes2 = (ano + 1, 1) if mes == 12 else (ano, mes + 1)
    ciclos.append(ciclo_bolsos(ano2, mes2, config=config,
                               lancamentos=lancamentos,
                               reservas=reservas, dividas=dividas))
    for indice_ciclo, ciclo in enumerate(ciclos):
        rotulo_ciclo = ("Ciclo atual" if indice_ciclo == 0
                        else "Próximo ciclo")
        st.markdown(
            f"#### {rotulo_ciclo} · {MESES_PT[ciclo['mes']-1]} "
            f"de {ciclo['ano']}")
        for chave in ("adiantamento", "salario"):
            bolso = ciclo["bolsos"][chave]
            data_entrada = date.fromisoformat(
                bolso["data_entrada"]).strftime("%d/%m/%Y")
            aberto = (st.session_state.get(chave_estado)
                      == f"{ciclo['ano']}-{ciclo['mes']}-{chave}")
            if _linha_clicavel(
                    bolso["rotulo"],
                    f"entra {data_entrada}",
                    f"sobra {mostra(bolso['sobra'])}",
                    key=f"bolso_{prefixo}_{ciclo['ano']}_"
                        f"{ciclo['mes']}_{chave}",
                    classe_valor=("negativo"
                                  if bolso["estourado"]
                                  else "positivo")):
                st.session_state[chave_estado] = (
                    None if aberto
                    else f"{ciclo['ano']}-{ciclo['mes']}-{chave}")
                st.rerun()
            _linha_composicao(
                f"Entra no {bolso['rotulo']}",
                f"em {data_entrada}", mostra(bolso["entra"]))
            _linha_composicao(
                "Comprometido (recorrentes, dívidas e "
                "pendentes)",
                f"vencimentos deste bolso em "
                f"{MESES_PT[ciclo['mes']-1]}",
                mostra(bolso["comprometido"]))
            _linha_composicao(
                "Já saiu (lançamentos pagos)",
                "conta neste bolso, sem descontar do outro",
                mostra(bolso["saiu"]))
            _linha_composicao(
                f"Sobra do {bolso['rotulo']}",
                "entra − comprometido − já saiu",
                mostra(bolso["sobra"]), forte=True)
            if bolso["estourado"]:
                outro = ciclo["bolsos"][
                    "salario" if chave == "adiantamento"
                    else "adiantamento"]
                st.error(
                    f"O {bolso['rotulo']} estourou: faltam "
                    f"{mostra(abs(bolso['sobra']))} neste ciclo"
                    + (f", mesmo com o {outro['rotulo']} sobrando "
                       f"{mostra(outro['sobra'])}. Um bolso não "
                       "cobre o outro nesta conta: antecipe, "
                       "mude o vencimento ou segure gasto deste "
                       "bolso."
                       if outro["sobra"] > 0 else "."))
            if aberto:
                _detalhe_bolso(ciclo, bolso, mostra, prefixo)
        agregado = ciclo["agregado"]
        st.markdown("##### Agregado dos dois bolsos")
        _linha_composicao(
            "Entra no mês (líquido)",
            "adiantamento + salário", mostra(agregado["entra"]),
            forte=True)
        _linha_composicao(
            "Comprometido nos dois bolsos",
            "recorrentes, dívidas e pendentes com "
            f"vencimento em {MESES_PT[ciclo['mes']-1]} de "
            f"{ciclo['ano']} · item a item nos bolsos acima",
            mostra(agregado["comprometido"]), forte=True)
        _linha_composicao(
            "Já saiu nos dois bolsos",
            "lançamentos pagos de despesa e investimento em "
            f"{MESES_PT[ciclo['mes']-1]} de {ciclo['ano']} · "
            "toque num bolso acima para ver item a item",
            mostra(agregado["saiu"]), forte=True)
        _linha_composicao(
            "Sobra do ciclo",
            "entra − comprometido − já saiu, fechando com os "
            "dois bolsos acima", mostra(agregado["sobra"]),
            forte=True)
        if agregado["saiu"] > agregado["entra"]:
            _como_funciona(
                "ja_saiu_maior_que_entra",
                "O já saiu soma tudo que foi pago no mês, "
                "inclusive com saldo de meses anteriores e "
                "compras de cartão pagas agora. A sobra é "
                "entra menos comprometido menos já saiu.")
        if ciclo.get("reservas_fora_calculo"):
            st.caption(
                "Reservado fora do cálculo deste ciclo: "
                + "; ".join(
                    f"{mascarar_documentos(i['nome'])} "
                    f"({mostra(i['valor'])})"
                    for i in ciclo["reservas_fora_calculo"])
                + ". Valor reservado já foi pago/separado e já "
                  "saiu do saldo livre, então não pesa de novo "
                  "nos bolsos.")
        if ciclo["sem_data"]:
            st.caption(
                "Fora dos bolsos por não ter data: "
                + "; ".join(
                    f"{mascarar_documentos(i['nome'])} "
                    f"({i['origem']}, {mostra(i['valor'])})"
                    for i in ciclo["sem_data"])
                + ". Dê uma data de uso/vencimento para entrar "
                  "no bolso certo.")
    if com_projecao:
        st.markdown("#### Projeção dos próximos meses por bolso")
        for ciclo in projecao_bolsos(
                meses=6, config=config, hoje=date(ano, mes, 1),
                reservas=reservas, dividas=dividas):
            partes = []
            for chave in ("adiantamento", "salario"):
                bolso = ciclo["bolsos"][chave]
                partes.append(
                    f"{bolso['rotulo']}: entra "
                    f"{mostra(bolso['entra'])}, comprometido "
                    f"{mostra(bolso['comprometido'])}, sobra "
                    f"{mostra(bolso['sobra'])}")
            _linha_composicao(
                f"{MESES_PT[ciclo['mes']-1].capitalize()} de "
                f"{ciclo['ano']}",
                " · ".join(partes),
                mostra(ciclo["agregado"]["sobra"]), forte=True)
            if ciclo["algum_estourado"]:
                estourados = ", ".join(
                    b["rotulo"] for b in ciclo["bolsos"].values()
                    if b["estourado"])
                st.warning(
                    f"Neste mês o {estourados} estoura na "
                    "projeção, mesmo se o outro bolso sobrar.")
    return ciclo_base


def _painel_saldo_projetado(lancamentos, saldo_livre, mostra):
    """Saldo projetado: atual, descontos da janela, próximos.

    Junto dos bolsos na Visão. Lista de descontos aplicados é
    clicável; linha do tempo mostra os próximos descontos por
    data de abertura de janela, com o projetado após cada um.
    """
    config = carregar_config()
    reservas, _o = listar_reservas()
    dividas, _od = listar_dividas()
    resultado = saldo_projetado(
        saldo_livre, hoje=date.today(), config=config,
        lancamentos=lancamentos, reservas=reservas,
        dividas=dividas)
    st.markdown("### Saldo projetado por janela de vencimento")
    excecoes_txt = ""
    for excecao in resultado["excecoes"]:
        ini = date.fromisoformat(excecao["inicio"]).strftime(
            "%d/%m/%Y")
        fim = date.fromisoformat(excecao["fim"]).strftime(
            "%d/%m/%Y")
        desde = date.fromisoformat(
            excecao["inicio_desconto"]).strftime("%d/%m/%Y")
        excecoes_txt += (
            f" Exceção configurada: vencimentos de {ini} a {fim} "
            f"só descontam a partir de {desde}.")
    st.caption(
        "Cada compromisso desconta na abertura da janela dele."
        + excecoes_txt)
    _linha_composicao(
        "Saldo atual (saldo livre bancário)",
        "disponível nos bancos menos reservas ativas",
        mostra(resultado["saldo_atual"]), forte=True)
    aberto = bool(st.session_state.get("projetado_aberto"))
    if st.button(
            ("Fechar descontos já aplicados" if aberto else
             "Ver descontos já aplicados "
             f"({len(resultado['descontos_aplicados'])} "
             "compromisso(s)) ›"),
            key="projetado_alternar", width="stretch"):
        st.session_state["projetado_aberto"] = not aberto
        st.rerun()
    _linha_composicao(
        "Descontos já aplicados",
        "janela já aberta até hoje",
        mostra(resultado["total_descontado"]))
    if aberto:
        with st.container(border=True):
            if not resultado["descontos_aplicados"]:
                st.info("Nenhum desconto aplicado hoje: nenhuma "
                        "janela de compromisso futuro está "
                        "aberta.")
            for item in resultado["descontos_aplicados"][:100]:
                venc = date.fromisoformat(
                    item["data"]).strftime("%d/%m/%Y")
                desde = date.fromisoformat(
                    item["data_desconto"]).strftime("%d/%m/%Y")
                _linha_composicao(
                    mascarar_documentos(item["nome"]),
                    f"vence {venc} · {item['origem']} · "
                    f"{item['janela']} · descontando desde "
                    f"{desde} · sai do "
                    f"{ROTULOS_BOLSO[item['bolso']]}",
                    mostra(item["valor"]))
            if len(resultado["descontos_aplicados"]) > 100:
                st.caption(
                    "Mostrando 100 de "
                    f"{len(resultado['descontos_aplicados'])} "
                    "descontos; o total é de todos.")
            if resultado["excluidos"]:
                st.markdown("#### Fora do desconto, e por quê")
                for item in resultado["excluidos"][:50]:
                    _linha_composicao(
                        mascarar_documentos(item["nome"]),
                        f"{item['origem']} · {item['motivo']}",
                        mostra(item["valor"]))
                if len(resultado["excluidos"]) > 50:
                    st.caption(
                        "Mostrando 50 de "
                        f"{len(resultado['excluidos'])} itens "
                        "fora do desconto.")
    _linha_composicao(
        "Saldo projetado",
        "saldo atual menos descontos já aplicados",
        mostra(resultado["saldo_projetado"]), forte=True)
    if resultado["saldo_projetado"] < 0:
        st.error(
            "O saldo projetado está negativo: os compromissos "
            "das janelas já abertas passam do saldo livre em "
            f"{mostra(abs(resultado['saldo_projetado']))}.")
    proximo = resultado["proximo_desconto"]
    if proximo:
        data_prox = date.fromisoformat(
            proximo["data"]).strftime("%d/%m/%Y")
        vencimentos = sorted({i["data"] for i in proximo["itens"]})
        faixa = (
            date.fromisoformat(vencimentos[0]).strftime("%d/%m/%Y")
            + " a "
            + date.fromisoformat(vencimentos[-1]).strftime(
                "%d/%m/%Y"))
        st.markdown("#### Próximos descontos programados")
        entradas_txt = ""
        if proximo.get("total_entradas_antes"):
            entradas_txt = (
                f" Entradas antes dele: "
                f"{mostra(proximo['total_entradas_antes'])} "
                "(adiantamento/salário), já contadas no "
                "projetado após.")
        _linha_composicao(
            f"Próximo desconto em {data_prox}",
            f"entram {len(proximo['itens'])} compromisso(s) "
            f"com vencimento de {faixa}; projetado após: "
            f"{mostra(proximo['saldo_projetado_apos'])}."
            + entradas_txt,
            mostra(proximo["total"]), forte=True)
        for grupo in resultado["proximos_descontos"][:8]:
            data_grupo = date.fromisoformat(
                grupo["data"]).strftime("%d/%m/%Y")
            nomes = "; ".join(
                f"{mascarar_documentos(i['nome'])} "
                f"({mostra(i['valor'])}, vence "
                f"{date.fromisoformat(i['data']).strftime('%d/%m/%Y')})"
                for i in grupo["itens"][:6])
            if len(grupo["itens"]) > 6:
                nomes += f"; e mais {len(grupo['itens']) - 6}"
            entradas_grupo = ""
            if grupo.get("total_entradas_antes"):
                entradas_grupo = (
                    f" · entradas antes: "
                    f"{mostra(grupo['total_entradas_antes'])}")
            _linha_composicao(
                f"Em {data_grupo} desconta",
                f"{nomes}{entradas_grupo} · projetado após: "
                f"{mostra(grupo['saldo_projetado_apos'])}",
                mostra(grupo["total"]))
        if len(resultado["proximos_descontos"]) > 8:
            st.caption(
                "Linha do tempo até "
                f"{resultado['horizonte_dias']} dias: mostrando "
                f"8 de {len(resultado['proximos_descontos'])} "
                "datas de desconto.")
    else:
        st.caption(
            "Nenhum desconto futuro programado nos próximos "
            f"{resultado['horizonte_dias']} dias.")
    return resultado


def _painel_progressao(lancamentos, saldo_livre, mostra, prefixo,
                       completo=True, com_balanco=False):
    """Dashboard de progressão: mês atual e 11 seguintes.

    Gráfico do saldo acumulado, cartões compactos por mês
    clicáveis para o detalhe (bolsos e compromissos), premissas
    visíveis e editáveis, cenário com e sem gasto variável.
    """
    config = carregar_config()
    reservas, _o = listar_reservas()
    dividas, _od = listar_dividas()
    ocultar = bool(st.session_state.get("ocultar_valores"))
    st.markdown("### Projeções de gastos por mês"
                if completo else
                "### Progressão dos próximos meses")
    _como_funciona(
        f"progressao_{prefixo}",
        "Cada mês: quanto entra (adiantamento + salário), "
        "quanto já saiu e quanto vai sair. Recorrentes ativos "
        "e lançamentos marcados recorrentes entram todo mês "
        "no vencimento. Valor reservado fica fora do cálculo: "
        "já foi pago/separado. Toque num mês para o detalhe "
        "e os balanços quinzenais.")
    _aviso_entradas_config(config, f"progressao_{prefixo}",
                           "a progressão")
    if saldo_livre is None:
        st.info("Sincronize os bancos para ver a progressão a "
                "partir do seu saldo livre atual.")
        return
    incluir = False
    dados = progressao_meses(
        saldo_livre, meses=12, config=config,
        lancamentos=lancamentos, reservas=reservas,
        dividas=dividas)
    if dados["algum_negativo"] and dados["entradas_configuradas"]:
        primeiro = next(l for l in dados["meses"] if l["negativo"])
        st.error(
            f"O saldo fica negativo em {primeiro['rotulo']}: "
            f"{mostra(primeiro['saldo'])}. Veja o detalhe do mês "
            "para saber o que pesa.")
    if not completo:
        pass  # resumo enxuto: gráfico só na projeção completa
    elif not dados["entradas_configuradas"]:
        st.caption("Configure salário e adiantamento em Dados.")
    elif ocultar:
        pass
    else:
        # Índice de data: com texto (dez/26, jan/27) o gráfico
        # ordenava os meses alfabeticamente.
        grafico = _pd().DataFrame(
            {"Saldo projetado": [l["saldo"]
                                 for l in dados["meses"]]},
            index=_pd().to_datetime(
                [f"{l['ano']:04d}-{l['mes']:02d}-01"
                 for l in dados["meses"]]))
        st.line_chart(grafico, height=240)
    chave_aberto = f"prog_mes_aberto_{prefixo}"
    aberto = st.session_state.get(chave_aberto)
    limite = 12 if completo else 4
    for indice, linha in enumerate(dados["meses"][:limite]):
        detalhe = (
            ("entradas não configuradas"
             if not dados["entradas_configuradas"] else
             f"entra {mostra(linha['entra_considerado'])}")
            + (" (ainda a entrar)" if linha["atual"] else
               f" (adiantamento {mostra(linha['adiantamento'])} + "
               f"salário {mostra(linha['salario'])})")
            + (" · líquido especial do mês"
               if linha.get("especial") else "")
            + f" · sai comprometido "
              f"{mostra(linha['comprometido'])}"
            + f" · sobra do mês {mostra(linha['resultado'])}"
            + " · saldo acumulado ao lado")
        if linha["bolsos_estourados"]:
            detalhe += (" · bolso estourado: "
                        + ", ".join(linha["bolsos_estourados"]))
        titulo = linha["rotulo"].capitalize()
        if linha["atual"]:
            titulo += " (mês atual)"
        if _linha_clicavel(
                titulo, detalhe, mostra(linha["resultado"]),
                key=f"prog_{prefixo}_{indice}",
                classe_valor=("negativo"
                              if linha["resultado"] < 0
                              else "positivo")):
            st.session_state[chave_aberto] = (
                None if aberto == indice else indice)
            st.rerun()
        if aberto == indice:
            _detalhe_mes_progressao(linha, mostra, incluir,
                                   lancamentos, prefixo=prefixo)
    if com_balanco:
        _balanco_progressao_ui(dados, mostra)


def _balanco_progressao_ui(dados, mostra):
    """Balanço do período projetado, logo abaixo das projeções."""
    balanco = balanco_progressao(dados)
    st.markdown("### Balanço do período projetado")
    _como_funciona(
        "balanco_progressao",
        "Soma dos 12 meses acima. Valor reservado fica fora: "
        "já foi pago/separado e já saiu do saldo livre.")
    _lista_compacta([
        {"titulo": "Saldo livre inicial",
         "detalhe": "ponto de partida da projeção",
         "valor": mostra(balanco["saldo_inicial"]), "forte": True},
        {"titulo": "Receitas projetadas",
         "detalhe": "adiantamento + salário dos meses, com "
                    "meses especiais quando houver",
         "valor": mostra(balanco["receitas"]),
         "classe_valor": "positivo"},
        {"titulo": "Despesas comprometidas",
         "detalhe": "recorrentes, dívidas/faturas, pendentes "
                    "e já saiu considerado, sem investimento",
         "valor": mostra(balanco["despesas"])},
        {"titulo": "Investimento",
         "detalhe": "investimento mensal projetado",
         "valor": mostra(balanco["investimento"])},
        {"titulo": "Resultado do período",
         "detalhe": "receitas − despesas − investimento",
         "valor": mostra(balanco["resultado"]),
         "classe_valor": ("negativo" if balanco["resultado"] < 0
                          else "positivo"), "forte": True},
        {"titulo": "Saldo projetado final",
         "detalhe": "saldo inicial + resultado do período",
         "valor": mostra(balanco["saldo_final"]),
         "classe_valor": ("negativo" if balanco["saldo_final"] < 0
                          else "positivo"), "forte": True}])
    return balanco



def _detalhe_mes_progressao(linha, mostra, incluir_variavel,
                            lancamentos=None, prefixo="prog"):
    """Detalhe completo de um mês: balanço, quinzenais e itens.

    Lançamentos reais do mês e compromissos projetados aparecem
    distinguidos; valor reservado fica fora do cálculo, porque
    já foi pago/separado e já saiu do saldo livre.
    """
    detalhe = detalhe_mes_planejamento(linha, lancamentos)
    ciclo = linha["ciclo"]
    with st.container(
            border=True,
            key=f"detalhe_mes_{prefixo}_{linha['ano']}"
                f"_{linha['mes']}"):
        st.markdown(f"#### {linha['rotulo'].capitalize()}"
                    + (" (mês atual)" if linha["atual"] else ""))
        if not ciclo["entradas_configuradas"]:
            st.warning(
                "Entradas não configuradas neste mês: configure "
                "salário líquido e adiantamento em Dados para "
                "ver as entradas do salário aqui.")
        if linha.get("especial"):
            st.caption(
                "Mês com líquido especial configurado: entra "
                f"{mostra(linha['entra_total'])} neste mês, "
                "diferente do líquido padrão.")
        vai_sair = [i for b in ciclo["bolsos"].values()
                    for i in b["itens_comprometidos"]]
        vai_sair.sort(key=lambda i: (i["data"],
                                     i["nome"].lower()))
        st.markdown("**Quanto entra**")
        _lista_compacta([
            {"titulo": "Adiantamento", "detalhe": "",
             "valor": mostra(linha["adiantamento"]),
             "classe_valor": "positivo"},
            {"titulo": "Salário", "detalhe": "",
             "valor": mostra(linha["salario"]),
             "classe_valor": "positivo"}]
            + [{"titulo": i["nome"], "detalhe": "",
                "valor": mostra(i["valor"]),
                "classe_valor": "positivo"}
               for i in ciclo.get("receitas_recorrentes") or []]
            + [{"titulo": "Total que entra"
                + (" (ainda a entrar)" if linha["atual"]
                   else ""),
                "detalhe": "",
                "valor": mostra(linha["entra_considerado"]),
                "classe_valor": "positivo", "forte": True}])
        st.markdown("**Quanto já saiu**")
        _lista_compacta([{
            "titulo": "Lançamentos pagos do ciclo",
            "detalhe": "na janela dos bolsos deste mês",
            "valor": mostra(linha["saiu_considerado"])}])
        st.markdown("**Quanto vai sair**")
        if vai_sair:
            _lista_compacta([{
                "titulo": "Total que vai sair",
                "detalhe": f"{len(vai_sair)} compromisso(s) · "
                           "item a item nos bolsos abaixo",
                "valor": mostra(linha["comprometido"]),
                "forte": True}])
        else:
            st.caption("Nada lançado para sair neste ciclo.")
        st.markdown("**Balanço**")
        _lista_compacta([
            {"titulo": "Sobra do mês",
             "detalhe": "entra − já saiu − vai sair",
             "valor": mostra(linha["resultado"]),
             "classe_valor": ("negativo"
                              if linha["resultado"] < 0
                              else "positivo"), "forte": True},
            {"titulo": "Saldo acumulado", "detalhe": "",
             "valor": mostra(linha["saldo"]),
             "classe_valor": ("negativo" if linha["negativo"]
                              else ""), "forte": True}])
        st.markdown("**Balanços quinzenais (dois bolsos)**")
        for chave in ("adiantamento", "salario"):
            bolso = ciclo["bolsos"][chave]
            entrada = date.fromisoformat(
                bolso["data_entrada"]).strftime("%d/%m/%Y")
            _lista_compacta([
                {"titulo": f"{bolso['rotulo']} · entra",
                 "detalhe": entrada,
                 "valor": mostra(bolso["entra"]),
                 "classe_valor": "positivo"},
                {"titulo": f"{bolso['rotulo']} · já saiu",
                 "detalhe": "",
                 "valor": mostra(bolso["saiu"])},
                {"titulo": f"{bolso['rotulo']} · vai sair",
                 "detalhe": "",
                 "valor": mostra(bolso["comprometido"])},
                {"titulo": f"{bolso['rotulo']} · sobra",
                 "detalhe": ("ESTOURADO"
                             if bolso["estourado"] else ""),
                 "valor": mostra(bolso["sobra"]),
                 "classe_valor": ("negativo"
                                  if bolso["estourado"]
                                  else "positivo"),
                 "forte": True}])
            itens = (bolso["itens_comprometidos"]
                     + bolso["itens_saiu"])
            if itens:
                _lista_compacta([{
                    "titulo": mascarar_documentos(item["nome"]),
                    "detalhe": (
                        ("projetado" if item["estado"]
                         == "comprometido" else "real, já pago")
                        + f" · {item['origem']} · "
                        + date.fromisoformat(
                            item["data"]).strftime("%d/%m/%Y")
                        + (f" · {item['detalhe']}"
                           if item.get("detalhe") else "")),
                    "valor": mostra(item["valor"])}
                    for item in sorted(
                        itens, key=lambda i: (i["data"],
                                              i["nome"].lower()))])
            else:
                st.caption(f"Nenhum compromisso nem lançamento "
                           f"pago no {bolso['rotulo'].lower()}.")
        if detalhe.get("recorrentes_mes"):
            st.markdown("**Recorrentes deste ciclo**")
            _lista_compacta([{
                "titulo": mascarar_documentos(item["nome"]),
                "detalhe": (
                    date.fromisoformat(item["data"]).strftime(
                        "%d/%m/%Y")
                    + f" · {item.get('tipo', 'despesa')}"
                    + (" · já pago" if item["estado"] == "ja_saiu"
                       else " · projetado")
                    + (f" · {item['detalhe']}"
                       if item.get("detalhe") else "")),
                "valor": (f"+ {mostra(item['valor'])}"
                          if item.get("tipo") == "receita"
                          else mostra(item["valor"])),
                "classe_valor": ("positivo"
                                 if item.get("tipo") == "receita"
                                 else "")}
                for item in detalhe["recorrentes_mes"]])
        if detalhe["categorias"]:
            st.markdown("**Gastos por categoria · "
                        "comprometido por tipo**")
            _lista_compacta([{
                "titulo": categoria, "detalhe": "",
                "valor": mostra(valor)}
                for categoria, valor in detalhe["categorias"]])
        if detalhe["dividas_mes"]:
            st.markdown("**Dívidas e faturas deste ciclo**")
            _lista_compacta([{
                "titulo": mascarar_documentos(item["nome"]),
                "detalhe": "vence em " + date.fromisoformat(
                    item["data"]).strftime("%d/%m/%Y")
                    + (f" · {item['detalhe']}"
                       if item.get("detalhe") else ""),
                "valor": mostra(item["valor"])}
                for item in detalhe["dividas_mes"]])
        st.markdown("**Lançamentos reais do mês**")
        reais = detalhe["lancamentos_reais"]
        if not reais:
            st.info("Nenhum lançamento real neste mês ainda. "
                    "Os compromissos acima são projetados.")
        else:
            st.caption(
                f"{len(reais)} lançamento(s) real(is) · "
                f"receitas {mostra(detalhe['total_receitas_reais'])}"
                f" · despesas {mostra(detalhe['total_despesas_reais'])}"
                f" · investimento "
                f"{mostra(detalhe['total_investimento_real'])}. "
                "Transferências entre suas contas ficam fora.")
            linhas_reais = []
            for lanc in reais[:100]:
                sinal = ("+" if lanc["tipo"] == "receita"
                         else "−")
                linhas_reais.append({
                    "titulo": mascarar_documentos(
                        str(lanc["descricao"])),
                    "detalhe": (
                        date.fromisoformat(
                            str(lanc["data"])[:10]).strftime(
                                "%d/%m/%Y")
                        + f" · {lanc['categoria']} · "
                        + ("pago" if int(lanc.get("pago") or 0)
                           else "pendente")),
                    "valor": f"{sinal} "
                             f"{mostra(float(lanc['valor']))}",
                    "classe_valor": (
                        "positivo" if lanc["tipo"] == "receita"
                        else "")})
            _lista_compacta(linhas_reais)
            if len(reais) > 100:
                st.caption(f"Mostrando 100 de {len(reais)} "
                           "lançamentos reais; os totais acima "
                           "são de todos.")
        if detalhe["reservas_fora_calculo"]:
            st.markdown("**Reservado, fora do cálculo**")
            _lista_compacta([{
                "titulo": mascarar_documentos(item["nome"]),
                "detalhe": (
                    "uso previsto em " + date.fromisoformat(
                        item["data"]).strftime("%d/%m/%Y")
                    if item.get("data") else "sem data de uso")
                    + (f" · guardado em {item['detalhe']}"
                       if item.get("detalhe") else ""),
                "valor": mostra(item["valor"])}
                for item in detalhe["reservas_fora_calculo"]])
        # Atalhos de edição do detalhe: chave sempre com o
        # prefixo do painel. Resumo e projeção completa mostram
        # o mesmo mês ao mesmo tempo; chave sem prefixo aqui
        # derrubava a tela com StreamlitDuplicateElementKey
        # (log real da hospedagem, detalhe_mes_editar_*).
        st.markdown("**Editar**")
        colunas_editar = st.columns(2)
        atalhos = (
            ("Recorrentes", "Planejamento", "recorrentes"),
            ("Dívidas", "Dívidas", "dividas"),
            ("Lançamentos", "Lançamentos", "lancamentos"),
            ("Dados", "Dados", "dados"),
        )
        for indice_atalho, (rotulo, destino, sufixo) in enumerate(
                atalhos):
            if colunas_editar[indice_atalho % 2].button(
                    rotulo,
                    key=(f"detalhe_mes_{prefixo}_{linha['ano']}"
                         f"_{linha['mes']}_editar_{sufixo}"),
                    width="stretch"):
                _navegar_para(destino)
                if sufixo == "recorrentes":
                    st.session_state["plan_orcamento"] = True
                st.rerun()
        if st.button("Voltar para as projeções por mês",
                     key=f"prog_voltar_{prefixo}_{linha['ano']}_{linha['mes']}",
                     width="stretch"):
            st.session_state[f"prog_mes_aberto_{prefixo}"] = None
            st.rerun()



def _alertas_inicio(lancamentos, ano, mes, mostra, ja_exibidos=0):
    """No máximo 2 alertas no Início, só os que exigem ação."""
    config = carregar_config()
    alertas = []
    if config["liquido_padrao"] <= 0 and not config["recorrentes"]:
        alertas.append(("Configure salário e contas em "
                        "Mais › Dados.", None))
    limites = config["categorias"]
    # Só limite de categoria: o saldo livre já está no cartão
    # acima (disponível − reservado); repetir a conta num
    # alerta era a mesma informação em dois lugares. Conta
    # leve, só do mês, sem varrer o histórico inteiro.
    gasto_categoria = {}
    for lanc in lancamentos:
        if (lanc.get("tipo") == "despesa"
                and str(lanc.get("data") or "")[:7]
                == f"{ano:04d}-{mes:02d}"):
            gasto_categoria[lanc["categoria"]] = (
                gasto_categoria.get(lanc["categoria"], 0.0)
                + float(lanc["valor"]))
    for nome, limite in limites.items():
        limite = float(limite or 0)
        gasto = gasto_categoria.get(nome, 0.0)
        if limite > 0 and gasto > limite:
            alertas.append((None, {
                "tipo": "acima_do_orcamento",
                "titulo": f"{nome} passou do limite",
                "detalhe": f"Gastou {mostra(gasto)} de um limite "
                           f"de {mostra(limite)} "
                           f"({mostra(gasto - limite)} acima)."}))
        elif limite > 0 and gasto >= 0.8 * limite:
            alertas.append((None, {
                "tipo": "perto_do_limite",
                "titulo": f"{nome} perto do limite",
                "detalhe": f"Gastou {mostra(gasto)} de "
                           f"{mostra(limite)} "
                           f"({gasto / limite:.0%}); restam "
                           f"{mostra(limite - gasto)}."}))
    vagas = max(0, 2 - ja_exibidos)
    for texto, insight in alertas[:vagas]:
        if insight is not None:
            _cartao_insight(insight)
        else:
            st.warning(texto)


def aba_visao(lancamentos, ano, mes):
    # Transferência entre contas próprias não é receita nem despesa.
    lancamentos = sem_transferencias_internas(lancamentos)
    do_periodo = do_mes(lancamentos, ano, mes)
    receitas = soma(do_periodo, "receita")
    despesas = soma(do_periodo, "despesa")
    investimentos = soma(do_periodo, "investimento")
    saldo_livre = receitas - despesas - investimentos

    ocultar = bool(st.session_state.get("ocultar_valores"))
    def mostra(valor):
        return "R$ •••••" if ocultar else brl(valor)

    # Saldo livre de verdade: disponível nos bancos MENOS reservas
    # ativas. Conta marcada como "não é saldo livre" ou "ignorar"
    # (ex.: fatura com limite garantido) nem entra no disponível.
    # Sem sincronização, o cartão mostra o resultado do mês.
    saldos = carregar_saldos_bancos()
    reservas, _origem_reservas = listar_reservas()
    disponivel, resumo_saldos = saldo_disponivel_bancos(saldos)
    tem_saldos = disponivel is not None
    resumo_r = resumo_reservas(reservas, disponivel)
    if tem_saldos:
        livre = resumo_r["saldo_livre"]
        classe = "cartao-saldo negativo" if livre < 0 else "cartao-saldo"
        _markdown_html(
            f"""<div class="{classe}">
                  <div class="rotulo">Saldo livre disponível menos reservas</div>
                  <div class="valor">{mostra(livre)}</div>
                  <div class="detalhe">Disponível {mostra(resumo_r['saldo_total'])} − reservado {mostra(resumo_r['total_reservado'])}</div>
                </div>""")
        if resumo_r["livre_negativo"]:
            st.error(
                "As reservas ativas passam do saldo disponível "
                "nos bancos: "
                f"faltam {mostra(abs(livre))} para cobrir tudo que já "
                "tem destino. Confira as reservas na seção Reservas.")
        _aviso_bancos_sem_nome(saldos, chave="visao")
    else:
        classe = "cartao-saldo negativo" if saldo_livre < 0 else "cartao-saldo"
        _markdown_html(
            f"""<div class="{classe}">
                  <div class="rotulo">Sobra de {MESES_PT[mes-1]} de {ano}</div>
                  <div class="valor">{mostra(saldo_livre)}</div>
                  <div class="detalhe">Receitas {mostra(receitas)}, despesas
                  {mostra(despesas)}, investido {mostra(investimentos)}</div>
                </div>""")
        if resumo_r["total_reservado"] > 0:
            st.info(
                f"Você tem {mostra(resumo_r['total_reservado'])} em "
                "reservas ativas. Sincronize os bancos na seção Banco "
                "para o cartão principal virar o saldo livre "
                "(disponível nos bancos menos reservas).")
        elif pluggy_configurado():
            st.caption("Sincronize na seção Banco para ver o saldo "
                       "livre: disponível nos bancos menos reservas.")

    col1, col2, col3 = st.columns(3)
    col1.metric("Receitas", mostra(receitas))
    col2.metric("Despesas", mostra(despesas))
    col3.metric("Investimento", mostra(investimentos))
    # Um só "Ver detalhes" no Início: saldo e mês juntos.
    _botao_detalhe(st, "Ver detalhes", "inicio")
    if st.session_state.get("detalhe_dashboard") == "inicio":
        if tem_saldos:
            _painel_detalhe_saldo(
                "livre",
                composicao_saldo_livre(resumo_saldos, resumo_r),
                mostra, _formatar_quando(saldos.get("quando")))
        for _chave_mes in ("receitas", "despesas", "investimento"):
            _painel_detalhe_mes(_chave_mes, do_periodo, mostra,
                                ano, mes)

    # Sem atalhos para as outras abas aqui: a navegação
    # inferior já faz isso; repetir era "duas vezes isso".
    st.subheader("Próximos vencimentos")
    hoje = date.today()
    pendentes = [l for l in lancamentos
                 if l["tipo"] == "despesa"
                 and not int(l.get("pago") or 0)]
    pendentes.sort(key=lambda l: str(l["data"]))
    if not pendentes:
        st.caption("Nenhuma despesa pendente. Contas vencidas e "
                   "não pagas também apareceriam aqui.")
    mostrar_todos_venc = bool(
        st.session_state.get("vencimentos_todos"))
    if len(pendentes) > 5:
        exibidos_venc = (len(pendentes) if mostrar_todos_venc
                         else 5)
        st.caption(f"Mostrando {exibidos_venc} de "
                   f"{len(pendentes)} pendentes.")
    # Vencimentos são só leitura aqui (ordem do dono: não
    # precisam ser clicáveis): título, data e valor em linhas
    # estáticas, sem botão nem chevron. Editar continua em
    # Lançamentos e Planejamento, onde já existe.
    linhas_venc = []
    for lanc in (pendentes if mostrar_todos_venc
                 else pendentes[:5]):
        data_lanc = date.fromisoformat(str(lanc["data"])[:10])
        dias = (data_lanc - hoje).days
        quando = ("hoje" if dias == 0 else "amanhã" if dias == 1
                  else f"em {dias} dias" if dias > 0
                  else "venceu ontem" if dias == -1
                  else f"venceu há {-dias} dias")
        correspondente = reserva_correspondente(lanc, reservas)
        nota_reserva = ""
        if correspondente:
            nota_reserva = (
                " · reserva correspondente: "
                + str(correspondente["nome"])
                + (f" · guardado em {correspondente['banco']}"
                   if correspondente.get("banco") else ""))
        linhas_venc.append({
            "titulo": mascarar_documentos(lanc["descricao"]),
            "detalhe": (f"{data_lanc.strftime('%d/%m/%Y')} · "
                        f"{quando}{nota_reserva}"),
            "valor": mostra(float(lanc["valor"])),
            "classe_valor": ("negativo" if dias < 0 else
                             "alerta" if dias <= 2 else "")})
    _lista_compacta(linhas_venc)
    if len(pendentes) > 5:
        rotulo_venc = ("Ver menos" if mostrar_todos_venc
                       else f"Ver todos ({len(pendentes)})")
        if st.button(rotulo_venc, key="vencimentos_expandir",
                     use_container_width=True):
            st.session_state["vencimentos_todos"] = (
                not mostrar_todos_venc)
            st.rerun()

    _alertas_inicio(lancamentos, ano, mes, mostra,
                    ja_exibidos=1 if (tem_saldos and
                    resumo_r["livre_negativo"]) else 0)


def _form_editar_lancamento(lanc, nomes_categorias, prefixo):
    """Edição completa em uma coluna: nome, valor, data,
    categoria, tipo, pago/pendente, banco/conta e observação."""
    if int(lanc.get("ajuste_manual") or 0):
        st.caption("Ajuste manual: sua edição vence a "
                   "ressincronização do banco.")
    with st.form(f"editar_lanc_{prefixo}"):
        descricao = st.text_input(
            "Nome / descrição",
            value=mascarar_documentos(str(lanc["descricao"])),
            max_chars=TEXTO_MAXIMO, key=f"{prefixo}_descricao")
        valor = st.number_input(
            "Valor (R$)", min_value=0.01, max_value=VALOR_MAXIMO,
            value=float(lanc["valor"]), step=1.0, format="%.2f",
            key=f"{prefixo}_valor")
        data_lanc = st.date_input(
            "Data",
            value=date.fromisoformat(str(lanc["data"])[:10]),
            format="DD/MM/YYYY", key=f"{prefixo}_data")
        tipo = st.selectbox(
            "Tipo", TIPOS,
            index=TIPOS.index(lanc["tipo"])
            if lanc["tipo"] in TIPOS else 0,
            format_func=str.capitalize, key=f"{prefixo}_tipo")
        categoria = st.selectbox(
            "Categoria", nomes_categorias,
            index=(nomes_categorias.index(lanc["categoria"])
                   if lanc["categoria"] in nomes_categorias else 0),
            key=f"{prefixo}_categoria")
        pagamento = st.selectbox(
            "Forma de pagamento", PAGAMENTOS,
            index=(PAGAMENTOS.index(lanc["pagamento"])
                   if lanc.get("pagamento") in PAGAMENTOS else 0),
            key=f"{prefixo}_pagamento")
        banco = st.text_input(
            "Banco de origem", value=lanc.get("banco") or "",
            max_chars=60, key=f"{prefixo}_banco")
        conta = st.text_input(
            "Conta de origem (mascarada)",
            value=lanc.get("conta") or "", max_chars=80,
            key=f"{prefixo}_conta")
        observacao = st.text_area(
            "Observação", value=lanc.get("observacao") or "",
            max_chars=300, key=f"{prefixo}_observacao")
        pago = st.toggle("Já pago/recebido",
                         value=bool(int(lanc.get("pago") or 0)),
                         key=f"{prefixo}_pago")
        recorrente = st.toggle(
            "Recorrente",
            value=bool(int(lanc.get("recorrente") or 0)),
            key=f"{prefixo}_recorrente")
        col_salvar, col_cancelar = st.columns(2)
        salvar = col_salvar.form_submit_button(
            "Salvar alterações", type="primary", width="stretch")
        cancelar = col_cancelar.form_submit_button(
            "Cancelar", width="stretch")
    if cancelar:
        st.session_state["lancamento_aberto"] = None
        st.rerun()
    if salvar:
        try:
            atualizar_lancamento(lanc["id"], {
                "descricao": descricao, "valor": valor,
                "data": data_lanc.isoformat(), "tipo": tipo,
                "categoria": categoria, "pagamento": pagamento,
                "banco": banco, "conta": conta,
                "observacao": observacao, "pago": int(pago),
                "recorrente": int(recorrente)}, atual=lanc)
        except ValueError:
            st.error("Confira os campos: nome, valor maior que "
                     "zero e data válida (dd/mm/aaaa).")
            return
        except Exception:
            st.error("Não foi possível salvar agora. Tente de "
                     "novo em alguns instantes.")
            return
        flash("Lançamento atualizado. Bolsos, projeção e "
              "balanços já refletem a edição.")
        st.rerun()
    if lanc.get("original_json"):
        if st.button("Restaurar valor original do banco",
                     key=f"{prefixo}_restaurar_original",
                     width="stretch"):
            try:
                restaurar_original_lancamento(lanc)
                flash("Original do banco restaurado; o ajuste "
                      "manual foi removido.")
            except Exception:
                flash("Não foi possível restaurar agora.")
            st.rerun()


def aba_lancamentos(lancamentos, categorias):
    mostra, _ocultar = _mostra_valor()
    nomes_categorias = [c["nome"] for c in categorias]
    # Lista primeiro: busca e filtros compactos no topo, botão
    # discreto abre o formulário sob demanda.
    aberto_novo = bool(
        st.session_state.get("novo_lancamento_aberto"))
    with st.container(horizontal=True,
                      key="filtros_lancamentos"):
        busca = st.text_input(
            "Pesquisar lançamentos", placeholder="Pesquisar",
            key="filtro_busca_lancamentos",
            label_visibility="collapsed")
        filtro_cat = st.selectbox(
            "Categoria", ["Todas"] + nomes_categorias,
            key="filtro_categoria_lancamentos",
            label_visibility="collapsed")
        if st.button(
                "Fechar" if aberto_novo else "Novo",
                key="abrir_novo_lancamento",
                help="Novo lançamento"):
            st.session_state["novo_lancamento_aberto"] = (
                not aberto_novo)
            st.rerun()
    if aberto_novo:
        _ano_g, _mes_g = _ano_mes_atual()
        if st.button("Gerar lançamentos do mês "
                     "(salário, recorrentes, Tesouro)",
                     key="gerar_lancamentos_mes", width="stretch"):
            criados = gerar_lancamentos_do_mes(_ano_g, _mes_g)
            flash(f"{criados} lançamento(s) do mês criado(s)."
                  if criados else
                  "Os lançamentos deste mês já existiam, "
                  "nada duplicado.")
            st.rerun()
        if _painel_preguicoso("Cadastro rápido de despesa",
                             "cadastro_rapido"):
            # Fora de form de propósito: a sugestão de categoria
            # acompanha a digitação e erro de validação não apaga
            # o que foi digitado.
            rodada = int(st.session_state.get("rodada_rapida", 0))
            col_desc, col_valor = st.columns([3, 2])
            desc_rapida = col_desc.text_input(
                "Descrição", placeholder="Ex.: padaria",
                max_chars=TEXTO_MAXIMO, key=f"desc_rapida_{rodada}")
            valor_rapido = col_valor.number_input(
                "Valor (R$)", min_value=0.01, max_value=VALOR_MAXIMO,
                value=None, placeholder="0,00",
                step=1.0, format="%.2f", key=f"valor_rapido_{rodada}")
            sugestao = sugerir_categoria(desc_rapida, lancamentos) \
                if len((desc_rapida or "").strip()) >= 3 else None
            indice = (nomes_categorias.index(sugestao)
                      if sugestao in nomes_categorias else 0)
            categoria_rapida = st.selectbox(
                "Categoria" + (f" (sugerida pelo histórico: {sugestao})"
                               if sugestao else ""),
                nomes_categorias, index=indice,
                key=f"cat_rapida_{rodada}_{sugestao or ''}")
            if st.button("Adicionar despesa de hoje (Pix, já paga)",
                         type="primary", width="stretch",
                         key="adicionar_rapida"):
                if not desc_rapida.strip():
                    st.error("Informe uma descrição.")
                elif not valor_rapido:
                    st.error("Informe o valor da despesa.")
                else:
                    inserir_lancamento(
                        date.today().isoformat(), "despesa",
                        categoria_rapida, desc_rapida.strip(),
                        valor_rapido, "Pix", 0, 1)
                    st.session_state["rodada_rapida"] = rodada + 1
                    flash("Despesa adicionada.")
                    st.rerun()
        with st.form("novo_lancamento"):
            tipo = st.segmented_control(
                "Tipo", TIPOS, default="despesa",
                format_func=lambda t: t.capitalize())
            col_data, col_valor = st.columns(2)
            data_lanc = col_data.date_input("Data", value=date.today(),
                                            format="DD/MM/YYYY")
            valor = col_valor.number_input(
                "Valor (R$)", min_value=0.01, max_value=VALOR_MAXIMO,
                value=None, placeholder="0,00", step=1.0, format="%.2f")
            descricao = st.text_input("Descrição", placeholder="Ex.: mercado, "
                                      "aluguel, salário", max_chars=TEXTO_MAXIMO)
            col_cat, col_pag = st.columns(2)
            categoria = col_cat.selectbox("Categoria", nomes_categorias)
            pagamento = col_pag.selectbox("Forma de pagamento", PAGAMENTOS)
            col_rec, col_pago = st.columns(2)
            recorrente = col_rec.toggle("Recorrente", value=False)
            pago = col_pago.toggle("Já pago/recebido", value=True)
            col_banco, col_conta = st.columns(2)
            banco_novo = col_banco.text_input(
                "Banco de origem (opcional)", max_chars=60)
            conta_nova = col_conta.text_input(
                "Conta de origem (opcional, mascarada)", max_chars=80)
            observacao_nova = st.text_area(
                "Observação (opcional)", max_chars=300)
            if st.form_submit_button("Adicionar lançamento", type="primary",
                                     width="stretch"):
                if not descricao.strip():
                    st.error("Informe uma descrição.")
                elif not valor:
                    st.error("Informe o valor do lançamento.")
                else:
                    inserir_lancamento(
                        data_lanc.isoformat(), tipo or "despesa",
                        categoria, descricao.strip(), valor,
                        pagamento, int(recorrente), int(pago),
                        banco=banco_novo.strip() or None,
                        conta=conta_nova.strip() or None,
                        observacao=observacao_nova.strip())
                    st.session_state["novo_lancamento_aberto"] = False
                    flash("Lançamento adicionado.")
                    st.rerun()

    filtrados = lancamentos
    if busca:
        termo = _normalizar_nome(busca)
        # Índice de busca normalizado uma vez por versão dos
        # dados: normalizar 1.552 descrições a cada clique com
        # busca ativa era custo puro repetido.
        indice = st.session_state.get("_indice_busca")
        if not indice or indice[0] != versao_dados() \
                or indice[1] != len(lancamentos):
            indice = (versao_dados(), len(lancamentos), {
                id(l): _normalizar_nome(
                    f"{l['descricao']} {l['categoria']} "
                    f"{l.get('banco') or ''}")
                for l in lancamentos})
            st.session_state["_indice_busca"] = indice
        textos = indice[2]
        filtrados = [l for l in filtrados
                     if termo in textos.get(id(l), "")]
    if filtro_cat != "Todas":
        filtrados = [l for l in filtrados if l["categoria"] == filtro_cat]

    if not filtrados:
        st.info("Nenhum lançamento encontrado com esses filtros. "
                "Limpe a busca ou escolha outra categoria; para "
                "adicionar, toque em Novo lançamento.")
    limite_lista = int(st.session_state.get("limite_lancamentos", 20))
    if len(filtrados) > limite_lista:
        st.caption(f"Mostrando {limite_lista} de {len(filtrados)} "
                   "lançamentos.")
    for indice_lanc, lanc in enumerate(filtrados[:limite_lista]):
        sinal = "+" if lanc["tipo"] == "receita" else "-"
        data_fmt = date.fromisoformat(
            str(lanc["data"])[:10]).strftime("%d/%m/%Y")
        origem = ""
        if lanc.get("banco"):
            origem = f" · {lanc['banco']}"
            if lanc.get("conta"):
                origem += f" {lanc['conta']}"
        detalhe = (
            f"{data_fmt} · {lanc['categoria']} · "
            f"{lanc['pagamento']}{origem}"
            + (" · recorrente"
               if int(lanc.get("recorrente") or 0) else "")
            + ("" if int(lanc.get("pago") or 0)
               else " · pendente")
            + (" · transferência entre suas contas "
               "(fora da análise)"
               if _eh_transferencia_interna(lanc) else "")
            + (" · ajuste manual"
               if int(lanc.get("ajuste_manual") or 0) else "")
            + (f" · {lanc['observacao']}"
               if lanc.get("observacao") else ""))
        chave_aberto = f"{indice_lanc}_{lanc['id']}"
        if _linha_clicavel(
                mascarar_documentos(lanc["descricao"]), detalhe,
                f"{sinal} {mostra(float(lanc['valor']))}",
                key=f"lanc_abrir_{indice_lanc}_{lanc['id']}",
                classe_valor=("positivo"
                              if lanc["tipo"] == "receita"
                              else ""),
                avatar=lanc["categoria"]):
            atual = st.session_state.get("lancamento_aberto")
            st.session_state["lancamento_aberto"] = (
                None if atual == chave_aberto else chave_aberto)
            st.rerun()
        if st.session_state.get("lancamento_aberto") == chave_aberto:
            with st.container(border=True):
                st.caption(detalhe)
                _form_editar_lancamento(
                    lanc, nomes_categorias,
                    f"lanc_{indice_lanc}_{lanc['id']}")
                col_pago, col_excluir = st.columns(2)
                rotulo_pago = (
                    "Marcar como pendente" if int(lanc.get("pago") or 0)
                    else "Marcar como recebido" if lanc["tipo"] == "receita"
                    else "Marcar como pago")
                if col_pago.button(rotulo_pago, key=f"pago_{indice_lanc}_{lanc['id']}",
                                   width="stretch"):
                    atualizar_pago(lanc["id"], 0 if int(lanc.get("pago") or 0) else 1)
                    flash("Lançamento marcado como "
                          + ("pendente." if int(lanc.get("pago") or 0)
                             else "pago/recebido."))
                    st.rerun()
                if _eh_transferencia_interna(lanc) and st.button(
                        "Não é transferência entre minhas contas (desfazer)",
                        key=f"desfazer_interna_{indice_lanc}_{lanc['id']}", width="stretch"):
                    desfazer_transferencia_interna(
                        grupo=lanc.get("transferencia_grupo"),
                        lanc_id=lanc["id"])
                    flash("Marcação desfeita: os dois lados voltaram para a "
                          "análise.")
                    st.rerun()
                chave_confirma = f"confirmar_excluir_{indice_lanc}_{lanc['id']}"
                if st.session_state.get(chave_confirma):
                    if col_excluir.button("Confirmar exclusão",
                                          key=f"excluir_{indice_lanc}_{lanc['id']}",
                                          type="primary",
                                          width="stretch"):
                        excluir_lancamento(lanc["id"])
                        st.session_state.pop(chave_confirma, None)
                        flash("Lançamento excluído. Ele fica na "
                              "lixeira da seção Dados.")
                        st.rerun()
                elif col_excluir.button("Excluir",
                                        key=f"excluir_{indice_lanc}_{lanc['id']}",
                                        width="stretch"):
                    st.session_state[chave_confirma] = True
                    st.rerun()
                if st.session_state.get(chave_confirma) and st.button(
                        "Cancelar exclusão",
                        key=f"cancelar_excluir_{indice_lanc}_{lanc['id']}",
                        width="stretch"):
                    st.session_state.pop(chave_confirma, None)
                    st.rerun()
    if len(filtrados) > limite_lista and st.button(
            f"Ver todos ({len(filtrados) - limite_lista} "
            "restantes)",
            key="mostrar_mais_lancamentos", width="stretch"):
        st.session_state["limite_lancamentos"] = limite_lista + 40
        st.rerun()


def aba_categorias(lancamentos, categorias, ano, mes):
    mostra, ocultar = _mostra_valor()
    do_periodo = [l for l in do_mes(sem_transferencias_internas(lancamentos),
                                    ano, mes)
                  if l["tipo"] in ("despesa", "investimento")]
    gasto_por_categoria = {}
    for lanc in do_periodo:
        gasto_por_categoria[lanc["categoria"]] = (
            gasto_por_categoria.get(lanc["categoria"], 0.0)
            + float(lanc["valor"]))

    st.subheader(f"Limites de {MESES_PT[mes-1]} de {ano}")
    linhas_limites = []
    for cat in categorias:
        nome, limite = cat["nome"], float(cat["limite"] or 0)
        gasto = gasto_por_categoria.get(nome, 0.0)
        if limite <= 0 and gasto == 0:
            continue
        if limite > 0:
            proporcao = gasto / limite
            detalhe = (
                f"limite estourado em {mostra(gasto - limite)}"
                if proporcao > 1 else
                f"{proporcao:.0%} do limite de {mostra(limite)} "
                "usado")
            linhas_limites.append({
                "titulo": nome, "detalhe": detalhe,
                "valor": mostra(gasto), "barra": proporcao,
                "classe_valor": ("negativo" if proporcao > 1
                                 else "alerta"
                                 if proporcao >= 0.8 else "")})
        else:
            linhas_limites.append({
                "titulo": nome, "detalhe": "sem limite definido",
                "valor": mostra(gasto)})
    _lista_compacta(linhas_limites)

    st.subheader("Despesas por categoria no mês")
    if gasto_por_categoria and ocultar:
        st.caption("Gráfico oculto enquanto os valores estiverem "
                   "ocultos.")
    elif gasto_por_categoria:
        serie = _pd().Series(gasto_por_categoria).sort_values(ascending=True)
        st.bar_chart(serie, horizontal=True, color="#0F766E",
                     height=300)
    else:
        st.caption("Sem despesas lançadas neste mês.")

    if _painel_preguicoso("Editar limites mensais",
                         "editar_limites"):
        for indice_cat, cat in enumerate(categorias):
            novo = st.number_input(
                f"Limite — {cat['nome']} (R$)", min_value=0.0,
                value=float(cat["limite"] or 0), step=10.0, format="%.2f",
                key=f"limite_{indice_cat}_{cat['nome']}")
            if novo != float(cat["limite"] or 0):
                salvar_limite_categoria(cat["nome"], novo)
        st.caption("Os limites são salvos ao alterar o valor.")


def _form_recorrente(prefixo, rec=None, categorias=None):
    """Todos os campos da recorrente, em uma coluna."""
    rec = rec or {}
    nomes = [c["nome"] for c in (categorias or listar_categorias())]
    if rec.get("categoria") and rec["categoria"] not in nomes:
        nomes.append(rec["categoria"])
    with st.form(f"form_recorrente_{prefixo}"):
        nome = st.text_input("Nome", value=rec.get("nome", ""),
                             max_chars=80, key=f"{prefixo}_nome")
        valor = st.number_input(
            "Valor (R$)", min_value=0.0, max_value=VALOR_MAXIMO,
            value=float(rec.get("valor") or 0), step=1.0,
            format="%.2f", key=f"{prefixo}_valor")
        dia = st.number_input(
            "Dia do vencimento", min_value=1, max_value=31, step=1,
            value=int(rec.get("dia") or 5), key=f"{prefixo}_dia")
        categoria = st.selectbox(
            "Categoria", nomes,
            index=(nomes.index(rec["categoria"])
                   if rec.get("categoria") in nomes else 0),
            key=f"{prefixo}_categoria")
        tipo = st.selectbox(
            "Tipo", TIPOS,
            index=TIPOS.index(rec["tipo"])
            if rec.get("tipo") in TIPOS else 0,
            format_func=str.capitalize, key=f"{prefixo}_tipo")
        pagamento = st.selectbox(
            "Forma de pagamento", PAGAMENTOS,
            index=(PAGAMENTOS.index(rec["pagamento"])
                   if rec.get("pagamento") in PAGAMENTOS else 0),
            key=f"{prefixo}_pagamento")
        ativo = st.toggle(
            "Ativa nas projeções",
            value=rec.get("ativo", True) is not False,
            key=f"{prefixo}_ativo",
            help="Desligada fica cadastrada, mas fora das "
                 "projeções, do balanço e dos bolsos.")
        col_salvar, col_cancelar = st.columns(2)
        salvar = col_salvar.form_submit_button(
            "Salvar recorrente" if rec else "Adicionar recorrente",
            type="primary", width="stretch")
        cancelar = col_cancelar.form_submit_button(
            "Cancelar", width="stretch")
    if cancelar:
        st.rerun()
    if salvar:
        try:
            salvar_recorrente({
                "nome": nome, "valor": valor, "dia": int(dia),
                "categoria": categoria, "tipo": tipo,
                "ativo": bool(ativo),
                "pagamento": pagamento},
                rec_id=rec.get("id"))
        except ValueError:
            st.error("Confira os campos: nome, valor e dia "
                     "entre 1 e 31.")
            return
        flash("Conta recorrente salva. Bolsos e projeções já "
              "refletem a edição.")
        st.rerun()


def aba_recorrentes(lancamentos, ano, mes):
    mostra, _ocultar = _mostra_valor()
    st.subheader("Contas recorrentes")
    _como_funciona(
        "recorrentes",
        "Recorrente ativa desconta todo mês no vencimento, "
        "na projeção, no balanço e nos bolsos. Vale o "
        "cadastro daqui e o lançamento marcado Recorrente "
        "em Lançamentos, sem duplicar.")
    do_periodo = do_mes(lancamentos, ano, mes)
    for indice_rec, rec in enumerate(listar_recorrentes()):
        lanc = next((l for l in do_periodo
                     if l["descricao"] == rec["nome"]
                     and int(l.get("recorrente") or 0)), None)
        with st.container(border=True):
            col_info, col_acao = st.columns([3, 2])
            col_info.markdown(
                f"**{texto_md(rec['nome'])}**"
                + (" · pausada, fora das projeções"
                   if rec.get("ativo", True) is False else "")
                + f"  \n{mostra(float(rec['valor']))} · "
                f"vence dia {int(rec['dia'])} · {texto_md(rec['categoria'])}")
            if lanc is None:
                col_acao.caption("Não lançado neste mês")
            elif int(lanc.get("pago") or 0):
                col_acao.success("Pago")
                if col_acao.button(
                        "Desmarcar",
                        key=f"rec_desmarcar_{indice_rec}_{rec['id']}",
                                   width="stretch"):
                    atualizar_pago(lanc["id"], 0)
                    flash("Conta recorrente desmarcada: voltou a "
                          "pendente.")
                    st.rerun()
            else:
                if col_acao.button(
                        "Marcar como pago",
                        key=f"rec_pagar_{indice_rec}_{rec['id']}",
                                   type="primary", width="stretch"):
                    atualizar_pago(lanc["id"], 1)
                    flash("Conta recorrente marcada como paga.")
                    st.rerun()
    efetivas = _recorrentes_efetivas(lancamentos=lancamentos)
    total = sum(float(r["valor"]) for r in efetivas)
    st.metric("Total mensal recorrente ativo", mostra(total))
    derivadas = [r for r in efetivas
                 if r.get("origem_cadastro") == "lancamento"]
    if derivadas:
        _lista_compacta([{
            "titulo": mascarar_documentos(r["nome"]),
            "detalhe": f"vence dia {int(r['dia'])} · "
                       f"{r['categoria']} · do lançamento",
            "valor": mostra(float(r["valor"]))}
            for r in sorted(derivadas,
                            key=lambda r: (r["dia"],
                                           r["nome"].lower()))])
    for indice_rec, rec in enumerate(listar_recorrentes()):
        if _painel_preguicoso(
                f"Editar · {rec['nome']}",
                f"editar_recorrente_{indice_rec}_{rec['id']}"):
            _form_recorrente(
                f"rec_{indice_rec}_{rec['id']}", rec)
            chave = (f"confirmar_excluir_recorrente_{indice_rec}"
                     f"_{rec['id']}")
            if st.session_state.get(chave):
                col_conf, col_canc = st.columns(2)
                if col_conf.button(
                        "Confirmar exclusão da recorrente",
                        key=f"excluir_recorrente_{indice_rec}"
                            f"_{rec['id']}",
                        type="primary", width="stretch"):
                    excluir_recorrente(rec["id"])
                    st.session_state.pop(chave, None)
                    flash("Recorrente excluída. Ela fica na "
                          "lixeira abaixo.")
                    st.rerun()
                if col_canc.button(
                        "Cancelar",
                        key=f"cancelar_recorrente_{indice_rec}"
                            f"_{rec['id']}", width="stretch"):
                    st.session_state.pop(chave, None)
                    st.rerun()
            elif st.button(
                    "Excluir recorrente",
                    key=f"excluir_recorrente_{indice_rec}"
                        f"_{rec['id']}", width="stretch"):
                st.session_state[chave] = True
                st.rerun()
    if _painel_preguicoso("Nova conta recorrente",
                          "nova_recorrente"):
        _form_recorrente("rec_nova")
    excluidas_rec = listar_recorrentes_excluidos()
    if excluidas_rec:
        if _painel_preguicoso(
                f"Lixeira de recorrentes ({len(excluidas_rec)})",
                "lixeira_recorrentes"):
            for indice_excl, rec in enumerate(excluidas_rec):
                col_info, col_acao = st.columns([3, 2])
                col_info.markdown(
                    f"**{texto_md(rec['nome'])}** · "
                    f"{mostra(float(rec['valor']))} · "
                    f"vence dia {int(rec['dia'])}")
                if col_acao.button(
                        "Restaurar",
                        key=f"restaurar_recorrente_{indice_excl}"
                            f"_{rec['id']}", width="stretch"):
                    restaurar_recorrente(rec["id"])
                    flash("Recorrente restaurada.")
                    st.rerun()


def aba_projecao(lancamentos=None):
    mostra, ocultar = _mostra_valor()
    st.subheader("Projeção 2027")
    config = carregar_config()
    if config["liquido_padrao"] <= 0:
        st.info("Configure salário, recorrentes e pontuais na seção Dados "
                "para a projeção refletir seus números.")
    st.caption(
        f"Premissas da sua configuração: salário líquido de "
        f"{mostra(liquido_do_mes(2027, 1))} em janeiro e "
        f"{mostra(config['liquido_padrao'])} nos demais meses (salvo "
        "mês especial configurado); contas recorrentes e despesas "
        f"pontuais cadastradas; Tesouro Direto de "
        f"{mostra(config['tesouro_mensal'])}"
        f"/mês a partir de {_mes_ano_br(config['tesouro_inicio']) or '—'}. "
        "VR fora da projeção.")
    linhas = projecao_2027(lancamentos)
    if ocultar:
        st.caption("Gráficos e tabela ocultos enquanto os valores "
                   "estiverem ocultos.")
    else:
        df = _pd().DataFrame(linhas).set_index("Mês")
        df_grafico = df.copy()
        df_grafico.index = _pd().to_datetime(
            [f"2027-{m:02d}-01" for m in range(1, 13)])
        st.bar_chart(df_grafico[["Resultado"]], color="#0F766E",
                     height=280)
        st.line_chart(df_grafico[["Acumulado",
                                  "Tesouro acumulado"]],
                      color=["#0F766E", "#64748B"], height=280)
        tabela = df.copy()
        for coluna in tabela.columns:
            tabela[coluna] = tabela[coluna].map(brl)
        st.dataframe(tabela, width="stretch")
        st.caption("Tabela larga: arraste para o lado para ver "
                   "todas as colunas.")
    st.metric("Tesouro Direto investido em 2027",
              mostra(linhas[-1]["Tesouro acumulado"]))
    st.metric("Sobra acumulada no ano", mostra(linhas[-1]["Acumulado"]))



def _sincronizar_e_guardar(apenas_indice=None, desde=None):
    """Sincroniza (todos ou um banco), guarda saldos e mostra
    resultado, com progresso por banco/página em importação longa."""
    barra = st.progress(0, text="Preparando a importação...")
    estado = {"bancos_vistos": set()}

    def _progresso(evento):
        total = evento.get("total_bancos") or max(
            len(estado["bancos_vistos"]), 1)
        if evento.get("inicio_banco"):
            estado["bancos_vistos"].add(evento["indice"])
        fracao = min(len(estado["bancos_vistos"]) / max(total, 1),
                     0.95)
        nome = evento.get("banco") or "banco conectado"
        barra.progress(
            fracao,
            text=(f"Importando {nome}: página "
                  f"{evento.get('paginas', 0)}, "
                  f"{evento.get('novas', 0)} novo(s), "
                  f"{evento.get('repetidas', 0)} já existente(s). "
                  "Período longo pode demorar; não feche a tela."))
    try:
        resultado = sincronizar_pluggy(
            apenas_indice=apenas_indice, desde=desde,
            progresso=_progresso)
        barra.progress(1.0, text="Importação concluída.")
    except Exception:
        barra.empty()
        st.error("Não foi possível sincronizar agora. Confira se o "
                 "consentimento continua ativo no Pluggy Passport e "
                 "tente de novo em alguns instantes.")
        return
    salvar_saldos_bancos(resultado["bancos"])
    try:
        # Saldo negativo/fatura viram dívida automática (cheque
        # especial nunca); falha aqui não derruba a sincronização.
        sincronizar_dividas_automaticas()
    except Exception:
        _avisar_dados("Os saldos sincronizaram, mas as dívidas "
                      "automáticas não atualizaram agora. Confira "
                      "a seção Dívidas após a próxima sincronização.")
    st.session_state["ultima_sincronizacao"] = resultado
    if any(b["erro"] for b in resultado["bancos"]):
        flash("Sincronização concluída com um banco falhando: os demais "
              "foram atualizados. Confira o consentimento do banco que "
              "falhou no Pluggy Passport.")
    else:
        flash("Sincronização concluída.")
    st.rerun()


def _ao_mudar_classificacao(banco, rotulo, conta_hash, chave_widget):
    """Callback de um toque: salva a marcação e reflete em Dívidas."""
    classe = st.session_state.get(f"classe_{chave_widget}",
                                  "disponivel")
    motivo = st.session_state.get(f"motivo_{chave_widget}",
                                  MOTIVOS_NAO_LIVRE[0])
    em_dividas = bool(st.session_state.get(
        f"em_dividas_{chave_widget}", True))
    try:
        onde = salvar_classificacao_conta(
            banco, rotulo, classe, motivo, conta_hash,
            em_dividas=em_dividas)
        sincronizar_dividas_automaticas()
        flash("Conta marcada: "
              f"{CLASSES_CONTA[classe].lower()}. Saldo livre e "
              "dívidas automáticas já refletem a marcação."
              + (" (guardado local; rode o SQL de atualização "
                 "para persistir no banco permanente)"
                 if onde == "local-fallback" else ""))
    except Exception:
        flash("Não foi possível salvar a marcação agora. "
              "Tente de novo em alguns instantes.")


def aba_banco(lancamentos=None):
    st.subheader("Bancos — Open Finance via Pluggy")
    _mostra_banco, _oc_banco = _mostra_valor()
    _painel_ultimos_valores(lancamentos or [], _mostra_banco,
                            "banco")
    if not pluggy_configurado():
        st.info("Sincronização com os bancos não configurada.")
        _como_funciona(
            "bancos_conectar",
            "No Pluggy Passport, verifique seu CPF, conecte "
            "cada banco e crie o acesso via API selecionando "
            "todas as conexões. Depois, nos secrets do "
            "Streamlit, adicione PLUGGY_CLIENT_ID, "
            "PLUGGY_CLIENT_SECRET e PLUGGY_ITEM_IDS com os "
            "itemIds separados por vírgula (README). Leitura "
            "só de entradas e saídas; o consentimento pode "
            "ser revogado no Passport ou no app do banco.")
        return
    total_bancos = len(pluggy_item_ids())
    st.caption(f"{total_bancos} banco(s) conectado(s)")
    _como_funciona(
        "bancos_importacao",
        "Importa entradas e saídas desde a data escolhida, "
        "sem duplicar o que já foi importado. Somente "
        "leitura: nada é movimentado nas suas contas. Cada "
        "banco pode entregar histórico menor que o pedido; "
        "depois de sincronizar, ele mostra o período "
        "efetivamente importado. Transferência entre suas "
        "próprias contas fica fora da análise. Para "
        "adicionar outro banco: conecte no Pluggy Passport, "
        "selecione a conexão no Acesso via API e acrescente "
        "o itemId ao secret PLUGGY_ITEM_IDS (README).")
    hoje = date.today()
    opcao_periodo = st.segmented_control(
        "Importar desde",
        ["Últimos 60 dias", "6 meses", "1 ano", "Desde 01/01",
         "Data livre"],
        default="Últimos 60 dias", key="importacao_periodo") \
        or "Últimos 60 dias"
    data_livre = None
    if opcao_periodo == "Data livre":
        data_livre = st.date_input(
            "Importar desde (data inicial)",
            value=hoje - timedelta(days=PLUGGY_DIAS),
            min_value=hoje - timedelta(
                days=365 * PLUGGY_ANOS_MAXIMOS),
            max_value=hoje, format="DD/MM/YYYY",
            key="importacao_data_livre")
    desde_importacao = periodo_importacao(
        opcao_periodo, hoje=hoje, data_livre=data_livre)
    st.caption(
        f"{desde_importacao.strftime('%d/%m/%Y')} a "
        f"{hoje.strftime('%d/%m/%Y')}")
    if st.button("Sincronizar todos os bancos",
                 type="primary", width="stretch"):
        _sincronizar_e_guardar(desde=desde_importacao)

    ocultar = bool(st.session_state.get("ocultar_valores"))
    mostra = lambda v: "R$ •••••" if ocultar else brl(v)  # noqa: E731
    saldos = carregar_saldos_bancos()
    _classificacoes, origem_class = carregar_classificacao_contas()
    resumo_saldos = resumo_saldos_bancos(saldos)
    por_indice = {b["indice"]: b for b in resumo_saldos["por_banco"]}
    if saldos["bancos"]:
        quando = _formatar_quando(saldos.get("quando"))
        col_disp, col_fora = st.columns(2)
        col_disp.metric("Disponível nos bancos",
                        mostra(resumo_saldos["disponivel_total"]),
                        help="Base do saldo livre: só contas "
                             "disponíveis e cheque especial.")
        col_fora.metric("Fora do saldo livre",
                        mostra(resumo_saldos["fora_total"]),
                        help="Contas marcadas como não é saldo "
                             "livre ou ignorar.")
        st.caption(f"Última sincronização: {quando}.")
        if origem_class == "local-fallback":
            st.warning("As marcações de contas estão no banco "
                       "local temporário: rode o SQL de "
                       "atualização na seção Dados para persistir "
                       "no banco permanente.")
    resultado = st.session_state.get("ultima_sincronizacao") or {}
    resultado_por_indice = {b["indice"]: b
                            for b in resultado.get("bancos", [])}
    for indice in range(total_bancos):
        guardado = por_indice.get(indice)
        nome = (guardado["banco"] if guardado
                else nome_personalizado_banco(indice=indice)
                or f"Banco conectado {indice + 1}")
        with st.container(border=True):
            titulo_banco = nome
            if _eh_nome_generico_banco(nome) and guardado:
                pista = _pista_contas_banco({
                    "saldos": [[c["rotulo"], c["saldo"], c["hash"],
                                c["tipo_conta"]]
                               for c in guardado["contas"]]})
                if pista:
                    titulo_banco = f"{nome} · {pista}"
            st.markdown(f"**{texto_md(titulo_banco)}**")
            original_banco = (guardado.get("banco_original")
                              if guardado else "")
            if _eh_nome_agregador(original_banco) or (
                    nome.startswith("Banco conectado")):
                _como_funciona(
                    f"banco_sem_nome_{indice}",
                    "A conexão não trouxe o nome do banco. "
                    "Dê o nome abaixo, uma vez: vale em toda "
                    "a tela, sem ressincronizar.")
            if _painel_preguicoso("Nome deste banco",
                             f"nome_banco_aberto_{indice}"):
                with st.form(f"form_renomear_banco_{indice}"):
                    novo_nome = st.text_input(
                        "Nome do banco",
                        value=(nome if not nome.startswith(
                            "Banco conectado") else ""),
                        placeholder="Ex.: nome da instituição",
                        max_chars=60,
                        key=f"nome_banco_{indice}")
                    if st.form_submit_button(
                            "Salvar nome", width="stretch"):
                        try:
                            renomear_banco(indice, novo_nome)
                            flash("Nome salvo: o banco aparece "
                                  "assim em toda a tela.")
                            st.rerun()
                        except ValueError as erro:
                            st.error(str(erro))
            if guardado:
                st.metric("Disponível neste banco",
                          mostra(guardado["disponivel"]))
                for indice_conta, conta in enumerate(
                        guardado["contas"]):
                    # Chave única por conta renderizada: duas
                    # contas do mesmo banco com mesmo rótulo
                    # mascarado e sem hash não podem colidir.
                    chave_widget = hashlib.sha1(
                        f"{indice}|{indice_conta}|{nome}|"
                        f"{conta['rotulo']}|{conta['hash']}"
                        .encode("utf-8")).hexdigest()[:16]
                    st.markdown(
                        f"{texto_md(conta['rotulo'])}: "
                        f"**{mostra(conta['saldo'])}**")
                    st.caption(
                        "Origem do valor: campo de saldo da "
                        f"conexão · {_descricao_tipo_conta(conta.get('tipo_conta'))}"
                        + (f" ({texto_md(conta['tipo_conta'])})"
                           if conta.get("tipo_conta") else "")
                        + ".")
                    if conta.get("limite") is not None:
                        st.caption(
                            "Limite do cartão: "
                            f"{mostra(conta['limite'])}"
                            + (f" · limite disponível "
                               f"{mostra(conta['limite_disponivel'])}"
                               if conta.get("limite_disponivel")
                               is not None else "")
                            + ". Limite não é dinheiro guardado e "
                            "não entra no saldo livre.")
                    if _eh_fatura(conta):
                        if conta.get("fatura_valor"):
                            fonte_txt = (
                                "pelo limite usado (limite menos "
                                "disponível), porque o saldo do "
                                "cartão veio zerado"
                                if conta.get("fatura_fonte")
                                == "limite_usado"
                                else "pelo saldo do cartão")
                            venc_txt = ""
                            if conta.get("vencimento_fatura"):
                                venc_txt = (
                                    ", vencimento em "
                                    + date.fromisoformat(
                                        conta["vencimento_fatura"]
                                    ).strftime("%d/%m/%Y"))
                            st.caption(
                                "Fatura em aberto de "
                                f"{mostra(conta['fatura_valor'])} "
                                f"({fonte_txt}{venc_txt}): fora do "
                                "disponível e em Dívidas, "
                                "atualizada a cada sincronização.")
                        elif conta.get("fatura_fonte") == \
                                "limite_sem_fatura":
                            st.caption(
                                "Conta de cartão sem fatura em "
                                "aberto: o valor acima é o limite, "
                                "não dívida, e não entra no "
                                "disponível.")
                        elif conta.get("fatura_fonte") == \
                                "fatura_sem_total":
                            st.warning(
                                "Este cartão tem pagamento mínimo, "
                                "mas o total da fatura não veio "
                                "da API: lance a fatura "
                                "manualmente em Dívidas, "
                                "vinculando a este banco.")
                        else:
                            st.caption(
                                "Conta de cartão sem fatura em "
                                "aberto na última leitura: nada em "
                                "Dívidas por este cartão.")
                    elif conta.get("padrao_por_tipo"):
                        st.warning(
                            "Tipo de conta ambíguo para saldo "
                            "livre: este valor ficou fora do "
                            "disponível até você classificar "
                            "abaixo (pode ser limite, garantia ou "
                            "cofrinho, não dinheiro em conta).")
                    # Valor redondo alto sem histórico compatível:
                    # avisa para conferir, sem corrigir por conta.
                    movimentado = sum(
                        abs(float(l.get("valor") or 0))
                        for l in (lancamentos or [])
                        if (l.get("conta") or "") == conta["rotulo"]
                        and (l.get("banco") or "") == nome)
                    if (conta["saldo"] >= 1000
                            and float(conta["saldo"]).is_integer()
                            and int(conta["saldo"]) % 100 == 0
                            and movimentado < conta["saldo"] / 3):
                        st.warning(
                            "Confira este valor: é redondo e alto "
                            f"({mostra(conta['saldo'])}) e o "
                            "histórico de lançamentos desta conta "
                            "não mostra movimentação compatível. "
                            "Pode ser limite de crédito ou "
                            "garantia, não saldo guardado. Se não "
                            "for dinheiro seu em conta, marque "
                            "abaixo como “Não é saldo livre”.")
                    if conta["classe"] == "cheque_especial":
                        st.caption(
                            "Cheque especial: continua visível, o "
                            "saldo real reduz o disponível e nunca "
                            "vira dívida.")
                    elif conta["classe"] != "disponivel":
                        st.caption(
                            "Fora do saldo livre"
                            + (f" — {texto_md(conta['motivo'])}"
                               if conta["motivo"] else "")
                            + ".")
                    elif _eh_cheque_especial(conta):
                        st.caption(
                            "Detectado como cheque especial pelo "
                            "tipo da conta: saldo negativo não "
                            "gera dívida.")
                    col_classe, col_motivo = st.columns(2)
                    col_classe.selectbox(
                        "Esta conta é",
                        list(CLASSES_CONTA),
                        index=list(CLASSES_CONTA).index(
                            conta["classe"]),
                        format_func=lambda c: CLASSES_CONTA[c],
                        key=f"classe_{chave_widget}",
                        on_change=_ao_mudar_classificacao,
                        args=(nome, conta["rotulo"], conta["hash"],
                              chave_widget))
                    if conta["classe"] == "nao_livre":
                        col_motivo.selectbox(
                            "Motivo", MOTIVOS_NAO_LIVRE,
                            index=(MOTIVOS_NAO_LIVRE.index(
                                conta["motivo"])
                                if conta["motivo"]
                                in MOTIVOS_NAO_LIVRE else 0),
                            key=f"motivo_{chave_widget}",
                            on_change=_ao_mudar_classificacao,
                            args=(nome, conta["rotulo"],
                                  conta["hash"], chave_widget))
                        st.checkbox(
                            "Mostrar em Dívidas como fatura",
                            value=conta["em_dividas"],
                            key=f"em_dividas_{chave_widget}",
                            on_change=_ao_mudar_classificacao,
                            args=(nome, conta["rotulo"],
                                  conta["hash"], chave_widget))
            else:
                st.caption("Ainda não sincronizado nesta instalação.")
            deste = resultado_por_indice.get(indice)
            if deste:
                if deste["erro"]:
                    st.error("Este banco não sincronizou. Confira se o "
                             "consentimento continua ativo no Pluggy "
                             "Passport e tente de novo.")
                else:
                    st.success(
                        f"{deste['novas']} lançamento(s) novo(s), "
                        f"{deste['repetidas']} já existia(m)"
                        + (f", {deste.get('atualizadas', 0)} "
                           "atualizado(s)"
                           if deste.get("atualizadas") else "")
                        + (f", {deste['ignoradas']} ignorado(s) por "
                           "dados inválidos"
                           if deste["ignoradas"] else "") + ".")
                    if deste.get("desde_solicitado"):
                        solicitado = (
                            date.fromisoformat(
                                deste["desde_solicitado"])
                            .strftime("%d/%m/%Y")
                            + " até " + date.fromisoformat(
                                deste["ate_solicitado"])
                            .strftime("%d/%m/%Y"))
                        if deste.get("data_mais_antiga"):
                            efetivo = (
                                date.fromisoformat(
                                    deste["data_mais_antiga"])
                                .strftime("%d/%m/%Y")
                                + " até " + date.fromisoformat(
                                    deste["data_mais_recente"])
                                .strftime("%d/%m/%Y"))
                        else:
                            efetivo = ("nenhuma movimentação "
                                       "entregue neste período")
                        st.caption(
                            f"Solicitado: {solicitado} · "
                            f"importado: {efetivo}")
                    if deste.get("truncado"):
                        st.warning(
                            "A importação deste banco atingiu o "
                            "teto de segurança do período e pode "
                            "não ter trazido tudo. Sincronize de "
                            "novo ou escolha um período menor para "
                            "conferir o restante.")
            if st.button("Sincronizar este banco",
                         key=f"sincronizar_banco_{indice}",
                         width="stretch"):
                _sincronizar_e_guardar(apenas_indice=indice,
                                       desde=desde_importacao)
    if resultado.get("transferencias_internas"):
        st.caption(
            f"{resultado['transferencias_internas']} transferência(s) "
            "entre suas contas fora da análise.")

    if lancamentos:
        internas = [l for l in lancamentos
                    if _eh_transferencia_interna(l)]
        if internas:
            st.markdown("#### Transferências entre suas contas (fora da "
                        "análise)")
            grupos_vistos = set()
            for indice_grupo, lanc in enumerate(internas):
                grupo = lanc.get("transferencia_grupo") or str(lanc["id"])
                if grupo in grupos_vistos:
                    continue
                grupos_vistos.add(grupo)
                lados = [l for l in internas
                         if (l.get("transferencia_grupo")
                             or str(l["id"])) == grupo]
                descricao = " ↔ ".join(
                    f"{texto_md(l.get('banco') or 'Banco')} "
                    f"{'−' if l['tipo'] == 'despesa' else '+'}"
                    f"{mostra(float(l['valor']))} em "
                    f"{date.fromisoformat(str(l['data'])[:10]).strftime('%d/%m/%Y')}"
                    for l in lados)
                with st.container(border=True):
                    st.markdown(descricao)
                    if st.button("Desfazer marcação (voltar para a "
                                 "análise)",
                                 key=f"desfazer_grupo_{indice_grupo}_{grupo}",
                                 width="stretch"):
                        desfazer_transferencia_interna(
                            grupo=lanc.get("transferencia_grupo"),
                            lanc_id=lanc["id"])
                        flash("Marcação desfeita.")
                        st.rerun()


def _csv_lancamentos(lancamentos):
    saida = io.StringIO()
    escritor = csv.writer(saida)
    escritor.writerow(["data", "tipo", "categoria", "descricao", "valor",
                       "pagamento", "recorrente", "pago", "origem_id",
                       "banco", "conta", "transferencia_interna",
                       "transferencia_grupo", "observacao"])
    for lanc in sorted(lancamentos, key=lambda l: str(l["data"])):
        escritor.writerow([celula_csv_segura(date.fromisoformat(
                               str(lanc["data"])[:10]).strftime(
                                   "%d/%m/%Y")),
                           celula_csv_segura(lanc["tipo"]),
                           celula_csv_segura(lanc["categoria"]),
                           celula_csv_segura(mascarar_documentos(
                               lanc["descricao"])),
                           lanc["valor"],
                           celula_csv_segura(lanc["pagamento"]),
                           lanc.get("recorrente", 0),
                           lanc.get("pago", 1),
                           celula_csv_segura(lanc.get("origem_id") or ""),
                           celula_csv_segura(lanc.get("banco") or ""),
                           celula_csv_segura(lanc.get("conta") or ""),
                           int(lanc.get("transferencia_interna") or 0),
                           celula_csv_segura(
                               lanc.get("transferencia_grupo") or ""),
                           celula_csv_segura(mascarar_documentos(
                               lanc.get("observacao") or ""))])
    return saida.getvalue().encode("utf-8-sig")


def _normalizar_linha_csv(linha):
    """Aceita CSV de planilha brasileira: data DD/MM/AAAA, tipo
    com maiúscula e valor com vírgula decimal (1.234,56)."""
    linha = dict(linha or {})
    data = str(linha.get("data") or "").strip()
    m = re.fullmatch(r"(\d{2})/(\d{2})/(\d{4})", data)
    if m:
        linha["data"] = f"{m.group(3)}-{m.group(2)}-{m.group(1)}"
    tipo = str(linha.get("tipo") or "").strip().lower()
    linha["tipo"] = {"despesa": "despesa", "receita": "receita",
                     "investimento": "investimento"}.get(tipo, tipo)
    valor = str(linha.get("valor") or "").strip()
    if "," in valor:
        valor = valor.replace(".", "").replace(",", ".")
    linha["valor"] = valor
    return linha


def _importar_csv_texto(texto):
    """Importa CSV exportado; erro não derruba a seção."""
    leitor = csv.DictReader(io.StringIO(texto))
    importados = rejeitados = duplicados = 0
    conteudos_existentes = {
        _chave_conteudo(l)
        for l in listar_lancamentos(incluir_excluidos=True)}
    for linha_bruta in leitor:
        linha = _normalizar_linha_csv(linha_bruta)
        if importados + rejeitados >= CSV_LINHAS_MAXIMAS:
            st.warning(f"Limite de {CSV_LINHAS_MAXIMAS} linhas atingido; "
                       "o restante do arquivo foi ignorado.")
            break
        try:
            if (not linha.get("origem_id")
                    and _chave_conteudo(linha)
                    in conteudos_existentes):
                duplicados += 1
                continue
            origem = _texto_seguro(linha.get("origem_id"), 200)
            if not origem:
                origem = "csv:" + hashlib.sha256(
                    _chave_conteudo(linha).encode("utf-8")
                ).hexdigest()[:40]
            criou = inserir_lancamento(
                linha["data"], linha["tipo"], linha["categoria"],
                linha["descricao"], float(linha["valor"]),
                linha.get("pagamento") or "Pix",
                int(linha.get("recorrente") or 0),
                _pago_de(linha), origem_id=origem,
                banco=_texto_seguro(linha.get("banco"), 60) or None,
                conta=_texto_seguro(linha.get("conta"), 80) or None,
                transferencia_interna=int(
                    linha.get("transferencia_interna") or 0),
                transferencia_grupo=_texto_seguro(
                    linha.get("transferencia_grupo"), 80) or None,
                observacao=_texto_seguro(
                    linha.get("observacao"), 300))
            if criou:
                importados += 1
                conteudos_existentes.add(_chave_conteudo(linha))
            else:
                duplicados += 1
        except (KeyError, TypeError, ValueError):
            rejeitados += 1
            continue
    registrar_auditoria("csv_importado",
                        f"importados={importados}")
    flash(f"{importados} lançamento(s) importado(s)"
          + (f", {duplicados} já existia(m)" if duplicados else "")
          + (f", {rejeitados} linha(s) rejeitada(s) por dados "
             "inválidos" if rejeitados else "") + ".")
    st.rerun()


def aba_dados(lancamentos):
    mostra, _ocultar = _mostra_valor()
    st.subheader("Backup e dados")
    if USA_SUPABASE:
        st.success("Lançamentos salvos no Supabase (permanentes).")
    else:
        st.warning(
            "Banco local (SQLite). No Streamlit Cloud o disco é temporário "
            "e os dados podem se perder em reinicializações. Faça o "
            "backup criptografado abaixo ou configure o Supabase "
            "(veja o README).")

    if _painel_preguicoso("Backup criptografado", "dados_backup"):
        st.markdown("#### Backup criptografado (recomendado)")
        st.caption("Arquivo cifrado com AES-256-GCM e senha sua (12+ "
                   "caracteres, diferente da senha do app). Inclui "
                   "lançamentos, dívidas e configuração. Sem a senha do "
                   "backup, ninguém abre — nem você. Guarde a senha no seu "
                   "gerenciador de senhas.")
        if exigir_reautenticacao("exportar backup"):
            senha_backup = st.text_input(
                "Senha do backup", type="password", key="senha_backup")
            senha_backup2 = st.text_input(
                "Repita a senha do backup", type="password",
                key="senha_backup2")
            if st.button("Gerar backup criptografado",
                         width="stretch"):
                if senha_backup != senha_backup2:
                    st.error("As senhas do backup não conferem.")
                else:
                    try:
                        envelope = criptografar_backup(montar_backup(),
                                                       senha_backup)
                        st.session_state["backup_pronto"] = envelope
                        registrar_auditoria(
                            "backup_exportado",
                            f"lancamentos={len(lancamentos)}")
                    except ValueError as erro:
                        st.error(str(erro))
            if st.session_state.get("backup_pronto"):
                st.download_button(
                    "Baixar backup criptografado",
                    data=st.session_state["backup_pronto"],
                    file_name="minhas-despesas-backup.json.enc",
                    mime="application/octet-stream", width="stretch")

        if _painel_preguicoso("Restaurar backup criptografado",
                             "restaurar_backup"):
            arquivo_backup = st.file_uploader(
                "Arquivo .json.enc", type=["enc", "json"], key="upload_backup")
            senha_restaurar = st.text_input(
                "Senha do backup", type="password", key="senha_restaurar")
            restaurar_cfg = st.toggle(
                "Restaurar também a configuração pessoal", value=False)
            if arquivo_backup is not None and st.button(
                    "Restaurar agora", type="primary", width="stretch"):
                st.session_state["confirmar_restaurar_backup"] = True
            if arquivo_backup is not None and st.session_state.get(
                    "confirmar_restaurar_backup"):
                if exigir_reautenticacao("restaurar backup"):
                    st.session_state.pop(
                        "confirmar_restaurar_backup", None)
                    try:
                        dados = descriptografar_backup(
                            arquivo_backup.getvalue(), senha_restaurar)
                        resultado = restaurar_backup(
                            dados, restaurar_config=restaurar_cfg)
                        flash(
                            f"{resultado['importados']} lançamento(s) e "
                            f"{resultado['dividas_novas']} dívida(s) "
                            "restaurado(s)"
                            + (f", {resultado['duplicados']} já existia(m)"
                               if resultado["duplicados"] else "")
                            + (f", {resultado['rejeitados']} rejeitado(s)"
                               if resultado["rejeitados"] else "") + ".")
                        st.rerun()
                    except ValueError as erro:
                        st.error(str(erro))

    if _painel_preguicoso("CSV e importação", "dados_csv"):
        st.markdown("#### CSV (texto claro)")
        st.caption("O CSV sai sem criptografia, com todo o histórico. "
                   "Prefira o backup criptografado acima.")
        if exigir_reautenticacao("exportar CSV"):
            st.download_button(
                "Exportar lançamentos (CSV)",
                data=_csv_lancamentos(lancamentos),
                file_name="lancamentos.csv", mime="text/csv",
                width="stretch",
                on_click=lambda: registrar_auditoria(
                    "csv_exportado", f"lancamentos={len(lancamentos)}"))

        # Importar é escrita em massa: mesma reautenticação da
        # exportação/restauração (PUB-MED-03).
        arquivo = None
        if exigir_reautenticacao("importar CSV"):
            arquivo = st.file_uploader(
                "Importar CSV (mesmo formato da exportação)",
                type=["csv"])
        if arquivo is not None and st.button("Importar agora", type="primary",
                                             width="stretch"):
            bruto = arquivo.getvalue()
            texto = None
            if len(bruto) > CSV_TAMANHO_MAXIMO:
                st.error("Arquivo grande demais para importar (máximo 1 MB).")
            else:
                try:
                    texto = bruto.decode("utf-8-sig")
                except UnicodeDecodeError:
                    st.error("Arquivo inválido: não é um CSV em UTF-8.")
            if texto is not None:
                _importar_csv_texto(texto)
    if _painel_preguicoso("Configuração pessoal", "dados_config"):
        st.markdown("#### Configuração pessoal")
        config = carregar_config()
        origens = {"supabase": "salva no Supabase",
                   "local": "salva no banco local",
                   "secret": "vindo do secret CONFIG_PESSOAL_JSON (salve "
                             "aqui para gravar no banco)",
                   "padrao": "ainda não configurada (valores zerados)"}
        st.caption("Salário, recorrentes, limites e pontuais ficam fora do "
                   f"código: {origens.get(origem_config(), origem_config())}.")
        if _painel_preguicoso("Editar configuração pessoal",
                             "editar_config"):
            col1, col2 = st.columns(2)
            liquido = col1.number_input(
                "Salário líquido mensal (R$)", min_value=0.0,
                max_value=VALOR_MAXIMO, step=1.0, format="%.2f",
                value=float(config["liquido_padrao"]), key="cfg_liquido")
            vr = col2.number_input(
                "VR mensal (R$)", min_value=0.0, max_value=VALOR_MAXIMO,
                step=1.0, format="%.2f", value=float(config["vr_mensal"]),
                key="cfg_vr")
            col3, col4 = st.columns(2)
            adiantamento = col3.number_input(
                "Adiantamento (R$)", min_value=0.0, max_value=VALOR_MAXIMO,
                step=1.0, format="%.2f",
                value=float(config["adiantamento"]), key="cfg_adiantamento")
            tesouro = col4.number_input(
                "Investimento mensal (R$)", min_value=0.0,
                max_value=VALOR_MAXIMO, step=1.0, format="%.2f",
                value=float(config["tesouro_mensal"]), key="cfg_tesouro")
            tesouro_inicio = st.text_input(
                "Início do investimento (MM/AAAA, vazio = não investir)",
                value=_mes_ano_br(config["tesouro_inicio"]),
                placeholder="Ex.: 02/2027", key="cfg_tesouro_inicio")
            col5, col6 = st.columns(2)
            dia_adiantamento = col5.number_input(
                "Dia do adiantamento", min_value=1, max_value=28,
                step=1, value=int(config["dia_adiantamento"]),
                key="cfg_dia_adiantamento",
                help="Dia do mês em que o adiantamento entra.")
            dia_corte = col6.number_input(
                "Dia de corte dos bolsos", min_value=1, max_value=31,
                step=1, value=int(config["dia_corte_bolso"]),
                key="cfg_dia_corte_bolso",
                help="Vencimentos do dia do adiantamento até "
                     "este dia saem do Bolso Adiantamento; "
                     "depois dele e no começo do mês seguinte, "
                     "do Bolso Salário (último dia útil).")
            st.caption(
                "Dois bolsos: o adiantamento cobre vencimentos "
                "do dia do adiantamento até o dia de corte; o "
                "salário (líquido menos adiantamento), no "
                "último dia útil, cobre depois do corte e o "
                "começo do mês seguinte, até a véspera do "
                "próximo adiantamento. O painel fica no "
                "Planejamento.")
            dia_limite_desconto = st.number_input(
                "Dia limite do desconto do adiantamento",
                min_value=1, max_value=31, step=1,
                value=int(config["dia_limite_desconto_adiantamento"]),
                key="cfg_dia_limite_desconto",
                help="Saldo projetado: vencimentos até este dia já "
                     "descontam desde a virada anterior; depois do "
                     "dia de corte, descontam na virada do bolso "
                     "salário.")
            excecoes_atuais = config.get("excecoes_desconto") or []
            primeira_excecao = excecoes_atuais[0] if excecoes_atuais \
                else None
            usar_excecao = st.checkbox(
                "Exceção de desconto por período (saldo projetado)",
                value=bool(primeira_excecao), key="cfg_usar_excecao",
                help="Vencimentos dentro do período só passam a "
                     "descontar do saldo projetado na data de início "
                     "do desconto, mesmo que a janela geral abrisse "
                     "antes. Desmarque para remover.")
            excecao_inicio = excecao_fim = excecao_desde = None
            if usar_excecao:
                col_e1, col_e2, col_e3 = st.columns(3)
                excecao_inicio = col_e1.date_input(
                    "Vencimentos de",
                    value=(date.fromisoformat(
                        primeira_excecao["inicio"])
                        if primeira_excecao else date.today()),
                    format="DD/MM/YYYY", key="cfg_excecao_inicio")
                excecao_fim = col_e2.date_input(
                    "Vencimentos até",
                    value=(date.fromisoformat(primeira_excecao["fim"])
                           if primeira_excecao else date.today()),
                    format="DD/MM/YYYY", key="cfg_excecao_fim")
                excecao_desde = col_e3.date_input(
                    "Só desconta a partir de",
                    value=(date.fromisoformat(
                        primeira_excecao["inicio_desconto"])
                        if primeira_excecao else date.today()),
                    format="DD/MM/YYYY", key="cfg_excecao_desde")
                st.caption(
                    "Exemplo: vencimentos de 08/01 a 20/01 só "
                    "descontando a partir de 08/01; antes disso, do "
                    "saldo atual só descontam os vencimentos "
                    "anteriores a 08/01.")
            st.caption("Recorrentes, limites de categoria, pontuais, meses "
                       "de salário especial e dívidas iniciais são editados "
                       "no JSON abaixo (validado antes de salvar).")
            resto = {chave: config[chave] for chave in
                     ("liquido_especial", "categorias", "recorrentes",
                      "pontuais", "dividas_iniciais")}
            texto_json = st.text_area(
                "Configuração avançada (JSON)",
                value=json.dumps(resto, ensure_ascii=False, indent=2),
                height=280, key="cfg_json")
            if st.button("Salvar configuração", type="primary",
                         width="stretch"):
                try:
                    nova = json.loads(texto_json)
                    if not isinstance(nova, dict):
                        raise ValueError("JSON inválido")
                    excecoes_novas = list(excecoes_atuais[1:])
                    if usar_excecao:
                        excecoes_novas.insert(0, {
                            "inicio": excecao_inicio.isoformat(),
                            "fim": excecao_fim.isoformat(),
                            "inicio_desconto":
                                excecao_desde.isoformat(),
                            "descricao": (
                                primeira_excecao.get("descricao", "")
                                if primeira_excecao else "")})
                    nova.update({
                        "liquido_padrao": liquido, "vr_mensal": vr,
                        "adiantamento": adiantamento,
                        "dia_adiantamento": int(dia_adiantamento),
                        "dia_corte_bolso": int(dia_corte),
                        "dia_limite_desconto_adiantamento":
                            int(dia_limite_desconto),
                        "excecoes_desconto": excecoes_novas,
                        "tesouro_mensal": tesouro,
                        "tesouro_inicio": tesouro_inicio.strip() or None})
                    onde = salvar_config(nova)
                    flash("Configuração salva "
                          + ("no Supabase." if onde == "supabase"
                             else "no banco local. Crie a tabela "
                                  "configuracao no Supabase (README) para "
                                  "ficar permanente."))
                    st.rerun()
                except (ValueError, TypeError):
                    st.error("Configuração inválida: confira o JSON e os "
                             "valores. Nada foi salvo.")

    if _painel_preguicoso("Retenção: apagar importados", "dados_retencao"):
        st.markdown("#### Retenção: apagar importados do banco")
        st.caption("Apaga definitivamente lançamentos importados via "
                   "Pluggy (não mexe nos manuais). Sugestão de política: "
                   "manter 24 meses. Faça um backup antes.")
        bancos_importados = sorted({l["banco"] for l in lancamentos
                                    if l.get("banco")})
        rotulos_retencao = rotulos_filtro_bancos(
            bancos_importados, lancamentos)
        col_banco, col_ate = st.columns(2)
        banco_escolhido = col_banco.selectbox(
            "Banco", ["Todos os bancos"] + bancos_importados,
            format_func=lambda b: rotulos_retencao.get(b, b),
            key="retencao_banco")
        if any(_eh_nome_generico_banco(b) for b in bancos_importados):
            _aviso_bancos_sem_nome(chave="dados")
        ate = col_ate.date_input("Apagar importados até", value=date.today(),
                                 format="DD/MM/YYYY", key="retencao_ate")
        banco_filtro = (None if banco_escolhido == "Todos os bancos"
                        else banco_escolhido)
        quantidade = sum(
            1 for l in lancamentos
            if str(l.get("origem_id") or "").startswith("pluggy:")
            and (not banco_filtro or l.get("banco") == banco_filtro)
            and str(l["data"])[:10] <= ate.isoformat())
        st.caption(f"{quantidade} lançamento(s) importado(s) seriam "
                   "apagados definitivamente.")
        if quantidade and exigir_reautenticacao("apagar importados"):
            confirma = st.checkbox(
                "Entendo que é definitivo e já fiz backup",
                key="retencao_confirma")
            if confirma and st.button(
                    "Apagar importados agora",
                    type="primary", width="stretch"):
                apagados = apagar_importados(banco=banco_filtro,
                                             ate=ate.isoformat())
                flash(f"{apagados} lançamento(s) importado(s) apagado(s).")
                st.rerun()

        excluidos = [l for l in listar_lancamentos(incluir_excluidos=True)
                     if l.get("excluido_em")]
        if excluidos:
            if _painel_preguicoso(
                    f"Lixeira de lançamentos ({len(excluidos)})",
                    "lixeira_lancamentos"):
                if len(excluidos) > 30:
                    st.caption(f"Mostrando 30 de {len(excluidos)} "
                               "itens da lixeira.")
                for indice_excl, lanc in enumerate(excluidos[:30]):
                    col_info, col_restaurar, col_purgar = st.columns([3, 2, 2])
                    col_info.markdown(
                        f"**{texto_md(mascarar_documentos(lanc['descricao']))}**"
                        "  \n" + date.fromisoformat(
                            str(lanc["data"])[:10]).strftime("%d/%m/%Y")
                        + " · "
                        f"{mostra(float(lanc['valor']))}")
                    if col_restaurar.button(
                            "Restaurar",
                            key=f"restaurar_{indice_excl}_{lanc['id']}",
                            width="stretch"):
                        restaurar_lancamento(lanc["id"])
                        flash("Lançamento restaurado.")
                        st.rerun()
                    chave_purgar = (
                        f"confirmar_purgar_{indice_excl}_{lanc['id']}")
                    if st.session_state.get(chave_purgar):
                        if exigir_reautenticacao(
                                "purgar lixeira",
                                f"{indice_excl}_{lanc['id']}"):
                            if st.button(
                                    "Confirmar: apagar de vez",
                                    key=f"purgar_{indice_excl}_{lanc['id']}",
                                    type="primary", width="stretch"):
                                purgar_lancamento(lanc["id"])
                                st.session_state.pop(chave_purgar, None)
                                flash("Lançamento apagado "
                                      "definitivamente.")
                                st.rerun()
                        if st.button(
                                "Cancelar",
                                key=f"cancelar_purgar_{indice_excl}_{lanc['id']}",
                                width="stretch"):
                            st.session_state.pop(chave_purgar, None)
                            st.rerun()
                    elif col_purgar.button(
                            "Apagar de vez",
                            key=f"purgar_{indice_excl}_{lanc['id']}",
                            width="stretch"):
                        st.session_state[chave_purgar] = True
                        st.rerun()

    if _painel_preguicoso("Segurança desta instalação", "dados_seguranca"):
        st.subheader("Segurança desta instalação")
        estado_senha = estado_senha_app()
        if estado_senha == "hash":
            st.success("Senha do app guardada como hash forte "
                       "(APP_PASSWORD_HASH). Estado seguro.")
        elif estado_senha in ("texto_claro", "ambas"):
            if estado_senha == "ambas":
                st.warning(
                    "APP_PASSWORD_HASH já existe, mas a senha antiga "
                    "em texto claro (APP_PASSWORD) continua nos "
                    "secrets. Apague a linha APP_PASSWORD para "
                    "concluir a migração.")
            else:
                st.warning(
                    "Senha do app em texto claro nos secrets "
                    "(APP_PASSWORD). Gere o hash abaixo, cole nos "
                    "secrets do Streamlit e apague a antiga.")
            if exigir_reautenticacao("gerar hash da senha atual",
                                     "hash_senha"):
                if st.button("Gerar hash da senha atual",
                             type="primary", width="stretch",
                             key="gerar_hash_senha_atual"):
                    linha = linha_hash_senha_atual()
                    if linha:
                        st.session_state["linha_hash_senha"] = linha
                        registrar_auditoria("hash_senha_gerado", "")
                    st.rerun()
                linha_hash = st.session_state.get("linha_hash_senha")
                if linha_hash:
                    st.caption(
                        "Copie a linha abaixo para os secrets do "
                        "Streamlit (Settings, Secrets), salve, "
                        "confira que o app abre com a mesma senha e "
                        "então apague a linha APP_PASSWORD. A senha "
                        "em si não aparece aqui.")
                    st.code(linha_hash, language="toml")
        else:
            st.warning("Credencial do app ausente ou inválida: o "
                       "aplicativo não abre nesse estado "
                       "(fail-closed). Configure APP_PASSWORD_HASH "
                       "válido nos secrets (gerar_hash.py).")
        if USA_SUPABASE and SUPABASE_JWT:
            st.success("Banco com papel restrito (menor privilégio ativo).")
        elif USA_SUPABASE:
            st.caption("Banco com chave secreta ampla (service_role). O "
                       "papel restrito está documentado no README "
                       "(HIGH-02).")
        st.caption("Bancos conectados via Pluggy: "
                   + (f"{len(pluggy_item_ids())}, credenciais nos secrets."
                      if pluggy_configurado() else "não configurado."))
        st.caption("Mantenha repositório e app privados, só você como "
                   "visualizador: não há isolamento entre usuários.")

        st.markdown("#### Face ID e aparelhos conectados")
        ativas = passkeys_ativas()
        st.caption(
            f"Passkeys cadastradas: {len(ativas)}. O Face ID "
            "desbloqueia a chave no aparelho; o app nunca recebe "
            "rosto nem biometria, só a assinatura.")
        if exigir_reautenticacao(
                "gerenciar Face ID e aparelhos", "face_id"):
            origem, rp_id = _origem_e_rp()
            if not origem:
                st.caption(
                    "Face ID precisa do endereço seguro do app "
                    "(https). Neste endereço, use a senha ou o "
                    "manter conectado.")
            else:
                guardado = st.session_state.get(
                    "desafio_passkey") or {}
                if not _desafio_passkey_valido(
                        guardado.get("valor")):
                    desafio = _novo_desafio_passkey()
                else:
                    desafio = guardado["valor"]
                valor = _componente_passkey()(
                    acao="cadastrar", desafio=desafio,
                    rotulo="Cadastrar Face ID neste aparelho",
                    opcoes={
                        "challenge": desafio,
                        "rp": {"name": "Minhas Despesas",
                               "id": rp_id},
                        "user": {
                            "id": _b64url_codificar(
                                hashlib.sha256(
                                    b"minhas-despesas-dono"
                                ).digest()[:16]),
                            "name": "dono",
                            "displayName": "Dono"},
                        "pubKeyCredParams": [
                            {"type": "public-key", "alg": -7}],
                        "authenticatorSelection": {
                            "authenticatorAttachment": "platform",
                            "residentKey": "required",
                            "userVerification": "required"},
                        "excludeCredentials": [
                            {"type": "public-key",
                             "id": p["credential_id"],
                             "transports": ["internal", "hybrid"]}
                            for p in ativas],
                        "timeout": 60000,
                        "attestation": "none",
                    },
                    key="passkey_cadastrar")
                if (isinstance(valor, dict)
                        and valor.get("acao") == "cadastrar"):
                    if valor.get("erro"):
                        if _desafio_passkey_valido(
                                valor.get("desafio")):
                            st.session_state.pop(
                                "desafio_passkey", None)
                            registrar_auditoria(
                                "passkey_cadastro_falha",
                                str(valor["erro"])[:40])
                    elif _desafio_passkey_valido(
                            valor.get("desafio")):
                        st.session_state.pop(
                            "desafio_passkey", None)
                        try:
                            passkey_verificar_cadastro(
                                valor.get("dados") or {},
                                desafio, origem, rp_id)
                            registrar_auditoria(
                                "passkey_cadastrada", "")
                            flash("Face ID cadastrado neste "
                                  "aparelho.")
                        except ValueError as erro:
                            st.error(
                                "Não foi possível cadastrar: "
                                + str(erro))
                        st.rerun()
            if ativas and st.button(
                    "Revogar Face ID de todos os aparelhos",
                    key="revogar_passkeys", width="stretch"):
                passkeys_revogar_todas()
                registrar_auditoria("passkeys_revogadas", "")
                flash("Face ID revogado em todos os aparelhos.")
                st.rerun()
            if st.button(
                    "Desconectar todos os aparelhos",
                    key="desconectar_todos", width="stretch"):
                sessoes_persistentes_revogar_todas()
                registrar_auditoria("desconectar_todos", "")
                _sair(revogar=False)
                flash("Todos os aparelhos foram desconectados.")
                st.rerun()

        registros = listar_auditoria(30)
        if registros:
            if _painel_preguicoso("Registro de ações (auditoria)",
                                   "registro_acoes"):
                st.caption("Só data, ação e contagem. Sem valores, "
                           "descrições ou credenciais.")
                for registro in registros:
                    st.caption(
                        f"{_formatar_quando(registro['quando'])} · "
                        f"{registro['acao']}"
                               + (f" · {registro['detalhe']}"
                                  if registro["detalhe"] else ""))


def _linha_barra(nome, valor, percentual, detalhe=""):
    valor_txt = ("R$ •••••" if st.session_state.get("ocultar_valores")
                 else brl(valor))
    _lista_compacta([{
        "titulo": str(nome),
        "detalhe": f"{percentual:.0%} do total {detalhe}".strip(),
        "valor": valor_txt, "barra": percentual}])


def _mostra_valor():
    ocultar = bool(st.session_state.get("ocultar_valores"))
    return (lambda v: "R$ •••••" if ocultar else brl(v)), ocultar


def _abrir_drilldown(filtro):
    st.session_state["drilldown"] = filtro
    st.rerun()


def _secao_drilldown(lancamentos, filtro, inicio, fim, rotulo_periodo):
    """Histórico de um clique: lista filtrada com total e voltar."""
    mostra, _ocultar = _mostra_valor()
    if st.button("Voltar para a análise", key="drill_voltar",
                 width="stretch"):
        st.session_state.pop("drilldown", None)
        st.rerun()
    st.subheader(filtro.get("titulo", "Histórico"))
    st.caption(f"Período: {rotulo_periodo}. Transferências entre suas "
               "contas ficam fora, como no resto da análise.")
    itens = filtrar_drilldown(lancamentos, filtro, inicio, fim)
    regras, _origem = carregar_regras_categoria()
    entradas = sum(float(l["valor"]) for l in itens
                   if l["tipo"] == "receita")
    saidas = sum(float(l["valor"]) for l in itens
                 if l["tipo"] == "despesa")
    col1, col2, col3 = st.columns(3)
    col1.metric("Saídas", mostra(saidas))
    col2.metric("Entradas", mostra(entradas))
    col3.metric("Lançamentos", str(len(itens)))
    if not itens:
        st.info("Nenhum lançamento neste filtro e período.")
        return
    for lanc in itens[:200]:
        data_fmt = date.fromisoformat(
            str(lanc["data"])[:10]).strftime("%d/%m/%Y")
        _categoria, regra = classificar_descricao(
            lanc.get("descricao"), lanc.get("tipo") or "despesa", regras)
        if int(lanc.get("categoria_manual") or 0):
            regra = "Categoria ajustada por você"
        sinal = "+" if lanc["tipo"] == "receita" else "-"
        origem = " · ".join(x for x in (
            str(lanc.get("banco") or ""),
            str(lanc.get("conta") or "")) if x)
        _markdown_html(
            f"""<div class="linha-analise">
                  <div><strong>{html.escape(mascarar_documentos(lanc['descricao']))}
                  </strong><br><span class="quando">{data_fmt} ·
                  {html.escape(str(lanc['categoria']))} · regra:
                  {html.escape(regra)}
                  {(' · ' + html.escape(origem)) if origem else ''}
                  </span></div>
                  <div><strong>{sinal} {mostra(float(lanc['valor']))}
                  </strong></div>
                </div>""")
    if len(itens) > 200:
        st.caption(f"Mostrando os 200 mais recentes de {len(itens)}. "
                   "Reduza o período para ver o restante.")


def _secao_regras_categoria(lancamentos):
    """Regras editáveis do dono + reclassificação dos importados."""
    regras, _origem = carregar_regras_categoria()
    if _painel_preguicoso(
            "Regras de categorização (suas regras vencem)",
            "regras_categoria"):
        st.caption(
            "Se a descrição contém o termo, o lançamento entra na "
            "categoria escolhida. Suas regras vêm antes das regras "
            "padrão. Categoria que você ajustou manualmente nunca é "
            "sobrescrita.")
        for indice, regra in enumerate(regras):
            col_termo, col_cat, col_apagar = st.columns([3, 3, 1])
            col_termo.write(f"Contém “{regra['termo']}”")
            col_cat.write(regra["categoria"])
            chave_regra = f"confirmar_apagar_regra_{indice}"
            if st.session_state.get(chave_regra):
                if col_apagar.button(
                        "Confirmar", key=f"regra_apagar_{indice}",
                        type="primary"):
                    salvar_regras_categoria(
                        [r for i, r in enumerate(regras)
                         if i != indice])
                    st.session_state.pop(chave_regra, None)
                    flash("Regra apagada. Reclassifique para "
                          "aplicar.")
                    st.rerun()
            elif col_apagar.button("Apagar",
                                   key=f"regra_apagar_{indice}"):
                st.session_state[chave_regra] = True
                st.rerun()
        with st.form("form_nova_regra"):
            termo = st.text_input(
                "Termo na descrição", max_chars=60,
                placeholder="Ex.: nome de uma loja ou pessoa")
            categoria = st.selectbox(
                "Categoria", CATEGORIAS_GENERICAS)
            if st.form_submit_button("Adicionar regra",
                                     width="stretch"):
                if not termo.strip():
                    st.error("Informe o termo da regra.")
                else:
                    salvar_regras_categoria(regras + [{
                        "termo": termo.strip(),
                        "categoria": categoria}])
                    flash("Regra adicionada. Reclassifique para "
                          "aplicar aos já importados.")
                    st.rerun()
        st.markdown("**Regras padrão** (nesta ordem): " + "; ".join(
            f"{nome} → {categoria}"
            for nome, categoria, _padrao, _tipos in REGRAS_CATEGORIA)
            + ". Sem regra: Banco.")
    sem_categoria = [l for l in lancamentos
                     if l.get("categoria") == "Banco"
                     and not int(l.get("categoria_manual") or 0)]
    if st.button(
            "Reclassificar lançamentos importados do banco",
            key="reclassificar", width="stretch"):
        resultado = reclassificar_importados(lancamentos)
        flash(
            f"Reclassificação pronta: {resultado['alterados']} "
            f"lançamento(s) mudaram de categoria, "
            f"{resultado['mantidos_manuais']} ajuste(s) seus foram "
            f"mantidos e {resultado['sem_regra']} seguem sem regra "
            "(Banco).")
        st.rerun()
    if sem_categoria:
        st.caption(
            f"{len(sem_categoria)} lançamento(s) ainda estão em "
            "“Banco” porque nenhuma regra reconheceu a descrição. "
            "Crie uma regra acima com um termo da descrição e "
            "reclassifique.")


def _cartao_destino(destino, indice, lancamentos, mostra, prefixo,
                    drill=False):
    """Um destino recorrente em destaque, com economia e meta."""
    chave = destino["chave"]
    sufixo = hashlib.sha1(
        f"{prefixo}|{indice}|{chave}".encode("utf-8")
    ).hexdigest()[:12]
    ultima = date.fromisoformat(
        destino["ultima_data"]).strftime("%d/%m/%Y")
    variacao = destino.get("variacao_tendencia")
    tendencia_txt = destino["tendencia"] + (
        f" ({variacao:+.0%} entre as metades do período)"
        if variacao is not None else "")
    chave_aberto_dest = f"destino_detalhe_aberto_{sufixo}"
    if _linha_clicavel(
            f"{indice + 1}. {destino['rotulo']}", "",
            mostra(destino['total_periodo']),
            key=f"dest_abrir_{sufixo}"):
        st.session_state[chave_aberto_dest] = not bool(
            st.session_state.get(chave_aberto_dest))
        st.rerun()
    if not st.session_state.get(chave_aberto_dest):
        return
    with st.container(border=True):
        st.caption(
            f"{mostra(destino['custo_mensal'])}/mês · "
            f"{destino['ocorrencias']}x · última {ultima} · "
            f"{CLASSES_DESTINO[destino['classe']]}"
            + (f" · meta: "
               f"{METAS_DESTINO[destino['meta']].lower()}"
               if destino["meta"] else ""))
        if destino["meta"]:
            marcacoes, _o = carregar_marcacoes_destinos()
            acomp = acompanhamento_destino(
                chave, marcacoes.get(chave), lancamentos)
            if acomp:
                marcado = date.fromisoformat(
                    acomp["marcado_em"]).strftime("%d/%m/%Y")
                if acomp["status"] == "cedo":
                    st.info(
                        f"Meta marcada em {marcado}: ainda é cedo "
                        f"para concluir ({acomp['dias']} dia(s), "
                        f"{acomp['ocorrencias_depois']} gasto(s) "
                        f"depois, {mostra(acomp['total_depois'])}). "
                        "Com 30 dias o app compara a média "
                        "mensal com a base de "
                        f"{mostra(acomp['base_mensal'])}/mês.")
                else:
                    veredito = {
                        "caiu": "caiu de verdade",
                        "subiu": "subiu, não caiu",
                        "igual": "ficou praticamente igual",
                        "sem_base": "sem base registrada para "
                                    "comparar",
                    }[acomp["status"]]
                    st.info(
                        f"Acompanhamento desde {marcado}: média "
                        f"de {mostra(acomp['media_mensal_depois'])}"
                        f"/mês depois da marcação contra base de "
                        f"{mostra(acomp['base_mensal'])}/mês "
                        f"({mostra(acomp['diferenca_mensal'])}/mês): "
                        f"o gasto {veredito}.")
        col_hist, col_classe = st.columns(2)
        if col_hist.button("Ver histórico deste destino",
                           key=f"dest_hist_{sufixo}",
                           width="stretch"):
            if drill:
                _abrir_drilldown({
                    "tipo": "destino", "ids": destino["ids"],
                    "titulo": f"Destino: {destino['rotulo']}"})
            else:
                atual = st.session_state.get(
                    f"{prefixo}_destino_aberto")
                st.session_state[f"{prefixo}_destino_aberto"] = (
                    None if atual == chave else chave)
                st.rerun()
        chave_classe = f"dest_classe_aberta_{sufixo}"
        if col_classe.button(
                "Fechar classificação"
                if st.session_state.get(chave_classe)
                else "Classificar e meta",
                key=f"dest_classe_btn_{sufixo}", width="stretch"):
            st.session_state[chave_classe] = not bool(
                st.session_state.get(chave_classe))
            st.rerun()
        if st.session_state.get(chave_classe):
            with st.form(f"form_destino_{sufixo}"):
                classe = st.selectbox(
                    "Este destino é",
                    list(CLASSES_DESTINO),
                    index=list(CLASSES_DESTINO).index(
                        destino["classe"]),
                    format_func=lambda c: CLASSES_DESTINO[c],
                    key=f"dest_classe_{sufixo}")
                meta = st.selectbox(
                    "Meta de economia",
                    list(METAS_DESTINO),
                    index=list(METAS_DESTINO).index(destino["meta"]),
                    format_func=lambda m: METAS_DESTINO[m],
                    key=f"dest_meta_{sufixo}")
                if st.form_submit_button("Salvar marcação",
                                         width="stretch"):
                    salvar_marcacao_destino(
                        chave, classe, meta,
                        rotulo=destino["rotulo"],
                        base_mensal=destino["custo_mensal"])
                    flash("Destino marcado. O acompanhamento "
                          "compara os meses seguintes com a "
                          "média de agora.")
                    st.rerun()
        if not drill and st.session_state.get(
                f"{prefixo}_destino_aberto") == chave:
            por_id = {l["id"]: l for l in lancamentos}
            itens = sorted(
                (por_id[i] for i in destino["ids"] if i in por_id),
                key=lambda l: str(l["data"]), reverse=True)
            st.markdown(
                f"**Histórico: {texto_md(destino['rotulo'])}** · "
                f"{len(itens)} lançamento(s) · total "
                f"{mostra(sum(float(l['valor']) for l in itens))}")
            for lanc in itens[:50]:
                data_fmt = date.fromisoformat(
                    str(lanc["data"])[:10]).strftime("%d/%m/%Y")
                _markdown_html(
                    f"""<div class="linha-analise"><div>
                    <strong>{html.escape(mascarar_documentos(lanc['descricao']))}</strong><br>
                    <span class="quando">{data_fmt} ·
                    {html.escape(str(lanc['categoria']))}</span>
                    </div><div><strong>-
                    {mostra(float(lanc['valor']))}</strong></div>
                    </div>""")
            if len(itens) > 50:
                st.caption(f"Mostrando os 50 mais recentes de "
                           f"{len(itens)}.")
            if st.button("Fechar histórico",
                         key=f"dest_fechar_{sufixo}",
                         width="stretch"):
                st.session_state[f"{prefixo}_destino_aberto"] = None
                st.rerun()


def _secao_destinos_recorrentes(lancamentos, inicio, fim, mostra,
                                prefixo, limite=10, drill=False):
    """Destaque: destinos recorrentes pelo total real lançado."""
    marcacoes, _origem = carregar_marcacoes_destinos()
    destinos = destinos_recorrentes(
        lancamentos, inicio, fim, marcacoes)
    st.markdown("#### Destinos recorrentes em destaque")
    st.caption("Pelo total lançado no período.")
    if not destinos:
        st.info("Nenhum destino com 3 ou mais repetições neste "
                "período ainda. Sincronize mais meses para o "
                "ranking aparecer.")
        return destinos
    analisar = [d for d in destinos if d["classe"] != "essencial"]
    essenciais = [d for d in destinos if d["classe"] == "essencial"]
    total_periodo = sum(d["total_periodo"] for d in analisar)
    st.markdown(
        f"**{len(analisar)} destino(s) para analisar** somam "
        f"**{mostra(total_periodo)}** lançados no período.")
    for indice, destino in enumerate(analisar[:limite]):
        _cartao_destino(destino, indice, lancamentos, mostra,
                        prefixo, drill=drill)
    if len(analisar) > limite:
        st.caption(f"Mostrando os {limite} de maior total de "
                   f"{len(analisar)} destinos. Na Análise, "
                   "amplie o período para ver o ranking "
                   "completo.")
        if _painel_preguicoso(
                f"Ver os demais destinos "
                f"({len(analisar) - limite})",
                f"destinos_demais_{prefixo}"):
            for indice, destino in enumerate(
                    analisar[limite:], start=limite):
                _cartao_destino(destino, indice, lancamentos,
                                mostra, prefixo, drill=drill)
    if essenciais:
        total_essencial = sum(d["total_periodo"]
                              for d in essenciais)
        if _painel_preguicoso(
                f"Essenciais marcados por você "
                f"({len(essenciais)} · {mostra(total_essencial)}"
                "/ano)", f"destinos_essenciais_{prefixo}"):
            st.caption("Fora do ranking de corte porque você "
                       "marcou como essencial. Dá para "
                       "reclassificar em cada cartão.")
            for indice, destino in enumerate(essenciais):
                _cartao_destino(destino, indice, lancamentos,
                                mostra, prefixo + "_ess",
                                drill=drill)
    return destinos


PESSOAS_INICIAL = 5


def _secao_pessoas_analise(lancamentos, inicio, fim, mostra):
    """Pessoas do período: busca, contador e expandir de verdade.

    Lista inicial curta; "Ver mais pessoas" abre o restante de
    uma vez (não de 20 em 20) e "Ver menos" recolhe. Cada
    pessoa é clicável para o histórico dela no período.
    """
    st.markdown("#### Pessoas (Pix e transferências)")
    busca_pessoa = st.text_input(
        "Buscar pessoa", key="busca_pessoa",
        placeholder="Ex.: nome da pessoa")
    pessoas = pessoas_periodo(lancamentos, inicio, fim,
                              busca_pessoa)
    if not pessoas:
        st.info("Nenhuma transferência com nome identificado "
                "neste período. Se o banco não trouxer o nome "
                "na descrição, a pessoa não aparece aqui.")
        return
    assinatura = (inicio.isoformat(), fim.isoformat(),
                  (busca_pessoa or "").strip().lower())
    if st.session_state.get("pessoas_assinatura") != assinatura:
        st.session_state["pessoas_assinatura"] = assinatura
        st.session_state["pessoas_expandido"] = False
    expandido = bool(st.session_state.get("pessoas_expandido"))
    limite = len(pessoas) if expandido else min(
        PESSOAS_INICIAL, len(pessoas))
    st.caption(
        f"Mostrando {limite} de {len(pessoas)} pessoa(s) no "
        "período. Toque numa pessoa para ver tudo que entrou "
        "e saiu com ela.")
    for indice_pessoa, pessoa in enumerate(pessoas[:limite]):
        ultima = (date.fromisoformat(pessoa["ultima_data"])
                  .strftime("%d/%m/%Y")
                  if pessoa["ultima_data"] else "—")
        if _linha_clicavel(
                pessoa["nome"],
                f"recebido {mostra(pessoa['recebido'])} · "
                f"{pessoa['quantidade']} transferência(s) · "
                f"última em {ultima}",
                f"enviado {mostra(pessoa['enviado'])}",
                key=f"drill_pessoa_{indice_pessoa}_"
                    f"{pessoa['chave']}",
                avatar=pessoa["nome"]):
            _abrir_drilldown({
                "tipo": "pessoa", "valor": pessoa["chave"],
                "titulo": "Transferências com "
                          + pessoa["nome"]})
    if len(pessoas) > PESSOAS_INICIAL and not expandido:
        if st.button(
                f"Ver mais pessoas "
                f"({len(pessoas) - limite} restantes)",
                key="ver_mais_pessoas", width="stretch"):
            st.session_state["pessoas_expandido"] = True
            st.rerun()
    elif expandido and len(pessoas) > PESSOAS_INICIAL:
        if st.button("Ver menos pessoas",
                     key="ver_menos_pessoas", width="stretch"):
            st.session_state["pessoas_expandido"] = False
            st.rerun()


def aba_analise(lancamentos, ano, mes):
    mostra, _ocultar = _mostra_valor()
    lancamentos_todos = lancamentos
    filtro_banco = "Todos os bancos"
    st.subheader("Análise histórica")
    cobertura = cobertura_dados(lancamentos)
    if cobertura:
        st.caption(
            "Dados de "
            f"{cobertura[0].strftime('%d/%m/%Y')} a "
            f"{cobertura[1].strftime('%d/%m/%Y')} "
            f"({len(lancamentos)} lançamento(s)).")
    bancos = sorted({l["banco"] for l in lancamentos if l.get("banco")})
    if bancos:
        rotulos_bancos = rotulos_filtro_bancos(bancos, lancamentos)
        filtro_banco = st.selectbox(
            "Banco", ["Todos os bancos"] + bancos
            + ["Sem banco (manual)"],
            format_func=lambda b: rotulos_bancos.get(b, b),
            key="filtro_banco_analise")
        if any(_eh_nome_generico_banco(b) for b in bancos):
            _aviso_bancos_sem_nome(chave="analise")
        if filtro_banco == "Sem banco (manual)":
            lancamentos = [l for l in lancamentos if not l.get("banco")]
        elif filtro_banco != "Todos os bancos":
            lancamentos = [l for l in lancamentos
                           if l.get("banco") == filtro_banco]
    opcao = st.segmented_control(
        "Período da análise",
        ["Mês", "Trimestre", "Ano", "Tudo", "Personalizado"],
        default="Mês", key="analise_periodo") or "Mês"
    personalizado = None
    if opcao == "Personalizado":
        hoje = date.today()
        intervalo = st.date_input(
            "Intervalo", value=(date(hoje.year, 1, 1), hoje),
            format="DD/MM/YYYY", key="analise_intervalo")
        if isinstance(intervalo, (list, tuple)) \
                and len(intervalo) == 2:
            personalizado = (intervalo[0], intervalo[1])
        else:
            st.info("Escolha a data inicial e a final do "
                    "intervalo; enquanto isso, a análise mostra "
                    "o mês selecionado.")
    inicio, fim, rotulo = periodo_analise(
        opcao, ano, mes, lancamentos, personalizado=personalizado)
    # Drill-down aberto vale para o filtro em que foi aberto:
    # trocar período/banco/mês fecha o histórico em vez de
    # mostrar lista de outro recorte com o título antigo.
    assinatura = (opcao, ano, mes, inicio.isoformat(),
                  fim.isoformat(),
                  st.session_state.get("filtro_banco_analise"))
    if st.session_state.get("drilldown_assinatura") != assinatura:
        st.session_state["drilldown_assinatura"] = assinatura
        st.session_state.pop("drilldown", None)
    filtro_drill = st.session_state.get("drilldown")
    if filtro_drill:
        _secao_drilldown(lancamentos, filtro_drill, inicio, fim,
                         rotulo)
        return
    # Saldo tem casa só (Início e Mais › Bancos): sem linha de
    # navegação repetida aqui.
    st.markdown("### Movimentação no período")
    historico = analisar_historico(lancamentos, inicio, fim)
    totais = historico["totais"]
    if totais["quantidade"] == 0:
        st.info("Nenhum lançamento neste período. Sincronize o banco "
                "na seção Banco ou escolha outro período.")
    else:
        st.markdown(f"#### {rotulo}")
        col1, col2, col3 = st.columns(3)
        col1.metric("Entradas", mostra(totais["entradas"]))
        col2.metric("Saídas", mostra(totais["saidas"]))
        col3.metric("Saldo do período", mostra(totais["saldo"]))
        anterior = historico["anterior"]
        if anterior["quantidade"]:
            partes = []
            for chave, nome in (("entradas", "entradas"),
                                ("saidas", "saídas")):
                variacao = historico["variacao"][chave]
                if variacao is not None:
                    sinal = "+" if variacao > 0 else ""
                    partes.append(
                        f"{nome} {sinal}{variacao:.0%} "
                        f"({mostra(anterior[chave])} antes)")
            st.caption("vs. período anterior: " + "; ".join(partes))

        if _painel_preguicoso("Evolução mês a mês", "analise_evolucao_painel"):
            st.markdown("#### Evolução mês a mês (toque num mês)")
            if any(item["futuro"]
                   and not item["entradas_configuradas"]
                   for item in historico["evolucao"]):
                _aviso_entradas_config(
                    carregar_config(), "analise_evolucao",
                    "a evolução dos meses futuros")
            if len(historico["evolucao"]) > 1 and _ocultar:
                st.caption("Gráfico oculto enquanto os valores "
                           "estiverem ocultos.")
            elif len(historico["evolucao"]) > 1:
                quadro = _pd().DataFrame(historico["evolucao"])
                quadro.index = _pd().to_datetime(
                    [f"{int(a):04d}-{int(m):02d}-01" for a, m in
                     zip(quadro["ano"], quadro["mes"])])
                st.bar_chart(quadro[["entradas", "saidas"]],
                             color=["#0F766E", "#B45309"], height=280)
            evolucao_visivel = historico["evolucao"]
            if len(evolucao_visivel) > 12 and not st.session_state.get(
                    "evolucao_todos_meses"):
                if st.button(
                        f"Mostrar todos os {len(evolucao_visivel)} "
                        "meses da evolução",
                        key="evolucao_mostrar_todos", width="stretch"):
                    st.session_state["evolucao_todos_meses"] = True
                    st.rerun()
                evolucao_visivel = evolucao_visivel[-12:]
            for indice_mes, item in enumerate(evolucao_visivel):
                entradas_txt = (
                    "entradas não configuradas"
                    if item["futuro"]
                    and not item["entradas_configuradas"] else
                    f"entradas {mostra(item['entradas'])}"
                    + (f" (salário projetado "
                       f"{mostra(item['entradas_projetadas'])})"
                       if item["entradas_projetadas"] else ""))
                if _linha_clicavel(
                        item["rotulo"],
                        f"{entradas_txt} · "
                        f"saídas {mostra(item['saidas'])}",
                        mostra(item["saldo"]),
                        key=f"drill_mes_{indice_mes}_{item['ano']}_{item['mes']}",
                        classe_valor=("negativo" if item["saldo"] < 0
                                      else "positivo")):
                    _abrir_drilldown({
                        "tipo": "mes", "ano": item["ano"],
                        "mes": item["mes"],
                        "titulo": f"{MESES_PT[item['mes']-1]} de "
                                  f"{item['ano']}"})

        st.markdown("#### Onde você mais gastou")
        for indice_cat, cat in enumerate(
                historico["categorias"][:5]):
            if _linha_clicavel(
                    cat["nome"],
                    f"{cat['percentual']:.0%} das saídas · "
                    f"{cat['quantidade']} lançamento(s)",
                    mostra(cat["valor"]),
                    key=f"drill_cat_{indice_cat}_{cat['nome']}"):
                _abrir_drilldown({
                    "tipo": "categoria", "valor": cat["nome"],
                    "titulo": f"Categoria: {cat['nome']}"})

        if len(historico["categorias"]) > 5 and _painel_preguicoso(
                f"Ver todas as categorias "
                f"({len(historico['categorias'])})",
                "analise_categorias_todas"):
            for indice_cat, cat in enumerate(
                    historico["categorias"][5:], start=5):
                if _linha_clicavel(
                        cat["nome"],
                        f"{cat['percentual']:.0%} das saídas",
                        mostra(cat["valor"]),
                        key=f"drill_cat_{indice_cat}_{cat['nome']}"):
                    _abrir_drilldown({
                        "tipo": "categoria", "valor": cat["nome"],
                        "titulo": f"Categoria: {cat['nome']}"})
        if _painel_preguicoso("Maiores gastos do período", "analise_maiores_painel"):
            st.markdown("#### Maiores gastos do período")
            for indice, lanc in enumerate(historico["maiores"]):
                data_fmt = date.fromisoformat(
                    str(lanc["data"])[:10]).strftime("%d/%m/%Y")
                if _linha_clicavel(
                        mascarar_documentos(lanc["descricao"]),
                        f"{data_fmt} · {lanc['categoria']}",
                        mostra(float(lanc["valor"])),
                        key=f"drill_maior_{lanc['id']}_{indice}"):
                    _abrir_drilldown({
                        "tipo": "descricao",
                        "valor": _normalizar_nome(mascarar_documentos(
                            lanc["descricao"])),
                        "titulo": "Histórico: "
                                  + mascarar_documentos(
                                      lanc["descricao"])})

    _secao_destinos_recorrentes(
        lancamentos, inicio, fim, mostra, "analise",
        limite=3, drill=True)

    _secao_pessoas_analise(lancamentos, inicio, fim, mostra)

    if _painel_preguicoso("Recorrências e mais",
                          "analise_mais_painel"):
        st.markdown("#### Recorrências detectadas")
        recorrencias = detectar_recorrencias(lancamentos, inicio, fim)
        if not recorrencias:
            st.info("Nenhuma recorrência com 3 ou mais repetições neste "
                    "período ainda.")
        limite_rec = int(st.session_state.get(
            "limite_recorrencias_analise", 10))
        for indice, rec in enumerate(recorrencias[:limite_rec]):
            ultima = date.fromisoformat(
                rec["ultima_data"]).strftime("%d/%m/%Y")
            proxima = date.fromisoformat(
                rec["proxima_esperada"]).strftime("%d/%m/%Y")
            if _linha_clicavel(
                    rec["rotulo"],
                    f"{rec['tipo_rotulo']} · {rec['frequencia']} · "
                    f"típico {mostra(rec['valor_tipico'])} · "
                    f"{rec['ocorrencias']}x · última {ultima} · "
                    f"próxima esperada {proxima}",
                    mostra(rec["total"]),
                    key=f"drill_rec_{indice}"):
                _abrir_drilldown({
                    "tipo": "recorrencia", "ids": rec["ids"],
                    "titulo": f"Recorrência: {rec['rotulo']}"})

        if len(recorrencias) > limite_rec:
            if st.button(
                    f"Mostrar mais recorrências "
                    f"({len(recorrencias) - limite_rec} restantes)",
                    key="mostrar_mais_recorrencias", width="stretch"):
                st.session_state["limite_recorrencias_analise"] = (
                    limite_rec + 20)
                st.rerun()

        _secao_regras_categoria(lancamentos)
        secao_dashboard_extra(lancamentos, ano, mes)
        secao_analise_extra(lancamentos, ano, mes)


_SELO_DIVIDA = {"negativada": "selo-negativada",
                "em negociação": "selo-negociacao",
                "acordada": "selo-acordada",
                "quitada": "selo-quitada",
                "em aberto": "selo-negociacao"}


def _form_divida(prefixo, divida=None):
    divida = divida or {}
    with st.form(f"form_divida_{prefixo}"):
        credor = st.text_input("Credor", value=divida.get("credor", ""),
                               max_chars=80, key=f"{prefixo}_credor")
        col1, col2 = st.columns(2)
        valor_original = col1.number_input(
            "Valor original (R$, 0 = a confirmar)", min_value=0.0,
            max_value=VALOR_MAXIMO, step=1.0, format="%.2f",
            value=float(divida.get("valor_original") or 0),
            key=f"{prefixo}_original")
        valor_atual = col2.number_input(
            "Valor atual (R$, 0 = a confirmar)", min_value=0.0,
            max_value=VALOR_MAXIMO, step=1.0, format="%.2f",
            value=float(divida.get("valor_atual") or 0),
            key=f"{prefixo}_atual")
        col3, col4 = st.columns(2)
        data_neg = col3.date_input(
            "Data da negativação (opcional)",
            value=(date.fromisoformat(str(divida["data_negativacao"])[:10])
                   if divida.get("data_negativacao") else None),
            format="DD/MM/YYYY", key=f"{prefixo}_data")
        status_manual = list(STATUS_DIVIDA)
        status = col4.selectbox(
            "Status", status_manual,
            index=(status_manual.index(divida["status"])
                   if divida.get("status") in status_manual else 0),
            format_func=str.capitalize, key=f"{prefixo}_status")
        col5, col6, col7 = st.columns(3)
        parcelas_total = col5.number_input(
            "Parcelas do acordo", min_value=0, max_value=600, step=1,
            value=int(divida.get("parcelas_total") or 0),
            key=f"{prefixo}_ptotal")
        parcelas_pagas = col6.number_input(
            "Parcelas pagas", min_value=0, max_value=600, step=1,
            value=int(divida.get("parcelas_pagas") or 0),
            key=f"{prefixo}_ppagas")
        valor_parcela = col7.number_input(
            "Valor da parcela (R$)", min_value=0.0, max_value=VALOR_MAXIMO,
            step=1.0, format="%.2f",
            value=float(divida.get("valor_parcela") or 0),
            key=f"{prefixo}_parcela")
        bancos_conhecidos = sorted({
            b["banco"] for b in resumo_saldos_bancos(
                carregar_saldos_bancos())["por_banco"]})
        opcoes_banco = ["Sem vínculo com banco"] + bancos_conhecidos
        banco_atual = divida.get("banco") or ""
        banco_vinculado = st.selectbox(
            "Banco vinculado (opcional, ex.: fatura que a API "
            "não trouxe)", opcoes_banco,
            index=(opcoes_banco.index(banco_atual)
                   if banco_atual in opcoes_banco else 0),
            key=f"{prefixo}_banco")
        vencimento = st.date_input(
            "Próximo vencimento (opcional)",
            value=(date.fromisoformat(str(divida["vencimento"])[:10])
                   if divida.get("vencimento") else None),
            format="DD/MM/YYYY", key=f"{prefixo}_venc")
        observacao = st.text_area("Observação",
                                  value=divida.get("observacao") or "",
                                  max_chars=300, key=f"{prefixo}_obs")
        enviado = st.form_submit_button(
            "Salvar dívida" if divida else "Adicionar dívida",
            type="primary", width="stretch")
    if not enviado:
        return
    try:
        salvar_divida({
            "credor": credor, "valor_original": valor_original,
            "valor_atual": valor_atual,
            "data_negativacao": (data_neg.isoformat()
                                 if data_neg else None),
            "status": status,
            "parcelas_total": int(parcelas_total),
            "parcelas_pagas": int(parcelas_pagas),
            "valor_parcela": valor_parcela,
            "vencimento": (vencimento.isoformat()
                           if vencimento else None),
            "observacao": observacao,
            "banco": ("" if banco_vinculado
                      == "Sem vínculo com banco"
                      else banco_vinculado),
            "conta": divida.get("conta") or "",
        }, divida_id=divida.get("id"))
        flash("Dívida salva na área privada.")
    except ValueError:
        st.error("Confira os campos: credor, valores e parcelas pagas "
                 "não podem passar do total de parcelas.")
        return
    except Exception:
        st.error("Não foi possível salvar agora. Tente de novo em "
                 "alguns instantes.")
        return
    st.rerun()


def aba_dividas():
    st.subheader("Dívidas")
    if not senha_configurada():
        st.warning(
            "Esta área só fica realmente privada com a senha do app "
            "(APP_PASSWORD_HASH nos secrets) e com o app privado no "
            "Streamlit Cloud. Sem a senha, quem tiver acesso de "
            "visualização ao app vê esta tela também.")
    ocultar = bool(st.session_state.get("ocultar_valores"))
    mostra = lambda v: "R$ •••••" if ocultar else brl(v)  # noqa: E731
    dividas, origem = listar_dividas()
    resumo = resumo_dividas(dividas)
    col1, col2 = st.columns(2)
    col1.metric("Total devido", mostra(resumo["total_atual"]),
                help="Cartões + saldo negativo + manuais. "
                     "Cheque especial e ocultas não entram.")
    col2.metric("Faturas de cartão", mostra(resumo["total_cartao"]),
                help="Fatura em aberto de cada cartão conectado, "
                     "atualizada na sincronização.")
    col3, col4 = st.columns(2)
    col3.metric("Saldo negativo",
                mostra(resumo["total_saldo_negativo"]),
                help="Conta negativada, exceto cheque especial.")
    col4.metric("Manuais", mostra(resumo["total_manual"]))
    st.caption(f"{resumo['abertas']} dívida(s) aberta(s). Saldo "
               "negativo e fatura em aberto entram automaticamente "
               "na sincronização, exceto cheque especial.")
    if resumo["sem_valor"]:
        st.caption(f"{resumo['sem_valor']} dívida(s) ainda sem valor "
                   "confirmado: o total acima não inclui esses valores.")
    st.progress(min(resumo["progresso"], 1.0),
                text=f"Progresso de quitação: {resumo['progresso']:.0%} "
                     f"({resumo['progresso_base']})")
    if origem == "local-fallback":
        st.warning("Supabase configurado, mas a tabela de dívidas ainda "
                   "não existe lá ou falta o SQL de atualização: as "
                   "dívidas estão no banco local temporário. Rode o "
                   "SQL na seção Dados para não perder em "
                   "reinicializações nem dividir os dados.")

    if any(d.get("origem") == "automatica"
           and _eh_nome_generico_banco(d.get("banco"))
           for d in dividas):
        _aviso_bancos_sem_nome(chave="dividas")
    sem_fatura = bancos_sem_fatura_api()
    if sem_fatura:
        if _painel_preguicoso(
                "Faturas que a API não trouxe "
                f"({len(sem_fatura)} banco(s))",
                "faturas_sem_api"):
            _como_funciona(
                "faturas_sem_api_texto",
                "Estes bancos não entregaram fatura na "
                "última sincronização. Com fatura em "
                "aberto, lance manualmente vinculando ao "
                "banco; a automática substitui quando a "
                "API trouxer.")
            for item in sem_fatura:
                st.markdown(
                    f"- **{texto_md(item['banco'])}**: "
                    f"{html.escape(item['motivo'])}.")
    visiveis = [d for d in dividas if not int(d.get("oculta") or 0)]
    ocultas = [d for d in dividas if int(d.get("oculta") or 0)]
    for indice_div, divida in enumerate(visiveis):
        automatica = divida.get("origem") == "automatica"
        atual = float(divida.get("valor_atual") or 0)
        original = float(divida.get("valor_original") or 0)
        chave_div_aberta = f"{indice_div}_{divida['id']}"
        detalhe_div = (
            str(divida.get("status", "")).capitalize()
            + (" · automática do banco" if automatica else "")
            + (f" · maior já lido {mostra(original)}"
               if automatica and original else
               f" · original {mostra(original)}" if original
               else ""))
        if _linha_clicavel(
                divida["credor"], detalhe_div,
                mostra(atual) if atual else "a confirmar",
                key=f"divida_abrir_{indice_div}_{divida['id']}",
                classe_valor="negativo" if atual else "alerta",
                avatar=divida["credor"]):
            atual_aberta = st.session_state.get("divida_aberta")
            st.session_state["divida_aberta"] = (
                None if atual_aberta == chave_div_aberta
                else chave_div_aberta)
            st.rerun()
        if st.session_state.get("divida_aberta") == chave_div_aberta:
          with st.container(border=True):
            st.caption(detalhe_div)
            detalhes = []
            if automatica:
                tipo_txt = (
                    "fatura de cartão em aberto"
                    if divida.get("tipo_automatica")
                    == "fatura_cartao"
                    else "fatura em aberto"
                    if divida.get("tipo_automatica") == "fatura"
                    else "saldo negativo")
                detalhes.append(f"automática do banco · {tipo_txt}")
                if divida.get("atualizado_em"):
                    detalhes.append(
                        "leitura de " + date.fromisoformat(
                            str(divida["atualizado_em"])[:10]
                        ).strftime("%d/%m/%Y"))
                if divida.get("status") == "quitada":
                    detalhes.append("encerrada automaticamente: a "
                                    "conta voltou a positivo ou a "
                                    "fatura foi paga")
            if divida.get("data_negativacao"):
                detalhes.append("negativada em " + date.fromisoformat(
                    str(divida["data_negativacao"])[:10]
                ).strftime("%d/%m/%Y"))
            if int(divida.get("parcelas_total") or 0):
                detalhes.append(
                    f"acordo {int(divida.get('parcelas_pagas') or 0)}/"
                    f"{int(divida['parcelas_total'])} parcelas de "
                    f"{mostra(float(divida.get('valor_parcela') or 0))}")
            if divida.get("vencimento"):
                detalhes.append("próximo vencimento " + date.fromisoformat(
                    str(divida["vencimento"])[:10]).strftime("%d/%m/%Y"))
            if detalhes:
                st.caption(" · ".join(detalhes))
            if divida.get("observacao"):
                st.caption(texto_md(divida["observacao"]))
            if automatica:
                st.caption("Valor somente leitura: vem do banco e "
                           "atualiza na sincronização. Você pode "
                           "anotar uma observação ou ocultar.")
                if _painel_preguicoso(
                        "Observação",
                        f"obs_divida_aberta_{indice_div}"
                        f"_{divida['id']}"):
                    with st.form(
                            f"obs_divida_{indice_div}_{divida['id']}"):
                        obs = st.text_area(
                            "Observação",
                            value=divida.get("observacao") or "",
                            max_chars=300,
                            key=f"obs_texto_{indice_div}_{divida['id']}")
                        if st.form_submit_button(
                                "Salvar observação",
                                width="stretch"):
                            salvar_observacao_divida_automatica(
                                divida, obs)
                            flash("Observação salva.")
                            st.rerun()
                if st.button("Ocultar da lista",
                             key=f"ocultar_divida_{indice_div}_{divida['id']}",
                             width="stretch"):
                    alterar_oculta_divida(divida, True)
                    flash("Dívida automática ocultada: saiu da "
                          "lista e do total.")
                    st.rerun()
            else:
                if _painel_preguicoso(
                        "Editar",
                        f"editar_divida_aberta_{indice_div}"
                        f"_{divida['id']}"):
                    _form_divida(f"editar_{indice_div}_{divida['id']}", divida)
                chave = (f"confirmar_excluir_divida_{indice_div}_"
                         f"{divida['id']}")
                if st.session_state.get(chave):
                    if (exigir_reautenticacao(
                                "excluir dívida",
                                f"{indice_div}_{divida['id']}")
                            and st.button(
                                "Confirmar exclusão da dívida",
                                key=f"excluir_divida_{indice_div}_{divida['id']}",
                                type="primary", width="stretch")):
                        excluir_divida(divida["id"])
                        st.session_state.pop(chave, None)
                        flash("Dívida excluída.")
                        st.rerun()
                elif st.button("Excluir dívida",
                               key=f"excluir_divida_{indice_div}_{divida['id']}",
                               width="stretch"):
                    st.session_state[chave] = True
                    st.rerun()

    if ocultas:
        if _painel_preguicoso(
                f"Dívidas automáticas ocultas ({len(ocultas)})",
                "dividas_ocultas"):
            for indice_oculta, divida in enumerate(ocultas):
                col_info, col_acao = st.columns([3, 2])
                col_info.markdown(
                    f"**{texto_md(divida['credor'])}** · "
                    f"{mostra(float(divida.get('valor_atual') or 0))}")
                if col_acao.button(
                        "Mostrar de novo",
                        key=f"mostrar_divida_{indice_oculta}_{divida['id']}",
                        width="stretch"):
                    alterar_oculta_divida(divida, False)
                    flash("Dívida automática visível de novo.")
                    st.rerun()

    if _painel_preguicoso("Cadastrar nova dívida manual",
                         "nova_divida"):
        _form_divida("nova")

    excluidas, _o = listar_dividas(incluir_excluidas=True)
    excluidas = [d for d in excluidas if d.get("excluido_em")]
    if excluidas:
        if _painel_preguicoso(
                f"Lixeira de dívidas ({len(excluidas)})",
                "lixeira_dividas"):
            for indice_excl_div, divida in enumerate(excluidas):
                col_info, col_acao = st.columns([3, 2])
                col_info.markdown(f"**{texto_md(divida['credor'])}**")
                if col_acao.button("Restaurar",
                                   key=f"restaurar_divida_{indice_excl_div}_{divida['id']}",
                                   width="stretch"):
                    restaurar_divida(divida["id"])
                    flash("Dívida restaurada.")
                    st.rerun()

def aba_orcamento(lancamentos, categorias, ano, mes):
    aba_categorias(lancamentos, categorias, ano, mes)
    st.divider()
    aba_recorrentes(lancamentos, ano, mes)
    st.divider()
    aba_projecao(lancamentos)


# --------------------------------------------------------------------------
# Premium: cálculos descritivos, insights, metas e simulações
# --------------------------------------------------------------------------
# Tudo aqui é cálculo sobre os dados reais do dono, com premissas
# exibidas na tela. Nada é inventado: sem dado, o insight não aparece.

def _mes_anterior(ano, mes):
    return (ano - 1, 12) if mes == 1 else (ano, mes - 1)


def resumo_mes(lancamentos, ano, mes, limites=None):
    """Fotografia do mês: receitas, despesas, economizado, taxa."""
    lancamentos = sem_transferencias_internas(lancamentos)
    atual = do_mes(lancamentos, ano, mes)
    receitas = soma(atual, "receita")
    despesas = soma(atual, "despesa")
    investimentos = soma(atual, "investimento")
    economizado = receitas - despesas
    ano_ant, mes_ant = _mes_anterior(ano, mes)
    anterior = do_mes(lancamentos, ano_ant, mes_ant)
    desp_ant = soma(anterior, "despesa")
    rec_ant = soma(anterior, "receita")
    limite_total = sum(float(v or 0) for v in (limites or {}).values())
    return {
        "receitas": round(receitas, 2), "despesas": round(despesas, 2),
        "investimentos": round(investimentos, 2),
        "economizado": round(economizado, 2),
        "saldo_livre": round(receitas - despesas - investimentos, 2),
        "taxa_economia": (economizado / receitas) if receitas > 0 else None,
        "limite_total": round(limite_total, 2),
        "orcamento_disponivel": (round(limite_total - despesas, 2)
                                 if limite_total > 0 else None),
        "despesas_mes_anterior": round(desp_ant, 2),
        "receitas_mes_anterior": round(rec_ant, 2),
        "variacao_despesas": ((despesas - desp_ant) / desp_ant
                              if desp_ant > 0 else None),
    }


def detectar_assinaturas(lancamentos, minimo_meses=2):
    """Descrições de despesa repetidas em meses diferentes com valor
    parecido (variação até 25%): candidatas a assinatura/recorrente."""
    grupos = defaultdict(list)
    for lanc in sem_transferencias_internas(lancamentos):
        if lanc["tipo"] != "despesa":
            continue
        chave = _normalizar_nome(mascarar_documentos(lanc["descricao"]))
        if chave:
            grupos[chave].append(lanc)
    resultado = []
    for chave, itens in grupos.items():
        meses = {str(i["data"])[:7] for i in itens}
        if len(meses) < minimo_meses:
            continue
        valores = [float(i["valor"]) for i in itens]
        media = sum(valores) / len(valores)
        if media <= 0 or (max(valores) - min(valores)) / media > 0.25:
            continue
        mensal = sum(valores) / len(meses)
        resultado.append({
            "descricao": mascarar_documentos(itens[0]["descricao"]),
            "categoria": itens[0]["categoria"],
            "meses": len(meses), "ocorrencias": len(itens),
            "valor_medio": round(mensal, 2),
            "custo_anual": round(mensal * 12, 2),
            "ultima_data": max(str(i["data"])[:10] for i in itens),
        })
    return sorted(resultado, key=lambda a: -a["custo_anual"])


def gastos_pequenos_recorrentes(lancamentos, ano, mes, teto=50.0):
    """Compras pequenas repetidas no mês somadas por descrição."""
    grupos = defaultdict(list)
    for lanc in do_mes(sem_transferencias_internas(lancamentos), ano, mes):
        if lanc["tipo"] == "despesa" and float(lanc["valor"]) <= teto:
            chave = _normalizar_nome(mascarar_documentos(lanc["descricao"]))
            if chave:
                grupos[chave].append(lanc)
    resultado = [{"descricao": mascarar_documentos(v[0]["descricao"]),
                  "quantidade": len(v),
                  "total": round(sum(float(i["valor"]) for i in v), 2)}
                 for v in grupos.values() if len(v) >= 3]
    return sorted(resultado, key=lambda g: -g["total"])


def insights_financeiros(lancamentos, ano, mes, limites=None, hoje=None,
                         reservas=None, saldo_total_bancos=None,
                         dividas=None):
    """Insights descritivos com os números que os sustentam."""
    hoje = hoje or date.today()
    limites = limites or {}
    resumo = resumo_mes(lancamentos, ano, mes, limites)
    insights = []
    analise = analisar_gastos(lancamentos, ano, mes, hoje=hoje)
    # Categoria acima do limite definido por ele.
    gasto_cat = {c["nome"]: c["valor"] for c in analise["categorias"]}
    for nome, limite in limites.items():
        limite = float(limite or 0)
        gasto = gasto_cat.get(nome, 0.0)
        if limite > 0 and gasto > limite:
            insights.append({
                "tipo": "acima_do_orcamento", "titulo":
                f"{nome} passou do limite",
                "detalhe": f"Gastou {brl(gasto)} de um limite de "
                           f"{brl(limite)} ({brl(gasto - limite)} acima)."})
        elif limite > 0 and gasto >= 0.8 * limite:
            insights.append({
                "tipo": "perto_do_limite", "titulo":
                f"{nome} perto do limite",
                "detalhe": f"Gastou {brl(gasto)} de {brl(limite)} "
                           f"({gasto / limite:.0%}); restam "
                           f"{brl(limite - gasto)}."})
    # Maior crescimento de categoria vs. mês anterior.
    ano_ant, mes_ant = _mes_anterior(ano, mes)
    ant = analisar_gastos(lancamentos, ano_ant, mes_ant, hoje=hoje)
    gasto_ant = {c["nome"]: c["valor"] for c in ant["categorias"]}
    crescimentos = []
    for nome, valor in gasto_cat.items():
        antes = gasto_ant.get(nome, 0.0)
        if antes > 0 and valor > antes:
            crescimentos.append((valor - antes, nome, valor, antes))
    if crescimentos:
        dif, nome, valor, antes = max(crescimentos)
        insights.append({
            "tipo": "crescimento", "titulo":
            f"{nome} foi a categoria que mais cresceu",
            "detalhe": f"De {brl(antes)} no mês anterior para "
                       f"{brl(valor)} neste mês (+{brl(dif)}, "
                       f"+{dif / antes:.0%})."})
    # Assinaturas/recorrentes detectadas.
    assinaturas = detectar_assinaturas(lancamentos)
    if assinaturas:
        total_anual = sum(a["custo_anual"] for a in assinaturas)
        insights.append({
            "tipo": "assinaturas", "titulo":
            f"{len(assinaturas)} gasto(s) recorrente(s) detectado(s)",
            "detalhe": "Somando os valores médios mensais, são cerca de "
                       f"{brl(total_anual)} por ano. Confira na Análise "
                       "se todos ainda fazem sentido."})
    # Oportunidade quantificada (maior categoria flexível).
    for eco in analise["economias"][:1]:
        insights.append({
            "tipo": "oportunidade", "titulo":
            f"Reduzir {eco['categoria']} tem impacto mensurável",
            "detalhe": f"Cortar {eco['percentual']:.0%} dessa categoria "
                       f"neste mês liberaria {brl(eco['valor_mes'])} "
                       f"({brl(eco['valor_ano'])} em 12 meses no mesmo "
                       "ritmo). É a conta, com essa premissa."})
    # Reservas: o que manda é o saldo livre (disponível - reservas).
    if reservas:
        resumo_r = resumo_reservas(reservas, saldo_total_bancos)
        if resumo_r["total_reservado"] > 0:
            if resumo_r["saldo_livre"] is not None:
                detalhe_r = (
                    f"Disponível {brl(resumo_r['saldo_total'])} − "
                    f"reservado {brl(resumo_r['total_reservado'])} = "
                    f"livre {brl(resumo_r['saldo_livre'])}. "
                    "Planeje pelo livre.")
                if resumo_r["livre_negativo"]:
                    detalhe_r += (" Atenção: as reservas passam do "
                                  "saldo disponível; falta dinheiro para "
                                  "cobrir tudo que já tem destino.")
            else:
                detalhe_r = (
                    f"{brl(resumo_r['total_reservado'])} já tem "
                    f"destino em {resumo_r['quantidade_ativas']} "
                    "reserva(s) ativa(s). Sincronize os bancos para "
                    "ver o saldo livre (disponível menos reservas).")
            insights.insert(0, {
                "tipo": "reservas",
                "titulo": "Saldo livre é disponível menos reservas",
                "detalhe": detalhe_r})
    # Dívidas: manuais + automáticas ativas. Cheque especial não
    # entra porque nunca gera dívida automática; ocultas também não.
    if dividas:
        resumo_d = resumo_dividas(dividas)
        if resumo_d["total_atual"] > 0:
            insights.append({
                "tipo": "dividas",
                "titulo": "Total de dívidas em aberto",
                "detalhe": (
                    f"{brl(resumo_d['total_atual'])} em "
                    f"{resumo_d['abertas']} dívida(s) aberta(s): "
                    f"{brl(resumo_d['total_cartao'])} de faturas "
                    "de cartão, "
                    f"{brl(resumo_d['total_saldo_negativo'])} de "
                    "saldo negativo e "
                    f"{brl(resumo_d['total_manual'])} manuais. "
                    "Cheque especial não entra nessa conta. "
                    "Detalhes na seção Dívidas.")})
    # Taxa de economia e projeção de fechamento.
    if resumo["taxa_economia"] is not None:
        insights.append({
            "tipo": "taxa_economia", "titulo": "Taxa de economia do mês",
            "detalhe": f"Economizou {brl(resumo['economizado'])} de "
                       f"{brl(resumo['receitas'])} de receita "
                       f"({resumo['taxa_economia']:.0%})."})
    if analise["projecao_ritmo"] is not None and resumo["receitas"] > 0:
        fechamento = resumo["receitas"] - analise["projecao_ritmo"]
        insights.append({
            "tipo": "projecao", "titulo": "Projeção de fechamento",
            "detalhe": "Mantido o ritmo diário de gasto, as despesas "
                       f"fecham perto de {brl(analise['projecao_ritmo'])}"
                       f" e sobram cerca de {brl(fechamento)} da receita "
                       "do mês. Contas fixas ainda não vencidas podem "
                       "mudar esse número."})
    return insights


def simular_cenario(receita_mensal, despesa_mensal, corte_percentual,
                    meses, aporte_extra=0.0):
    """Cenário simples e transparente, premissas constantes."""
    receita = max(0.0, float(receita_mensal or 0))
    despesa = max(0.0, float(despesa_mensal or 0))
    corte = min(max(float(corte_percentual or 0), 0.0), 0.9)
    meses = max(1, min(int(meses), 120))
    sobra_atual = receita - despesa
    sobra_cenario = receita - despesa * (1 - corte) + float(aporte_extra)
    return {
        "sobra_atual_mensal": round(sobra_atual, 2),
        "sobra_cenario_mensal": round(sobra_cenario, 2),
        "ganho_mensal": round(sobra_cenario - sobra_atual, 2),
        "acumulado_atual": round(sobra_atual * meses, 2),
        "acumulado_cenario": round(sobra_cenario * meses, 2),
        "meses": meses,
        "capacidade_investimento": round(max(sobra_cenario, 0.0), 2),
    }


def sugerir_categoria(descricao, lancamentos):
    """Categoria mais usada para descrições parecidas no histórico."""
    alvo = _normalizar_nome(descricao)
    if not alvo:
        return None
    contagem = defaultdict(int)
    for lanc in lancamentos:
        nome = _normalizar_nome(lanc.get("descricao"))
        if nome and (nome in alvo or alvo in nome):
            contagem[lanc["categoria"]] += 1
    if not contagem:
        return None
    return max(contagem, key=contagem.get)


def resumo_semanal(lancamentos, hoje=None):
    hoje = hoje or date.today()
    inicio = hoje - timedelta(days=6)
    semana = [l for l in sem_transferencias_internas(lancamentos)
              if inicio.isoformat() <= str(l["data"])[:10]
              <= hoje.isoformat()]
    despesas = [l for l in semana if l["tipo"] == "despesa"]
    por_cat = defaultdict(float)
    for lanc in despesas:
        por_cat[lanc["categoria"]] += float(lanc["valor"])
    return {
        "inicio": inicio.isoformat(), "fim": hoje.isoformat(),
        "receitas": round(soma(semana, "receita"), 2),
        "despesas": round(soma(semana, "despesa"), 2),
        "quantidade_despesas": len(despesas),
        "maior_categoria": (max(por_cat, key=por_cat.get)
                            if por_cat else None),
        "maior_categoria_valor": (round(max(por_cat.values()), 2)
                                  if por_cat else 0.0),
    }


def relatorio_mensal(lancamentos, ano, mes, limites=None):
    resumo = resumo_mes(lancamentos, ano, mes, limites)
    analise = analisar_gastos(lancamentos, ano, mes)
    linhas = [
        f"Relatório de {MESES_PT[mes - 1]} de {ano}",
        f"Receitas: {brl(resumo['receitas'])}",
        f"Despesas: {brl(resumo['despesas'])}",
        f"Investido: {brl(resumo['investimentos'])}",
        f"Economizado: {brl(resumo['economizado'])}"
        + (f" ({resumo['taxa_economia']:.0%} da receita)"
           if resumo["taxa_economia"] is not None else ""),
    ]
    if analise["categorias"]:
        linhas.append("Maiores categorias: " + "; ".join(
            f"{c['nome']} {brl(c['valor'])} ({c['percentual']:.0%})"
            for c in analise["categorias"][:5]))
    if resumo["variacao_despesas"] is not None:
        linhas.append(
            "Despesas vs. mês anterior: "
            f"{resumo['variacao_despesas']:+.0%} "
            f"({brl(resumo['despesas_mes_anterior'])} → "
            f"{brl(resumo['despesas'])}).")
    return "\n".join(linhas)


# ---- Metas financeiras ----

def validar_meta(nome, valor_alvo, valor_acumulado=0.0,
                 contribuicao_mensal=0.0, prazo=None):
    nome = mascarar_documentos(_texto_seguro(nome, 80))
    if not nome:
        raise ValueError("dê um nome à meta")
    alvo = _valor_opcional(valor_alvo)
    if alvo <= 0:
        raise ValueError("o valor-alvo precisa ser maior que zero")
    prazo_iso = None
    if prazo:
        prazo_iso = date.fromisoformat(str(prazo)[:10]).isoformat()
    return {"nome": nome, "valor_alvo": alvo,
            "valor_acumulado": _valor_opcional(valor_acumulado),
            "contribuicao_mensal": _valor_opcional(contribuicao_mensal),
            "prazo": prazo_iso}


def projecao_meta(meta, hoje=None):
    hoje = hoje or date.today()
    alvo = float(meta.get("valor_alvo") or 0)
    acumulado = float(meta.get("valor_acumulado") or 0)
    mensal = float(meta.get("contribuicao_mensal") or 0)
    falta = max(alvo - acumulado, 0.0)
    progresso = min(acumulado / alvo, 1.0) if alvo > 0 else 0.0
    meses = None
    conclusao = None
    if falta == 0:
        meses, conclusao = 0, hoje.isoformat()
    elif mensal > 0:
        meses = math.ceil(falta / mensal)
        ano = hoje.year + (hoje.month - 1 + meses) // 12
        mes = (hoje.month - 1 + meses) % 12 + 1
        dia = min(hoje.day, calendar.monthrange(ano, mes)[1])
        conclusao = date(ano, mes, dia).isoformat()
    necessaria = None
    if meta.get("prazo") and falta > 0:
        prazo = date.fromisoformat(str(meta["prazo"])[:10])
        meses_prazo = max((prazo.year - hoje.year) * 12
                          + prazo.month - hoje.month, 0)
        necessaria = (round(falta / meses_prazo, 2)
                      if meses_prazo > 0 else falta)
    return {"progresso": progresso, "falta": round(falta, 2),
            "meses_restantes": meses, "conclusao_estimada": conclusao,
            "contribuicao_necessaria": necessaria}


def _metas_locais(incluir_excluidas=False):
    conn = conectar()
    filtro = "" if incluir_excluidas else "WHERE excluido_em IS NULL"
    linhas = conn.execute(
        f"SELECT * FROM metas {filtro}"
        " ORDER BY prazo IS NULL, prazo, nome").fetchall()
    conn.close()
    return [dict(l) for l in linhas]


def listar_metas(incluir_excluidas=False):
    """(metas, origem); tabela ausente degrada para local com aviso."""
    if USA_SUPABASE:
        try:
            linhas = _supabase_listar_paginado(
                "metas?select=*&order=id",
                LEITURA_MAXIMA_SECUNDARIA, "metas")
            return ([dict(m) for m in linhas
                     if incluir_excluidas
                     or not m.get("excluido_em")], "supabase")
        except Exception:
            _avisar_dados("A tabela de metas ainda não existe no "
                          "banco permanente; metas ficam locais até "
                          "rodar o SQL de atualização na seção Dados.")
            return (_metas_locais(incluir_excluidas),
                    "local-fallback")
    return _metas_locais(incluir_excluidas), "local"


def salvar_meta(registro, meta_id=None):
    registro = validar_meta(**registro)
    if USA_SUPABASE:
        try:
            if meta_id:
                _supabase_request("PATCH", f"metas?id=eq.{int(meta_id)}",
                                  registro)
            else:
                _supabase_request("POST", "metas", registro)
            return "supabase"
        except Exception:
            pass  # tabela ausente: local, com aviso na listagem
    conn = conectar()
    colunas = list(registro)
    if meta_id:
        conn.execute(
            "UPDATE metas SET " + ", ".join(f"{c} = ?" for c in colunas)
            + " WHERE id = ?",
            [registro[c] for c in colunas] + [int(meta_id)])
    else:
        conn.execute(
            f"INSERT INTO metas ({', '.join(colunas)}) VALUES"
            f" ({', '.join('?' for _ in colunas)})",
            [registro[c] for c in colunas])
    conn.commit()
    conn.close()
    return "local-fallback" if USA_SUPABASE else "local"


def restaurar_meta(meta_id):
    if USA_SUPABASE:
        try:
            _supabase_request(
                "PATCH", f"metas?id=eq.{int(meta_id)}",
                {"excluido_em": None})
            return
        except Exception:
            pass
    conn = conectar()
    conn.execute("UPDATE metas SET excluido_em = NULL WHERE id = ?",
                 (int(meta_id),))
    conn.commit()
    conn.close()


def excluir_meta(meta_id):
    quando = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if USA_SUPABASE:
        try:
            _supabase_request("PATCH", f"metas?id=eq.{int(meta_id)}",
                              {"excluido_em": quando})
            return
        except Exception:
            try:
                _supabase_request("DELETE", f"metas?id=eq.{int(meta_id)}")
                return
            except Exception:
                pass
    conn = conectar()
    conn.execute("UPDATE metas SET excluido_em = ? WHERE id = ?",
                 (quando, int(meta_id)))
    conn.commit()
    conn.close()


# ---- Reservas (dinheiro comprometido) ----
# Regra do dono: saldo livre = saldo total dos bancos - reservas
# ativas. Dinheiro guardado para um destino (aluguel, uma pessoa,
# uma conta futura) existe na conta, mas NÃO é livre. Persistência:
# tabela "reservas" no Supabase (SQL em SUPABASE-ATUALIZACAO.sql,
# RLS sem políticas); sem a tabela, degrada para local com aviso,
# igual às metas. Nenhuma reserva pré-carregada no código.

def _reservas_locais(incluir_excluidas=False):
    conn = conectar()
    linhas = conn.execute(
        "SELECT * FROM reservas"
        " ORDER BY (status = 'usada'), data_prevista IS NULL,"
        " data_prevista, nome").fetchall()
    conn.close()
    resultado = [dict(l) for l in linhas]
    if not incluir_excluidas:
        resultado = [r for r in resultado if not r.get("excluido_em")]
    return resultado


def listar_reservas(incluir_excluidas=False):
    """(reservas, origem); tabela ausente degrada para local."""
    if USA_SUPABASE:
        try:
            linhas = _supabase_listar_paginado(
                "reservas?select=*&order=id",
                LEITURA_MAXIMA_SECUNDARIA, "reservas")
            resultado = [dict(r) for r in linhas]
            if not incluir_excluidas:
                resultado = [r for r in resultado
                             if not r.get("excluido_em")]
            resultado.sort(key=lambda r: (
                r.get("status") == "usada",
                r.get("data_prevista") is None,
                str(r.get("data_prevista") or ""),
                str(r.get("nome") or "")))
            return aplicar_nomes_bancos_reservas(resultado), "supabase"
        except Exception:
            _avisar_dados("A tabela de reservas ainda não existe no "
                          "banco permanente; reservas ficam locais "
                          "até rodar o SQL de atualização na seção "
                          "Dados.")
            return (aplicar_nomes_bancos_reservas(
                        _reservas_locais(incluir_excluidas)),
                    "local-fallback")
    return (aplicar_nomes_bancos_reservas(
                _reservas_locais(incluir_excluidas)), "local")


def salvar_reserva(registro, reserva_id=None):
    registro = validar_reserva(**registro)
    if USA_SUPABASE:
        try:
            if reserva_id:
                _supabase_request("PATCH",
                                  f"reservas?id=eq.{int(reserva_id)}",
                                  registro)
            else:
                _supabase_request("POST", "reservas", registro)
            registrar_auditoria("reserva_salva", "")
            return "supabase"
        except Exception:
            pass  # tabela ausente: local, com aviso na listagem
    conn = conectar()
    colunas = list(registro)
    if reserva_id:
        conn.execute(
            "UPDATE reservas SET " + ", ".join(f"{c} = ?" for c in colunas)
            + " WHERE id = ?",
            [registro[c] for c in colunas] + [int(reserva_id)])
    else:
        conn.execute(
            f"INSERT INTO reservas ({', '.join(colunas)}) VALUES"
            f" ({', '.join('?' for _ in colunas)})",
            [registro[c] for c in colunas])
    conn.commit()
    conn.close()
    registrar_auditoria("reserva_salva", "")
    return "local-fallback" if USA_SUPABASE else "local"


def alterar_status_reserva(reserva_id, status):
    """Marca como usada (sai do cálculo) ou reativa."""
    if status not in STATUS_RESERVA:
        raise ValueError("status inválido")
    if USA_SUPABASE:
        try:
            _supabase_request("PATCH",
                              f"reservas?id=eq.{int(reserva_id)}",
                              {"status": status})
            registrar_auditoria(f"reserva_{status}", "")
            return
        except Exception:
            pass
    conn = conectar()
    conn.execute("UPDATE reservas SET status = ? WHERE id = ?",
                 (status, int(reserva_id)))
    conn.commit()
    conn.close()
    registrar_auditoria(f"reserva_{status}", "")


def excluir_reserva(reserva_id):
    """Soft-delete (lixeira), igual a dívidas e metas."""
    quando = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if USA_SUPABASE:
        try:
            _supabase_request("PATCH",
                              f"reservas?id=eq.{int(reserva_id)}",
                              {"excluido_em": quando})
            registrar_auditoria("reserva_excluida", "lixeira")
            return
        except Exception:
            try:
                _supabase_request(
                    "DELETE", f"reservas?id=eq.{int(reserva_id)}")
                registrar_auditoria("reserva_excluida",
                                    "definitivo-sem-coluna")
                return
            except Exception:
                pass
    conn = conectar()
    conn.execute("UPDATE reservas SET excluido_em = ? WHERE id = ?",
                 (quando, int(reserva_id)))
    conn.commit()
    conn.close()
    registrar_auditoria("reserva_excluida", "lixeira")


def restaurar_reserva(reserva_id):
    if USA_SUPABASE:
        try:
            _supabase_request("PATCH",
                              f"reservas?id=eq.{int(reserva_id)}",
                              {"excluido_em": None})
            registrar_auditoria("reserva_restaurada", "")
            return
        except Exception:
            pass
    conn = conectar()
    conn.execute("UPDATE reservas SET excluido_em = NULL WHERE id = ?",
                 (int(reserva_id),))
    conn.commit()
    conn.close()
    registrar_auditoria("reserva_restaurada", "")


def resumo_reservas(reservas, saldo_total=None):
    """Total reservado e saldo livre (função pura, testável).

    saldo livre = saldo total dos bancos - reservas ATIVAS.
    Reserva usada é histórico e não entra na conta. Livre negativo
    (reservas maiores que o total) é devolvido como está, para a
    tela destacar, nunca escondido nem zerado.
    """
    ativas = [r for r in reservas
              if r.get("status", "ativa") == "ativa"
              and not r.get("excluido_em")]
    usadas = [r for r in reservas
              if r.get("status") == "usada"
              and not r.get("excluido_em")]
    total_reservado = round(
        sum(float(r.get("valor") or 0) for r in ativas), 2)
    resultado = {
        "ativas": ativas,
        "usadas": usadas,
        "total_reservado": total_reservado,
        "quantidade_ativas": len(ativas),
        "saldo_total": (round(float(saldo_total), 2)
                        if saldo_total is not None else None),
        "saldo_livre": None,
        "livre_negativo": False,
        "percentual_reservado": None,
    }
    if saldo_total is not None:
        livre = round(float(saldo_total) - total_reservado, 2)
        resultado["saldo_livre"] = livre
        resultado["livre_negativo"] = livre < 0
        if float(saldo_total) > 0:
            resultado["percentual_reservado"] = (
                total_reservado / float(saldo_total))
    return resultado


def composicao_saldo_livre(resumo_saldos, resumo_r):
    """De onde vêm Disponível, Reservado e Saldo livre (pura).

    Linhas conta a conta somando exatamente os cartões: contas
    disponíveis e cheque especial compõem o disponível; contas
    fora (não é saldo livre/ignorar) são listadas à parte, sem
    somar; reservas ativas compõem o reservado; livre é a conta
    disponível − reservado. "fecha" confere cada soma.
    """
    dentro, fora = [], []
    for banco in (resumo_saldos or {}).get("por_banco") or []:
        for conta in banco.get("contas") or []:
            linha = {
                "banco": conta["banco"],
                "banco_original": conta.get("banco_original") or "",
                "rotulo": conta["rotulo"],
                "saldo": round(float(conta["saldo"]), 2),
                "classe": conta["classe"],
                "classe_rotulo": CLASSES_CONTA[conta["classe"]],
                "motivo": conta.get("motivo") or "",
                "cheque_especial": conta["classe"]
                == "cheque_especial",
            }
            if conta["classe"] in ("disponivel",
                                   "cheque_especial"):
                dentro.append(linha)
            else:
                fora.append(linha)
    reservado_linhas = [{
        "nome": reserva.get("nome") or "Reserva",
        "banco": reserva.get("banco") or "",
        "data_prevista": reserva.get("data_prevista"),
        "valor": round(float(reserva.get("valor") or 0), 2),
    } for reserva in (resumo_r or {}).get("ativas") or []]
    disponivel = round(float(
        (resumo_r or {}).get("saldo_total") or 0), 2)
    reservado = round(float(
        (resumo_r or {}).get("total_reservado") or 0), 2)
    livre = (resumo_r or {}).get("saldo_livre")
    livre = round(float(livre), 2) if livre is not None else None
    soma_dentro = round(sum(l["saldo"] for l in dentro), 2)
    soma_fora = round(sum(l["saldo"] for l in fora), 2)
    soma_reservado = round(
        sum(l["valor"] for l in reservado_linhas), 2)
    return {
        "dentro": dentro, "fora": fora,
        "reservas": reservado_linhas,
        "disponivel": disponivel, "reservado": reservado,
        "livre": livre,
        "soma_dentro": soma_dentro, "soma_fora": soma_fora,
        "soma_reservado": soma_reservado,
        "fecha_disponivel": soma_dentro == disponivel,
        "fecha_reservado": soma_reservado == reservado,
        "fecha_livre": (livre is not None
                        and round(disponivel - reservado, 2)
                        == livre),
    }


def _rotulo_classe_conta(conta):
    """Classificação em linguagem da tela, cartão/fatura à parte."""
    classe = conta.get("classe") or "disponivel"
    tipo = str(conta.get("tipo_conta") or "").upper()
    if classe == "nao_livre" and ("CREDIT" in tipo
                                  or "Fatura" in str(
                                      conta.get("motivo") or "")):
        return "Cartão/fatura (não é saldo livre)"
    return CLASSES_CONTA.get(classe, classe)


def ultimos_valores_disponiveis(saldos, classificacoes=None,
                                reservas=None, banco_filtro=None):
    """Últimos valores: individuais primeiro, agregados depois.

    Função pura sobre o resumo de saldos: cada conta com banco,
    rótulo mascarado, tipo, saldo mais recente, data/hora da
    última sincronização daquela conexão, classificação e se
    entra no agregado. Ordenação: primeiro quem entra no
    disponível, depois quem fica fora; em cada grupo, maior
    valor primeiro (desempate por banco e conta). Os agregados
    fecham com os cartões: disponível, fora do disponível,
    reservado e saldo livre (reservado/livre só com reservas).
    Com banco_filtro, individuais e agregados de banco são só
    daquele banco; reservado/livre continuam globais e rotulados.
    """
    resumo_saldos = resumo_saldos_bancos(saldos, classificacoes)
    individuais = []
    for banco in resumo_saldos["por_banco"]:
        if banco_filtro and banco["banco"] != banco_filtro:
            continue
        for conta in banco["contas"]:
            entra = conta["classe"] in ("disponivel",
                                        "cheque_especial")
            individuais.append({
                "indice": banco.get("indice"),
                "banco": conta["banco"],
                "banco_original": conta.get("banco_original") or "",
                "rotulo": conta["rotulo"],
                "tipo_conta": conta.get("tipo_conta") or "",
                "tipo_rotulo": _descricao_tipo_conta(
                    conta.get("tipo_conta")),
                "saldo": round(float(conta["saldo"]), 2),
                "hash": conta.get("hash") or "",
                "classe": conta["classe"],
                "classe_rotulo": _rotulo_classe_conta(conta),
                "motivo": conta.get("motivo") or "",
                "entra_no_disponivel": entra,
                "quando": banco.get("quando"),
                "limite": conta.get("limite"),
                "limite_disponivel": conta.get(
                    "limite_disponivel"),
            })
    individuais.sort(key=lambda c: (
        0 if c["entra_no_disponivel"] else 1,
        -c["saldo"], c["banco"].lower(), c["rotulo"].lower()))
    dentro = [c for c in individuais if c["entra_no_disponivel"]]
    fora = [c for c in individuais
            if not c["entra_no_disponivel"]]
    disponivel = round(sum(c["saldo"] for c in dentro), 2)
    fora_total = round(sum(c["saldo"] for c in fora), 2)
    motivos_fora = []
    for conta in fora:
        motivo = conta["motivo"] or conta["classe_rotulo"]
        if motivo not in motivos_fora:
            motivos_fora.append(motivo)
    agregados = {
        "disponivel": disponivel,
        "fora_total": fora_total,
        "motivos_fora": motivos_fora,
        "reservado": None,
        "livre": None,
        "disponivel_global": resumo_saldos["disponivel_total"],
        "fora_global": resumo_saldos["fora_total"],
    }
    if reservas is not None:
        resumo_r = resumo_reservas(
            reservas, resumo_saldos["disponivel_total"]
            if resumo_saldos["tem_saldos"] else None)
        agregados["reservado"] = resumo_r["total_reservado"]
        agregados["livre"] = resumo_r["saldo_livre"]
    return {
        "tem_saldos": bool(individuais),
        "individuais": individuais,
        "dentro": dentro,
        "fora": fora,
        "agregados": agregados,
        "fecha_disponivel": disponivel == round(
            sum(c["saldo"] for c in dentro), 2),
        "fecha_fora": fora_total == round(
            sum(c["saldo"] for c in fora), 2),
        "fecha_livre": (
            agregados["livre"] is not None
            and round(agregados["disponivel_global"]
                      - agregados["reservado"], 2)
            == agregados["livre"]),
    }


def reserva_correspondente(lancamento, reservas):
    """Reserva ativa obviamente ligada a uma conta a vencer.

    Só casa quando é óbvio: mesmo valor (centavo a centavo) E nome
    da reserva contido na descrição/categoria da conta (ou o
    contrário), sem acento/caixa. Sem isso, devolve None: vínculo
    não se inventa.
    """
    valor = round(float(lancamento.get("valor") or 0), 2)
    texto = _normalizar_nome(
        f"{lancamento.get('descricao', '')} "
        f"{lancamento.get('categoria', '')}")
    for reserva in reservas:
        if reserva.get("status", "ativa") != "ativa":
            continue
        if reserva.get("excluido_em"):
            continue
        if round(float(reserva.get("valor") or 0), 2) != valor:
            continue
        nome = _normalizar_nome(reserva.get("nome", ""))
        if nome and (nome in texto or texto in nome):
            return reserva
    return None


# ---- UI premium: dashboard, planejamento, metas, insights ----

def _cartao_insight(insight):
    detalhe = insight["detalhe"]
    if st.session_state.get("ocultar_valores"):
        # Ocultar valores cobre também os números dos insights
        # (incluindo reservas e saldo livre citados no texto).
        detalhe = re.sub(r"-?R\$ [\d.]+,\d{2}", "R$ •••••", detalhe)
    _markdown_html(
        f"""<div class="cartao-insight">
        <strong>{html.escape(insight['titulo'])}</strong>
        <span class="quando">{html.escape(detalhe)}</span>
        </div>""")


def secao_dashboard_extra(lancamentos, ano, mes):
    """Economizado, taxa, orçamento, comparação, metas e alertas."""
    config = carregar_config()
    limites = config["categorias"]
    resumo = resumo_mes(lancamentos, ano, mes, limites)
    ocultar = bool(st.session_state.get("ocultar_valores"))
    mostra = lambda v: "R$ •••••" if ocultar else brl(v)  # noqa: E731
    col1, col2, col3 = st.columns(3)
    col1.metric("Economizado no mês", mostra(resumo["economizado"]))
    col2.metric("Taxa de economia",
                f"{resumo['taxa_economia']:.0%}"
                if resumo["taxa_economia"] is not None else "—")
    col3.metric("Orçamento disponível",
                mostra(resumo["orcamento_disponivel"])
                if resumo["orcamento_disponivel"] is not None else "—",
                help="Soma dos limites por categoria menos as "
                     "despesas do mês. Defina limites no Planejamento.")
    _botao_detalhe(st, "Ver detalhes", "extra")
    detalhe_extra = st.session_state.get("detalhe_dashboard")
    for detalhe_extra in (("economizado", "taxa_economia",
                           "orcamento")
                          if detalhe_extra == "extra" else ()):
        with st.container(border=True):
            if detalhe_extra == "economizado":
                st.markdown("### De onde vem o economizado")
                _linha_composicao("Receitas do mês", "",
                                  mostra(resumo["receitas"]))
                _linha_composicao("Menos: despesas do mês", "",
                                  "− " + mostra(resumo["despesas"]))
                _linha_composicao(
                    "Economizado no mês", "receitas − despesas",
                    mostra(resumo["economizado"]), forte=True)
                st.caption(
                    "Investimento do mês: "
                    f"{mostra(resumo['investimentos'])} (não entra "
                    "nesta conta; a sobra com investimento aparece "
                    "na Visão).")
            elif detalhe_extra == "taxa_economia":
                st.markdown("### De onde vem a taxa de economia")
                _linha_composicao("Economizado no mês", "",
                                  mostra(resumo["economizado"]))
                _linha_composicao("Receitas do mês", "",
                                  mostra(resumo["receitas"]))
                _linha_composicao(
                    "Taxa de economia",
                    "economizado ÷ receitas",
                    (f"{resumo['taxa_economia']:.0%}"
                     if resumo["taxa_economia"] is not None
                     else "—"), forte=True)
            else:
                st.markdown("### De onde vem o orçamento "
                            "disponível")
                _linha_composicao(
                    "Limites por categoria (soma)", "",
                    mostra(resumo["limite_total"]))
                _linha_composicao("Menos: despesas do mês", "",
                                  "− " + mostra(resumo["despesas"]))
                _linha_composicao(
                    "Orçamento disponível",
                    "limites − despesas",
                    (mostra(resumo["orcamento_disponivel"])
                     if resumo["orcamento_disponivel"] is not None
                     else "—"), forte=True)
                if resumo["limite_total"] <= 0:
                    st.caption("Sem limites definidos ainda: "
                               "defina no Planejamento.")
            if st.button("Fechar",
                         key=f"detalhe_fechar_{detalhe_extra}",
                         width="stretch"):
                st.session_state["detalhe_dashboard"] = None
                st.rerun()
    if resumo["variacao_despesas"] is not None:
        st.caption(
            f"Despesas {resumo['variacao_despesas']:+.0%} vs. mês "
            f"anterior ({mostra(resumo['despesas_mes_anterior'])} → "
            f"{mostra(resumo['despesas'])}).")
    reservas_dash, _o = listar_reservas()
    dividas_dash, _od = listar_dividas()
    disponivel_dash, _rs = saldo_disponivel_bancos()
    insights = insights_financeiros(
        lancamentos, ano, mes, limites, reservas=reservas_dash,
        saldo_total_bancos=disponivel_dash, dividas=dividas_dash)
    outros = [i for i in insights
              if i["tipo"] not in ("acima_do_orcamento",
                                   "perto_do_limite",
                                   "reservas")]
    if outros:
        st.subheader("Leitura do mês")
        for insight in outros[:3]:
            _cartao_insight(insight)


def _form_reserva(prefixo, reserva=None, bancos_conhecidos=None):
    """Formulário de reserva. bancos_conhecidos: opções de
    opcoes_bancos_conhecidos() (nome resolvido + pista da conta
    quando ainda genérico); lista de nomes simples também vale."""
    reserva = reserva or {}
    opcoes_banco = []
    for item in bancos_conhecidos or []:
        if isinstance(item, dict):
            opcoes_banco.append(item)
        elif item:
            opcoes_banco.append({
                "valor": str(item), "rotulo": str(item),
                "generico": _eh_nome_generico_banco(item),
                "indice": None, "pista": ""})
    with st.form(f"form_reserva_{prefixo}"):
        nome = st.text_input(
            "Nome / destino", value=reserva.get("nome", ""),
            placeholder="Ex.: aluguel do mês que vem",
            max_chars=80, key=f"{prefixo}_nome")
        col1, col2 = st.columns(2)
        valor = col1.number_input(
            "Valor reservado (R$)", min_value=0.0,
            max_value=VALOR_MAXIMO,
            value=float(reserva.get("valor") or 0), step=50.0,
            format="%.2f", key=f"{prefixo}_valor")
        data_prevista = col2.date_input(
            "Data prevista de uso (opcional)",
            value=(date.fromisoformat(str(reserva["data_prevista"])[:10])
                   if reserva.get("data_prevista") else None),
            format="DD/MM/YYYY", key=f"{prefixo}_data")
        # Valor interno único por conexão; o que se grava é o
        # nome resolvido. Banco genérico mostra a pista das
        # contas no rótulo, para identificar qual é qual.
        valores = [o["valor"] for o in opcoes_banco]
        opcoes = [""] + [f"conexao:{i}"
                         for i in range(len(opcoes_banco))] \
            + ["Outro (escrever abaixo)"]
        rotulos_opcoes = {"": "Não informar",
                          "Outro (escrever abaixo)":
                          "Outro (escrever abaixo)"}
        for i, opcao_banco in enumerate(opcoes_banco):
            rotulos_opcoes[f"conexao:{i}"] = opcao_banco["rotulo"]
        atual = reserva.get("banco") or ""
        indice = (1 + valores.index(atual) if atual in valores
                  else len(opcoes) - 1 if atual else 0)
        banco_sel = st.selectbox(
            "Onde está guardado", opcoes, index=indice,
            format_func=lambda o: rotulos_opcoes.get(o, o),
            key=f"{prefixo}_banco")
        if any(o["generico"] for o in opcoes_banco):
            _como_funciona(
                f"banco_sem_nome_reserva_{prefixo}",
                "Banco sem nome aparece com a pista das "
                "contas. Nomeie em Nome deste banco, na "
                "seção Bancos.")
        banco_outro = st.text_input(
            "Banco/conta (se escolheu Outro)",
            value=atual if atual and atual not in valores
            else "", max_chars=80, key=f"{prefixo}_banco_outro")
        observacao = st.text_input(
            "Observação (opcional)",
            value=reserva.get("observacao") or "", max_chars=300,
            key=f"{prefixo}_obs")
        if st.form_submit_button(
                "Salvar reserva", type="primary",
                width="stretch"):
            if banco_sel == "Outro (escrever abaixo)":
                banco = banco_outro.strip()
            elif str(banco_sel).startswith("conexao:"):
                banco = opcoes_banco[
                    int(str(banco_sel).split(":", 1)[1])]["valor"]
            else:
                banco = ""
            try:
                salvar_reserva(
                    {"nome": nome, "valor": valor, "banco": banco,
                     "data_prevista": data_prevista,
                     "observacao": observacao,
                     "status": reserva.get("status") or "ativa"},
                    reserva.get("id"))
                flash("Reserva salva. O saldo livre já desconta "
                      "este valor.")
                st.rerun()
            except ValueError as erro:
                st.error(str(erro))


def aba_reservas():
    st.subheader("Reservas")
    _como_funciona(
        "reservas",
        "Dinheiro que já tem destino não é saldo livre. "
        "Cadastre aqui o que está guardado nas contas para "
        "um fim certo: saldo livre = disponível nos bancos "
        "menos reservas ativas. O que está fora do "
        "disponível aparece no detalhe da conta em Bancos.")
    ocultar = bool(st.session_state.get("ocultar_valores"))
    mostra = lambda v: "R$ •••••" if ocultar else brl(v)  # noqa: E731
    reservas, origem = listar_reservas()
    saldos = carregar_saldos_bancos()
    disponivel_res, resumo_saldos_res = saldo_disponivel_bancos(saldos)
    resumo = resumo_reservas(reservas, disponivel_res)
    col1, col2, col3 = st.columns(3)
    col1.metric("Disponível",
                mostra(resumo["saldo_total"])
                if resumo["saldo_total"] is not None else "—",
                help="Sincronize na seção Banco para atualizar.")
    col2.metric("Reservado", mostra(resumo["total_reservado"]))
    col3.metric("Saldo livre",
                mostra(resumo["saldo_livre"])
                if resumo["saldo_livre"] is not None else "—")
    if resumo["livre_negativo"]:
        st.error("As reservas ativas passam do saldo disponível: faltam "
                 f"{mostra(abs(resumo['saldo_livre']))} para cobrir "
                 "tudo que já tem destino.")
    # O que está fora do disponível fica no detalhe da conta
    # em Bancos, sem despejar a lista aqui (ordem do dono).
    if origem == "local-fallback":
        st.warning("A tabela de reservas ainda não existe no banco "
                   "permanente: elas estão no banco local temporário. "
                   "Rode o SQL de atualização na seção Dados.")
    bancos_conhecidos = opcoes_bancos_conhecidos(saldos)
    _aviso_bancos_sem_nome(saldos, chave="reservas")
    if not reservas:
        st.info("Nenhuma reserva ainda.")
    for indice_res, reserva in enumerate(reservas):
        usada = reserva.get("status") == "usada"
        detalhes = []
        if reserva.get("banco"):
            detalhes.append(f"guardado em {reserva['banco']}")
        if reserva.get("data_prevista"):
            detalhes.append(
                "uso previsto em " + date.fromisoformat(
                    str(reserva["data_prevista"])[:10]
                ).strftime("%d/%m/%Y"))
        if usada:
            detalhes.append("usada")
        if reserva.get("observacao"):
            detalhes.append(str(reserva["observacao"]))
        chave_res_aberta = f"{indice_res}_{reserva['id']}"
        if _linha_clicavel(
                reserva["nome"], " · ".join(detalhes),
                mostra(float(reserva["valor"] or 0)),
                key=f"reserva_abrir_{indice_res}_{reserva['id']}",
                avatar=reserva["nome"]):
            atual_aberta = st.session_state.get("reserva_aberta")
            st.session_state["reserva_aberta"] = (
                None if atual_aberta == chave_res_aberta
                else chave_res_aberta)
            st.rerun()
        if st.session_state.get("reserva_aberta") == chave_res_aberta:
          with st.container(border=True):
            if detalhes:
                st.caption(" · ".join(detalhes))
            col_status, col_editar = st.columns(2)
            if usada:
                if col_status.button(
                        "Reativar reserva",
                        key=f"reativar_reserva_{indice_res}_{reserva['id']}",
                        width="stretch"):
                    alterar_status_reserva(reserva["id"], "ativa")
                    flash("Reserva reativada: voltou a sair do "
                          "saldo livre.")
                    st.rerun()
            else:
                if col_status.button(
                        "Marcar como usada",
                        key=f"usar_reserva_{indice_res}_{reserva['id']}",
                        width="stretch"):
                    alterar_status_reserva(reserva["id"], "usada")
                    flash("Reserva marcada como usada: saiu do "
                          "cálculo e ficou no histórico.")
                    st.rerun()
            chave_editar_res = (
                f"editar_reserva_aberta_{indice_res}_{reserva['id']}")
            if col_editar.button(
                    "Fechar edição"
                    if st.session_state.get(chave_editar_res)
                    else "Editar",
                    key=f"editar_reserva_btn_{indice_res}"
                        f"_{reserva['id']}", width="stretch"):
                st.session_state[chave_editar_res] = not bool(
                    st.session_state.get(chave_editar_res))
                st.rerun()
            if st.session_state.get(chave_editar_res):
                _form_reserva(f"editar_{indice_res}_{reserva['id']}",
                              reserva, bancos_conhecidos)
            chave = (f"confirmar_excluir_reserva_{indice_res}_"
                         f"{reserva['id']}")
            if st.session_state.get(chave):
                if (exigir_reautenticacao(
                            "excluir reserva",
                            f"{indice_res}_{reserva['id']}")
                        and st.button(
                            "Confirmar exclusão "
                            "da reserva",
                            key=f"excluir_reserva_{indice_res}_{reserva['id']}",
                            type="primary", width="stretch")):
                    excluir_reserva(reserva["id"])
                    st.session_state.pop(chave, None)
                    flash("Reserva excluída (lixeira).")
                    st.rerun()
            elif st.button("Excluir reserva",
                           key=f"excluir_reserva_{indice_res}_{reserva['id']}",
                           width="stretch"):
                st.session_state[chave] = True
                st.rerun()
    if not reservas or _painel_preguicoso(
            "Nova reserva", "nova_reserva"):
        _form_reserva("nova", None, bancos_conhecidos)
    excluidas, _o = listar_reservas(incluir_excluidas=True)
    excluidas = [r for r in excluidas if r.get("excluido_em")]
    if excluidas:
        if _painel_preguicoso(
                f"Lixeira de reservas ({len(excluidas)})",
                "lixeira_reservas"):
            for indice_excl_res, reserva in enumerate(excluidas):
                col_info, col_acao = st.columns([3, 2])
                col_info.markdown(f"**{texto_md(reserva['nome'])}**")
                if col_acao.button(
                        "Restaurar",
                        key=f"restaurar_reserva_{indice_excl_res}_{reserva['id']}",
                        width="stretch"):
                    restaurar_reserva(reserva["id"])
                    flash("Reserva restaurada.")
                    st.rerun()


def aba_metas():
    mostra, _ocultar = _mostra_valor()
    st.subheader("Metas financeiras")
    _como_funciona(
        "metas",
        "Objetivos com alvo, prazo e contribuição mensal. "
        "A conclusão estimada é a conta simples: falta ÷ "
        "contribuição mensal, sem rendimento presumido.")
    metas, origem = listar_metas()
    if origem == "local-fallback":
        st.warning("Metas guardadas localmente por enquanto: a tabela "
                   "metas ainda não existe no banco permanente. Rode "
                   "o SQL de atualização na seção Dados.")
    if not metas:
        st.info("Nenhuma meta ainda.")
    for indice_meta, meta in enumerate(metas):
        proj = projecao_meta(meta)
        chave_meta_aberta = (
            f"editar_meta_aberta_{indice_meta}_{meta['id']}")
        if _linha_clicavel(
                meta["nome"], "",
                f"faltam {mostra(proj['falta'])}",
                key=f"meta_abrir_{indice_meta}_{meta['id']}",
                barra=proj["progresso"]):
            st.session_state[chave_meta_aberta] = not bool(
                st.session_state.get(chave_meta_aberta))
            st.rerun()
        detalhes = []
        if proj["conclusao_estimada"]:
            detalhes.append("conclusão estimada em "
                            + date.fromisoformat(
                                proj["conclusao_estimada"]
                            ).strftime("%d/%m/%Y"))
        if meta.get("prazo"):
            detalhes.append("prazo "
                            + date.fromisoformat(
                                str(meta["prazo"])[:10]
                            ).strftime("%d/%m/%Y"))
        if proj["contribuicao_necessaria"] is not None:
            detalhes.append("para o prazo: guardar "
                            f"{mostra(proj['contribuicao_necessaria'])}/mês")
        if st.session_state.get(chave_meta_aberta):
            st.caption(
                f"{mostra(float(meta['valor_acumulado'] or 0))} "
                f"de {mostra(float(meta['valor_alvo'] or 0))} · "
                f"{proj['progresso']:.0%} concluído"
                + ((" · " + " · ".join(detalhes))
                   if detalhes else ""))
            with st.form(f"meta_{indice_meta}_{meta['id']}"):
                chave_meta = f"meta_{indice_meta}_{meta['id']}"
                nome = st.text_input("Nome", value=meta["nome"],
                                     key=f"{chave_meta}_nome")
                col1, col2 = st.columns(2)
                alvo = col1.number_input(
                    "Valor-alvo (R$)", min_value=0.0,
                    value=float(meta["valor_alvo"] or 0), step=50.0,
                    key=f"{chave_meta}_alvo")
                acumulado = col2.number_input(
                    "Já acumulado (R$)", min_value=0.0,
                    value=float(meta["valor_acumulado"] or 0), step=50.0,
                    key=f"{chave_meta}_acumulado")
                mensal = st.number_input(
                    "Contribuição mensal (R$)", min_value=0.0,
                    value=float(meta["contribuicao_mensal"] or 0),
                    step=50.0, key=f"{chave_meta}_mensal")
                prazo = st.date_input(
                    "Prazo (opcional)",
                    value=(date.fromisoformat(str(meta["prazo"])[:10])
                           if meta.get("prazo") else None),
                    format="DD/MM/YYYY", key=f"{chave_meta}_prazo")
                if st.form_submit_button("Salvar meta",
                                         width="stretch"):
                    try:
                        salvar_meta({"nome": nome, "valor_alvo": alvo,
                                     "valor_acumulado": acumulado,
                                     "contribuicao_mensal": mensal,
                                     "prazo": prazo}, meta["id"])
                        flash("Meta atualizada.")
                        st.rerun()
                    except ValueError as erro:
                        st.error(str(erro))
            chave_excluir_meta = (
                f"confirmar_excluir_meta_{indice_meta}_{meta['id']}")
            if st.session_state.get(chave_excluir_meta):
                col_conf, col_canc = st.columns(2)
                if col_conf.button(
                        "Confirmar exclusão da meta",
                        key=f"excluir_meta_{indice_meta}_{meta['id']}",
                        type="primary", width="stretch"):
                    excluir_meta(meta["id"])
                    st.session_state.pop(chave_excluir_meta, None)
                    flash("Meta excluída. Ela fica na lixeira "
                          "abaixo, se mudar de ideia.")
                    st.rerun()
                if col_canc.button(
                        "Cancelar",
                        key=f"cancelar_meta_{indice_meta}_{meta['id']}",
                        width="stretch"):
                    st.session_state.pop(chave_excluir_meta, None)
                    st.rerun()
            elif st.button("Excluir meta",
                           key=f"excluir_meta_{indice_meta}_{meta['id']}",
                           width="stretch"):
                st.session_state[chave_excluir_meta] = True
                st.rerun()
    st.markdown("#### Nova meta")
    with st.form("nova_meta"):
        nome = st.text_input("Nome da meta",
                             placeholder="Ex.: reserva de emergência")
        col1, col2 = st.columns(2)
        alvo = col1.number_input("Valor-alvo (R$)", min_value=0.0,
                                 step=100.0)
        acumulado = col2.number_input("Já acumulado (R$)", min_value=0.0,
                                      step=50.0)
        mensal = st.number_input("Contribuição mensal (R$)",
                                 min_value=0.0, step=50.0)
        prazo = st.date_input("Prazo (opcional)", value=None,
                              format="DD/MM/YYYY")
        if st.form_submit_button("Criar meta",
                                 type="primary", width="stretch"):
            try:
                salvar_meta({"nome": nome, "valor_alvo": alvo,
                             "valor_acumulado": acumulado,
                             "contribuicao_mensal": mensal,
                             "prazo": prazo})
                flash("Meta criada.")
                st.rerun()
            except ValueError as erro:
                st.error(str(erro))
    todas_meta, _om = listar_metas(incluir_excluidas=True)
    excluidas_meta = [m for m in todas_meta if m.get("excluido_em")]
    if excluidas_meta:
        if _painel_preguicoso(
                f"Lixeira de metas ({len(excluidas_meta)})",
                "lixeira_metas"):
            for indice_excl_meta, meta in enumerate(excluidas_meta):
                col_info, col_acao = st.columns([3, 2])
                col_info.markdown(f"**{texto_md(meta['nome'])}**")
                if col_acao.button(
                        "Restaurar",
                        key=f"restaurar_meta_{indice_excl_meta}_{meta['id']}",
                        width="stretch"):
                    restaurar_meta(meta["id"])
                    flash("Meta restaurada.")
                    st.rerun()


def secao_planejamento(lancamentos, ano, mes):
    """Projeções por mês no topo, balanço, bolsos e cenários.

    Estrutura, de cima para baixo: projeções de gastos por mês
    (12 meses, cada mês clicável para o detalhe com balanços
    quinzenais), balanço do período projetado, dois bolsos do
    ciclo atual e do próximo, distribuição da receita e
    simulação de cenário. Valor reservado fica fora de todo o
    cálculo: já foi pago/separado.
    """
    config = carregar_config()
    resumo = resumo_mes(lancamentos, ano, mes, config["categorias"])
    reservas_plan, _o = listar_reservas()
    disponivel_plan, _rs_plan = saldo_disponivel_bancos()
    resumo_r = resumo_reservas(reservas_plan, disponivel_plan)
    _ocultar_plan = bool(st.session_state.get("ocultar_valores"))
    _mostra_plan = (lambda v: "R$ •••••" if _ocultar_plan
                    else brl(v))
    if any(_eh_nome_generico_banco(r.get("banco"))
           for r in reservas_plan):
        _aviso_bancos_sem_nome(chave="planejamento")
    _painel_progressao(lancamentos, resumo_r["saldo_livre"],
                       _mostra_plan, "planejamento_resumo",
                       completo=False, com_balanco=False)
    if _painel_preguicoso("Dois bolsos: adiantamento e salário",
                          "plan_bolsos"):
        _painel_bolsos(lancamentos, ano, mes, _mostra_plan,
                       "planejamento", com_projecao=False)
    if _painel_preguicoso("Projeção completa de 12 meses e balanço",
                          "plan_completa"):
        _painel_progressao(lancamentos, resumo_r["saldo_livre"],
                           _mostra_plan, "planejamento",
                           completo=True, com_balanco=True)
    if (resumo_r["saldo_livre"] is not None
            and _painel_preguicoso(
                "Saldo projetado por janela de vencimento",
                "plan_projetado")):
        _painel_saldo_projetado(lancamentos,
                                resumo_r["saldo_livre"],
                                _mostra_plan)
    if _painel_preguicoso("Distribuição e simulação", "plan_simulacao"):
        st.subheader("Distribuição da receita (você define)")
        _como_funciona(
            "distribuicao_simulacao",
            "Sem percentuais impostos: ajuste como quer "
            "repartir a receita do mês. A simulação usa "
            "receita e despesa mensais do mês selecionado, "
            "constantes, sem rendimento.")
        receita_base = resumo["receitas"] or config["liquido_padrao"]
        col1, col2, col3 = st.columns(3)
        p_fixas = col1.slider("Fixas e essenciais (%)", 0, 100, 50,
                              key="dist_fixas")
        p_var = col2.slider("Variáveis e lazer (%)", 0, 100, 30,
                            key="dist_var")
        p_econ = col3.slider("Economia e investimento (%)", 0, 100, 20,
                             key="dist_econ")
        total_pct = p_fixas + p_var + p_econ
        if total_pct != 100:
            st.caption(f"A soma está em {total_pct}%. Ajuste para 100% "
                       "para fechar a distribuição.")
        else:
            st.caption(
                f"Sobre {_mostra_plan(receita_base)}: fixas "
                f"{_mostra_plan(receita_base * p_fixas / 100)} · "
                f"variáveis {_mostra_plan(receita_base * p_var / 100)} "
                f"· economia {_mostra_plan(receita_base * p_econ / 100)}.")
        st.subheader("Simulação de cenário")
        corte = st.slider("Cortar despesas em (%)", 0, 50, 10,
                          key="sim_corte")
        meses = st.slider("Horizonte (meses)", 1, 60, 12, key="sim_meses")
        aporte = st.number_input("Aporte extra mensal (R$)", min_value=0.0,
                                 step=50.0, key="sim_aporte")
        sim = simular_cenario(resumo["receitas"], resumo["despesas"],
                              corte / 100, meses, aporte)
        col1, col2, col3 = st.columns(3)
        col1.metric("Sobra mensal hoje",
                    _mostra_plan(sim["sobra_atual_mensal"]))
        col2.metric("Sobra no cenário",
                    _mostra_plan(sim["sobra_cenario_mensal"]))
        col3.metric(f"Acumulado em {meses} meses",
                    _mostra_plan(sim["acumulado_cenario"]))
        st.caption(
            f"Ganho de {_mostra_plan(sim['ganho_mensal'])}/mês no "
            f"cenário; capacidade de investimento de "
            f"{_mostra_plan(sim['capacidade_investimento'])}/mês se a "
            "sobra for "
            "toda investida. Não é promessa: é a conta com essas premissas.")


def secao_analise_extra(lancamentos, ano, mes):
    """Assinaturas, pequenos recorrentes, insights e resumos."""
    mostra, _ocultar = _mostra_valor()
    config = carregar_config()
    reservas_an, _o = listar_reservas()
    dividas_an, _od_an = listar_dividas()
    disponivel_an, _rs_an = saldo_disponivel_bancos()
    insights = insights_financeiros(
        lancamentos, ano, mes, config["categorias"],
        reservas=reservas_an, saldo_total_bancos=disponivel_an,
        dividas=dividas_an)
    if insights:
        st.markdown("#### Insights fundamentados nos seus dados")
        for insight in insights:
            _cartao_insight(insight)
    assinaturas = detectar_assinaturas(lancamentos)
    st.markdown("#### Assinaturas e recorrentes detectados")
    if not assinaturas:
        st.info("Nenhum gasto repetido em meses diferentes com valor "
                "parecido ainda. Conforme os meses sincronizados "
                "acumulam, assinaturas aparecem aqui.")
    _lista_compacta([{
        "titulo": ass["descricao"],
        "detalhe": f"{ass['categoria']} · {ass['meses']} meses · "
                   "última em "
                   + date.fromisoformat(
                       ass["ultima_data"]).strftime("%d/%m/%Y")
                   + f" · {mostra(ass['custo_anual'])}/ano",
        "valor": f"{mostra(ass['valor_medio'])}/mês"}
        for ass in assinaturas[:15]])
    pequenos = gastos_pequenos_recorrentes(lancamentos, ano, mes)
    if pequenos:
        st.markdown("#### Gastos pequenos que se repetem no mês")
        for grupo in pequenos[:10]:
            _linha_barra(
                f"{grupo['descricao']} ({grupo['quantidade']}x)",
                grupo["total"],
                grupo["total"] / max(pequenos[0]["total"], 1))
    semana = resumo_semanal(lancamentos)
    st.markdown("#### Resumo dos últimos 7 dias")
    st.caption(
        f"De {date.fromisoformat(semana['inicio']).strftime('%d/%m/%Y')} a "
        f"{date.fromisoformat(semana['fim']).strftime('%d/%m/%Y')}: "
        f"receitas {mostra(semana['receitas'])}, despesas "
        f"{mostra(semana['despesas'])} em "
        f"{semana['quantidade_despesas']} lançamento(s)"
        + (f"; maior categoria {semana['maior_categoria']} "
           f"({mostra(semana['maior_categoria_valor'])})."
           if semana["maior_categoria"] else "."))
    if _painel_preguicoso("Relatório do mês (texto para copiar)",
                         "relatorio_mes"):
        texto_relatorio = relatorio_mensal(
            lancamentos, ano, mes, config["categorias"])
        if _ocultar:
            texto_relatorio = re.sub(
                r"-?R\$ [\d.]+,\d{2}", "R$ •••••", texto_relatorio)
        st.code(texto_relatorio, language=None)


def secao_diagnostico():
    """Diagnóstico seguro: tabelas que respondem, sem valores."""
    st.markdown("#### Diagnóstico do banco de dados")
    st.caption("Mostra quais tabelas respondem à leitura. Nenhum "
               "valor, saldo ou credencial aparece aqui.")
    if st.button("Testar tabelas",
                 key="diagnostico_banco", width="stretch"):
        for item in diagnostico_banco():
            rotulo = {"ok": "OK", "ausente": "Ausente",
                      "erro": "Erro", "local": "Local"}[item["estado"]]
            st.markdown(f"**{item['tabela']}** — {rotulo}: "
                        f"{item['detalhe']}")
    st.caption("Se alguma tabela estiver ausente, execute o SQL de "
               "atualização abaixo no SQL Editor do Supabase. Ele é "
               "idempotente: pode rodar mais de uma vez sem apagar "
               "dados.")
    if _painel_preguicoso("SQL de atualização do banco (copiar)",
                         "sql_atualizacao"):
        st.code(SQL_ATUALIZACAO_SUPABASE, language="sql")


SQL_ATUALIZACAO_SUPABASE = """
-- Atualização idempotente: pode rodar mais de uma vez.
-- Cria tabelas/colunas novas sem apagar dados existentes.
alter table lancamentos add column if not exists origem_id text unique;
alter table lancamentos add column if not exists banco text;
alter table lancamentos add column if not exists conta text;
alter table lancamentos
  add column if not exists transferencia_interna int default 0;
alter table lancamentos
  add column if not exists transferencia_grupo text;
alter table lancamentos add column if not exists excluido_em text;
-- Categoria ajustada pelo dono: reclassificação automática não toca.
alter table lancamentos
  add column if not exists categoria_manual int default 0;
-- Edição completa: observação, ajuste manual do dono (vence a
-- ressincronização) e original do banco para restaurar.
alter table lancamentos
  add column if not exists observacao text default '';
alter table lancamentos
  add column if not exists ajuste_manual int default 0;
alter table lancamentos
  add column if not exists original_json text;
alter table dividas add column if not exists excluido_em text;

create table if not exists configuracao (
  chave text primary key,
  valor text not null
);
create table if not exists auditoria (
  id bigint generated always as identity primary key,
  quando text not null,
  acao text not null,
  detalhe text default ''
);
create table if not exists reservas (
  id bigint generated always as identity primary key,
  nome text not null,
  valor numeric not null default 0,
  banco text default '',
  data_prevista date,
  observacao text default '',
  status text not null default 'ativa',
  excluido_em text
);
create table if not exists metas (
  id bigint generated always as identity primary key,
  nome text not null,
  valor_alvo numeric not null default 0,
  valor_acumulado numeric not null default 0,
  contribuicao_mensal numeric not null default 0,
  prazo date,
  excluido_em text
);

-- Dívidas automáticas (saldo negativo/fatura; cheque especial
-- nunca gera). Classificação de contas fica em configuracao
-- (chave classificacao_contas), sem tabela nova.
alter table dividas add column if not exists origem text default 'manual';
alter table dividas add column if not exists origem_chave text;
alter table dividas add column if not exists banco text default '';
alter table dividas add column if not exists conta text default '';
alter table dividas add column if not exists tipo_automatica text default '';
alter table dividas add column if not exists oculta int default 0;
alter table dividas add column if not exists atualizado_em date;
create unique index if not exists idx_dividas_origem_chave
  on dividas (origem_chave) where origem_chave is not null;

alter table lancamentos enable row level security;
alter table dividas enable row level security;
alter table configuracao enable row level security;
alter table auditoria enable row level security;
alter table metas enable row level security;
alter table reservas enable row level security;
-- Sem políticas para anon/authenticated: ninguém acessa pela API
-- pública. Só o servidor do app, com a chave secreta, lê e grava.
-- Nunca desative o RLS nem crie política using (true).
grant usage on schema public to service_role;
grant all privileges on table public.lancamentos to service_role;
grant all privileges on table public.dividas to service_role;
grant all privileges on table public.configuracao to service_role;
grant all privileges on table public.auditoria to service_role;
grant all privileges on table public.metas to service_role;
grant all privileges on table public.reservas to service_role;
grant usage, select on all sequences in schema public to service_role;

-- Manter conectado + Face ID (passkey): token só como hash com
-- salt; passkey só com a chave pública. RLS sem políticas.
create table if not exists sessoes_persistentes (
  seletor text primary key,
  token_hash text not null,
  salt text not null,
  versao_senha text not null,
  criado_em bigint not null,
  expira_em bigint not null,
  ultimo_uso bigint not null,
  revogado_em bigint
);
create table if not exists passkeys (
  credential_id text primary key,
  chave_x text not null,
  chave_y text not null,
  contador bigint not null default 0,
  versao_senha text not null,
  criado_em bigint not null,
  ultimo_uso bigint,
  revogado_em bigint
);
alter table sessoes_persistentes enable row level security;
alter table passkeys enable row level security;
grant all privileges on table public.sessoes_persistentes to service_role;
grant all privileges on table public.passkeys to service_role;
""".strip()



# ---- Leituras com cache de sessão ----
# As funções originais leem do Supabase/SQLite; os invólucros
# abaixo servem a leitura em cache (TTL curto) entre cliques e
# só releem após escrita (invalidação), TTL ou "Atualizar
# dados". Fora do runtime do Streamlit o cache fica desligado
# e cada chamada lê de verdade (testes unitários).
_listar_lancamentos_sem_cache = listar_lancamentos
_listar_dividas_sem_cache = listar_dividas
_listar_reservas_sem_cache = listar_reservas
_listar_metas_sem_cache = listar_metas
_carregar_config_sem_cache = carregar_config
_carregar_regras_sem_cache = carregar_regras_categoria
_carregar_nomes_sem_cache = carregar_nomes_bancos
_carregar_classificacao_sem_cache = carregar_classificacao_contas
_carregar_marcacoes_sem_cache = carregar_marcacoes_destinos
_carregar_saldos_sem_cache = carregar_saldos_bancos


def listar_lancamentos(incluir_excluidos=False,
                       limite=LISTAGEM_MAXIMA):
    chave = f"lancamentos:{int(bool(incluir_excluidos))}:{limite}"
    hit = _cache_obter(chave)
    if hit is not None:
        return hit[0]
    if not incluir_excluidos:
        # A leitura completa (com lixeira) já em cache serve
        # para a filtrada, sem reler do banco.
        completo = _cache_obter(f"lancamentos:1:{limite}")
        if completo is not None:
            return [l for l in completo[0]
                    if not l.get("excluido_em")]
    return _cache_guardar(
        chave, _listar_lancamentos_sem_cache(incluir_excluidos,
                                             limite))


def listar_dividas(incluir_excluidas=False):
    chave = f"dividas:{int(bool(incluir_excluidas))}"
    hit = _cache_obter(chave)
    if hit is not None:
        return hit[0]
    if not incluir_excluidas:
        completo = _cache_obter("dividas:1")
        if completo is not None:
            dados, origem = completo[0]
            return ([d for d in dados
                     if not d.get("excluido_em")], origem)
    return _cache_guardar(
        chave, _listar_dividas_sem_cache(incluir_excluidas))


def listar_reservas(incluir_excluidas=False):
    chave = f"reservas:{int(bool(incluir_excluidas))}"
    hit = _cache_obter(chave)
    if hit is not None:
        return hit[0]
    if not incluir_excluidas:
        completo = _cache_obter("reservas:1")
        if completo is not None:
            dados, origem = completo[0]
            return ([d for d in dados
                     if not d.get("excluido_em")], origem)
    return _cache_guardar(
        chave, _listar_reservas_sem_cache(incluir_excluidas))


def listar_metas(incluir_excluidas=False):
    chave = f"metas:{int(bool(incluir_excluidas))}"
    hit = _cache_obter(chave)
    if hit is not None:
        return hit[0]
    if not incluir_excluidas:
        completo = _cache_obter("metas:1")
        if completo is not None:
            dados, origem = completo[0]
            return ([d for d in dados
                     if not d.get("excluido_em")], origem)
    return _cache_guardar(
        chave, _listar_metas_sem_cache(incluir_excluidas))


def _carregar_com_cache(chave, original, forcar):
    if forcar:
        invalidar_cache_dados()
        return original(forcar=True)
    hit = _cache_obter(chave)
    if hit is not None:
        return hit[0]
    return _cache_guardar(chave, original())


def carregar_config(forcar=False):
    return _carregar_com_cache("config_pessoal",
                               _carregar_config_sem_cache, forcar)


def carregar_regras_categoria(forcar=False):
    return _carregar_com_cache("regras_categoria",
                               _carregar_regras_sem_cache, forcar)


def carregar_nomes_bancos(forcar=False):
    return _carregar_com_cache("nomes_bancos",
                               _carregar_nomes_sem_cache, forcar)


def carregar_classificacao_contas(forcar=False):
    return _carregar_com_cache(
        "classificacao_contas", _carregar_classificacao_sem_cache,
        forcar)


def carregar_marcacoes_destinos(forcar=False):
    return _carregar_com_cache("marcacoes_destinos",
                               _carregar_marcacoes_sem_cache, forcar)


def carregar_saldos_bancos():
    hit = _cache_obter("saldos_bancos")
    if hit is not None:
        return hit[0]
    return _cache_guardar("saldos_bancos",
                          _carregar_saldos_sem_cache())



def _precarregar_dados():
    """Carga inicial/fria: leituras independentes em paralelo.

    Antes eram ~10 requisições sequenciais ao Supabase (lança-
    mentos paginados, reservas, dívidas, metas e cinco chaves
    de configuração), cada uma um RTT inteiro antes da primeira
    tela. Agora vão juntas (até 6 por vez) e o resultado entra
    no cache da sessão aqui, na thread principal. Falha numa
    leitura não derruba as outras: a tela relê aquela pelo
    caminho normal, com o aviso de degradação de sempre.
    Sem Supabase (SQLite local) não há o que paralelizar."""
    if not USA_SUPABASE or not _cache_ativo():
        return False
    tarefas = {
        f"lancamentos:0:{LISTAGEM_MAXIMA}":
            lambda: _listar_lancamentos_sem_cache(False),
        "reservas:0": lambda: _listar_reservas_sem_cache(False),
        "dividas:0": lambda: _listar_dividas_sem_cache(False),
        "metas:0": lambda: _listar_metas_sem_cache(False),
        "config_pessoal": _carregar_config_sem_cache,
        "nomes_bancos": _carregar_nomes_sem_cache,
        "classificacao_contas": _carregar_classificacao_sem_cache,
        "destinos_recorrentes": _carregar_marcacoes_sem_cache,
        "regras_categoria": _carregar_regras_sem_cache,
        "saldos_bancos": _carregar_saldos_sem_cache,
    }
    pendentes = {chave: fn for chave, fn in tarefas.items()
                 if _cache_obter(chave) is None}
    if not pendentes:
        return False
    with ThreadPoolExecutor(
            max_workers=min(6, len(pendentes))) as pool:
        futuros = {chave: pool.submit(fn)
                   for chave, fn in pendentes.items()}
        for chave, futuro in futuros.items():
            try:
                _cache_guardar(chave, futuro.result())
            except Exception:
                pass  # relê pelo caminho normal, com aviso
    return True


# ---- Computações pesadas memoizadas por assinatura ----
# Análise histórica, pessoas, destinos recorrentes, insights,
# bolsos e projetado varrem milhares de lançamentos. Com a
# mesma assinatura de dados e os mesmos parâmetros, o clique
# seguinte reutiliza o resultado; qualquer escrita sobe a
# versão dos dados e limpa a memoização. Sem cópia profunda na
# entrega (copiar=False): copiar a progressão de 12 ciclos a
# cada clique custava mais que a conta; quem chama não muta o
# resultado memoizado.
_analisar_historico_sem_memo = analisar_historico
_pessoas_periodo_sem_memo = pessoas_periodo
_destinos_recorrentes_sem_memo = destinos_recorrentes
_insights_sem_memo = insights_financeiros
_resumo_mes_sem_memo = resumo_mes
_ciclo_bolsos_sem_memo = ciclo_bolsos
_saldo_projetado_sem_memo = saldo_projetado
_detectar_recorrencias_sem_memo = detectar_recorrencias
_detectar_assinaturas_sem_memo = detectar_assinaturas
_gastos_pequenos_sem_memo = gastos_pequenos_recorrentes
_resumo_semanal_sem_memo = resumo_semanal


def _assinatura_extra(valor):
    try:
        texto = json.dumps(valor, sort_keys=True, default=str)
    except (TypeError, ValueError):
        texto = repr(valor)
    return hashlib.sha1(texto.encode("utf-8")).hexdigest()[:16]


def _assinatura_registros(registros):
    if not registros:
        return (0, 0.0)
    total = 0.0
    for registro in registros:
        for campo in ("valor_atual", "valor", "valor_alvo"):
            if registro.get(campo) is not None:
                total += float(registro.get(campo) or 0)
                break
    return (len(registros), round(total, 2))


def analisar_historico(lancamentos, inicio, fim, config=None,
                       hoje=None):
    chave = ("historico", _fingerprint_lancamentos(lancamentos),
             str(inicio), str(fim),
             _assinatura_extra(config or carregar_config()),
             str(hoje or date.today()), versao_dados())
    return _memo(chave, lambda: _analisar_historico_sem_memo(
        lancamentos, inicio, fim, config, hoje), copiar=False)


def pessoas_periodo(lancamentos, inicio, fim, busca=""):
    chave = ("pessoas", _fingerprint_lancamentos(lancamentos),
             str(inicio), str(fim), busca or "")
    return _memo(chave, lambda: _pessoas_periodo_sem_memo(
        lancamentos, inicio, fim, busca), copiar=False)


def destinos_recorrentes(lancamentos, inicio, fim, marcacoes=None,
                         hoje=None, minimo=3):
    chave = ("destinos", _fingerprint_lancamentos(lancamentos),
             str(inicio), str(fim),
             _assinatura_extra(marcacoes or {}),
             str(hoje or date.today()), minimo)
    return _memo(chave, lambda: _destinos_recorrentes_sem_memo(
        lancamentos, inicio, fim, marcacoes, hoje, minimo), copiar=False)


def resumo_mes(lancamentos, ano, mes, limites=None):
    chave = ("resumo_mes", _fingerprint_lancamentos(lancamentos),
             ano, mes, _assinatura_extra(limites or {}))
    return _memo(chave, lambda: _resumo_mes_sem_memo(
        lancamentos, ano, mes, limites), copiar=False)


def insights_financeiros(lancamentos, ano, mes, limites=None,
                         hoje=None, reservas=None,
                         saldo_total_bancos=None, dividas=None):
    chave = ("insights", _fingerprint_lancamentos(lancamentos),
             ano, mes, _assinatura_extra(limites or {}),
             str(hoje or date.today()),
             _assinatura_registros(reservas),
             saldo_total_bancos,
             _assinatura_registros(dividas))
    return _memo(chave, lambda: _insights_sem_memo(
        lancamentos, ano, mes, limites, hoje, reservas,
        saldo_total_bancos, dividas), copiar=False)


def ciclo_bolsos(ano, mes, config=None, lancamentos=None,
                 reservas=None, dividas=None):
    chave = ("bolsos", ano, mes,
             _assinatura_extra(config or carregar_config()),
             _fingerprint_lancamentos(lancamentos or []),
             _assinatura_registros(reservas),
             _assinatura_registros(dividas), versao_dados())
    return _memo(chave, lambda: _ciclo_bolsos_sem_memo(
        ano, mes, config, lancamentos, reservas, dividas), copiar=False)


def saldo_projetado(saldo_livre, hoje=None, config=None,
                    lancamentos=None, reservas=None, dividas=None,
                    horizonte_dias=120):
    chave = ("projetado", round(float(saldo_livre or 0), 2),
             str(hoje or date.today()),
             _assinatura_extra(config or carregar_config()),
             _fingerprint_lancamentos(lancamentos or []),
             _assinatura_registros(reservas),
             _assinatura_registros(dividas), horizonte_dias,
             versao_dados())
    return _memo(chave, lambda: _saldo_projetado_sem_memo(
        saldo_livre, hoje, config, lancamentos, reservas,
        dividas, horizonte_dias), copiar=False)


def progressao_meses(saldo_inicial, hoje=None, meses=12, config=None,
                     lancamentos=None, reservas=None, dividas=None,
                     incluir_variavel=True, meses_media=3):
    chave = ("progressao", round(float(saldo_inicial or 0), 2),
             str(hoje or date.today()), meses,
             _assinatura_extra(config or carregar_config()),
             _fingerprint_lancamentos(lancamentos or []),
             _assinatura_registros(reservas),
             _assinatura_registros(dividas),
             bool(incluir_variavel), int(meses_media or 3),
             versao_dados())
    return _memo(chave, lambda: _progressao_meses_sem_memo(
        saldo_inicial, hoje, meses, config, lancamentos, reservas,
        dividas, incluir_variavel, meses_media), copiar=False)



def main():
    st.set_page_config(
        page_title="Minhas Despesas",
        page_icon=ICONE_PATH if os.path.exists(ICONE_PATH) else None,
        layout="centered")
    # Tema lembrado: cookie deste aparelho manda já na tela de
    # senha; sem cookie, a preferência do banco reaplica logo
    # após o login (abaixo). Preferência fora da chave do
    # widget: o Streamlit apaga o estado de widget que sai da
    # tela, e o escuro sumia ao trocar de aba.
    if "tema_escuro_pref" not in st.session_state:
        _tema_cookie = _tema_cookie_ler()
        if _tema_cookie is not None:
            st.session_state["tema_escuro_pref"] = _tema_cookie
            st.session_state["_tema_do_cookie"] = True
    _renderizar_cookie_tema()
    st.markdown(
        css_tema(bool(st.session_state.get(
            "tema_escuro_pref",
            st.session_state.get("tema_escuro")))),
        unsafe_allow_html=True)
    if not exigir_senha():
        return
    if not st.session_state.get("_tema_banco_aplicado"):
        st.session_state["_tema_banco_aplicado"] = True
        if not st.session_state.get("_tema_do_cookie"):
            _tema_banco = carregar_tema_preferencia()
            if _tema_banco is not None and bool(
                    st.session_state.get(
                        "tema_escuro_pref")) != _tema_banco:
                st.session_state["tema_escuro_pref"] = _tema_banco
                st.session_state["_cookie_tema_pendente"] = (
                    _tema_banco)
                st.rerun()
    if not st.session_state.get("_tabelas_locais_prontas"):
        try:
            _SUPRIMIR_INVALIDACAO[0] = True
            criar_tabelas_locais()
            st.session_state["_tabelas_locais_prontas"] = True
        except sqlite3.Error:
            _avisar_dados("O banco local desta sessão não "
                          "respondeu; recursos locais ficam "
                          "limitados.")
        finally:
            _SUPRIMIR_INVALIDACAO[0] = False
        semear_pontuais_se_vazio()
    idade_antes = idade_cache_dados()
    try:
        if _cache_obter(f"lancamentos:0:{LISTAGEM_MAXIMA}") is None:
            with st.spinner("Carregando seus dados..."):
                _precarregar_dados()
                lancamentos = listar_lancamentos()
        else:
            lancamentos = listar_lancamentos()
    except Exception:
        _avisar_dados("Não foi possível acessar os dados agora; "
                      "mostrando a estrutura do app para conferir o "
                      "diagnóstico na seção Dados.")
        lancamentos = []
    for aviso in AVISOS_DADOS:
        st.warning(aviso)
    # Truncamento de leitura (teto de segurança) já vem declarado
    # em AVISOS_DADOS pelo paginador, com quantos ficaram de fora.
    categorias = listar_categorias()

    # Cabeçalho compacto fixo no topo (CSS .st-key-cabecalho_app):
    # ícone, título e controles rápidos sempre na sua área.
    with st.container(key="cabecalho_app"):
        with st.container(horizontal=True,
                          key="cabecalho_titulo"):
            _mostrar_icone(48)
            st.title("Minhas Despesas")
        with st.container(horizontal=True,
                          key="cabecalho_controles"):
            st.session_state.setdefault("ocultar_valores", False)
            st.toggle("Ocultar", key="ocultar_valores")
            if st.button("Atualizar", key="atualizar_dados"):
                with st.spinner("Atualizando dados..."):
                    invalidar_cache_dados()
                st.rerun()
    if st.session_state.get("flash"):
        mensagem_flash = st.session_state.pop("flash")
        st.success(mensagem_flash)
        st.toast(mensagem_flash)
    # Navegação principal: texto limpo, sem ícone técnico vazando.
    # Segmented control em pílulas, rolagem horizontal no celular
    # e seção ativa óbvia. Só a seção escolhida é renderizada.
    # No mobile, o CSS fixa esta navegação na base da tela.
    _aplicar_nav_pendente()
    _atual = st.session_state.get("navegacao_principal")
    if _atual in _MAPA_ABAS and _atual not in (
            "Início", "Lançamentos", "Análise", "Planejamento",
            "Mais"):
        _ir_para_aba(_atual)()
    # Sem default junto da chave: o valor inicial mora só no
    # Session State (default + Session State gerava aviso a
    # cada clique e comportamento imprevisível).
    st.session_state.setdefault("navegacao_principal", "Início")
    if st.session_state["navegacao_principal"] not in (
            "Início", "Lançamentos", "Análise", "Planejamento",
            "Mais"):
        st.session_state["navegacao_principal"] = "Início"
    with st.container(key="nav_principal"):
        secao = st.segmented_control(
            "Seções do aplicativo",
            ["Início", "Lançamentos", "Análise", "Planejamento",
             "Mais"],
            key="navegacao_principal",
            label_visibility="collapsed") or "Início"
    # Tela dedicada por aba: Ano/Mês, Atualizar e Pesquisa só na
    # Visão. Aba que usa período tem o seletor compacto dentro
    # dela (mesmas chaves: trocar de aba não perde o mês);
    # pesquisa mora em Lançamentos e na Visão.
    ano, mes = _ano_mes_atual()
    if secao == "Início":
        ano, mes = seletor_mes()
        frase_idade = _frase_idade_dados(idade_antes)
        if frase_idade:
            st.caption(frase_idade)
    elif secao in ("Análise", "Planejamento"):
        ano, mes = seletor_mes()
    lancamentos_completos = lancamentos
    if secao == "Início":
        aba_visao(lancamentos, ano, mes)
    elif secao == "Lançamentos":
        aba_lancamentos(lancamentos, categorias)
    elif secao == "Análise":
        aba_analise(lancamentos, ano, mes)
    elif secao == "Planejamento":
        st.session_state.setdefault("sub_planejamento", "Projeção")
        if st.session_state["sub_planejamento"] not in (
                "Projeção", "Metas", "Reservas"):
            st.session_state["sub_planejamento"] = "Projeção"
        sub = st.segmented_control(
            "Planejamento",
            ["Projeção", "Metas", "Reservas"],
            key="sub_planejamento",
            label_visibility="collapsed") or "Projeção"
        if sub == "Metas":
            aba_metas()
        elif sub == "Reservas":
            aba_reservas()
        else:
            secao_planejamento(lancamentos, ano, mes)
            if _painel_preguicoso(
                    "Limites, recorrentes e projeção anual",
                    "plan_orcamento"):
                aba_orcamento(lancamentos, categorias, ano, mes)
    else:  # Mais: lista de destinos, um conteúdo por vez
        sub = st.session_state.get("sub_mais")
        if sub not in ("Bancos", "Dívidas", "Dados",
                       "Diagnóstico"):
            for destino in ("Bancos", "Dívidas", "Dados",
                            "Diagnóstico"):
                if _linha_clicavel(
                        destino, "", "",
                        key=f"mais_ir_{destino}"):
                    st.session_state["sub_mais"] = destino
                    st.rerun()
            def _guardar_tema():
                escuro = bool(st.session_state.get(
                    "tema_escuro_toggle"))
                st.session_state["tema_escuro_pref"] = escuro
                st.session_state["_tema_do_cookie"] = True
                st.session_state["_cookie_tema_pendente"] = escuro
                gravar_tema_preferencia(escuro)
            st.toggle(
                "Escuro", key="tema_escuro_toggle",
                value=bool(st.session_state.get(
                    "tema_escuro_pref")),
                on_change=_guardar_tema)
            if senha_configurada() and st.button(
                    "Sair", key="logout"):
                _sair(revogar=True)
                registrar_auditoria("logout", "")
                st.rerun()
            return
        if st.button("‹ Mais", key="mais_voltar"):
            st.session_state["sub_mais"] = None
            st.rerun()
        if sub == "Dívidas":
            aba_dividas()
        elif sub == "Dados":
            aba_dados(lancamentos_completos)
        elif sub == "Diagnóstico":
            secao_diagnostico()
        else:
            aba_banco(lancamentos_completos)
        pass


if __name__ == "__main__":
    main()
