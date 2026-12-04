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
| `hub-api` | API HTTP e o servidor MCP da integração com IA (`/api/v1/mcp`): login, requisições (e a prévia do arquivo), revisão, merge, versões (e a reversão), bancos de destino, deploy, rollback de emergência e a matriz de versões. Em `127.0.0.1:${HUB_API_PORT}`. | `backend/Dockerfile` |
| `hub-worker` | Publica no Git as requisições em `awaiting_publish`: branch, commit e PR. | `backend/Dockerfile` |
| `hub-runner` | Roda os checks de cada commit (dry-run, lint com o Squawk, aplicar, desfazer, reaplicar). | `backend/runner.Dockerfile` |
| `hub-db` | Banco do hub (schema `hub`), que também guarda as filas. Em `127.0.0.1:${HUB_DB_PORT}`. | `postgres:16` |
| `check-db` | Postgres só dos checks (um banco `run_<id>` por check), na rede interna `checks`. | `${HUB_CHECK_PG_IMAGE}` |
| `hub-migrate` | Aplica as migrations do próprio hub (`db/changelog`) e termina. | `db/liquibase/Dockerfile` |
| `hub-seed` | Aplica o seed de desenvolvimento (`db/seed/dev_seed.sql`: usuários) a cada subida, depois do `hub-migrate`, e termina. A `hub-api` só sobe depois dele. | imagem `postgres:16` |
| `hub-deployer` | Aplica e desfaz versões nos bancos de destino (fila em `deployments`), com o Liquibase. | `backend/runner.Dockerfile` |

Não há banco de destino no compose: o gestor cadastra os bancos na tela de Gestão (aba Bancos), com a senha cifrada no banco do hub (`HUB_SECRETS_KEY`). Os testes sobem um Postgres de destino fictício (`target-db`, com `clientea_dev` e `clientea_prod`) pelo `docker-compose.test.yaml`.

O repositório de changelogs é um Git bare no volume `hub-git`: o worker (branches) e a API (merge na `main`) escrevem; o runner e o deployer só leem.

## Login

Só pelo GitHub, sem usuário e senha nem cadastro pelo login ([`backend/app/auth.py`](../backend/app/auth.py), [`backend/app/github_oauth.py`](../backend/app/github_oauth.py)). Em `HUB_AUTH_MODE=github`:

1. **Entrar com GitHub** (`GET /auth/github/login`) manda para a autorização do app do GitHub, com um `state` aleatório num cookie curto (SameSite=Lax, para voltar no redirect do GitHub).
2. No callback, a API confere o `state`, troca o `code` pelo token, lê quem é a pessoa (`GET /user`) e se ela é **membro ativo da org** `HUB_GITHUB_ORG` (`GET /user/memberships/orgs/{org}`). O token é descartado.
3. A pessoa é achada em `hub.users` pelo `github_id` (o login do GitHub pode mudar; o hub atualiza `github_login` e `name`). Se não existe, é criada como **leitor** (`viewer`: só vê) e pede permissão a um DBA ou gestor (`can_manage_users`). Desativada não entra.
4. Tudo certo: cookie `hub_session` (HMAC, 8 h) e volta para o front. Senão, volta para `/login?erro=<state|github|fora_da_org|inativo>` e a tela mostra o motivo.
5. Durante a sessão, a cada `HUB_GITHUB_ORG_RECHECK_MINUTES` (padrão 5), a API reconfere a filiação com a credencial do **próprio GitHub App** ([`backend/app/org_check.py`](../backend/app/org_check.py)): JWT assinado com a chave privada do app, token da instalação na org e `GET /orgs/{org}/members/{login}`. Quem saiu da org (ou foi desativado em `hub.users`) passa a receber 403 e o front volta para o login com o motivo. Se o GitHub não responder, a sessão segue e a API tenta de novo em 1 minuto.

**Usuário inicial:** `hub-inicial` (`is_bootstrap`), criado pela migration `0015` com todas as permissões, para configurar o pessoal numa instalação nova (local ou FENG). Sem conta no GitHub e sem senha: entra por `GET /auth/bootstrap`, que só funciona enquanto ele existir e estiver ativo, e não passa pela checagem da org. O caminho não tem segredo (decisão do time): enquanto o `hub-inicial` existir, quem o conhece entra como superusuário, então ele deve ser excluído assim que o pessoal estiver configurado; cada uso vai para o log. Por ser de uma migration, não volta.

