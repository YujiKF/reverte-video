#!/usr/bin/env bash
# Duplo clique no Finder (macOS): só chama o iniciar.sh a partir da pasta deste arquivo.
cd "$(dirname "$0")" || exit 1
./iniciar.sh "$@"
status=$?
if [ "$status" -ne 0 ]; then
    echo
    read -r -p "Pressione Enter para fechar..." _
fi
exit "$status"
