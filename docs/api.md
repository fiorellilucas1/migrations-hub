# API

O contrato completo está em [`api/openapi.yaml`](../api/openapi.yaml) (OpenAPI 3.1). Este documento resume o que **já está implementado** e como usar.

- **Base:** `http://127.0.0.1:${HUB_API_PORT}/api/v1` (porta padrão 8000).
- **Formato:** JSON, com nomes em `snake_case` iguais aos do banco.
- **Swagger:** `http://127.0.0.1:8000/docs` serve para clicar e testar (usa o mesmo cookie). A documentação gerada ali é a do FastAPI; a referência é o `openapi.yaml`.

## Autenticação

A sessão é o cookie `hub_session`. Toda rota, menos as de login, exige esse cookie.

| Rota | O que faz |
| --- | --- |
| `GET /auth/config` | Público: `{ "mode": "dev" \| "github", "org": "<HUB_GITHUB_ORG>" \| null }`. O front usa para montar a tela de login. |
| `GET /auth/github/login` | Em `HUB_AUTH_MODE=github`, redireciona para a autorização do GitHub com um `state` aleatório (cookie `hub_oauth_state`, HttpOnly, SameSite=Lax, 10 min); o `?github_id=` é ignorado. Em `HUB_AUTH_MODE=dev`, entra direto como o usuário de `?github_id=` (ou de `HUB_DEV_USER_GITHUB_ID`), grava o cookie e redireciona para `HUB_FRONT_URL`. |
| `GET /auth/github/callback` | Só no modo github. Confere o `state`, troca o `code` pelo token, lê `GET /user` e confere se a pessoa é membro ativo da org (`GET /user/memberships/orgs/{org}`). O token é descartado. Procura a pessoa por `github_id` em `auth.users` (e atualiza `github_login` e `name` se mudaram); quem é da org e não está lá é **criado como leitor** (`role: viewer`). Sucesso: cookie de sessão e 302 para o front. Recusa: 302 para `/login?erro=<motivo>`, com `state`, `github`, `fora_da_org` ou `inativo`. No modo dev, 404. |
| `GET /auth/bootstrap` | Login do **usuário inicial** (`hub-inicial`), sem GitHub e sem senha. Só funciona enquanto ele existir e estiver ativo; senão, `/login?erro=inicial`. **Sem segredo**: enquanto ele existir, quem conhece o caminho entra como ele. Cada uso vai para o log. |
| `GET /auth/dev-users` | Só em `HUB_AUTH_MODE=dev`: os usuários ativos, para o seletor do front. Fora do modo dev, 404. |
| `GET /auth/impersonate/users` | Só para quem tem `can_impersonate`: os usuários ativos, para o seletor "Entrar como" do topo. Sem a permissão, 403. |
| `POST /auth/impersonate` | `{ "github_id": N }`. Só para quem tem `can_impersonate`: grava o cookie assinado `hub_as` e, daí em diante, a API age como essa pessoa, **com as permissões dela**. O `/me` traz `impersonated_by` (o login de quem está por trás). O próprio `github_id` volta a ser você. Cada troca vai para o log da API. |
| `POST /auth/impersonate/stop` | Apaga o `hub_as`: volta a ser você. |
| `POST /auth/logout` | Apaga os cookies `hub_session` e `hub_as`. Responde 204. |

**Quem entra:** no modo github, quem é **membro ativo da org** `HUB_GITHUB_ORG` e não está desativado em `auth.users`. No primeiro login a pessoa é criada como **leitor** (`viewer`): vê tudo, mas criar ou corrigir requisição responde 403 ("acesso só de leitura") e o resto já pede DBA. Permissão a mais é dada por um gestor (`can_manage_users`) na tela Gestão (`GET`/`PATCH /users` e os cargos em `/cargos`). Não há usuário e senha. A sessão dura 8 h.

**Usuário inicial:** `hub-inicial` (`is_bootstrap`, todas as permissões), criado pela migration `0015`, para configurar o pessoal numa instalação nova. Não tem conta no GitHub: entra por `GET /auth/bootstrap` e não passa pela checagem da org. Enquanto existir, quem conhece o caminho entra como ele: depois de configurar o pessoal, **exclua**.

**Quem perde o acesso no meio da sessão** recebe 403 em toda rota, com o motivo no `detail`, e o front volta para a tela de login mostrando esse texto:
- desativado em `auth.users`: na requisição seguinte;
- fora da org (modo github): em até `HUB_GITHUB_ORG_RECHECK_MINUTES` (padrão 5). A API reconfere a filiação com a credencial do próprio GitHub App (JWT da chave privada → token da instalação na org → `GET /orgs/{org}/members/{login}`), sem guardar token de ninguém. Se o GitHub não responder, a sessão segue e a API tenta de novo em 1 minuto.

## Papéis

| Ação | dev | dba | dba com `can_approve` |
| --- | --- | --- | --- |
| Criar, listar e ver requisições e migrations | ✓ | ✓ | ✓ |
| Corrigir a própria requisição (`PATCH`) | ✓ | ✓ | ✓ |
| Ver versões, bancos de destino, deploys e a matriz | ✓ | ✓ | ✓ |
| Fila do DBA e "testar agora" | | ✓ | ✓ |
| Deploy, reverter uma versão e rollback de emergência | | ✓ | ✓ |
| Aprovar ou reprovar | | | ✓ (não aprova a própria requisição) |

## Erros

Os erros saem como `application/problem+json` (RFC 9457):

```json
{ "type": "about:blank", "title": "Conflito", "status": 409,
  "detail": "Esta migration não é o commit mais recente da requisição." }
```

Um erro de validação (400) traz também a lista `errors` com `field` e `message`:

| Status | Quando |
| --- | --- |
| 400 | JSON mal formado, campo faltando ou valor fora do formato |
| 401 | Sem sessão ou sessão expirada |
| 403 | Usuário inativo, papel errado, sem `can_approve` ou autoaprovação |
| 404 | Registro não encontrado |
| 409 | O estado não permite a ação (veja cada rota) |
| 501 | Recurso ainda não implementado (login com GitHub) |

