#!/usr/bin/env bash
# Tokvia — sobe o Ollama (se estiver instalado e parado) e o painel Tokvia.
set -e
cd "$(dirname "$0")"
OLLAMA_BIN=""
for c in "$HOME/.local/bin/ollama" "$HOME/bin/ollama" "$(command -v ollama || true)"; do
  if [ -n "$c" ] && [ -x "$c" ]; then OLLAMA_BIN="$c"; break; fi
done
if [ -n "$OLLAMA_BIN" ]; then
  if curl -fs http://localhost:11434/ >/dev/null 2>&1; then
    echo "Ollama já está rodando em http://localhost:11434"
  else
    echo "Subindo Ollama..."
    nohup "$OLLAMA_BIN" serve > ollama.log 2>&1 &
    sleep 3
  fi
else
  echo "Ollama não encontrado (opcional): o painel abre mesmo assim."
  echo "Para medir modelo real, instale o Ollama ou use vLLM/llama.cpp."
fi
echo "Painel Tokvia: http://127.0.0.1:8765"
exec python3 server.py
