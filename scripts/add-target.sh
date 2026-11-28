#!/usr/bin/env bash
# Cadastra um banco de destino no hub e diz o que falta no targets.env.
#   scripts/add-target.sh <client> <ambiente> [onda]
#   ex.: scripts/add-target.sh poc dev
# O banco do hub guarda só o nome do secret (connection_ref = secret/<client>-<ambiente>); host, porta,
# usuário e senha ficam no targets.env, que não vai para o Git. Este script não lê valores do targets.env:
# só confere se cada variável já tem uma linha nele.
set -euo pipefail
cd "$(dirname "$0")/.."

client=${1:-}; env=${2:-}; wave=${3:-1}
if [[ ! $client =~ ^[a-z0-9_-]+$ ]] || [[ ! $env =~ ^(dev|stg|prod)$ ]] || [[ ! $wave =~ ^[1-9][0-9]*$ ]]; then
  echo "uso: $0 <client: a-z 0-9 _ -> <ambiente: dev|stg|prod> [onda >= 1]" >&2
  exit 2
fi
ref="secret/$client-$env"

id=$(docker compose exec -T hub-db sh -c \
  "psql -U \"\$POSTGRES_USER\" -d \"\$POSTGRES_DB\" -Atq -v ON_ERROR_STOP=1 -v client='$client' -v env='$env' -v wave='$wave' -v ref='$ref'" <<'SQL'
INSERT INTO hub.target_databases (client, environment, wave, connection_ref)
VALUES (:'client', :'env', :'wave'::smallint, :'ref')
ON CONFLICT (client, environment) DO NOTHING;
SELECT id FROM hub.target_databases WHERE client = :'client' AND environment = :'env';
SQL
)
echo "banco de destino $client/$env: id $id, connection_ref $ref"

prefix="HUB_TARGET_$(echo "$client-$env" | tr 'a-z-' 'A-Z_')_"
missing=()
for k in HOST PORT DATABASE USER PASSWORD; do
  grep -q "^${prefix}${k}=." targets.env 2>/dev/null || missing+=("${prefix}${k}")
done
if ((${#missing[@]})); then
  echo
  echo "Falta no targets.env (copie de targets.env.example se ainda não existe):"
  printf '  %s=\n' "${missing[@]}"
  echo "  (banco na sua máquina ou em outro compose: HOST=host.docker.internal e a porta publicada no host)"
fi
echo
echo "Confira se o host:porta dele está em HUB_TARGET_ALLOWED no targets.env, e depois:"
echo "  docker compose up -d hub-deployer"
