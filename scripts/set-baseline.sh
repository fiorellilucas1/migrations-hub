#!/usr/bin/env bash
# Registra ou troca a baseline (versão 0) de um escopo: grava baselines/<escopo>.sql na main do repositório de
# changelogs e registra o commit no hub. O runner refaz o estado do escopo em seguida.
#   scripts/set-baseline.sh <whitelabel|client:nome> <arquivo.sql|arquivo.dump>
# O arquivo é um dump só de schema. Se vier no formato custom (.dump), converte para SQL puro antes, com o
# pg_restore de um container postgres:16 (nada conecta em banco nenhum: só lê o arquivo).
set -euo pipefail
cd "$(dirname "$0")/.."

scope=${1:-}; file=${2:-}
if [[ ! $scope =~ ^(whitelabel|client:[a-z0-9_-]+)$ ]] || [[ ! -f $file ]]; then
  echo "uso: $0 <whitelabel|client:nome> <arquivo.sql|arquivo.dump>" >&2
  exit 2
fi

if [[ $(head -c 5 "$file") == PGDMP ]]; then
  echo "formato custom: convertendo para SQL puro"
  sql() { docker run --rm -i postgres:16 pg_restore --schema-only --no-owner --no-privileges -f - < "$file"; }
else
  sql() { cat "$file"; }
fi
sql | docker compose exec -T hub-api python -m app.baselines "$scope" -
