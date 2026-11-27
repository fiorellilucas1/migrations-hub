# migrations-hub

Protótipo do hub de migrations. O hub cuida do processo: requisição, PR, checks, aprovação do DBA, versões e deploy em ondas. O motor que gera, aplica e registra as migrations nos bancos é o **Liquibase**; o **Atlas** é o backup.

## Banco do hub

O banco do hub roda em Docker (PostgreSQL 16) e as migrations dele são aplicadas pelo próprio Liquibase, o mesmo motor que o hub vai usar nos bancos dos clientes.

```bash
cp .env.example .env    # preencha HUB_DB_PASSWORD e HUB_SESSION_SECRET
docker compose up -d    # hub-db, hub-migrate (liquibase update) e hub-api
# dados fictícios de dev (usuários dev-ana e dba-bia, dois bancos de destino):
docker compose exec -T hub-db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1' < db/seed/dev_seed.sql
```

- `hub-db` escuta só em `127.0.0.1`, na porta `HUB_DB_PORT` (5440 por padrão).
- `hub-api` escuta só em `127.0.0.1`, na porta `HUB_API_PORT` (8000 por padrão). Em `HUB_AUTH_MODE=dev`, abrir `/api/v1/auth/github/login` entra direto como o usuário de `HUB_DEV_USER_GITHUB_ID`.
- `hub-migrate` roda `liquibase update` e termina. Para outros comandos: `docker compose run --rm hub-migrate status` (ou `history`, `update-sql`, `rollback-count --count=1`).
- O Dockerfile em `db/liquibase/` só adiciona o driver do Postgres, que a imagem oficial não traz.

**Mudanças no schema:** um arquivo novo em `db/changelog/changes/` (`0002_<slug>.sql`, `0003_...`), em SQL formatado do Liquibase, com `--rollback`, incluído no fim de [`db.changelog-master.yaml`](db/changelog/db.changelog-master.yaml). Arquivo já aplicado não se edita: o Liquibase recusa por checksum.

O schema inicial está em [`0001_initial_schema.sql`](db/changelog/changes/0001_initial_schema.sql): schema `hub`, 7 tabelas, a view `applied_migrations` e o papel `hub_app`.

| Tabela | Para que serve |
| --- | --- |
| `users` | Login com GitHub e papel (`dev` ou `dba`); só DBA pode ter `can_approve` |
| `target_databases` | Bancos de destino (cliente × ambiente) e onda do deploy |
| `requests` | Pedido do solicitante (modo guiado ou SQL), com o motivo da falha de geração |
| `migrations` | Uma linha por commit do PR; `version_number` e `scope` |
| `check_runs` | Checks do runner; também é a fila |
| `decisions` | Aprovações e reprovações, com motivo; só insert |
| `deployments` | Aplicar ou desfazer, banco a banco, com quem rodou |

## API

O contrato está em [`api/openapi.yaml`](api/openapi.yaml) (OpenAPI 3.1), escrito antes da implementação. Base `/api/v1`, JSON em snake_case, erros em `application/problem+json` (RFC 9457) e paginação por cursor. Login com GitHub (GitHub App) só para identificar a pessoa; a sessão é um cookie do próprio hub e nenhum token do GitHub é guardado.

A implementação fica em `backend/` (Python, FastAPI, psycopg 3 com SQL puro). Já existem: login de dev, `GET /me` e as rotas de requisições (criar, listar, detalhar e corrigir).

**Geração da migration** ([`backend/app/generation.py`](backend/app/generation.py)): função pura, que recebe a requisição e devolve o arquivo do changelog. O hub não guarda o arquivo: ele é recalculado quando preciso.
- Modo guiado: `create_table` e `add_column` viram YAML do Liquibase (`createTable` e `addColumn`, com rollback automático).
- Modo SQL: SQL formatado do Liquibase com `--rollback` vindo do `rollback_sql`. Ganha `runInTransaction:false` quando tem `CONCURRENTLY`, e `splitStatements:false` quando tem bloco `$$`.
- Erro de regra (nome ou tipo inválido, coluna repetida, rollback vazio) deixa a requisição em `generation_failed` com o motivo em `generation_error`. O solicitante corrige com `PATCH /requests/{id}`.

- O `default` de coluna aceita só literal (número, texto entre aspas, `true`, `false`, `null`) ou `now()`, `current_date`, `current_timestamp`, `localtimestamp` e `gen_random_uuid()`. O Liquibase põe o default no SQL sem escapar, então qualquer outra coisa é recusada.

**Testes**, contra um banco descartável com o seed aplicado:

```bash
docker compose exec -e HUB_COOKIE_SECURE=false hub-api pytest
scripts/check-generated-with-liquibase.sh   # roda os arquivos gerados no Liquibase: update, filtro por label e rollback
```

## Convenções

- **Nomes em inglês**, tabelas em snake_case e no plural.
- Constraints com nome explícito: `pk_`, `fk_<tabela>_<coluna>`, `uq_`, `ck_`, `ix_`.
- **Versão:** número global e sequencial, dado no merge. É o mesmo em todos os ambientes.
- **Escopo:** `core` (todos os clientes) ou `client:<nome>`.
- **Estado de cada banco:** é calculado (`hub.applied_migrations`), nunca gravado.
- Para o que o hub gera nos bancos dos clientes (o número da versão só existe no merge, por isso os nomes usam o id da requisição):
  - branch `migration/<request_id>-<slug>`;
  - arquivo `changelogs/<core|client-nome>/r<request_id>_<slug>.(yaml|sql)`;
  - changeset com `id` = `r<request_id>-<slug>`, `author` = login do GitHub de quem pediu e `labels` = `core` ou `client-<nome>`;
  - tag `v<number>`, aplicada no deploy (`liquibase tag`), não dentro do arquivo. Assim o arquivo não muda depois de aprovado.

## Links

- Decisões e modelo: página "Hub de migrations" no Notion
- [ERD do hub](https://claude.ai/artifact/3vCQ41hHZqZPpZkr8xM9SV) e [Fluxo do checker](https://claude.ai/artifact/KrxMG1Rgvtu2XZp1Ma9quW)
- Quadro: [Protótipo hub de migrations](https://trello.com/b/Yrs4tpc2/prototipo-hub-de-migrations)
