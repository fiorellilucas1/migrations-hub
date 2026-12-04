#!/bin/sh
# Bancos de destino fictícios só dos testes (docker-compose.test.yaml). Roda uma vez, quando o volume do target-db é criado.
# Cada banco começa com a mesma baseline fictícia dos checks. Nada aqui aponta para banco real.
set -eu
for db in clientea_dev clientea_prod; do
  psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d postgres -q -c "CREATE DATABASE $db"
  psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$db" -q -f /baseline/baseline.sql
done
