# Banco do hub (ERD)

O banco do hub é um Postgres 16 (`hub-db`), com um schema por assunto. Guarda o estado de cada requisição, versão,
deploy e alerta, e também as filas dos processos ([Filas](filas.md)). O SQL é puro, sem ORM: as consultas estão no
código, perto de quem as usa.

| Schema | O que guarda |
| --- | --- |
| `flow` | O caminho de uma mudança: requisição, migration, check, decisão, versão e deploy |
| `scope` | Os escopos: a v0, o schema lido e os bancos de destino de cada um |
| `auth` | Pessoas e acesso: usuários, cargos, permissões, chaves do MCP e contas do Jira |
| `drift` | As comparações de drift e as correções delas |
| `notify` | Os alertas do Discord: regras, eventos, entregas e lembretes |
| `lint` | As regras do linter que o gestor muda |
| `local` | Os ambientes locais: o agente de cada pessoa, os containers e a fila dele |
| `hub` | Os processos do próprio hub: o sinal de vida da tela Status |

- **Como o código acha as tabelas:** as consultas citam a tabela sem o schema (`FROM requests`), e toda conexão com o
  banco do hub usa o `search_path` com todos eles (`CONN_OPTIONS`, em [`backend/app/db.py`](../../backend/app/db.py)).
  Por isso o nome de uma tabela não se repete entre schemas; o `test_db_schema.py` confere os dois. No `psql`, cite o
  schema: `SELECT * FROM flow.requests`. O `public` só tem as tabelas de controle do Liquibase.
