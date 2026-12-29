# -*- coding: utf-8 -*-
"""Gera o JWT do papel restrito app_despesas (menor privilégio).

Pré-requisito: executar docs/supabase-menor-privilegio.sql no SQL Editor
do Supabase. Depois, no seu computador:

    python gerar_jwt_supabase.py

Ele pede o JWT secret do projeto (Supabase > Settings > API > JWT
Settings) sem mostrar na tela e imprime o token para o secret
SUPABASE_JWT do Streamlit. Com ele, SUPABASE_KEY passa a ser a chave
publishable/anon e a chave secreta ampla (service_role/sb_secret)
pode sair dos secrets do app.

O token vale 90 dias por padrão; gere outro antes de vencer
(credencial de vida curta, rotação programada). Quem tem
este token só alcança as tabelas do app, via políticas RLS do papel
app_despesas — sem DDL e sem acesso ao resto do projeto.
Só biblioteca padrão; o JWT secret não sai da sua máquina.
"""

import base64
import getpass
import hashlib
import hmac
import json
import sys
import time


def _b64url(dados):
    return base64.urlsafe_b64encode(dados).rstrip(b"=").decode("ascii")


def gerar_jwt(jwt_secret, papel="app_despesas", validade_dias=90):
    agora = int(time.time())
    cabecalho = {"alg": "HS256", "typ": "JWT"}
    corpo = {"role": papel, "aud": "authenticated",
             "iat": agora, "exp": agora + validade_dias * 86400}
    entrada = ".".join([
        _b64url(json.dumps(cabecalho, separators=(",", ":")).encode()),
        _b64url(json.dumps(corpo, separators=(",", ":")).encode()),
    ])
    assinatura = hmac.new(jwt_secret.encode("utf-8"),
                          entrada.encode("ascii"),
                          hashlib.sha256).digest()
    return entrada + "." + _b64url(assinatura)


def main():
    segredo = getpass.getpass(
        "JWT secret do projeto Supabase (não aparece na tela): ")
    if len(segredo) < 20:
        print("JWT secret parece curto demais; confira em Settings > "
              "API > JWT Settings.", file=sys.stderr)
        return 1
    print("\nCole nos secrets do Streamlit (Settings > Secrets):\n")
    print(f'SUPABASE_JWT = "{gerar_jwt(segredo)}"')
    print('SUPABASE_KEY = "<chave publishable/anon do projeto>"')
    print("\nDepois: salve, abra o app e confirme que lançamentos e "
          "dívidas carregam. Só então remova a chave secreta ampla "
          "dos secrets. Se algo falhar, volte a chave antiga e "
          "apague SUPABASE_JWT.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
