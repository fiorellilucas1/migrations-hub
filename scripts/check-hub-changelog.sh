#!/usr/bin/env bash
# Testa o changelog do próprio hub (db/changelog) num Postgres descartável próprio, separado do hub-db
# (o rollback do 0001 remove o papel hub_app, que é do cluster e está em uso pelo banco do hub):
# aplica do zero, desfaz tudo, confere que o schema sumiu, reaplica, roda de novo (não pode
# aplicar nada) e confere que editar um changeset já aplicado é recusado por checksum.
# Uso (com a stack de pé):  scripts/check-hub-changelog.sh [args extras do docker compose]
set -euo pipefail
cd "$(dirname "$0")/.."
C=(docker compose "$@")
work=$(mktemp -d)
pg="hub-changelog-pg-$$"
trap 'docker rm -f "$pg" >/dev/null 2>&1 || true; rm -rf "$work"' EXIT
chmod 755 "$work"

fail() { echo "FALHOU: $*" >&2; exit 1; }
DB=hub_changelog_test
pass=$(openssl rand -hex 16)
psql_db() { docker exec -i "$pg" psql -U postgres -d "$1" -v ON_ERROR_STOP=1 -Atq; }
lb() {  # $1 = pasta do changelog; resto = comando do Liquibase
  local dir=$1; shift
  "${C[@]}" run --rm -T --no-deps -v "$dir:/liquibase/check:ro" -e LIQUIBASE_SEARCH_PATH=/liquibase/check \
    -e LIQUIBASE_COMMAND_USERNAME=postgres -e LIQUIBASE_COMMAND_PASSWORD="$pass" \
    hub-migrate "$@" --url=jdbc:postgresql://$pg:5432/$DB
}
schemas() { echo "SELECT count(*) FROM pg_namespace WHERE nspname IN ('hub', 'auth', 'scope', 'flow', 'lint', 'drift', 'notify', 'local');" | psql_db $DB; }

cp -r db/changelog "$work/original"
chmod -R a+rX "$work"
n=$(grep -c '^--changeset' "$work"/original/changes/*.sql | awk -F: '{s+=$2} END {print s}')

echo "== Postgres descartável $pg"
net=$("${C[@]}" ps -q hub-db | xargs docker inspect -f '{{range $k, $v := .NetworkSettings.Networks}}{{$k}}{{end}}')
docker run -d --rm --name "$pg" --network "$net" -e POSTGRES_PASSWORD="$pass" -e POSTGRES_DB=$DB postgres:16 >/dev/null
for _ in $(seq 1 30); do docker exec "$pg" pg_isready -U postgres -d $DB -q 2>/dev/null && break; sleep 1; done

echo "== update do zero ($n changesets)"
lb "$work/original" update > "$work/u1.log" 2>&1 || { cat "$work/u1.log"; fail "update do zero"; }
[ "$(grep -c 'Running Changeset' "$work/u1.log")" = "$n" ] || fail "não aplicou os $n changesets"

echo "== update de novo não aplica nada"
lb "$work/original" update > "$work/u2.log" 2>&1 || fail "segundo update"
grep -q 'Run:  *0' "$work/u2.log" || { cat "$work/u2.log"; fail "segundo update aplicou algo"; }

echo "== rollback de tudo"
lb "$work/original" rollback-count --count="$n" > "$work/rb.log" 2>&1 || { cat "$work/rb.log"; fail "rollback"; }
[ "$(schemas)" = "0" ] || fail "sobrou schema do hub depois do rollback"
roles=$(echo "SELECT count(*) FROM pg_roles WHERE rolname = 'hub_app';" | psql_db $DB)
[ "$roles" = "0" ] || fail "papel hub_app continua depois do rollback"

echo "== reaplica depois do rollback"
lb "$work/original" update > "$work/u3.log" 2>&1 || { cat "$work/u3.log"; fail "reaplicar"; }
[ "$(schemas)" = "8" ] || fail "os 8 schemas do hub não voltaram"

echo "== editar changeset já aplicado é recusado"
cp -r "$work/original" "$work/edited"
sed -i 's/Usuários do hub\./Usuários do hub (editado)./' "$work/edited/changes/0001_initial_schema.sql"
grep -q '(editado)' "$work/edited/changes/0001_initial_schema.sql" || fail "não consegui editar o arquivo de teste"
chmod -R a+rX "$work"
if lb "$work/edited" update > "$work/u4.log" 2>&1; then fail "update aceitou changeset editado"; fi
grep -qiE 'check ?sum' "$work/u4.log" || { cat "$work/u4.log"; fail "a recusa não foi por checksum"; }

echo "OK: changelog do hub aplica do zero, desfaz, reaplica e recusa edição"
