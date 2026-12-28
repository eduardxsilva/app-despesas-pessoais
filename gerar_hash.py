# -*- coding: utf-8 -*-
"""Gera o hash da senha do app para o secret APP_PASSWORD_HASH.

Uso (no seu computador, nunca no chat):
    python gerar_hash.py

Ele pede a senha sem mostrar na tela e imprime a linha pronta para
colar nos secrets do Streamlit. Depois de salvar o hash e confirmar
que o app aceita a senha, apague o secret APP_PASSWORD antigo.

Formato: pbkdf2-sha256$iteracoes$salt_base64$hash_base64
PBKDF2-HMAC-SHA256, 600 mil iterações (recomendação OWASP atual).
Só biblioteca padrão; a senha não sai da sua máquina.
"""

import base64
import getpass
import hashlib
import os
import sys

ITERACOES = 600_000


def gerar_hash(senha, iteracoes=ITERACOES):
    salt = os.urandom(16)
    derivado = hashlib.pbkdf2_hmac("sha256", senha.encode("utf-8"),
                                   salt, iteracoes)
    return "pbkdf2-sha256${}${}${}".format(
        iteracoes,
        base64.b64encode(salt).decode("ascii"),
        base64.b64encode(derivado).decode("ascii"))


def main():
    senha = getpass.getpass("Nova senha do app (16+ caracteres): ")
    if len(senha) < 16:
        print("Senha curta demais: use 16 ou mais caracteres, única "
              "para este app.", file=sys.stderr)
        return 1
    if getpass.getpass("Repita a senha: ") != senha:
        print("As senhas não conferem.", file=sys.stderr)
        return 1
    print("\nCole nos secrets do Streamlit (Settings > Secrets):\n")
    print(f'APP_PASSWORD_HASH = "{gerar_hash(senha)}"')
    print("\nDepois: salve, confirme que o app aceita a senha e apague "
          "o secret APP_PASSWORD antigo, se existir.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
