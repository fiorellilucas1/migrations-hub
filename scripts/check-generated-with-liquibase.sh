#!/usr/bin/env bash
# Prova que os arquivos gerados pelo hub rodam no Liquibase de verdade.
# Gera os casos de backend/tests/liquibase_cases.py, cria o banco descartável lb_proof no hub-db
# e roda update-sql, update, status (filtro de outro banco), rollback-count e confere o schema.
# Uso (com a stack de pé):  scripts/check-generated-with-liquibase.sh [args extras do docker compose]
#   ex.: scripts/check-generated-with-liquibase.sh -p hub-test --env-file /caminho/test.env
set -euo pipefail
cd "$(dirname "$0")/.."
C=(docker compose "$@")
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
chmod 755 "$work"  # o usuário do container do Liquibase precisa ler a pasta

fail() { echo "FALHOU: $*" >&2; exit 1; }
psql_db() { "${C[@]}" exec -T hub-db sh -c "psql -U \"\$POSTGRES_USER\" -d $1 -v ON_ERROR_STOP=1 -Atq"; }

echo "== gerando os casos"
"${C[@]}" exec -T hub-api python -m tests.liquibase_cases > "$work/files.json"
python3 -I - "$work" <<'EOF'
import json, os, sys
work = sys.argv[1]
files = json.load(open(f"{work}/files.json"))
for path, content in files:
    os.makedirs(os.path.dirname(f"{work}/{path}"), exist_ok=True)
    open(f"{work}/{path}", "w").write(content)
inc = "".join(f"  - include:\n      file: {p}\n      relativeToChangelogFile: true\n" for p, _ in files)
open(f"{work}/master.yaml", "w").write("databaseChangeLog:\n" + inc)
print(f"{len(files)} arquivos")
EOF
n=$(python3 -I -c "import json,sys; print(len(json.load(open(sys.argv[1]))))" "$work/files.json")

echo "== banco descartável lb_proof"
echo "DROP DATABASE IF EXISTS lb_proof; CREATE DATABASE lb_proof;" | psql_db '"$POSTGRES_DB"'
echo "CREATE SCHEMA iam; CREATE TABLE iam.member (id bigint PRIMARY KEY);" | psql_db lb_proof

lb() {
  "${C[@]}" run --rm -T -v "$work:/liquibase/proof:ro" \
    -e LIQUIBASE_SEARCH_PATH=/liquibase/proof -e LIQUIBASE_COMMAND_CHANGELOG_FILE=master.yaml \
    hub-migrate "$@" --url=jdbc:postgresql://hub-db:5432/lb_proof
}
labels="--label-filter=whitelabel or whitelabel-dev or clientea or clientea-dev"

echo "== update-sql";  lb update-sql "$labels" > "$work/updsql.log" 2>&1 || { cat "$work/updsql.log"; fail "update-sql"; }
echo "== update";      lb update "$labels"     > "$work/upd.log" 2>&1    || { cat "$work/upd.log"; fail "update"; }
ran=$(grep -c 'Running Changeset' "$work/upd.log" || true)
[ "$ran" = "$n" ] || fail "update aplicou $ran de $n changesets"

echo "== filtro de outro banco pula o changeset do clientea:dev"
lb status "--label-filter=whitelabel or whitelabel-dev or outro or outro-dev" > "$work/status.log" 2>&1 || fail "status"
grep -q 'is up to date' "$work/status.log" || { cat "$work/status.log"; fail "o filtro não pulou o clientea"; }

echo "== rollback-count $n"
lb rollback-count --count="$n" "$labels" > "$work/rb.log" 2>&1 || { cat "$work/rb.log"; fail "rollback"; }

left=$(echo "SELECT string_agg(table_name || '.' || column_name, ',' ORDER BY table_name, column_name)
             FROM information_schema.columns WHERE table_schema = 'iam';" | psql_db lb_proof)
funcs=$(echo "SELECT count(*) FROM pg_proc WHERE pronamespace = 'iam'::regnamespace;" | psql_db lb_proof)
seqs=$(echo "SELECT count(*) FROM pg_class WHERE relnamespace = 'iam'::regnamespace AND relkind = 'S';" | psql_db lb_proof)
[ "$left" = "member.id" ] && [ "$funcs" = "0" ] && [ "$seqs" = "0" ] || fail "schema depois do rollback: colunas=$left funções=$funcs sequências=$seqs"

echo "DROP DATABASE lb_proof;" | psql_db '"$POSTGRES_DB"'
echo "OK: $n changesets aplicados, filtrados por label e desfeitos"
