# Arquitetura (resumo)

O hub cuida do **processo** de uma migration: a requisição, a geração do arquivo, o PR, os checks, a aprovação do DBA, o merge com a versão, o deploy nos bancos de destino e a reversão para a frente. Quem gera o SQL, aplica e registra no banco é o **motor**, o [Liquibase](https://www.liquibase.com/) 5 Community.

> **A documentação principal é a página do Notion "Hub de migrations: arquitetura"**
> (https://app.notion.com/p/4265bcd82718813f8976cffb0c05f113). Ela descreve cada etapa do fluxo: quem age, o endpoint, o que é lido e gravado, os status, os erros, as decisões e as nomenclaturas. Este arquivo é só um resumo para quem está no código.

## Componentes

Tudo roda em Docker, pelo [`docker-compose.yaml`](../docker-compose.yaml).

![Componentes do hub: serviços, redes, volumes e montagens](img/componentes.svg)

| Serviço | O que faz | Imagem |
| --- | --- | --- |
| `hub-web` | Front (React). O nginx serve o build e repassa `/api` para a `hub-api`. Em `127.0.0.1:${HUB_WEB_PORT}`. | `web/Dockerfile` |
| `hub-api` | API HTTP: login, requisições (e a prévia do arquivo), revisão, merge, versões (e a reversão), bancos de destino, deploy, rollback de emergência e a matriz de versões. Em `127.0.0.1:${HUB_API_PORT}`. | `backend/Dockerfile` |
| `hub-worker` | Publica no Git as requisições em `awaiting_publish`: branch, commit e PR. | `backend/Dockerfile` |
| `hub-runner` | Roda os checks de cada commit (dry-run, lint com o Squawk, aplicar, desfazer, reaplicar). | `backend/runner.Dockerfile` |
| `hub-db` | Banco do hub (schema `hub`), que também guarda as filas. Em `127.0.0.1:${HUB_DB_PORT}`. | `postgres:16` |
| `check-db` | Postgres só dos checks (um banco `run_<id>` por check), na rede interna `checks`. | `${HUB_CHECK_PG_IMAGE}` |
| `hub-migrate` | Aplica as migrations do próprio hub (`db/changelog`) e termina. | `db/liquibase/Dockerfile` |
| `hub-seed` | Aplica o seed de desenvolvimento (`db/seed/dev_seed.sql`: usuários e bancos de destino) a cada subida, depois do `hub-migrate`, e termina. A `hub-api` só sobe depois dele. | imagem `postgres:16` |
| `hub-deployer` | Aplica e desfaz versões nos bancos de destino (fila em `deployments`), com o Liquibase. | `backend/runner.Dockerfile` |
| `target-db` | Bancos de destino fictícios (`clientea_dev`, `clientea_prod`), na rede interna `targets`. | `${HUB_CHECK_PG_IMAGE}` |

O repositório de changelogs é um Git bare no volume `hub-git`: o worker (branches) e a API (merge na `main`) escrevem; o runner e o deployer só leem.

## O fluxo em sequência

![Fluxo do hub em sequência: login, criar, publicar, checar, revisar, merge, deploy, reverter e rollback de emergência](img/sequencia.svg)

Gerado por [`scripts/diagrams/sequencia.py`](../scripts/diagrams/sequencia.py) (`python3 scripts/diagrams/sequencia.py > docs/img/sequencia.svg`).

## Ciclo de vida de uma requisição

![Ciclo de vida de uma requisição: etapas, serviços e status](img/ciclo-requisicao.svg)

`awaiting_publish` → `awaiting_checks` → `checking` → `awaiting_dba` → `approved` → `merged`, com os desvios `generation_failed` e `rejected`. Um `PATCH` de quem pediu gera um commit novo e volta para `awaiting_publish`. Depois do merge, a requisição fica em `merged`; o deploy tem status próprio por versão e banco (`deployments`): `queued` → `running` → `succeeded` ou `failed`, e as versões seguintes de um deploy que falhou ficam `canceled`. O deploy é linear (aplicar até a versão N roda todas as pendentes até N), então desfazer uma versão é revertê-la para a frente: `POST /versions/{n}/revert` cria uma requisição que desfaz a versão e vira uma versão nova. O rollback direto de um banco é só de emergência.

## Fluxo do runner

![Fluxo do runner: fila, sete passos e resultado](img/runner.svg)

### Estado do schema por escopo

Algumas operações do modo guiado precisam saber como a coluna está antes da migration, porque o rollback automático do Liquibase não sabe:

- `set_default`: o rollback automático do `addDefaultValue` é sempre `dropDefaultValue`. Se a coluna já tinha default, o desfazer a deixaria sem default.
- `set_not_null` / `drop_not_null`: se a coluna já está no estado pedido, a operação não muda nada e o rollback inverteria um estado que a migration não criou.
- `add_primary_key`: o Postgres torna NOT NULL as colunas da PK, e o rollback automático (`dropPrimaryKey`) não devolve a nulabilidade. Se alguma coluna aceitava nulo no ponto da requisição (pelos fatos, ou por uma operação anterior que a criou ou mudou), o rollback explícito ganha um `dropNotNullConstraint` dela logo depois do `dropPrimaryKey`.

Com a fila de checks vazia, o runner monta, para cada escopo (`whitelabel` e os de requisições), um banco `state_*` com a baseline + a `main`, lê o `pg_catalog` e grava em `hub.scope_schema`, com a versão da `main`:

- `columns`: `{"schema.tabela.coluna": {type, default, nullable, identity, pk, pos}}`;
- `objects`: `{indexes, foreign_keys, sequences}`.

Refaz quando a `main` muda; se falhar, tenta de novo em 60 s. O mesmo estado alimenta o modo guiado do front (`GET /scopes/{escopo}/schema`), que navega por schemas, tabelas e colunas e aplica por cima as operações da própria requisição.

Na criação e na correção, a API pega desse estado só as colunas que as operações citam e guarda em `requests.schema_facts` (com `schema_version`). A geração continua pura: recebe os fatos. O worker e o detalhe geram com os fatos guardados, então o arquivo publicado é o mesmo da criação.

- `set_default` sobre coluna com default: o changeset ganha um bloco `rollback` explícito. Como esse bloco substitui o automático do changeset inteiro, ele traz o inverso de todas as operações, na ordem reversa; o do `set_default` volta ao default anterior.
- `set_not_null` / `drop_not_null` que não mudariam nada: erro de geração.
- Escopo ainda sem estado lido e operação que precisa dele: erro de geração ("tente de novo em instantes").
- Coluna fora do estado (criada na própria requisição): vale o rollback automático.

O estado é o da criação. Se outra versão mudar a coluna antes do deploy, o rollback guardado fica desatualizado; comparar com o estado atual é o card de comparação de schema.

## Onde está cada parte no código

| Etapa | Código |
| --- | --- |
| Login e sessão | [`backend/app/auth.py`](../backend/app/auth.py) |
| Criar e corrigir a requisição, prévia, merge | [`backend/app/routes/requests.py`](../backend/app/routes/requests.py) |
| Geração do arquivo (função pura) | [`backend/app/generation.py`](../backend/app/generation.py) |
| Publicação no Git | [`backend/app/worker.py`](../backend/app/worker.py), [`backend/app/git/`](../backend/app/git/) |
| Checks e estado do schema por escopo | [`backend/app/runner/`](../backend/app/runner/), [`backend/app/schema_state.py`](../backend/app/schema_state.py) |
| Revisão do DBA e "testar agora" | [`backend/app/routes/review.py`](../backend/app/routes/review.py) |
| Versões, reversão e `changelog.yaml` | [`backend/app/routes/versions.py`](../backend/app/routes/versions.py), [`backend/app/versions.py`](../backend/app/versions.py) |
| Tela Versões: árvore do Git (lida do banco do hub) | [`backend/app/routes/tree.py`](../backend/app/routes/tree.py), [`web/src/pages/GitTree.tsx`](../web/src/pages/GitTree.tsx) |
| Bancos de destino, deploy, rollback de emergência e matriz de versões | [`backend/app/routes/deployments.py`](../backend/app/routes/deployments.py), [`backend/app/deployer/`](../backend/app/deployer/) |
| Banco do hub | [`db/changelog/changes/`](../db/changelog/changes/) |
| Contrato da API | [`api/openapi.yaml`](../api/openapi.yaml) |
| Front | [`web/`](../web/); o construtor da requisição em [`web/src/components/guided/`](../web/src/components/guided/) |
