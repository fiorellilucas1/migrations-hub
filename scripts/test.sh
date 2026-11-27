#!/usr/bin/env bash
# Roda todos os testes do hub numa stack descartável (banco limpo a cada execução) e derruba no fim.
#   1. pytest: geração, sessão, schema do banco, API (conferida contra o contrato), com cobertura
#   2. changelog do hub: aplica do zero, desfaz, reaplica e recusa edição
#   3. arquivos gerados rodando no Liquibase
#   4. lint do contrato (Redocly); pule com SKIP_LINT=1
# Todas as etapas rodam, mesmo se uma falhar; o resumo no fim diz quais passaram.
# Só usa Docker local e dados fictícios.
set -uo pipefail
cd "$(dirname "$0")/.."

work=$(mktemp -d)
project="hub-test-$$"
env_file="$work/test.env"
free_port() { python3 -I -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])'; }
cat > "$env_file" <<EOF
HUB_DB_NAME=hub
HUB_DB_USER=hub_owner
HUB_DB_PASSWORD=$(openssl rand -hex 16)
HUB_DB_PORT=$(free_port)
HUB_API_PORT=$(free_port)
HUB_SESSION_SECRET=$(openssl rand -hex 32)
HUB_AUTH_MODE=dev
HUB_DEV_USER_GITHUB_ID=1001
HUB_COOKIE_SECURE=false
EOF
C=(docker compose -p "$project" --env-file "$env_file")
cleanup() { "${C[@]}" down -v --remove-orphans >/dev/null 2>&1; rm -rf "$work"; }
trap cleanup EXIT

declare -a results
run() {  # run "<nome>" comando...
  local name=$1; shift
  echo; echo "######## $name"
  if "$@"; then results+=("OK      $name"); else results+=("FALHOU  $name"); fi
}

echo "######## subindo a stack $project"
if ! "${C[@]}" up -d --build > "$work/up.log" 2>&1; then cat "$work/up.log"; exit 1; fi
"${C[@]}" wait hub-migrate >/dev/null 2>&1
if [ "$(docker inspect -f '{{.State.ExitCode}}' "$("${C[@]}" ps -aq hub-migrate)")" != "0" ]; then
  "${C[@]}" logs hub-migrate; echo "FALHOU: migrations do hub"; exit 1
fi
"${C[@]}" exec -T hub-db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 -q' < db/seed/dev_seed.sql || exit 1

run "pytest (unitários, schema, API e contrato) com cobertura" \
  "${C[@]}" run --rm -T --no-deps -v "$PWD/api:/spec:ro" -e HUB_OPENAPI=/spec/openapi.yaml \
  -e HUB_COOKIE_SECURE=false hub-api \
  pytest -q -p no:cacheprovider -W ignore::DeprecationWarning --cov=app --cov-report=term-missing
run "changelog do hub no Liquibase" scripts/check-hub-changelog.sh -p "$project" --env-file "$env_file"
run "arquivos gerados no Liquibase" scripts/check-generated-with-liquibase.sh -p "$project" --env-file "$env_file"
if [ "${SKIP_LINT:-0}" = "1" ]; then
  results+=("PULADO  lint do contrato (SKIP_LINT=1)")
else
  run "lint do contrato" npx --yes @redocly/cli@1.25.0 lint api/openapi.yaml
fi

echo; echo "######## resumo"
printf '%s\n' "${results[@]}"
! printf '%s\n' "${results[@]}" | grep -q '^FALHOU'
