#!/usr/bin/env bash
# Roda todos os testes do hub numa stack descartável (banco limpo a cada execução) e derruba no fim.
#   1. pytest: geração, sessão, schema do banco, API (conferida contra o contrato), drift puro, com cobertura
#   2. changelog do hub: aplica do zero, desfaz, reaplica e recusa edição
#   3. arquivos gerados rodando no Liquibase
#   deployer: deploy com Liquibase nos bancos de destino fictícios (target-db)
#   agente local: cria, falha, continua, para e apaga um container de verdade no Docker desta máquina
#   4. front: tipos do contrato em dia, tsc e Vitest
#   5. lint do contrato (Redocly); pule com SKIP_LINT=1
# Todas as etapas rodam, mesmo se uma falhar; o resumo no fim diz quais passaram.
# Só usa Docker local e dados fictícios.
set -uo pipefail
cd "$(dirname "$0")/.."

work=$(mktemp -d)
# Os testes usam a baseline fictícia: uma pasta de baselines vazia, para não pegar dumps reais de db/seed/baselines.
mkdir -p "$work/baselines" && chmod 755 "$work" "$work/baselines"
project="hub-test-$$"
env_file="$work/test.env"
free_port() { python3 -I -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])'; }
cat > "$env_file" <<EOF
HUB_DB_NAME=hub
HUB_DB_USER=hub_owner
HUB_DB_PASSWORD=$(openssl rand -hex 16)
HUB_DB_PORT=$(free_port)
HUB_API_DB_PASSWORD=$(openssl rand -hex 16)
HUB_PUBLISHER_DB_PASSWORD=$(openssl rand -hex 16)
HUB_CHECKER_DB_PASSWORD=$(openssl rand -hex 16)
HUB_DEPLOYER_DB_PASSWORD=$(openssl rand -hex 16)
HUB_NOTIFIER_DB_PASSWORD=$(openssl rand -hex 16)
HUB_API_PORT=$(free_port)
HUB_SESSION_SECRET=$(openssl rand -hex 32)
HUB_AUTH_MODE=dev
HUB_DEV_USER_GITHUB_ID=1001
HUB_SEED_FILE=./db/seed/test_seed.sql
HUB_COOKIE_SECURE=false
HUB_CHECK_DB_PASSWORD=$(openssl rand -hex 16)
HUB_BASELINES_DIR=$work/baselines
HUB_SCALE_WAIT_SECONDS=2
HUB_SCALE_IDLE_SECONDS=5
HUB_TARGET_DB_PASSWORD=$(openssl rand -hex 16)
HUB_SECRETS_KEY=$(python3 -I -c 'import base64, os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())')
EOF
# O docker-compose.test.yaml põe o target-db (bancos de destino fictícios) e a conexão deles no deployer.
C=(docker compose -p "$project" -f docker-compose.yaml -f docker-compose.test.yaml --env-file "$env_file")
cleanup() { "${C[@]}" down -v --remove-orphans >/dev/null 2>&1; rm -rf "$work"; }
trap cleanup EXIT

declare -a results
run() {  # run "<nome>" comando...
  local name=$1; shift
  echo; echo "######## $name"
  if "$@"; then results+=("OK      $name"); else results+=("FALHOU  $name"); fi
}

echo "######## subindo a stack $project"
# Sem o hub-publisher, o hub-checker e o hub-deployer aqui: eles pegariam da fila o que os testes criam. Sobem na etapa própria.
if ! "${C[@]}" up -d --build hub-db hub-migrate hub-api check-db target-db > "$work/up.log" 2>&1; then
  cat "$work/up.log"; "${C[@]}" logs hub-migrate hub-seed 2>&1 | tail -40; exit 1
fi
if ! "${C[@]}" build hub-checker hub-deployer > "$work/build-checker.log" 2>&1; then cat "$work/build-checker.log"; exit 1; fi
"${C[@]}" wait hub-migrate >/dev/null 2>&1
if [ "$(docker inspect -f '{{.State.ExitCode}}' "$("${C[@]}" ps -aq hub-migrate)")" != "0" ]; then
  "${C[@]}" logs hub-migrate; echo "FALHOU: migrations do hub"; exit 1