**Entrar como:** quem tem `hub.users.can_impersonate` (quem mantém o hub; dado por SQL) tem no topo o seletor "Entrar como" e usa o hub como outra pessoa, com as permissões dela, com uma faixa "Você está como X · Voltar". O cookie `hub_as` é assinado para a sessão de quem está por trás e só vale enquanto essa pessoa tiver a permissão. Cada troca vai para o log da API.

**Permissões:** cada pessoa tem um papel (`viewer` leitor, `dev` ou `dba`) e permissões próprias em `hub.users`: `can_create` (criar e corrigir requisição), `can_approve` (aprovar, só dba), `can_merge`, `can_deploy_dev`, `can_deploy_stg`, `can_deploy_prod` (deploy e rollback por ambiente do banco), `can_manage_users` (gestor) e `is_active`. O papel ainda decide a Fila do DBA e a reversão de versão, e serve de ponto de partida: trocar o papel aplica as permissões padrão dele. Quem muda tudo isso é o gestor, na tela **Gestão** (`GET`/`PATCH /users`, [`backend/app/routes/users.py`](../backend/app/routes/users.py)); cada mudança fica em `hub.user_permission_changes`. No banco, leitor não pode ter permissão de escrita (`ck_users_viewer_read_only`).

Precisa de um **GitHub App** instalado na org com a permissão *Members: read* (o passo 5 usa a credencial da instalação). Em `HUB_AUTH_MODE=dev` (local e testes) não há GitHub: o login entra direto e o front mostra o seletor de usuário, que não existe no modo github.

## O fluxo em sequência