- **Quem muda o schema:** as migrations em [`db/changelog/changes/`](../../db/changelog/changes/), aplicadas pelo
  `hub-migrate` a cada subida. Como mudar está em [Desenvolvimento](../desenvolvimento.md#mudar-o-schema-do-hub).
- **Descrições:** a coluna "O que é" vem do `COMMENT ON TABLE` de cada tabela. Tabela nova ganha um `COMMENT` na
  própria migration.
- **Diagramas:** um por schema, para cada um caber na tela. As setas ficam no schema da tabela que tem a FK. Quase
  toda tabela aponta para `users` (quem pediu, quem fez): fora do `auth`, essas FKs aparecem só como `FK` na coluna,
  sem seta.

O trecho abaixo é gerado por [`scripts/diagrams/erd.py`](../../scripts/diagrams/erd.py), que lê o schema do banco
depois das migrations. Não edite à mão: mudou o schema, rode

```bash
docker compose up -d hub-migrate
docker compose exec -T hub-db psql -U "$HUB_DB_USER" -d "$HUB_DB_NAME" -Atc "$(python3 scripts/diagrams/erd.py --sql)" | python3 scripts/diagrams/erd.py --write docs/arquitetura/banco.md
```

Tabela nova que não está em nenhum schema do script faz ele falhar: ponha-a em `SCHEMAS`, no próprio script.

<!-- erd:inicio -->

### `flow`: requisição, check, versão e deploy

| Tabela | O que é |
| --- | --- |
| `requests` | Requisições. input guarda os campos do modo guiado ou o SQL colado no modo sql. |
| `migrations` | Uma linha por commit do PR. O SQL e o rollback ficam no changelog, no Git; o registro de aplicação fica na databasechangelog de cada banco. version_number é dado no merge (inteiro global, na ordem dos merges) e define a ordem de aplicação, que o hub também grava em changelogs/changelog.yaml na main. |
| `check_runs` | Checks de uma migration (lint, dry-run com update-sql, testes, reversibilidade). result guarda o resultado estruturado, inclusive o SQL do update-sql. |
| `decisions` | Aprovações e reprovações, sempre com motivo. Só insert (hub_app não tem UPDATE/DELETE). A decisão aponta para o commit (migration_id): um commit novo não tem decisão e volta para a fila. |
| `releases` | Versões: uma por requisição aprovada, numerada na linha do escopo (WL 43, flamengo 8). |
| `deployments` | Uma linha por migration x banco x tentativa. Registra quem rodou (o Liquibase não guarda). liquibase_deployment_id liga o deploy às linhas da databasechangelog do banco. canceled: não rodou porque uma versão menor do mesmo deploy falhou antes. |

```mermaid
erDiagram
    requests {
        bigint id PK
        bigint requester_id FK
        text title
        text mode
        jsonb input
        text status
        timestamptz created_at
        timestamptz updated_at
        text scope
        text generation_error
        text branch
        text publish_error
        int reverts_version
        jsonb schema_facts
        int schema_version
        text created_via
        timestamptz awaiting_dba_since
        text jira_issue_key
        text jira_issue_summary
        bigint reverts_release_id FK
        bigint keeps_drift_target_id FK
        bigint keeps_drift_check_id FK
        int publish_failures
        timestamptz publish_retry_at
    }
    migrations {
        bigint id PK
        bigint request_id FK
        text changeset_id
        text file_path
        text scope
        text pr_url
        text commit_sha
        int version_number
        timestamptz merged_at
        text merge_commit_sha
        timestamptz created_at
        bigint release_id FK
    }
    check_runs {
        bigint id PK
        bigint migration_id FK
        text status
        jsonb result
        text log
        timestamptz created_at
        timestamptz started_at
        timestamptz finished_at
        bigint requested_by FK
        text scope
        bigint batch
        jsonb progress
    }
    decisions {
        bigint id PK
        bigint migration_id FK
        text decision
        text origin
        bigint user_id FK
        bigint check_run_id FK
        text reason
        timestamptz created_at
    }
    releases {
        bigint id PK
        text scope
        timestamptz created_at
        bigint created_by FK
        int number
    }
    deployments {
        bigint id PK
        bigint migration_id FK
        bigint target_database_id FK
        text kind
        text status
        bigint executed_by FK
        varchar liquibase_deployment_id
        text log
        timestamptz created_at
        timestamptz started_at
        timestamptz finished_at
        text override_reason
    }
    check_runs |o--o{ decisions : check_run_id
    drift_checks |o--o{ requests : keeps_drift_check_id
    migrations ||--o{ check_runs : migration_id
    migrations ||--o{ decisions : migration_id
    migrations ||--o{ deployments : migration_id
    releases |o--o{ migrations : release_id
    releases |o--o{ requests : reverts_release_id
    requests ||--o{ migrations : request_id
    target_databases ||--o{ deployments : target_database_id
    target_databases |o--o{ requests : keeps_drift_target_id
```

### `scope`: escopos e bancos de destino

| Tabela | O que é |
| --- | --- |
| `scopes` | Escopos cadastrados pelo gestor: whitelabel (vale para todos os clientes) e um por cliente. Cada um tem uma v0 fixa (scope.baselines, subida no cadastro do escopo) e os bancos dele (scope.target_databases.client). |
| `baselines` | Baselines (versão 0) por escopo: arquivo e commit na main do repositório de changelogs. Vale a mais recente. |
| `scope_schema` | Schema de cada escopo depois da baseline + main (versão main_version), lido pelo checker. columns: {"schema.tabela.coluna": {type, default, nullable, identity, pk, pos}}; objects: {indexes, foreign_keys, sequences}. |
| `target_databases` | Bancos de destino (cliente x ambiente). client vira o label do Liquibase (whitelabel or client-&lt;client&gt;). connection_ref é só o nome do secret com a conexão; nunca guardar senha aqui. |

```mermaid
erDiagram
    scopes {
        text name PK
        timestamptz created_at
        bigint created_by FK
    }
    baselines {
        bigint id PK
        text scope
        text file_path
        text commit_sha
        text sha256
        bigint size_bytes
        bigint created_by FK
        timestamptz created_at
    }
    scope_schema {
        text scope PK
        int main_version
        text baseline
        jsonb columns
        timestamptz taken_at
        jsonb objects
    }
    target_databases {
        bigint id PK
        text client
        text environment
        smallint wave
        text connection_ref
        bool is_active
        timestamptz created_at
        text host
        int port
        text dbname
        text username
        bytea password_enc
        bigint created_by FK
    }
```

### `auth`: pessoas e acesso

| Tabela | O que é |
| --- | --- |
| `users` | Usuários do hub. github_id é o id numérico do GitHub (não muda); github_login pode mudar. |
| `cargos` | Cargos da tela Gestão: o pacote de permissões que cada pessoa recebe. viewer, dev e dba são fixos (builtin). |
| `user_permission_changes` | Histórico das mudanças de papel e permissões feitas na tela Gestão. |
| `api_tokens` | Tokens pessoais do MCP (integração com IA). Só o hash SHA-256; o token aparece uma vez, na criação. |
| `jira_accounts` | Conta do Jira vinculada por cada pessoa (Integrações → Jira), por OAuth 2.0 da Atlassian. Os tokens são cifrados (Fernet, HUB_SECRETS_KEY); o refresh token gira a cada renovação. |

```mermaid
erDiagram
    users {
        bigint id PK
        bigint github_id
        text github_login
        text name
        text role
        bool can_approve
        bool is_active
        timestamptz created_at
        bool can_impersonate
        bool can_manage_users
        bool is_bootstrap
        bool can_create
        bool can_merge
        bool can_deploy_dev
        bool can_deploy_stg
        bool can_deploy_prod
        text discord_user_id
        text discord_username
        timestamptz discord_linked_at
        timestamptz discord_dm_blocked_warned_at
        bool can_self_approve
        text cargo FK
    }
    cargos {
        text key PK
        text name
        text base
        bool can_create
        bool can_approve
        bool can_self_approve
        bool can_merge
        bool can_deploy_dev
        bool can_deploy_stg
        bool can_deploy_prod
        bool builtin
        timestamptz created_at
    }
    user_permission_changes {
        bigint id PK
        bigint user_id FK
        bigint changed_by FK
        text field
        text old_value
        text new_value
        timestamptz changed_at
    }
    api_tokens {
        bigint id PK
        bigint user_id FK
        text name
        text token_hash
        text token_prefix
        timestamptz created_at
        timestamptz expires_at
        timestamptz last_used_at
        timestamptz revoked_at
    }
    jira_accounts {
        bigint user_id PK,FK
        text account_id
        text display_name
        text email
        text cloud_id
        bytea access_token
        bytea refresh_token
        timestamptz expires_at
        timestamptz linked_at
    }
    cargos |o--o{ users : cargo
    users ||--o{ api_tokens : user_id
    users ||--o{ jira_accounts : user_id
    users ||--o{ user_permission_changes : changed_by
    users ||--o{ user_permission_changes : user_id
```

### `drift`: comparações e correções

| Tabela | O que é |
| --- | --- |
| `drift_checks` | Comparações de drift por banco. color: ok (sem drift), yellow (a volta testada na cópia deixa o schema igual ao esperado, sem perder dados), red (não volta igual, ou a volta apaga dados: DBA analisa). requested_by nulo: a comparação diária automática. |
| `drift_fixes` | Correções de drift por banco, abertas pelo deployer no amarelo. awaiting_dba → approved (DBA) → running → applied ou failed; rejected (DBA recusou); superseded (o drift mudou ou sumiu antes de rodar). Uma aberta por banco. |

```mermaid
erDiagram
    drift_checks {
        bigint id PK
        bigint target_database_id FK
        bigint requested_by FK
        text status
        text color
        int_array expected_versions
        jsonb items
        text script_sql
        jsonb reasons
        text log
        timestamptz created_at
        timestamptz started_at
        timestamptz finished_at
    }
    drift_fixes {
        bigint id PK
        bigint target_database_id FK
        bigint drift_check_id FK
        text script_sql
        text status
        bigint decided_by FK
        timestamptz decided_at
        text reason
        text log
        timestamptz created_at
        timestamptz started_at
        timestamptz finished_at
        jsonb lint
    }
    drift_checks ||--o{ drift_fixes : drift_check_id
    target_databases ||--o{ drift_checks : target_database_id
    target_databases ||--o{ drift_fixes : target_database_id
```

### `notify`: alertas do Discord

| Tabela | O que é |
| --- | --- |
| `alert_rules` | Regras de alerta do Discord, montadas na Gestão &gt; Alertas. Cada regra: um evento do catálogo (app/alerts/catalog.py), condições, destinos (canal, cargos marcados, pessoas por DM ou marcadas no canal, quem pediu, quem fez) e o template da mensagem (layout novo ou antigo, emoji, cor, textos com {{variáveis}}, botões). |
| `alert_events` | Eventos do fluxo (requisição, deploy, drift, gestão), gravados na mesma transação da mudança, só quando existe regra ativa para o evento. O hub-notifier processa (processed_at) e grava as entregas em notify.notifications. |
| `notifications` | Entregas no Discord: uma por destino de cada regra (DM de uma pessoa ou um canal), com a mensagem já montada. pending → sent; skipped (sem Discord vinculado, ou DMs fechadas: aí vai só um aviso sem conteúdo no canal do sistema); failed (o Discord recusou ou desistiu depois de várias tentativas). |
| `dba_queue_reminders` | Quando cada requisição apareceu no último lembrete de cada regra da Fila do DBA. Ela só volta a aparecer depois de mais N horas úteis (params.stale_hours da regra). |

```mermaid
erDiagram
    alert_rules {
        bigint id PK
        text name
        text event
        bool enabled
        jsonb conditions
        text channel_id
        text_array role_ids
        bigint_array user_ids
        bigint_array mention_user_ids
        bool dm_requester
        bool dm_actor
        jsonb template
        jsonb params
        text seed_key
        bigint created_by FK
        bigint updated_by FK
        timestamptz created_at
        timestamptz updated_at
    }
    alert_events {
        bigint id PK
        text event
        bigint request_id FK
        bigint deployment_id FK
        bigint target_database_id FK
        bigint drift_check_id FK
        bigint drift_fix_id FK
        bigint actor_user_id FK
        bigint subject_user_id FK
        jsonb payload
        timestamptz created_at
        timestamptz processed_at
    }
    notifications {
        bigint id PK
        text event
        bigint request_id FK
        bigint recipient_user_id FK
        jsonb payload
        text status
        int attempts
        timestamptz next_attempt_at
        text last_error
        timestamptz created_at
        timestamptz sent_at
        bigint rule_id FK
        bigint alert_event_id FK
        text kind
        text channel_id
        jsonb message
    }
    dba_queue_reminders {
        bigint request_id PK,FK
        timestamptz reminded_at
        bigint rule_id PK,FK
    }
    alert_events |o--o{ notifications : alert_event_id
    alert_rules ||--o{ dba_queue_reminders : rule_id
    alert_rules |o--o{ notifications : rule_id
    deployments |o--o{ alert_events : deployment_id
    drift_checks |o--o{ alert_events : drift_check_id
    drift_fixes |o--o{ alert_events : drift_fix_id
    requests |o--o{ alert_events : request_id
    requests ||--o{ dba_queue_reminders : request_id
    requests |o--o{ notifications : request_id
    target_databases |o--o{ alert_events : target_database_id
```

### `lint`: regras do linter

| Tabela | O que é |
| --- | --- |
| `lint_levels` | Nível das regras prontas do linter que o gestor mudou. Sem linha, vale o de fábrica (app/lint_rules.py). |
| `lint_house_rules` | Regras da casa do linter: padrão de nome, trecho obrigatório e trecho proibido, por tipo de objeto. |
| `lint_rule_changes` | Histórico do linter: old nulo é regra criada, new nulo é regra apagada. |

```mermaid
erDiagram
    lint_levels {
        text rule_key PK
        text level
        bigint updated_by FK
        timestamptz updated_at
    }
    lint_house_rules {
        text key PK
        text name
        text target
        text kind
        text pattern
        text message
        text level
        bigint updated_by FK
        timestamptz created_at
        timestamptz updated_at
        jsonb params
    }
    lint_rule_changes {
        bigint id PK
        text rule_key
        jsonb old
        jsonb new
        bigint changed_by FK
        timestamptz changed_at
    }
```

### `local`: ambientes locais

| Tabela | O que é |
| --- | --- |
| `local_agents` | O agente local de cada pessoa (um PC por pessoa). Só o hash SHA-256 da chave; gerar outra invalida a anterior. |
| `local_envs` | Containers Postgres no PC de cada pessoa, criados pelo agente local dela. |
| `local_jobs` | Fila do agente local: criar, iniciar, parar e apagar. Um pedido por container de cada vez. |

```mermaid
erDiagram
    local_agents {
        bigint user_id PK,FK
        text token_hash
        timestamptz created_at
        timestamptz last_seen_at
        text docker_version
    }
    local_envs {
        bigint id PK
        uuid uid
        bigint user_id FK
        text name
        text scope
        text mirrors
        bigint_array migration_ids
        int applied_count
        int port
        bool ready
        text docker_state
        timestamptz created_at
        jsonb changes
    }
    local_jobs {
        bigint id PK
        bigint env_id FK
        text kind
        text status
        jsonb steps
        text error
        text log
        timestamptz created_at
        timestamptz finished_at
    }
    local_envs ||--o{ local_jobs : env_id
```

### `hub`: os processos do hub

| Tabela | O que é |
| --- | --- |
| `process_heartbeats` | Último sinal de cada processo, um por instância (instance = hostname do contêiner; `<hostname>/2` numa extra do scaling). Gravado por uma thread do próprio processo; o sinal de um contêiner que sumiu há mais de um dia sai quando outro do mesmo serviço sobe. |

```mermaid
erDiagram
    process_heartbeats {
        text service PK
        text instance PK
        int pid
        timestamptz started_at
        timestamptz seen_at
        text activity
        timestamptz activity_since
        jsonb ref
    }
```

### Views

| View | O que é |
| --- | --- |
| `flow.applied_migrations` | Migrations aplicadas em cada banco, calculadas a partir de deployments. |
| `flow.dba_queue` | Fila do DBA: requisições em awaiting_dba cujo commit mais recente passou na última rodada de checks e não tem decisão de DBA. Uma awaiting_dba fora daqui está sendo testada de novo (recheck depois de um merge) e conta como em checks. |

<!-- erd:fim -->

---

[← Arquitetura](../arquitetura.md)
