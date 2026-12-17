#!/usr/bin/env bash
# instalar.sh — verifica a instalação da Tokvia e diz OK/erro em pt-BR.
# Uso: ./instalar.sh            (verifica tudo, incluindo testes)
#      ./instalar.sh --sem-testes
set -uo pipefail

cd "$(dirname "$0")"

if ! command -v python3 >/dev/null 2>&1; then
  echo "ERRO: python3 não encontrado."
  echo "No Kali/Debian: sudo apt update && sudo apt install -y python3"
  exit 2
fi

echo "Python encontrado: $(python3 --version)"
mkdir -p dados
exec python3 tokvia.py instalar "$@"