```mermaid
sequenceDiagram
    autonumber
    participant P as Pessoa / front
    participant API as hub-api
    participant DB as hub-db
    participant W as hub-worker
    participant GIT as hub-git
    participant R as hub-runner
    participant CDB as check-db
    participant D as hub-deployer
    participant TDB as banco de destino
    rect rgba(59, 91, 219, 0.12)
        Note over P,TDB: 1. Login
        P->>API: GET /auth/github/login → 302 para o GitHub (state em cookie)
        P->>API: GET /auth/github/callback?code&state (volta do GitHub)
        API->>API: GitHub: troca o code, GET /user, membro ativo da org? (token descartado)
        API->>DB: users por github_id: novo vira leitor, ativo?, atualiza login e nome
        API->>P: 302 + cookie hub_session (HMAC, 8 h) | /login?erro=#lt;motivo#gt;
        P->>API: GET /me: papel e permissões (can_create, can_merge, can_deploy_*, gestor)
    end
    rect rgba(59, 91, 219, 0.12)
        Note over P,TDB: 2. Criar requisição
        P->>API: POST /requests/preview (enquanto preenche): o arquivo gerado, sem gravar
        P->>API: POST /requests (pede can_create, guiado: 13 operações | SQL + rollback)
        API->>API: generate(): YAML ou SQL do changeset
        API->>DB: INSERT requests (awaiting_publish | generation_failed)
    end
    rect rgba(47, 158, 68, 0.12)
        Note over P,TDB: 3. Publicar no Git
        W->>DB: pega requests awaiting_publish (SKIP LOCKED)
        W->>GIT: push branch migration/#lt;id#gt;-#lt;slug#gt; (commit da pessoa)
        W->>DB: INSERT migrations + check_runs queued, status awaiting_checks
    end
    rect rgba(232, 89, 12, 0.12)
        Note over P,TDB: 4. Checar
        R->>DB: pega check_runs queued (SKIP LOCKED), status checking
        R->>GIT: git show: arquivos da main + do PR
        R->>CDB: CREATE DATABASE run_#lt;id#gt; TEMPLATE main_#lt;escopo#gt;_v#lt;N#gt; (baseline + main)
        R->>CDB: Liquibase: update (o que falta da main), update-sql → lint (Squawk + irreversible)
        R->>CDB: update, rollback-count-sql (guarda), rollback-count, update
        R->>DB: result + status: awaiting_dba | rejected (+ decisão automática)
    end
    rect rgba(156, 54, 181, 0.12)
        Note over P,TDB: 5. Revisão do DBA
        P->>API: POST /migrations/#123;id#125;/decisions (quatro olhos, irreversível pede confirmação)
        API->>DB: INSERT decisions, status approved | rejected
    end
    rect rgba(201, 42, 42, 0.12)
        Note over P,TDB: 6. Merge
        P->>API: POST /requests/#123;id#125;/merge (pede can_merge)
        API->>DB: nextval(migration_version_seq) → versão N
        API->>GIT: push main: merge --no-ff + changelogs/changelog.yaml
        API->>DB: version_number, merge_commit_sha, status merged
    end
    rect rgba(12, 133, 153, 0.12)
        Note over P,TDB: 7. Deploy (linear: até a versão N)
        P->>API: GET /target-databases/#123;id#125;/pending (prévia, SQL do check)
        P->>API: POST /deployments #123;target_database_id, to_version#125;
        API->>DB: regras (can_deploy_#lt;env do banco#gt;, fora de dev, exige dev), INSERT deployments queued, um por versão
        D->>DB: pega deployments queued (SKIP LOCKED + lock do banco), running
        D->>TDB: databasechangelog: já aplicada?
        D->>GIT: git show #lt;merge_commit_sha#gt;:#lt;arquivo#gt;
        D->>TDB: liquibase update (filtro do cliente, lock_timeout)
        D->>DB: succeeded | failed (+ canceled nas seguintes), log
    end
    rect rgba(95, 61, 196, 0.12)
        Note over P,TDB: 8. Reverter uma versão (para a frente)
        P->>API: POST /versions/#123;n#125;/revert
        API->>DB: INSERT requests 'Reverte vN' (SQL = rollback da versão, reverts_version = N)
        API->>API: segue as etapas 3 a 7: vira a versão N+k e vai para os bancos na ordem
    end
    rect rgba(134, 142, 150, 0.12)
        Note over P,TDB: 9. Rollback de emergência (só o banco, sem requisição)
        P->>API: POST /target-databases/#123;id#125;/rollback #123;to_version#125; (pede can_deploy_#lt;env#gt;)
        API->>DB: INSERT deployments rollback, da maior para a menor
        D->>TDB: liquibase rollback-count --count=1
        D->>DB: succeeded | failed, log: a versão volta a ser pendente
    end
    rect rgba(230, 119, 0, 0.12)
        Note over P,TDB: 10. Gestão (só gestor: can_manage_users)
        P->>API: GET /users?q&page (8 por página, busca por login ou nome)
        P->>API: PATCH /users #123;changes#125; (as chaves acumuladas, em lote)
        API->>API: regras: papel aplica os padrões, leitor sem escrita, aprovar só dba, gestor não se tranca
        API->>DB: UPDATE users + INSERT user_permission_changes (uma transação: tudo ou nada)
    end
```

Gerado por [`scripts/diagrams/sequencia.py`](../scripts/diagrams/sequencia.py), que tem as etapas e faz as duas saídas: `--mermaid > docs/img/sequencia.mmd` (este diagrama, também colado num bloco Mermaid na página do Notion) e, sem argumento, `> docs/img/sequencia.svg` (a mesma coisa como imagem). Mudou uma etapa? Edite o script, gere os dois e cole o `.mmd` aqui e no Notion.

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