fi

# O pytest prepara e limpa as tabelas, então entra como dono do banco, não com o usuário do serviço.
owner_url="postgresql://hub_owner:$(sed -n 's/^HUB_DB_PASSWORD=//p' "$env_file")@hub-db:5432/hub"

run "pytest (unitários, schema, API e contrato) com cobertura" \
  "${C[@]}" run --rm -T --no-deps -e HUB_DATABASE_URL="$owner_url" -v "$PWD/api:/spec:ro" -e HUB_OPENAPI=/spec/openapi.yaml \
  -e HUB_COOKIE_SECURE=false hub-api \
  pytest -q -p no:cacheprovider -W ignore::DeprecationWarning --cov=app --cov-report=term-missing
run "checker (Liquibase e Postgres dos checks de verdade) e volta de drift" \
  "${C[@]}" run --rm -T --no-deps -e HUB_DATABASE_URL="$owner_url" hub-checker pytest -q -p no:cacheprovider --cov=app.checker --cov=app.drift --cov=app.schema_catalog --cov-report=term-missing tests/test_checker_integration.py tests/test_checker_unit.py tests/test_drift_integration.py
run "deployer (Liquibase, bancos de destino de verdade e drift)" \
  "${C[@]}" run --rm -T --no-deps -e HUB_DATABASE_URL="$owner_url" hub-deployer pytest -q -p no:cacheprovider --cov=app.deployer --cov-report=term-missing tests/test_deployer_integration.py tests/test_deployer_unit.py tests/test_deployer_drift.py
