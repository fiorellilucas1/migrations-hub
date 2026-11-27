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

**Publicação no Git** ([`backend/app/worker.py`](backend/app/worker.py), serviço `hub-worker`): um worker pega as requisições em `generating` (fila com `FOR UPDATE SKIP LOCKED`) e, numa transação:
1. gera o arquivo;
2. faz branch `migration/<id>-<slug>`, que fica fixa por requisição;
3. faz o commit, com a pessoa como autora e `hub[bot]` como committer;
4. abre o PR;
5. grava a linha em `migrations` com o SHA real;
6. cria um `check_run` em `queued`;
7. passa a requisição para `checking`.

- **Se o Git falhar:** a requisição continua em `generating`, com o erro em `publish_error`, e vai para o fim da fila. Publicar de novo o mesmo conteúdo não cria commit, então a nova tentativa não duplica nada.
- **Providers** ([`backend/app/git/`](backend/app/git/)): interface `GitProvider`. Por enquanto só existe o `local`, um repositório bare no volume `hub-git` em que o "PR" é a branch (`pr_url = local:<branch>`). O GitHub App entra quando o app for criado.
- **Sem changelog mestre:** o repositório de changelogs não tem arquivo mestre, e cada PR só adiciona o arquivo da sua migration. A ordem de aplicação é a do `version_number` do hub: quem aplica (runner e deploy) monta na hora um changelog com a `main` nessa ordem. Isso evita conflito entre PRs abertos ao mesmo tempo.

