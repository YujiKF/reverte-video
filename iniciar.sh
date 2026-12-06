#!/usr/bin/env bash
# Lançador do reverte-video (Linux/macOS): prepara tudo na primeira vez e depois só roda.
# Argumentos extras são repassados ao app.py (ex.: ./iniciar.sh --no-browser --port 9000).
set -u
cd "$(dirname "$0")" || exit 1

VENV=".venv"
STAMP="$VENV/requirements.instalado.txt"

# 1) Python 3.10+
PYTHON=""
for candidate in python3 python; do
    if command -v "$candidate" >/dev/null 2>&1 &&
        "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 10))' >/dev/null 2>&1; then
        PYTHON="$candidate"
        break
    fi
done
if [ -z "$PYTHON" ] && [ ! -x "$VENV/bin/python" ]; then
    echo
    echo "Não encontrei o Python 3.10 ou mais novo."
    echo "Instale em https://www.python.org/downloads/ (ou: sudo apt install python3 python3-venv)"
    echo "e rode este arquivo de novo."
    exit 1
fi

# 2) Ambiente virtual (só na primeira vez)
if [ ! -x "$VENV/bin/python" ]; then
    echo "Primeira execução: criando o ambiente (.venv)..."
    rm -rf "$VENV"
    if ! "$PYTHON" -m venv "$VENV" >/dev/null 2>&1; then
        rm -rf "$VENV"
        echo
        echo "Não consegui criar o ambiente virtual do Python."
        echo "No Debian/Ubuntu, instale o módulo que falta e tente de novo:"
        echo "    sudo apt install python3-venv"
        exit 1
    fi
fi

# 3) Dependências (só na primeira vez ou quando requirements.txt mudar)
if ! cmp -s requirements.txt "$STAMP"; then
    echo "Instalando dependências (pode levar um minuto)..."
    if ! "$VENV/bin/python" -m pip install --disable-pip-version-check -q -r requirements.txt; then
        echo
        echo "Não consegui instalar as dependências. Verifique sua conexão com a internet"
        echo "e rode este arquivo de novo."
        exit 1
    fi
    cp requirements.txt "$STAMP"
fi

# 4) Roda o app
exec "$VENV/bin/python" app.py "$@"