## Paginação

As listas devolvem `{"items": [...], "next_cursor": "..."}`. Para pedir a próxima página, mande `cursor=<next_cursor>`. Na última página, `next_cursor` vem `null`. O parâmetro `limit` vai de 1 a 100 (padrão 25).

---

## `GET /me`

Devolve o usuário logado.

```json
{ "id": 1, "github_id": 1001, "github_login": "dev-ana", "name": "Ana (dev)",
  "role": "dev", "can_approve": false, "is_active": true, "can_impersonate": false,
  "impersonated_by": null, "can_manage_users": false, "can_create": true, "can_merge": false,
  "can_deploy_dev": false, "can_deploy_stg": false, "can_deploy_prod": false }
```

## `GET /users` e `PATCH /users` (gestor)

A tela Gestão. Só quem tem `can_manage_users`; os outros recebem 403.

`GET /users?q=&page=1&per_page=8`: os usuários em ordem de login, com todas as permissões, mais `total`, `page` e `per_page`. `q` busca no login ou no nome.

`PATCH /users` grava várias mudanças numa transação só (se uma é recusada, nenhuma fica):

```json
{"changes": [{"id": 12, "role": "dba", "can_deploy_prod": false}, {"id": 15, "is_active": false}]}
```

Só os campos enviados mudam. Trocar `role` aplica as permissões padrão do papel (leitor: nenhuma; dev: `can_create`; dba: `can_create`, `can_merge`, `can_approve` e deploy nos três ambientes) e os campos enviados junto valem por cima. Responde 400 se um leitor ficaria com permissão de escrita, se alguém que não é dba ficaria com `can_approve`, se o gestor tira o próprio `can_manage_users` ou se desativa, ou se o mesmo `id` vem duas vezes. Cada campo que mudou vai para `auth.user_permission_changes` (de/para, quem mudou e quando).

## `POST /requests`

Cria uma requisição e gera o arquivo do changelog na hora.

**Modo guiado:**

```json
{
  "title": "Adicionar email em member",
  "mode": "guided",
  "scope": "whitelabel",
  "input": {
    "operations": [
      { "type": "add_column", "table": "iam.member",
        "column": { "name": "email", "data_type": "varchar(255)", "nullable": true } }
    ]
  }
}
```