**Runner de checks** ([`backend/app/runner/`](backend/app/runner/), serviço `hub-runner`): pega os `check_runs` em `queued` e segue o [Fluxo do checker](https://claude.ai/artifact/KrxMG1Rgvtu2XZp1Ma9quW).
1. **Preparar:** cria um banco `run_<id>` no `check-db`, que é um Postgres só dos checks numa rede própria, a partir de um modelo com a baseline. Depois aplica a `main` (migrations mergeadas, na ordem do `version_number`) com o filtro `core` ou `core or client-x` e tira a foto do schema.
2. **Dry-run:** roda `update-sql`.
3. **Lint:** aplica as regras próprias de [`lint.py`](backend/app/runner/lint.py).
4. **Aplicar.**
5. **Desfazer:** o schema tem que voltar igual. A ordem das colunas não conta.
6. **Reaplicar.**
7. **Fechar:** apaga o banco e grava o resultado.

Todos os passos rodam, e um passo que depende de outro que falhou fica `skipped`. O resultado muda o estado da requisição:
- `failed`: decisão automática `rejected` e requisição `rejected`;
- `succeeded`: `awaiting_dba`;
- `error`: problema do hub, sem decisão.

O runner não tem acesso ao Docker nem a credencial de banco real.

| Regra de lint | Nível |
| --- | --- |
| `ADD COLUMN ... NOT NULL` sem `DEFAULT` | erro (reprova) |
| `DROP TABLE`, `DROP COLUMN`, `TRUNCATE`, `DROP SCHEMA` | aviso (irreversível) |
| `CREATE INDEX` sem `CONCURRENTLY` | aviso |
| `ALTER COLUMN ... TYPE` | aviso |
| `FOREIGN KEY` sem `NOT VALID` | aviso |

**Baseline dos checks:** por padrão é a fictícia [`db/seed/baseline_dev.sql`](db/seed/baseline_dev.sql). Para testar com um dump só de schema (`pg_dump -Fc --schema-only`), aponte `HUB_BASELINE_FILE` no `.env`; o arquivo nunca vai para o repositório. Ela é restaurada uma vez num banco modelo, e cada check só copia o modelo. Com um schema de 782 tabelas, a primeira restauração levou cerca de 14 s e cada check seguinte prepara em cerca de 1 s.

**Revisão do DBA** ([`backend/app/routes/review.py`](backend/app/routes/review.py)):
- `GET /review-queue` lista as requisições em `awaiting_dba` cujo commit mais recente passou no último check e ainda não tem decisão de DBA. Mostra o SQL e os avisos do lint.
- `POST /migrations/{id}/decisions` aprova ou reprova, sempre com motivo. Só DBA com `can_approve`, e quem pediu não aprova a própria requisição (reprovar pode). Com aviso de operação irreversível, aprovar exige `acknowledge_irreversible: true`.
- A decisão fica presa ao commit. Se o solicitante corrigir (`PATCH`, aceito em `generation_failed`, `rejected`, `awaiting_dba` e `approved`), o worker faz um commit novo, e a aprovação antiga deixa de valer.
- `POST /migrations/{id}/check-runs` é o "testar agora": roda o mesmo fluxo do zero. Se o commit é o mais recente e não tem decisão de DBA, a requisição volta para `checking`.
- **Correção que não muda nada:** se a correção gera o mesmo conteúdo, não há commit novo. Vale a decisão que esse commit já tem, ou o check roda de novo se ainda não houver decisão.

- O `default` de coluna aceita só literal (número, texto entre aspas, `true`, `false`, `null`) ou `now()`, `current_date`, `current_timestamp`, `localtimestamp` e `gen_random_uuid()`. O Liquibase põe o default no SQL sem escapar, então qualquer outra coisa é recusada.

## Testes

Um comando roda tudo numa stack descartável e derruba no fim. Cada execução começa com o banco limpo, usa só dados fictícios e um `.env` próprio gerado na hora, então não mexe no seu `.env` nem no banco de dev.

```bash
scripts/test.sh              # tudo, inclusive o lint do contrato (npx @redocly/cli)
SKIP_LINT=1 scripts/test.sh  # sem o lint
```

| Etapa | O que confere |
| --- | --- |
| `pytest` (`backend/tests/`) | **Revisão** (`test_review.py`): fila, quem pode decidir, autoaprovação, confirmação de irreversível, commit antigo, "testar agora" e correção por status. **Git local** (`test_git_local.py`): branch, autor e committer, idempotência, correção na mesma branch, troca de caminho. **Worker** (`test_worker.py`): publicação, falha do Git e nova tentativa, repetição sem duplicar, correção. **Geração** (`test_generation.py`): YAML e SQL gerados, validações, injeção no default. **Sessão** (`test_auth.py`): cookie adulterado ou expirado. **Schema do banco** (`test_db_schema.py`): cada CHECK, FK e UNIQUE pelo nome da constraint, o "só insert" de `decisions` como `hub_app` e a view `applied_migrations`. **API** (`test_api.py`): todas as rotas implementadas, e **toda resposta é conferida contra o `openapi.yaml`** (`contract.py`). Status não documentado ou corpo fora do schema faz o teste falhar. Sai com relatório de cobertura. |
| runner | Dentro do container do runner, com Liquibase e `check-db` de verdade: migration boa, `NOT NULL` sem default, SQL inválido, rollback que não desfaz, `DROP COLUMN` com aviso, `CONCURRENTLY`, escopo de cliente, baseline ausente (`error`) e commit antigo. |
| worker e runner no compose | Sobe o `hub-worker` e o `hub-runner` e confere que uma requisição sai de `generating` e chega a `awaiting_dba`. |
| `scripts/check-hub-changelog.sh` | O changelog do hub, num Postgres separado: aplica do zero, roda de novo sem aplicar nada, desfaz tudo (schema e papel somem), reaplica e recusa um changeset editado por checksum. |
| `scripts/check-generated-with-liquibase.sh` | Os arquivos que o hub gera rodam no Liquibase: `update-sql`, `update`, filtro por label de cliente, `rollback-count` e o schema de volta ao inicial. |
| lint | `@redocly/cli lint` no contrato, com as regras de `redocly.yaml`. |

Todas as etapas rodam mesmo se uma falhar, e o resumo no fim mostra quais passaram. Regra do projeto: código novo entra com teste, e card só vai para Feito com testes e um report.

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