publisher_e2e() {
  # Tira da fila o que os testes de antes deixaram: são dezenas de checks de ~4 s, que iam na frente e estouravam a espera.
  "${C[@]}" exec -T hub-db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -q -v ON_ERROR_STOP=1' <<'SQL' || return 1
DELETE FROM flow.check_runs WHERE status = 'queued';
UPDATE flow.requests SET status = 'rejected' WHERE status = 'awaiting_publish';
SQL
  "${C[@]}" up -d hub-publisher hub-checker > /dev/null 2>&1 || return 1
  local rid
  rid=$("${C[@]}" exec -T hub-db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atq -v ON_ERROR_STOP=1' <<'SQL'
INSERT INTO flow.requests (requester_id, title, mode, scope, input)
SELECT id, 'E2E do publisher', 'sql', 'clientea', '{"sql": "CREATE TABLE iam.e2e (id int);", "rollback_sql": "DROP TABLE iam.e2e;"}'
FROM auth.users WHERE github_id = 1001 RETURNING id;
SQL
)
  echo "requisição $rid em awaiting_publish; esperando o publisher publicar e o checker rodar os checks"
  for _ in $(seq 1 90); do
    status=$(echo "SELECT status || ' ' || coalesce(branch, '-') FROM flow.requests WHERE id = $rid" |
      "${C[@]}" exec -T hub-db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atq')
    case $status in awaiting_dba*) echo "publicada e checada: $status"; return 0;; esac
    sleep 1
  done
  "${C[@]}" logs hub-publisher hub-checker | tail -30; echo "a requisição não chegou a awaiting_dba: $status"; return 1
}
run "publisher e checker no compose (requisição de ponta a ponta até awaiting_dba)" publisher_e2e
scaling_e2e() {
  # Enche a fila de uma vez: o checker sobe extras, a fila anda sem erro do hub e as extras saem depois.
  local psql='psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atq -v ON_ERROR_STOP=1' n most=0 left
  "${C[@]}" exec -T hub-db sh -c "$psql" <<'SQL' || return 1
INSERT INTO flow.requests (requester_id, title, mode, scope, input)
SELECT id, 'E2E do scaling', 'sql', (ARRAY['clientea', 'whitelabel'])[1 + g % 2],
       jsonb_build_object('sql', format('CREATE TABLE iam.s%s (id int);', g), 'rollback_sql', format('DROP TABLE iam.s%s;', g))
FROM auth.users, generate_series(1, 16) g WHERE github_id = 1001;
SQL
  for _ in $(seq 1 180); do
    IFS='|' read -r n left <<< "$(echo "SELECT (SELECT count(*) FROM hub.process_heartbeats WHERE service = 'checker' AND seen_at > now() - interval '30 seconds'),
      (SELECT count(*) FROM flow.requests WHERE title = 'E2E do scaling' AND status <> 'awaiting_dba')" | "${C[@]}" exec -T hub-db sh -c "$psql")"
    [ "$n" -gt "$most" ] && most=$n && echo "$n checkers, $left requisições por checar"
    [ "$left" = 0 ] && [ "$n" = 1 ] && break
    sleep 1
  done
  echo "no pico, $most checkers; no fim, $n, com $left requisições por checar"
  [ "$most" = 4 ] && [ "$n" = 1 ] && [ "$left" = 0 ] && return 0
  "${C[@]}" logs hub-checker | tail -60; return 1
}
run "scaling do checker (fila cheia sobe extras, fila vazia desce)" scaling_e2e
run "changelog do hub no Liquibase" scripts/check-hub-changelog.sh -p "$project" -f docker-compose.yaml -f docker-compose.test.yaml --env-file "$env_file"
run "arquivos gerados no Liquibase" scripts/check-generated-with-liquibase.sh -p "$project" -f docker-compose.yaml -f docker-compose.test.yaml --env-file "$env_file"
seed_again() {
  # O dev_seed roda a cada `up`: tem que passar também depois de alguém mexer nos usuários dele pela Gestão.
  # Fica depois das outras etapas do banco porque troca os usuários de teste 1001 e 1002.
  local psql='psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -q -v ON_ERROR_STOP=1'
  "${C[@]}" exec -T hub-db sh -c "$psql" < db/seed/dev_seed.sql || return 1
  "${C[@]}" exec -T hub-db sh -c "$psql" <<'SQL' || return 1
UPDATE auth.users SET can_approve = true, can_self_approve = true WHERE github_id = 1004;
UPDATE auth.users SET role = 'dba', cargo = 'dba' WHERE github_id = 1008;
SQL
  "${C[@]}" exec -T hub-db sh -c "$psql" < db/seed/dev_seed.sql && echo "o seed passa de novo depois da Gestão"
}
run "seed de dev de novo, depois de mudanças na Gestão" seed_again
run "agente dos ambientes locais (Docker de verdade)" scripts/check-local-agent.sh -p "$project" -f docker-compose.yaml -f docker-compose.test.yaml --env-file "$env_file"
front() {
  # tsc + Vitest num container Node (não precisa de Node na máquina). Confere também se os tipos
  # gerados do contrato (web/src/api-types.ts) estão em dia com api/openapi.yaml.
  docker run --rm -v "$PWD:/repo" -w /repo/web -u "$(id -u):$(id -g)" -e npm_config_cache=/tmp/.npm \
    -e NPM_CONFIG_UPDATE_NOTIFIER=false node:22-alpine sh -c '
      set -e
      [ -d node_modules ] || npm ci --no-audit --no-fund
      npx openapi-typescript ../api/openapi.yaml -o /tmp/api-types.ts >/dev/null
      if ! cmp -s /tmp/api-types.ts src/api-types.ts; then
        echo "web/src/api-types.ts desatualizado: rode npm run types em web/"; exit 1
      fi
      npm run check'
}
run "front (tipos do contrato, tsc e Vitest)" front
if [ "${SKIP_LINT:-0}" = "1" ]; then
  results+=("PULADO  lint do contrato (SKIP_LINT=1)")
else
  run "lint do contrato" npx --yes @redocly/cli@1.25.0 lint api/openapi.yaml
fi

echo; echo "######## resumo"
printf '%s\n' "${results[@]}"
! printf '%s\n' "${results[@]}" | grep -q '^FALHOU'