As operações vão num changeset só, na ordem da lista. Todas usam um change do Liquibase com rollback automático, então o modo guiado não pede o SQL de desfazer. A exceção é `set_default` sobre coluna que já tinha default: aí o changeset ganha um `rollback` explícito, com o inverso de todas as operações e o default anterior (ver [Estado do schema por escopo](arquitetura/checker.md#estado-do-schema-por-escopo)). `table` é sempre `schema.tabela` em minúsculas; nomes de coluna, índice e restrição seguem a mesma regra (até 63 caracteres).

| `type` | Campos | Change do Liquibase |
| --- | --- | --- |
| `create_table` | `table`, `columns` (lista de colunas) | `createTable` |
| `add_column` | `table`, `column` (uma coluna) | `addColumn` |
| `create_index` | `table`, `columns`, `name`, `unique` (padrão `false`) | `createIndex` |
| `add_foreign_key` | `table`, `columns`, `references_table`, `references_columns`, `name` | `addForeignKeyConstraint` com `validate: false` (`NOT VALID`) |
| `add_unique` | `table`, `columns`, `name` | `addUniqueConstraint` |
| `add_primary_key` | `table`, `columns`, `name` | `addPrimaryKey` |
| `set_not_null` / `drop_not_null` | `table`, `column` | `addNotNullConstraint` / `dropNotNullConstraint` |
| `set_default` | `table`, `column`, `default` | `addDefaultValue` |
| `rename_column` | `table`, `column`, `new_name` | `renameColumn` |
| `rename_table` | `table`, `new_name` (no mesmo schema) | `renameTable` |
| `create_sequence` | `sequence` (`schema.sequencia`), `start` e `increment` (opcionais) | `createSequence` |
| `rename_sequence` | `sequence`, `new_name` | `renameSequence` |

- Cada coluna de `create_table` e `add_column` tem `name`, `data_type`, `nullable` (padrão `true`), `default` (opcional) e `primary_key` (só em `create_table`).
- O nome é obrigatório em índice, FK, unique e PK, porque o rollback automático (o `DROP`) usa ele.
- `default` (na coluna e em `set_default`) aceita só literal (número, texto entre aspas simples, `true`, `false`, `null`) ou `now()`, `current_date`, `current_time`, `current_timestamp`, `localtime`, `localtimestamp`, `gen_random_uuid()`.
- `set_not_null` em coluna que já é NOT NULL, ou `drop_not_null` em coluna que já aceita nulo, é erro de geração.
- `set_default`, `set_not_null` e `drop_not_null` precisam do estado do escopo lido pelo checker (`scope.scope_schema`). Sem ele, a geração falha com "estado do schema do escopo ainda não foi lido"; tente de novo em instantes.
- Fica fora do modo guiado o que não tem rollback automático (drops, mudar tipo) e o que pede SQL livre (view). Use o modo SQL.

**Modo SQL** (`rollback_sql` é obrigatório):

```json
{
  "title": "Índice em member.name",
  "mode": "sql",
  "scope": "teste",
  "input": {
    "sql": "CREATE INDEX CONCURRENTLY ix_member_name ON iam.member (name);",
    "rollback_sql": "DROP INDEX CONCURRENTLY iam.ix_member_name;"
  }
}
```

- **Arquivo do modo SQL:** um YAML com dois changes `sql`, um para o SQL e outro no `rollback`. Cada lado que tem um bloco `$$` ou `$tag$` (corpo de função, procedure, `DO`) ganha `splitStatements: false`, para o Liquibase não cortar o texto nos `;` de dentro do bloco. Com `CONCURRENTLY`, o changeset ganha `runInTransaction: false`. (O formato "SQL formatado" do Liquibase, usado antes, corta as linhas `--rollback` sempre em `;`, e um rollback com função quebrava.)
- **`scope`:** `whitelabel` (vale para todos os clientes) ou o nome do cliente (ex.: `teste`). O ambiente não é escopo: a versão vai de dev para prod pelo deploy.
- **201:** devolve o detalhe da requisição, como em `GET /requests/{id}`.
  - Se a geração passou: `status = "awaiting_publish"`, com o arquivo em `generated_file`.
  - Se uma regra quebrou: `status = "generation_failed"`, com todos os motivos em `generation_error`. A requisição é gravada mesmo assim.
- **400:** JSON mal formado, ou título sem nenhuma letra ou número (ex.: `.`). Nada é gravado. O `PATCH` segue a mesma regra para o título.

`jira_issue`: a chave de uma demanda do Jira (ex.: `"DB-312"`) ou o link dela. Obrigatório quando o Jira está ligado
no hub (`GET /jira` → `required`); sem ele, 400. O hub confere no Jira com a conta de quem pede (ou a conta de
serviço, se a pessoa não conectou) e guarda a chave e o título; a resposta traz `jira: {key, summary}`. Demanda que
não existe, ou sem conta para conferir, dá 400; Jira fora do ar, 502.

## `POST /requests/preview`

Mesmo corpo de `POST /requests`, mas não grava nada: devolve `{ "file": { "file_path", "content" }, "errors": [] }` com o arquivo que a criação geraria, ou `{ "file": null, "errors": [...] }` com todos os motivos quando a geração falha. Na prévia, o id da requisição é `0` (o arquivo e o changeset ganham o id de verdade na criação). JSON mal formado é recusado com 400, como na criação. O front usa só os `errors`, para mostrar os problemas antes de enviar; o arquivo aparece no detalhe da requisição. Usa o estado do escopo da hora, sem gravar.

## `GET /requests`

Lista as requisições, da mais nova para a mais antiga.

**Filtros:**

| Parâmetro | O que filtra |
| --- | --- |
| `status` | Status da requisição |
| `requester_id` | Quem pediu |
| `scope` | Escopo |
| `mine=true` | Só as suas |
| `q` | Busca no título, na chave do Jira e no login de quem pediu; um número (`17` ou `#17`) acha pelo id |

Também aceita `limit` e `cursor`. Cada item tem os mesmos campos da requisição, sem `migrations` e sem `generated_file`.

## `GET /requests/{id}`

Detalhe da requisição, com o pipeline inteiro:

```json
{
  "id": 1, "title": "Adicionar email em member", "mode": "guided", "scope": "whitelabel",
  "status": "awaiting_dba", "generation_error": null,
  "branch": "migration/1-adicionar-email-em-member", "publish_error": null, "reverts_version": null,
  "requester": { "id": 1, "github_login": "dev-ana", "name": "Ana (dev)" },
  "input": { "operations": [ ... ] },
  "generated_file": { "file_path": "changelogs/whitelabel-dev/r1_adicionar-email-em-member.yaml", "content": "..." },
  "migrations": [
    {
      "id": 1, "commit_sha": "39485e3d...", "pr_url": "local:migration/1-adicionar-email-em-member",
      "changeset_id": "r1-adicionar-email-em-member", "file_path": "changelogs/whitelabel-dev/r1_...yaml",
      "is_latest_commit": true, "version_number": null, "latest_check_status": "succeeded",
      "generated_sql": "ALTER TABLE iam.member ADD email VARCHAR(255);",
      "warnings": [],
      "check_runs": [ { "id": 1, "status": "succeeded", "result": { "steps": [ ... ] }, "log": "..." } ],
      "decisions": []
    }
  ],
  "created_at": "...", "updated_at": "..."
}
```

`migrations` vem do commit mais novo para o mais antigo. Em cada check, o campo `result` traz:

| Campo | O que é |
| --- | --- |
| `steps` | Lista de passos, cada um com `name`, `status` (`passed`, `failed` ou `skipped`), `seconds` e `detail` |
| `generated_sql` | SQL do changeset, tirado do dry-run |
| `rollback_sql` | SQL que desfaz o changeset (`liquibase rollback-count-sql`, antes do passo desfazer). É a base da reversão da versão |
| `lint` e `warnings` | Achados do lint, com `rule`, `level`, `message` e `statement` (`lint` tem todos; `warnings` é só o recorte dos avisos). `rule` é o nome da regra do Squawk (por exemplo `adding-required-field`, `require-concurrent-index-creation`) ou `irreversible`, a regra própria |
| `schema_diff` | Diferença do schema antes e depois de aplicar |
| `baseline` | A baseline usada no check (ver a baseline por escopo em `uso.md`) |
| `error` | Preenchido só quando o status é `error` |

## `PATCH /requests/{id}`

Corrige uma requisição. Só quem pediu pode corrigir, e só nos status `generation_failed`, `rejected`, `awaiting_dba` e `approved`.

```json
{ "title": "Adicionar email em member (corrigido)", "input": { "operations": [ ... ] } }
```

Os campos são `title`, `scope`, `input` e `jira_issue`, e é preciso mandar pelo menos um. O `input` tem que ser do mesmo modo da requisição.

`jira_issue`: uma chave (ou link) troca a demanda, ausente mantém; `null` tira, mas só com o Jira desligado no hub
(com ele, 400). Mandar só `jira_issue` não gera o
arquivo de novo: o status e a aprovação continuam como estão.

- **200:** a geração rodou de novo. A requisição vai para `awaiting_publish`, e o publisher vai fazer um commit novo, que invalida qualquer aprovação anterior. Se a geração falhar, ela fica em `generation_failed`.
- **403:** você não é quem pediu.
- **409:** a requisição está em `awaiting_publish`, `awaiting_checks`, `checking` ou `merged`.

## `GET /migrations/{id}`

Uma migration, ou seja, um commit do PR. Vem com `generated_sql`, `warnings`, `latest_check_status` e `check_outdated` (o último check rodou sobre outra base: entrou versão nova na `main` do escopo; não dá para aprovar até o novo teste).

## `GET /review-queue` (DBA)

Lista as requisições que estão esperando o DBA, da mais antiga para a mais nova (paginada por `cursor`; a tela junta todas as páginas e pagina a lista, 7 por página). Entra na fila a requisição que cumpre todas estas condições:
- está em `awaiting_dba`;
- o commit mais recente dela passou no último check;
- esse commit ainda não tem decisão de DBA.

Cada item vem assim:

```json
{ "request": { ... }, "migration": { ..., "generated_sql": "...", "warnings": [ ... ] } }
```

## `POST /migrations/{id}/decisions` (DBA com `can_approve`)

```json
{ "decision": "approved", "reason": "Revisado, ok", "acknowledge_irreversible": false }
```

- **`decision`:** `approved` ou `rejected`.
- **`reason`:** obrigatório, e não pode ser só espaços.
- **`acknowledge_irreversible`:** só importa ao aprovar. Precisa ser `true` quando o último check tem aviso `irreversible`.

**201:** devolve a decisão. Reprovada, a requisição vai para `rejected`. Aprovada, vai para `merged`: na mesma transação, vira a próxima versão da linha do escopo (`WL 43`, `flamengo 8`), e as outras requisições do escopo em andamento (todas, se é whitelabel) são testadas de novo.

| Erro | Quando |
| --- | --- |
| 403 | O usuário não é DBA ou não tem `can_approve`, ou é quem pediu e está tentando **aprovar** (reprovar a própria pode) |
| 409 | Não é o commit mais recente, o último check não passou, o commit já tem decisão de DBA, a requisição não está em `awaiting_dba`, o check está desatualizado ou falta `acknowledge_irreversible` |
| 502 | Falha no Git ao aprovar. Nada foi gravado (nem a decisão); dá para tentar de novo |

## `POST /migrations/{id}/check-runs` (DBA)

O "testar agora": coloca um check novo na fila. Ele roda o mesmo fluxo de sempre, do zero.

- **202:** devolve o check em `queued`, com `requested_by` = o DBA que chamou. Nos checks automáticos, `requested_by` é `null`. Se o commit é o mais recente e ainda não tem decisão de DBA, a requisição volta para `awaiting_checks`, e o resultado do check novo passa a valer para ela.
- **409:** já existe um check em `queued` ou `running` para esse commit, ou a migration já foi aprovada (os checks valem até aí: o arquivo já está na `main`, e o checker o incluiria duas vezes). Para mudar uma versão, reverta-a (`POST /versions/{n}/revert`) ou crie uma requisição nova.

## `GET /releases`

As versões, uma por requisição aprovada, da mais nova para a mais antiga. Filtro `scope` (só a linha dele) e `limit` (até 200). Cada uma traz `label` (`WL 43`, `flamengo 8`), `scope`, `number` (a posição na linha do escopo), `version_number` (a ordem interna de aplicação), `request_id`, `title`, `created_at` e `created_by` (quem aprovou). `GET /releases/{id}` devolve uma só.

## `POST /releases/{id}/revert` (DBA)

Reverte a versão **para a frente**: cria uma requisição no modo SQL, título `Reverte WL 43: <título>`, no mesmo escopo, com `sql` = o rollback da versão e `rollback_sql` = o SQL dela. Aprovada, vira a próxima versão da mesma linha. Responde **201** com o detalhe da requisição. 409 se a versão já tem reversão, ou é do modo guiado sem o rollback guardado.

## `POST /requests/{id}/merge` (`can_approve`, obsoleto)

Só para requisição que ficou em `approved` antes de a aprovação já criar a versão: termina essa aprovação. Pede o check em dia. Responde com o detalhe da requisição.

## `GET /versions`

As versões, da maior para a menor: `version_number`, `request_id`, `title`, `scope`, `merged_at` e `merge_commit_sha`. Filtro `scope`; paginação por `cursor` (o número da última versão da página).

## `GET /target-databases`

Os bancos de destino ativos, com `current_version` (a maior versão aplicada, ou `null`) e `pending_count` (versões mergeadas que valem para o banco e ainda não foram aplicadas). Uma versão vale para o banco se o escopo é `whitelabel` ou o cliente do banco. Filtros `client` e `environment`. A conexão não sai por aqui (ver Bancos de destino, abaixo).

## `GET /version-matrix`

Todas as versões (da maior para a menor) e todos os bancos ativos (com os campos de `GET /target-databases`). Cada banco traz `cells`: uma por versão, na mesma ordem, com o `state`:

| `state` | Quando |
| --- | --- |
| `not_applicable` | A versão é de outro banco ou de outro ambiente |
| `running` | O último deploy da versão no banco está `queued` ou `running` |
| `applied` | Aplicada (view `flow.applied_migrations`) |
| `failed` | O último deploy da versão no banco falhou e ela não está aplicada |
| `pending` | Vale para o banco e não está aplicada |

Sem paginação no protótipo.

## `GET /git-tree`

A árvore do Git (a página de uma versão usa para mostrar as reversões), lida do banco do hub (cada commit e cada merge que o hub faz fica em `flow.migrations`), não do `git log`. Funciona igual com o Git local e com o GitHub.

- `main_version`: a maior versão mergeada (ou `null`).
- `targets`: os bancos ativos, com os campos de `GET /target-databases`.
- `branches`: uma por requisição com ao menos um commit. Primeiro as abertas (o último commit mais recente primeiro), depois as mergeadas (da maior versão para a menor). Cada uma com `request_id`, `title`, `status`, `scope`, `branch`, `requester_login`, `approved_by` (último DBA que aprovou), `version_number`, `merge_commit_sha`, `merged_at`, `file_path`, `reverts_version`, `reverted_by_version`, `applied_on` (ids dos bancos com a versão aplicada) e `commits`: do mais recente para o mais antigo, com `commit_sha`, `created_at`, `check_status` (do último check do commit, ou `null`) e `lint_findings`.

As branches são desenhadas uma depois da outra, sem cruzar: uma branch que saiu antes de um merge e foi mergeada depois aparece inteira acima dele. Sem paginação no protótipo.

## `GET /scopes`

Os escopos: `whitelabel` primeiro e depois os clientes (com banco ativo, usados em requisições ou com v0). Cada item tem `scope`, `schema_ready` (o checker já leu o schema do escopo: v0 + versões) e `configured` (o escopo está cadastrado em Gestão → Escopos, e não só citado numa requisição). A tela Diagramas mostra só os `configured`.

## `GET /scopes/{escopo}/schema`

O schema do escopo na versão atual da `main` (v0 do escopo + versões que valem para ele), lido pelo checker em `scope.scope_schema`. O modo guiado do front navega por aqui.

- `scope`, `main_version`, `baseline`, `taken_at`;
- `schemas`: em ordem alfabética, cada um com `tables` e `sequences`. Cada tabela tem `columns` (na ordem da tabela, com `type`, `nullable`, `default`, `primary_key`, `identity`), `indexes` (`name`, `columns`, `unique`, `primary`) e `foreign_keys` (`name`, `columns`, `references_table`, `references_columns`).
- `schema_order`: os schemas na ordem em que apareceram no escopo. Um novo entra no fim, e um que saiu do banco guarda o lugar. Os Diagramas dão a cor por essa ordem, então um schema novo não troca a cor dos outros.

404 enquanto o checker ainda não leu o escopo (ele lê com a fila de checks vazia). Escopo fora do formato (`<cliente>:<dev|stg|prod>`): 400.

## Bancos de destino (Gestão, só gestor)

- `GET /admin/scopes`: os escopos cadastrados (`whitelabel` primeiro), com a v0 (`v0`: o registro de `GET /baselines`) e quantos bancos ativos cada um tem.
- `POST /admin/scopes` `{name, sql}`: cadastra o escopo e a v0 dele (dump só de schema, em SQL puro), gravada em `baselines/<escopo>.sql` na `main` do repositório de changelogs. A v0 é fixa: não há como trocar. 409 se o escopo já existe; 400 se o arquivo não serve (formato custom do `pg_dump`, vazio) ou o nome é inválido; 502 se o Git falhou (nada fica gravado).
- `GET /admin/target-databases`: os bancos, com o escopo (`client`) e a conexão (`host`, `port`, `database`, `username`, `has_password`; a senha nunca sai). `from_env` = conexão das variáveis de ambiente (testes).
- `POST /admin/target-databases` `{client, environment, host, port?, database, username, password}`: cadastra um banco no escopo `client`, que precisa existir (409 se não existe). 201. 409 também se o banco já existe ou se o servidor não tem `HUB_SECRETS_KEY`.
- `PATCH /admin/target-databases/{id}` `{host?, port?, database?, username?, password?, is_active?}`: a senha só muda se vier.

## Baselines (versão 0)

- `GET /baselines`: as v0 registradas, uma por escopo (`scope`, `file_path`, `commit_sha`, `sha256`, `size_bytes`, `created_at`, `created_by`).

## `GET /target-databases/{id}/applied-migrations`

As versões aplicadas no banco, da maior para a menor, pela view `flow.applied_migrations` (o último deploy `succeeded` de cada migration foi um `apply`). Cada uma traz `request_id` e `title`, `reverted_by` (a versão que a reverteu, já mergeada) e `revert_request_id` (a requisição de reversão aberta ou mergeada).

## `GET /target-databases/{id}/pending`

Prévia de um deploy: as versões que `POST /deployments` com o mesmo `to_version` aplicaria, da menor para a maior, cada uma com `title`, `scope`, `file_path`, `changeset_id` e o `generated_sql` do check (o SQL do `liquibase update-sql` daquele changeset). Sem `to_version`, todas as pendentes. A API não acessa o banco de destino.

## `POST /deployments` (`can_deploy_<ambiente do banco>`)

```json
{"target_database_id": 1, "to_version": 7}
```

Cria um deploy `apply` em `queued` para cada versão pendente no banco até `to_version`, na ordem, e responde **202** com eles. O `hub-deployer` aplica uma de cada vez com o Liquibase:
1. se o changeset já está na `databasechangelog` do banco, o deploy fica `succeeded` sem rodar o Liquibase, e o `log` diz que a versão já estava aplicada;
2. senão, roda `liquibase update` só com o arquivo da versão e o filtro `whitelabel-<ambiente> or <cliente>-<ambiente>`;
3. confere que o changeset entrou na `databasechangelog` e grava o `liquibase_deployment_id`.

Se uma versão falha, ela fica `failed`, com a saída do Liquibase no `log`, e as seguintes ficam `canceled`. A senha do banco nunca aparece no `log`.

| Erro | Quando |
| --- | --- |
| 400 | Campo faltando, `to_version` menor que 1, ou campo a mais |
| 403 | Não é DBA |
| 404 | O banco não existe ou está inativo |
| 409 | `to_version` não é uma versão mergeada; nada pendente até ela; já há deploy `queued` ou `running` no banco; ou o banco não é de dev e alguma versão ainda não está aplicada no dev do mesmo cliente (o `detail` lista quais) |

## `POST /target-databases/{id}/move` (`can_deploy_<env>`)

```json
{ "whitelabel": 43, "client": 8, "override_reason": "opcional, só DBA" }
```

Leva o banco para o par `WL.X`, subindo ou descendo cada linha. É o que a tela do banco usa. Primeiro um `rollback` para cada versão que passou do destino, na ordem inversa da que entrou neste banco; depois um `apply` para cada uma que falta, na ordem de aprovação. Responde **202** com os deploys, em `queued`; se um falha, os seguintes ficam `canceled`.

| Erro | Quando |
| --- | --- |
| 403 | Sem a permissão de deploy do ambiente, ou quem não é DBA mandou `override_reason` |
| 409 | O banco já está nesse par; a linha não vai até lá; uma versão do cliente precisa de uma WL maior (`min_whitelabel`, em `pending` e `applied-migrations`); fora da ordem de promoção (só para aplicar), sem motivo; ou há deploy em andamento |

## `POST /versions/{n}/revert` (DBA)

Reverte a versão `n` **para a frente**: cria uma requisição no modo SQL, título `Reverte v<n>: <título>`, mesmo escopo e `reverts_version = n`, com `sql` = o rollback da versão e `rollback_sql` = o SQL dela. No modo SQL, os dois vêm da própria requisição; no modo guiado, do último check que guardou `result.rollback_sql`. Responde **201** com o detalhe da requisição, que segue o caminho normal (publicação, check, aprovação) e vira a próxima versão.

| Erro | Quando |
| --- | --- |
| 403 | Não é DBA |
| 404 | A versão não existe |
| 409 | A versão já tem uma reversão aberta ou mergeada, ou é do modo guiado sem o rollback guardado (checada antes da captura): crie a reversão à mão, no modo SQL |

## `POST /target-databases/{id}/rollback` (`can_deploy_<ambiente do banco>`) — emergência

```json
{"to_version": 3}
```

Rollback direto, para emergência: o caminho normal para desfazer uma versão é `POST /versions/{n}/revert`, porque o deploy é linear e uma versão desfeita só num banco volta no próximo deploy. Volta o banco até a versão `to_version`: cria um deploy `rollback` em `queued` para cada versão aplicada nele acima dela (pela view `applied_migrations`), **da maior para a menor**, e responde **202**. `to_version: 0` desfaz tudo o que o hub aplicou. O `hub-deployer` desfaz uma de cada vez:
1. se o changeset não está na `databasechangelog` do banco, a versão já foi desfeita fora do hub: `succeeded` sem rodar o Liquibase, e o `log` diz isso;
2. senão, roda `liquibase rollback-count --count=N` com um changelog só com o arquivo da versão (N: quantos changesets o banco tem do mais novo até ela; os que vieram depois ficam, porque não estão nesse changelog) e o filtro `whitelabel-<ambiente> or <cliente>-<ambiente>`;
3. confere que o changeset saiu da `databasechangelog`. O `liquibase_deployment_id` do rollback é o do deploy que ele desfez. O `log` avisa que a versão voltou a ficar pendente e que o próximo deploy a aplica de novo.

Se a versão teve aviso de operação irreversível no check, o rollback roda normalmente e o `log` lembra que ele recria a estrutura, mas não os dados. A confirmação de operação irreversível é na aprovação. Não há regra de ambiente. Se um rollback falha, os seguintes ficam `canceled`. Depois do rollback, as versões desfeitas voltam a ser pendentes no banco; num banco de dev, isso também faz prod recusar essas versões até elas voltarem para dev.

| Erro | Quando |
| --- | --- |
| 400 | `to_version` faltando ou negativo, ou campo a mais |
| 403 | Não é DBA |
| 404 | O banco não existe ou está inativo |
| 409 | O banco já está em `to_version` ou abaixo, ou já há deploy `queued` ou `running` nele |

## `GET /deployments` e `GET /deployments/{id}`

Os deploys (`kind` `apply` ou `rollback`), do mais novo para o mais antigo, com `status` (`queued`, `running`, `succeeded`, `failed`, `canceled`), `executed_by`, `liquibase_deployment_id` e o `log`. Filtros `target_database_id`, `version_number` e `status`; paginação por `cursor` (o id do último deploy da página).

---

## Tokens pessoais (integração com IA)

- `GET /me/tokens`: as chaves ativas do usuário (sem o valor).
- `POST /me/tokens` `{name, expires_in_days}`: gera uma chave `hub_...`. O valor só vem nesta resposta; o hub guarda
  o SHA-256. Pede `can_create`; "como outra pessoa" dá 409. `expires_in_days` de 1 a 365 (padrão 90) ou nulo, sem validade.
- `DELETE /me/tokens/{id}`: revoga uma chave sua.
- `GET /tokens` e `DELETE /tokens/{id}` (gestor): as chaves ativas de todos, com o login do dono, e a revogação.

## Ambientes locais

Como funciona: [Ambientes locais](arquitetura/ambientes-locais.md). As de `/local` usam a sessão e só mostram o PC de quem
chama ("como outra pessoa" dá 409):

- `GET /local`: o agente (`connected`, `last_seen_at`) e os containers, com versão, estado, passos e erro.
- `GET /local/options`: os escopos com v0 e as versões de cada um.
- `GET /local/preview?scope=&mirrors=`: o que entraria num container criado agora.
- `GET /local/envs/{id}/versions`: o que está no container, o que falta e o que foi mudado na mão (`changes`, da última comparação).
- `POST /local/key`: gera a chave do agente (só aparece aqui) e invalida a anterior. `DELETE /local/key` desconecta o PC.
- `POST /local/envs` `{scope, mirrors}`: cria. `mirrors`: `latest`, `dev`, `stg` ou `prod`.
- `POST /local/envs/{id}/{start|stop|retry|update|check|recreate}`, `DELETE /local/envs/{id}` (apaga; numa criação, cancela) e
  `GET /local/envs/{id}/log`.

As ações respondem 202 e vão para a fila do agente; com ele desconectado, 409. As rotas `/local-agent/...` são só do agente,
com a chave dele em `Authorization: Bearer`.

## Discord (vínculo da conta, página Integrações)

- `GET /me/discord`: `{configured, linked, username, linked_at}`. `configured` falso quando o hub não tem
  `HUB_DISCORD_CLIENT_ID`, `HUB_DISCORD_CLIENT_SECRET` e `HUB_DISCORD_REDIRECT_URI`.
- `GET /me/discord/link`: 302 para a autorização do Discord (OAuth2, escopo `identify`). "Como outra pessoa" dá 409.
- `GET /me/discord/callback`: a volta do Discord. Quem está vinculando vem no `state` assinado (cookie
  `hub_discord_state`, Lax), porque o cookie de sessão (Strict) não volta numa navegação vinda de outro site. Sempre
  302 para `/integrar?discord=<ok|cancelado|state|erro|em_uso>`; `em_uso`: a conta já está com outra pessoa.
- `DELETE /me/discord`: desvincula.

Os alertas saem pelas regras de **Gestão → Alertas** (abaixo). Cada etapa do fluxo grava o evento em
`notify.alert_events` na mesma transação da mudança, e só se existe regra ativa para ele. Quem manda é o serviço
`hub-notifier` (`python -m app.notifier`): cruza o evento com as regras, grava as entregas (canal e DM) em
`notify.notifications` e manda; se a pessoa fechou as DMs, só um aviso no canal do sistema, sem o conteúdo, no máximo um
por dia. As regras `queue.dba_stale` lembram, no horário útil (padrão seg a sex, 9h às 18h, `America/Sao_Paulo`), das
requisições paradas na Fila do DBA há mais de `params.stale_hours` horas úteis; cada uma só volta ao lembrete depois de
mais esse tanto de horas úteis.

## Jira (demanda da requisição)

Só leitura. Cada pessoa conecta a própria conta (OAuth 2.0 da Atlassian) e o hub busca com ela; a conta de serviço
(`HUB_JIRA_EMAIL`, `HUB_JIRA_API_TOKEN`), se existir, só confere a demanda colada por quem não conectou.

- `GET /jira`: `{configured, required, base_url, can_connect, can_paste, connected, account}`. `required`: toda
  requisição nova precisa da demanda. O link de uma demanda é `<base_url>/browse/<chave>`.
- `GET /jira/issues?q=&mine=&cursor=`: uma página (20) de demandas
  `{key, summary, type, type_icon, status, status_category, project, project_key, updated, url}` e `next` (vai em
  `cursor` para a próxima; nulo na última). `mine=true`: as da pessoa, sem as concluídas. Sem `mine` e sem texto: as
  que ela abriu por último. Com texto: cada palavra como prefixo no título (sem resultado, no texto todo; o `next`
  começa com `t:`); `COB-` é só o projeto e `COB` traz o projeto e os títulos. Ordem: vistas por último, depois as que
  mudaram por último. Chave digitada vem primeiro; link colado traz só ela. 409 se a pessoa não conectou o Jira.
- `GET /jira/issues/{key}`: uma demanda com o status de agora (cache de 60 s), para o cartão dos detalhes. 404 se
  não existe.
- `GET /jira/issues/{key}/details`: a demanda inteira para a gaveta dos detalhes: `description` (ADF), `priority`,
  `assignee`/`reporter` (`{name, avatar}`), `labels`, `created`, os últimos 20 `comments`, o `epic` de que ela faz
  parte (pai que agrupa ou primeira ligada acima na hierarquia) e, se ela agrupa, `children` (`items` com o
  responsável, `total`, `done`, `in_progress`, `todo`, `more`). Cache de 60 s.
- `GET /jira/icon?path=`: o ícone do tipo (`type_icon`), buscado no Jira e guardado em memória.
- `GET /jira/avatar?url=`: a foto (`avatar`) de quem aparece na demanda. Só endereços de foto da Atlassian e do
  Gravatar, por https, sem seguir redirecionamento; sem foto no Gravatar, a imagem padrão da Atlassian (as iniciais).
- `GET /me/jira/link` → Atlassian → `GET /me/jira/callback` → `/integrar?aba=jira&jira=<ok|cancelado|state|sem_acesso|erro>`;
  `DELETE /me/jira` desconecta.

Erros: 409 quando a conexão da pessoa expirou ou foi recusada (conectar de novo); 502 quando o Jira limita (429), nega
(403) ou não responde.

## Alertas (`/alerts`, gestor)

Tudo pede `can_manage_users` (403 para os outros).

- `GET /alerts/catalog`: os eventos (chave, grupo, nome, variáveis com o valor de exemplo, variáveis dos itens do
  periódico, links e filtros aceitos, se tem quem pediu e quem fez), os links dos botões e os nomes de exemplo das
  menções. É o que a tela usa para montar a regra e a prévia.
- `GET /alerts/rules`: `{items}`, por nome. Cada regra tem os campos do corpo abaixo mais `id`, `seed_key` (as regras
  de fábrica), `created_at`, `updated_at` e `updated_by_login`. `conditions` e `template` vêm completos, com os
  padrões; `params` só com os valores numéricos.
- `POST /alerts/rules` (201), `GET`, `PUT` e `DELETE /alerts/rules/{id}` (DELETE 204), `PATCH /alerts/rules/{id}` com
  `{enabled}`. O corpo: `name`, `event`, `enabled`, `conditions` (filtros), `channel_id`, `role_ids` (marcados no
  canal), `user_ids` (DM), `mention_user_ids` (marcados no canal), `dm_requester`, `dm_actor`, `template` (layout `v2`
  ou `embed`, cor, emoji, título, link do título, descrição, campos, imagem, botões, rodapé) e `params`. Recusa (400):
  regra sem destino, cargo ou pessoa marcada sem canal, DM para quem pediu ou quem fez num evento que não tem, filtro
  ou link que o evento não aceita, `{{variável}}` que o evento não tem, pessoa inexistente ou inativa.
- `GET /alerts/discord`: `{configured, error, channels, roles, emojis}` do servidor do bot (`HUB_DISCORD_GUILD_ID`):
  canais de texto e de anúncio com a categoria, cargos (sem `@everyone` e sem os de integração) e emojis. Sem token ou
  servidor: `configured` falso e listas vazias. Erro do Discord: `error` com a mensagem. Cache de 60 s.
- `GET /alerts/people?q=&limit=`: pessoas ativas, por login ou nome (limite 20, até 50), com `discord_user_id`.
- `POST /alerts/test` com `{rule, target}`: manda a mensagem da regra com os valores de exemplo, marcada como teste.
  `target` `channel`: só a entrega do canal (409 se a regra não tem canal); `me`: a DM de quem chamou, sem marcar
  ninguém (409 sem o Discord vinculado ou "como outra pessoa"). Responde `{sent: [{kind, to}]}`. 503 sem o bot, 502 se
  o Discord recusa (sem permissão no canal, DM fechada).

## Home (`/overview`) e contagens

- `GET /overview`: o que a home mostra. `stages` (quanto há em cada etapa, dos checks ao deploy), `waiting` (o que só
  anda se quem chamou agir, conforme as permissões dele: `fix_request`, `review`, `drift_fix`, `merge`, `close_release`,
  `deploy`; no máximo 12, com o total em `waiting_total`), `mine` (as últimas requisições dele), `targets` (como em
  `GET /target-databases`) e `events` (os 6 últimos). Reprovada há mais de 30 dias sai do `waiting`.
- `GET /requests/counts?mine=`: `{counts: {status: n}}`. Status sem requisição não aparece. `awaiting_dba` é a Fila do
  DBA (a view `flow.dba_queue`, a mesma do `GET /review-queue`): a requisição em `awaiting_dba` que está sendo testada de
  novo (`retesting: true` na requisição) conta em `checking`, e o filtro `GET /requests?status=` segue a mesma regra.
  Assim o menu, a home, a lista e a fila dão o mesmo número.

Enquanto um check roda, `progress` no check traz os passos já terminados (`name`, `status`, `seconds` e, no
`lint`, `findings`: quantos achados); no fim volta a nulo e vale o `result`.

## Status (`/status`, gestor)

- `GET /status`: o que cada processo está fazendo agora, para a tela Status. `processes` traz sempre checker, publisher,
  deployer e notifier, nessa ordem. Cada um tem `state` (`working`, `idle`, `disabled` para o notifier sem token,
  `down` sem sinal há mais de 30 s, `unknown` se nunca mandou sinal), o trabalho de agora em `now` (com os passos do
  check, da versão ou da publicação, ou o lote do deploy por versão em `deploy`), a fila (`queue`, no máximo 8, com o
  total em `queue_count`), `recent` (os 5 últimos), `history` (os 30 últimos, `ok: false` é erro do hub) e os números
  do cartão (`avg_seconds`, `last_24h`, `last_hour`). O publisher traz também `attention` (as requisições que falharam no
  Git) e `last_release`. O sinal vem de `hub.process_heartbeats`; o resto, das filas.

## Linter (`/lint`, gestor)

Tudo pede `can_manage_users` (403 para os outros), menos o `review`. Vale para os próximos checks.

- `GET /lint/rules`: `{builtin, house}`. `builtin` são as regras prontas (Squawk e `irreversible`), com `group`,
  `title`, `level`, `default_level` e `levels` (os níveis aceitos); `house`, as da casa.
- `PATCH /lint/rules` com `{changes: [{key, level}]}`: muda vários níveis, dos dois tipos, tudo ou nada. `level` é
  `off`, `warning` ou `error`. 400 para nível que a regra não aceita; 404 para regra que não existe.
- `POST /lint/house-rules` (201), `PUT` e `DELETE /lint/house-rules/{key}` (DELETE 204). O corpo: `target` (o
  objeto), `kind` (o que conferir), `level` e `message`, mais `params` nas montadas na tela (o nome é a frase da regra,
  gerada pela API) ou `name` e `pattern` nas de expressão regular (`name`, `require` e `forbid`). O `params` de cada
  `kind` está no contrato. 400 para `params` ou expressão inválidos e para combinação que o objeto não aceita; 409 para
  nome repetido.
- `POST /lint/example` com `{target, kind, params}`: `{name, ok, bad, why}`, a frase da regra, um SQL que passa, um que
  ela acusa e o motivo. Os exemplos são conferidos pelo motor; nulos se ele não confirmar.
- `POST /lint/test` com `{rule, sql}`: roda a regra, salva ou não, e responde `{matched, findings}`. Não grava nada.
- `POST /lint/review` com `{sql}` ou `{operations}` (as do modo guiado), para qualquer pessoa logada: as regras da casa
  ligadas e o que elas acusam, `{rules, findings, error}`. `checked` em cada regra diz quantos objetos ela conferiu e
  `index` em cada achado, o comando ou a operação. Sem o Squawk. No guiado, `later` marca as
  regras que leem o texto do comando e só são conferidas no check. As de formato vêm como `name`, com a expressão e um
  `hint` em português.

## MCP (`/api/v1/mcp`)

Servidor MCP em HTTP streamable, sem sessão (cada chamada é independente), resposta JSON. Autentica por
`Authorization: Bearer hub_...` (sem chave: 401). Não está no `openapi.yaml`, porque não é REST: é JSON-RPC do MCP.

| Ferramenta | O que faz |
| --- | --- |
| `listar_escopos` | Os escopos e se o schema de cada um já foi lido. |
| `descrever_schema(escopo, busca?, tabela?)` | Sem filtro: schemas e quantas tabelas; `busca`: até 30 tabelas cujo nome ou coluna contém o texto; `tabela`: colunas, índices e FKs. |
| `previa_requisicao(requisicao)` | O changeset que seria gerado, ou os erros. Sem erros, devolve o `preview_id`. |
| `criar_requisicao(requisicao, preview_id)` | Cria no nome do dono da chave, com `created_via = mcp`. Exige o `preview_id` do mesmo conteúdo. |
| `corrigir_requisicao(id, requisicao, preview_id)` | Corrige uma requisição sua (requisição inteira, mesmo modo). Mesma regra do `preview_id`. |
| `status_requisicao(id)` | Status, erro de geração, passos que falharam no último check e decisões, com o link. |
| `minhas_requisicoes(limite?)` | As requisições do dono da chave, da mais recente para a mais antiga. |

`requisicao` tem o mesmo formato do corpo de `POST /requests`, com `jira_issue` (obrigatório com o Jira ligado). O `preview_id` é um HMAC
do conteúdo com o segredo da sessão do hub e o id do usuário: mudar qualquer campo depois da prévia pede prévia nova.
Com `jira_issue`, a prévia confere a demanda e devolve `jira` (chave, título, status, projeto, link); `status_requisicao`
e as respostas de criar e corrigir também trazem `jira`. Em `corrigir_requisicao`, sem `jira_issue` a demanda que já
está vinculada continua. Não há ferramenta de busca no Jira: a IA só usa a chave ou o link que a pessoa informar.

## Rotas do contrato ainda não implementadas

Estas rotas estão em `openapi.yaml`, mas ainda não existem na API; chamar qualquer uma dá 404:
- `POST /webhooks/github` (não é necessário: o merge é sempre feito pelo hub)
