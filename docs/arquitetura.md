# Arquitetura

O hub cuida do **processo** de uma migration: a requisição, a geração do arquivo, o PR, os checks, a aprovação do DBA e, mais adiante, as versões e o deploy em ondas. Quem gera o SQL, aplica e registra no banco é o **motor**, o [Liquibase](https://www.liquibase.com/) 5 Community.

## Componentes

Tudo roda em Docker, pelo [`docker-compose.yaml`](../docker-compose.yaml).

![Componentes do hub: serviços, bancos e filas](img/componentes.svg)

| Serviço | O que faz | Imagem |
| --- | --- | --- |
| `hub-db` | Banco do próprio hub (schema `hub`). Escuta só em `127.0.0.1:${HUB_DB_PORT}`. | `postgres:16` |
| `hub-migrate` | Aplica as migrations do próprio hub (`db/changelog`) com `liquibase update` e termina. Os outros serviços só sobem depois dele. | `db/liquibase/Dockerfile` (Liquibase 5.0.4 + driver do Postgres) |
| `hub-web` | Front (React). O nginx serve o build e repassa `/api` para a `hub-api`, então front e API ficam no mesmo endereço. Escuta só em `127.0.0.1:${HUB_WEB_PORT}`. | `web/Dockerfile` |
| `hub-api` | API HTTP usada pelo front e por quem testa. Escuta só em `127.0.0.1:${HUB_API_PORT}`. | `backend/Dockerfile` |
| `hub-worker` | Publica no Git as requisições geradas: branch, commit e PR. | `backend/Dockerfile` |
| `hub-runner` | Roda os checks de cada commit (dry-run, lint, aplicar, desfazer, reaplicar). | `backend/runner.Dockerfile` (Liquibase + Python + cliente do Postgres) |
| `check-db` | Postgres só dos checks. Cada check cria um banco `run_<id>` e apaga no fim. Fica na rede interna `checks`, que o `hub-db` não enxerga. | `${HUB_CHECK_PG_IMAGE}` (padrão `postgres:16`) |

**Redes:**
- `default`: todos os serviços menos o `check-db`. Só o `hub-api` (`8000`) e o `hub-db` (`HUB_DB_PORT`) são expostos na máquina, e só em `127.0.0.1`.
- `checks` (`internal: true`, sem saída): o `check-db` e o `hub-runner`. O runner é o único serviço nas duas redes.

**Volumes e arquivos montados:**
- `hub-db-data`: os dados do banco do hub.
- `hub-git`: o repositório de changelogs (bare). O worker (branches) e a API (merge na `main`) escrevem nele (`rw`); o runner só lê (`ro`).
- `db/changelog` (pasta do host): as migrations do próprio hub, só leitura no `hub-migrate`.
- Baseline (`HUB_BASELINE_FILE`, arquivo do host): só leitura no `hub-runner`.

## Ciclo de vida de uma requisição

![Ciclo de vida de uma requisição: status e transições](img/ciclo-requisicao.svg)

| Status | Significado | Quem tira a requisição daqui |
| --- | --- | --- |
| `awaiting_publish` | Arquivo gerado, esperando o worker publicar no Git | worker |
| `generation_failed` | A requisição quebra uma regra; o motivo está em `generation_error` | solicitante (`PATCH`) |
| `awaiting_checks` | Commit publicado; check na fila | runner (ao pegar o check) |
| `checking` | O runner está rodando o check | runner (ao terminar) |
| `awaiting_dba` | Checks passaram; está na fila do DBA | DBA, ou o solicitante corrigindo |
| `rejected` | Reprovada pelo runner (decisão automática) ou pelo DBA | solicitante (`PATCH`) |
| `approved` | Aprovada pelo DBA | DBA (merge), ou o solicitante corrigindo |
| `merged` | Mergeada: tem número de versão e está na `main` | — |

**A decisão fica presa ao commit.** Cada correção gera um commit novo (uma linha nova em `migrations`), e uma aprovação antiga não vale para ele.

## Filas

Não há fila externa. As filas são tabelas lidas com `SELECT ... FOR UPDATE SKIP LOCKED`, então dois processos nunca pegam o mesmo item.

| Fila | Item | Consumidor |
| --- | --- | --- |
| Publicação | `requests` com `status = 'awaiting_publish'`, a mais antiga primeiro | `hub-worker` |
| Checks | `check_runs` com `status = 'queued'` | `hub-runner` |

Os dois consultam a fila a cada 2 s (`HUB_WORKER_POLL_SECONDS`).

## Geração do arquivo

[`backend/app/generation.py`](../backend/app/generation.py) é uma função pura: recebe a requisição e devolve o caminho e o conteúdo do arquivo do changelog. O hub não guarda o arquivo gerado. Ele é recalculado quando é preciso (no detalhe da requisição e na publicação).

| Modo | Entrada | Saída |
| --- | --- | --- |
| `guided` | `create_table` e `add_column`, com tabela no formato `schema.tabela`, colunas, tipo, `nullable`, `default` e `primary_key` | YAML do Liquibase (`createTable`/`addColumn`, com rollback automático) |
| `sql` | `sql` e `rollback_sql` (obrigatório) | SQL formatado do Liquibase com `--rollback`. Ganha `runInTransaction:false` quando tem `CONCURRENTLY` e `splitStatements:false` quando tem bloco `$$`. |

**Título:** precisa ter ao menos uma letra ou número, porque é dele que sai o slug do arquivo e da branch. Sem isso, o `POST` e o `PATCH` respondem 400 e nada é gravado.

**Validações** (todas as falhas aparecem juntas em `generation_error`):
- nome de tabela e de coluna em minúsculas;
- tipo de dado, que não aceita `;` nem SQL extra;
- coluna repetida;
- `rollback_sql` vazio;
- diretivas do Liquibase coladas no SQL;
- `default`, que só aceita literal (número, `'texto'`, `true`, `false`, `null`) ou `now()`, `current_date`, `current_timestamp`, `localtimestamp` e `gen_random_uuid()`.

**Nomes:**

| O quê | Formato |
| --- | --- |
| Arquivo | `changelogs/<core\|client-nome>/r<request_id>_<slug>.(yaml\|sql)` |
| Changeset | `id: r<request_id>-<slug>`, `author: <login do GitHub>`, `labels: core` ou `client-<nome>` |
| Branch | `migration/<request_id>-<slug>`, fixa por requisição |
| Versão | Inteiro global (1, 2, 3…), dado no merge, na ordem em que os merges acontecem. Não entra no nome do arquivo nem do changeset |

**Versão:** o deploy aplica em ordem de versão e o rollback desfaz da maior para a menor. O hub sabe o que aplicou em cada banco pela tabela `deployments`, então não usa tag do Liquibase.

## Repositório de changelogs

- **Provider:** por enquanto só existe o `local`, um repositório Git bare no volume `hub-git`. O "PR" é a própria branch (`pr_url = local:<branch>`). A interface [`GitProvider`](../backend/app/git/base.py) é onde vai entrar o provider do GitHub App.
- **Commit:** a pessoa que pediu é a autora (`<github_id>+<login>@users.noreply.github.com`) e `hub[bot]` é o committer.
- **Cada PR só adiciona o arquivo da sua migration.** Não há arquivo compartilhado no PR, então os PRs nunca dão conflito.
- **Merge** (`POST /requests/{id}/merge`, DBA): dá o `version_number` (próximo da sequência, na ordem dos merges), faz um commit de merge do `hub[bot]` na `main` e, no mesmo commit, atualiza **`changelogs/changelog.yaml`** com os `include` de todas as versões, em ordem. Só o hub escreve esse arquivo, um merge de cada vez. Com ele, a `main` sozinha diz a ordem de aplicação; numa emergência, sem o hub: `liquibase update --changelog-file=changelogs/changelog.yaml --label-filter="core or client-x"`.
- **O runner** monta a "main" do check pelas migrations com `version_number`, na ordem. Um check que rodou antes do merge mais recente fica marcado como desatualizado (`check_outdated`); o recheck automático fica para depois.
- **Falha no Git:** a requisição continua em `awaiting_publish`, com o erro em `publish_error`, e o worker tenta de novo. Publicar o mesmo conteúdo outra vez não cria commit.

## Fluxo do checker

Cada `check_run` passa por estes passos ([`backend/app/runner/run.py`](../backend/app/runner/run.py)). Quadro visual: [Fluxo do checker](https://claude.ai/artifact/KrxMG1Rgvtu2XZp1Ma9quW).

![Fluxo do runner: fila, sete passos e resultado](img/runner.svg)

| Passo | O que faz | Se falhar |
| --- | --- | --- |
| Preparar | Cria `run_<id>` copiando o banco modelo da baseline (`CREATE DATABASE ... TEMPLATE`). Aplica a `main` (migrations já mergeadas, na ordem do `version_number`) com o filtro `core` ou `core or client-x` e tira a foto do schema (S0). | `error`: problema do hub, sem decisão |
| Dry-run | `liquibase update-sql`; guarda o SQL do changeset | `failed` |
| Lint | Regras próprias sobre o SQL (tabela abaixo) | `failed` só com regra de nível erro |
| Aplicar | `liquibase update` e foto S1; guarda o diff S0→S1 | `failed`; Desfazer e Reaplicar ficam `skipped` |
| Desfazer | `liquibase rollback-count --count=1` e foto S2. S2 tem que ser igual a S0 (a ordem das colunas não conta). | `failed`, com o diff; Reaplicar fica `skipped` |
| Reaplicar | `liquibase update` de novo | `failed` |
| Fechar | Apaga `run_<id>` e grava tudo no `check_run` | — |

Todos os passos rodam, mesmo que um falhe, para o solicitante ver todos os problemas de uma vez. A exceção são os passos que dependem do anterior: sem aplicar não há o que desfazer, e reaplicar sobre um schema que não voltou ao S0 só repetiria o erro do desfazer. Esses ficam `skipped`, com o motivo.

| Regra de lint | Nível |
| --- | --- |
| `ADD COLUMN ... NOT NULL` sem `DEFAULT` em tabela que já existe | erro |
| `DROP TABLE`, `DROP COLUMN`, `TRUNCATE`, `DROP SCHEMA` | aviso (irreversível) |
| `CREATE INDEX` sem `CONCURRENTLY` em tabela que já existe | aviso |
| `ALTER COLUMN ... TYPE` | aviso |
| `FOREIGN KEY` sem `NOT VALID` em tabela que já existe | aviso |

**Resultado:**
- `failed`: decisão automática `rejected`, com o motivo, e a requisição vai para `rejected`.
- `succeeded`: a requisição vai para `awaiting_dba`.
- `error`: sem decisão; a requisição volta para `awaiting_checks`, e o DBA pode usar o "testar agora".
- **Commit antigo:** se a requisição já tem um commit mais novo, o resultado é gravado, mas não muda o status.

**Baseline:** é o "banco atual" antes das migrations do hub. O padrão é a fictícia [`db/seed/baseline_dev.sql`](../db/seed/baseline_dev.sql), com o schema `iam` e as tabelas `member` e `member_login`. Para usar um dump só de schema (`pg_dump -Fc --schema-only`), aponte `HUB_BASELINE_FILE`. Ela é restaurada uma vez num banco modelo, e cada check só copia esse modelo. Com 782 tabelas, a primeira restauração leva cerca de 14 s e cada check seguinte prepara em cerca de 1 s.

## Banco do hub

Schema `hub`, criado pelos changesets de [`db/changelog/changes/`](../db/changelog/changes/). Diagrama: [ERD do hub](https://claude.ai/artifact/3vCQ41hHZqZPpZkr8xM9SV).

| Tabela | Para que serve |
| --- | --- |
| `users` | Pessoas com acesso. `role` é `dev` ou `dba`; só um `dba` pode ter `can_approve`. |
| `target_databases` | Bancos de destino (cliente × ambiente, onda). Guarda só o nome do secret da conexão. |
| `requests` | Requisições: modo, escopo, entrada, status, `generation_error`, `branch` e `publish_error`. |
| `migrations` | Uma linha por commit do PR: changeset, arquivo, `commit_sha` e `version_number` (nulo até o merge). |
| `check_runs` | Execuções do runner, que também são a fila. `result` guarda passos, SQL, avisos e diff. `requested_by` é o DBA que disparou pelo "testar agora", ou nulo quando o check veio do fluxo automático. |
| `decisions` | Aprovações e reprovações (`origin` = `automatic` ou `dba`), sempre com motivo. Só aceita insert. |
| `deployments` | Aplicar ou desfazer banco a banco (usada pelo Backend 4). |

Também fazem parte do schema:
- a view `applied_migrations`, com o estado calculado de cada banco;
- a sequência `migration_version_seq`, de onde sai o `version_number`;
- o papel `hub_app`, que não tem UPDATE nem DELETE em `decisions`.

## Segurança

- **Sessão:** um cookie `hub_session` assinado com HMAC (HttpOnly, SameSite=Strict, 8 h). Nenhum token do GitHub é guardado.
- **Quem pode o quê:** papéis `dev` e `dba`. Aprovar exige `can_approve`, e quem pediu não aprova a própria requisição. Detalhes em [api.md](api.md#papéis).
- **Entrada:** a geração recusa SQL extra no tipo e no `default`. O SQL colado no modo SQL é revisado pelo lint, pelos checks e pelo DBA.
- **Isolamento do runner:** ele não tem acesso ao Docker nem credencial de banco real. Só conhece o `check-db`, que fica numa rede interna.
- **Configuração:** as senhas ficam no `.env`, que não vai para o git.

## O que ainda não existe

- **Deploy e rollback de bancos de destino** (Backend 4c e 4d). As rotas `/target-databases`, `/deployments` e `/webhooks/github` estão no contrato, mas não foram implementadas.
- **Recheck automático** das requisições abertas depois de um merge: hoje o hub só avisa (`check_outdated`).
- **Avisos no Discord** (Backend 5).
- **Login com o GitHub App de verdade:** hoje é só o modo dev. Também falta o provider Git do GitHub.
- **Telas de versões e deploy** no front (Front 2).
- **Usuário de banco com o papel `hub_app` para a API, o worker e o runner:** hoje eles conectam como dono do banco.
