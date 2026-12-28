#!/usr/bin/env bash
# Registra ou troca a baseline (versão 0) de um escopo: grava baselines/<escopo>.sql na main do repositório de
# changelogs e registra o commit no hub. O checker refaz o estado do escopo em seguida.
#   scripts/set-baseline.sh <whitelabel|client:nome> <arquivo.sql|arquivo.dump>
# O arquivo é um dump só de schema. Se vier no formato custom (.dump), converte para SQL puro antes, com o
# pg_restore do container do checker, a mesma versão do psql que restaura a baseline nos checks (só lê o arquivo,
# não conecta em banco nenhum).
set -euo pipefail
cd "$(dirname "$0")/.."

scope=${1:-}; file=${2:-}
if [[ ! $scope =~ ^(whitelabel|client:[a-z0-9_-]+)$ ]] || [[ ! -f $file ]]; then
  echo "uso: $0 <whitelabel|client:nome> <arquivo.sql|arquivo.dump>" >&2
  exit 2
fi

if [[ $(head -c 5 "$file") == PGDMP ]]; then
  echo "formato custom: convertendo para SQL puro"
  sql() { docker compose exec -T hub-checker pg_restore --schema-only --no-owner --no-privileges -f - < "$file"; }
else
  sql() { cat "$file"; }
fi
sql | docker compose exec -T hub-api python -m app.baselines "$scope" -