Com a fila de checks vazia, o runner pega cada escopo (um por banco ativo, o compartilhado de cada ambiente, os de requisições e os com v0) sem estado em dia, monta ou reaproveita o modelo do escopo (v0 + versões até a vN, ver [Bancos cadastrados e v0 automática](#bancos-cadastrados-e-v0-automática)), lê o `pg_catalog` dele e grava em `hub.scope_schema`, com a versão da `main`:

- `columns`: `{"schema.tabela.coluna": {type, default, nullable, identity, pk, pos}}`;
- `objects`: `{indexes, foreign_keys, sequences}`.

Refaz quando a `main` muda ou quando a baseline do escopo é trocada; se falhar, tenta de novo em 60 s. O mesmo estado alimenta o modo guiado do front (`GET /scopes/{escopo}/schema`), que navega por schemas, tabelas e colunas e aplica por cima as operações da própria requisição.

Na criação e na correção, a API pega desse estado só as colunas que as operações citam e guarda em `requests.schema_facts` (com `schema_version`). A geração continua pura: recebe os fatos. O worker e o detalhe geram com os fatos guardados, então o arquivo publicado é o mesmo da criação.

- `set_default` sobre coluna com default: o changeset ganha um bloco `rollback` explícito. Como esse bloco substitui o automático do changeset inteiro, ele traz o inverso de todas as operações, na ordem reversa; o do `set_default` volta ao default anterior.
- `set_not_null` / `drop_not_null` que não mudariam nada: erro de geração.
- Escopo ainda sem estado lido e operação que precisa dele: erro de geração ("tente de novo em instantes").
- Coluna fora do estado (criada na própria requisição): vale o rollback automático.

O estado é o da criação. Se outra versão mudar a coluna antes do deploy, o rollback guardado fica desatualizado; comparar com o estado atual é o card de comparação de schema.

## Escopos

O escopo diz em quais bancos a requisição vale. O ambiente é opcional:

| Escopo | Bancos | Label do Liquibase e pasta |
| --- | --- | --- |
| `whitelabel` | todos os bancos ativos | `whitelabel` |
| `whitelabel:<amb>` | todos os bancos ativos do ambiente | `whitelabel-<amb>` |
| `<cliente>` | os bancos do cliente em todos os ambientes | `<cliente>` |
| `<cliente>:<amb>` | um banco | `<cliente>-<amb>` |

O whitelabel é um cliente e um escopo ao mesmo tempo: os bancos dele são cadastrados como os outros (`whitelabel:<amb>`
é o escopo de cada um na v0 e nos checks) e entram em todo escopo whitelabel. Não existe escopo só do banco do
whitelabel: o que muda nele vale para todos. O modelo segue o nx-feng-db, em que `@FengDB` é o whitelabel e
`src/@custom-db/st-<cliente>-db` é o projeto do cliente, e o ambiente é só a conexão.

- **Check:** um check por banco que o escopo cobre (`check_runs.scope`), todos na mesma rodada (`check_runs.batch`); a
  decisão sai quando a rodada termina (`check_batch_status`): reprova se algum banco reprovou. Cada check usa a v0 do
  banco e as versões que valem para ele.
- **Deploy:** o banco (c, e) aplica com o filtro `c-e or c or whitelabel-e or whitelabel` (`generation.scopes_of`).
  Uma versão sem ambiente vai de um ambiente para o outro pelo deploy, sem requisição nova.
- **Schema do modo guiado:** num escopo de um banco, o do modelo do banco; num de vários, o que eles têm em comum
  (colunas, índices, FKs, sequences). O schema de cada banco do whitelabel fica em `scope_schema` como
  `whitelabel@<amb>`, porque `whitelabel:<amb>` é o comum do ambiente.

As versões continuam com um número só, em ordem; cada banco recebe as que valem para ele, e a matriz mostra "não se
aplica" no resto.

**Promoção** ([`backend/app/promotion.py`](../backend/app/promotion.py)): uma versão sem ambiente vai de um ambiente
para o outro na ordem dev → stg → prod. A de `<cliente>` espera o banco do cliente no ambiente anterior (o mais próximo
abaixo em que ele tem banco); a de `whitelabel` espera todos os bancos ativos do ambiente anterior. Numa versão do
whitelabel (com ou sem ambiente), o banco da onda N espera os bancos de onda menor do mesmo ambiente
(`target_databases.wave`). O `POST /deployments` recusa (409) o que está fora da ordem; um DBA fura com
`override_reason`, que fica em `deployments.override_reason`. A prévia (`/pending`) e a matriz (`blocked`) mostram o
motivo. O rollback não tem trava.

## Bancos cadastrados e v0 automática

O gestor cadastra cada banco na tela de Gestão (aba Bancos): cliente, ambiente, host, porta, banco, usuário e senha (`/admin/target-databases`). A senha vai cifrada para `target_databases.password_enc` (Fernet, chave `HUB_SECRETS_KEY`, fora do Git); só a API (para cifrar) e o deployer (para conectar) têm a chave, e a senha nunca sai pela API. O deployer só conecta nos `host:porta` de `HUB_TARGET_ALLOWED`.

No cadastro (e no "Tirar a v0 de novo"), o deployer, com a fila de deploys vazia naquele banco:

1. conecta com a conexão cadastrada e tira `pg_dump --schema-only --no-owner --no-privileges` em SQL puro;
2. registra a baseline do escopo do banco: `baselines/<cliente>-<ambiente>.sql` na `main` do repositório de changelogs (o deployer escreve no `hub-git` para isso) e uma linha em `hub.baselines`. As linhas `\restrict`/`\unrestrict` do pg_dump (chave aleatória) saem, então o mesmo schema não cria commit novo;
3. marca `baseline_status` `ok` ou `error`, com o motivo sem a senha.

Só lê o banco. A v0 nunca é aplicada nem marcada (`changelog-sync`) no banco: é o ponto de partida dos checks e do schema do escopo. Registrar uma v0 marca o schema do escopo e o do compartilhado do ambiente como desatualizados (`scope_schema.main_version = -1`), e o runner refaz.

Também dá para registrar uma v0 de arquivo: `POST /baselines/{escopo}` (DBA) ou `scripts/set-baseline.sh <escopo> <arquivo>`. Na transição, escopo sem v0 usa `<cliente>-<ambiente>.*` de `HUB_BASELINES_DIR` e, por fim, `HUB_BASELINE_FILE`.

Bancos no `check-db`:

| Banco | O que é | Quando muda |
| --- | --- | --- |
| `baseline_<sha256>` | a v0 restaurada (modelo, sem conexões) | um por conteúdo de v0 |
| `main_<escopo>_<v0>_v<N>` | a v0 + as versões até a N que valem para o banco (modelo) | quando entra versão nova ou a v0 muda; o antigo do escopo é apagado |
| `run_<id>` (`run_<id>_<n>` no compartilhado) | o banco de um check, copiado do modelo do banco | apagado no fim do check |

O check copia o modelo e roda `update` das versões mesmo assim: se entrou uma versão depois que o modelo foi montado, ela é aplicada ali, e o modelo novo é montado na próxima vez. Depois aplica só o changeset da requisição. O estado do schema (`hub.scope_schema`) é lido do mesmo modelo; o do compartilhado é o comum aos bancos do ambiente.

## Onde está cada parte no código

| Etapa | Código |
| --- | --- |
| Login e sessão | [`backend/app/auth.py`](../backend/app/auth.py) |
| Integração com IA: chaves pessoais e servidor MCP | [`backend/app/tokens.py`](../backend/app/tokens.py), [`backend/app/routes/tokens.py`](../backend/app/routes/tokens.py), [`backend/app/mcp_server.py`](../backend/app/mcp_server.py), [`web/src/pages/Integrar.tsx`](../web/src/pages/Integrar.tsx), [`plugin/`](../plugin/) |
| Criar e corrigir a requisição, prévia, merge | [`backend/app/routes/requests.py`](../backend/app/routes/requests.py) |
| Geração do arquivo (função pura) | [`backend/app/generation.py`](../backend/app/generation.py) |
| Publicação no Git | [`backend/app/worker.py`](../backend/app/worker.py), [`backend/app/git/`](../backend/app/git/) |
| Checks e estado do schema por escopo | [`backend/app/runner/`](../backend/app/runner/), [`backend/app/schema_state.py`](../backend/app/schema_state.py) |
| Tela Gestão: usuários e permissões | [`backend/app/routes/users.py`](../backend/app/routes/users.py), [`web/src/pages/Gestao.tsx`](../web/src/pages/Gestao.tsx) |
| Revisão do DBA e "testar agora" | [`backend/app/routes/review.py`](../backend/app/routes/review.py) |
| Versões, reversão e `changelog.yaml` | [`backend/app/routes/versions.py`](../backend/app/routes/versions.py), [`backend/app/versions.py`](../backend/app/versions.py) |
| Tela Versões: árvore do Git (lida do banco do hub) | [`backend/app/routes/tree.py`](../backend/app/routes/tree.py), [`web/src/pages/GitTree.tsx`](../web/src/pages/GitTree.tsx) |
| Bancos de destino, deploy, rollback de emergência e matriz de versões | [`backend/app/routes/deployments.py`](../backend/app/routes/deployments.py), [`backend/app/deployer/`](../backend/app/deployer/) |
| Banco do hub | [`db/changelog/changes/`](../db/changelog/changes/) |
| Contrato da API | [`api/openapi.yaml`](../api/openapi.yaml) |
| Front | [`web/`](../web/); o construtor da requisição em [`web/src/components/guided/`](../web/src/components/guided/) |
