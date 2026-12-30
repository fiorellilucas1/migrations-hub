# O fluxo em sequência

Cada etapa do hub, de ponta a ponta: quem age, a rota, o que é lido e gravado. Os detalhes de cada etapa estão nos outros arquivos desta pasta.

```mermaid
sequenceDiagram
    autonumber
    participant P as Pessoa / front
    participant AI as Claude (MCP)
    participant API as hub-api
    participant DB as hub-db
    participant PUB as hub-publisher
    participant GIT as hub-git
    participant CHK as hub-checker
    participant CDB as check-db
    participant D as hub-deployer
    participant TDB as banco de destino
    participant N as hub-notifier
    participant DC as Discord
    rect rgba(59, 91, 219, 0.12)
        Note over P,DC: 1. Login
        P->>API: GET /auth/github/login → 302 para o GitHub (state em cookie)
        P->>API: GET /auth/github/callback?code&state (volta do GitHub)
        API->>API: GitHub: troca o code, GET /user, membro ativo da org? (token descartado)
        API->>DB: users por github_id: novo vira leitor, ativo?, atualiza login e nome
        API->>P: 302 + cookie hub_session (HMAC, 8 h) | /login?erro=#lt;motivo#gt;
        P->>API: GET /me: papel e permissões (can_create, can_approve, can_deploy_*, gestor)
    end
    rect rgba(59, 91, 219, 0.12)
        Note over P,DC: 2. Criar requisição
        P->>API: GET /scopes, /scopes/#123;escopo#125;/schema: escolhe o escopo e navega pelo schema (v0 + versões, lido pelo checker, 4b)
        API->>DB: scope_schema (colunas, índices, FKs, sequências)
        P->>API: POST /requests/preview (enquanto preenche): o arquivo gerado, sem gravar
        P->>API: POST /requests (pede can_create, escopo whitelabel ou cliente, guiado: 13 operações | SQL + rollback)
        API->>API: generate(): YAML do changeset, com os fatos das colunas (rollback do default e da PK)
        API->>DB: INSERT requests (created_via = web, awaiting_publish | generation_failed)
    end
    rect rgba(25, 113, 194, 0.12)
        Note over P,DC: 2b. Criar pelo MCP (Claude Code, Cursor, VS Code)
        P->>API: Integrações → Integrar a IA: POST /me/tokens → chave hub_... (aparece uma vez)
        API->>DB: INSERT api_tokens (só o SHA-256)
        AI->>API: POST /api/v1/mcp (Bearer hub_...): listar_escopos, descrever_schema
        API->>DB: a cada ferramenta: chave válida, dono ativo (e na org), last_used_at
        AI->>API: previa_requisicao → erros | preview_id (HMAC do conteúdo)
        AI->>API: criar_requisicao(requisicao, preview_id), depois da confirmação da pessoa
        API->>DB: INSERT requests (created_via = mcp), segue na etapa 3
    end
    rect rgba(47, 158, 68, 0.12)
        Note over P,DC: 3. Publicar no Git
        PUB->>DB: pega requests awaiting_publish (SKIP LOCKED)
        PUB->>GIT: push branch migration/#lt;id#gt;-#lt;slug#gt; (commit da pessoa)
        PUB->>DB: INSERT migrations + check_runs queued, status awaiting_checks
    end
    rect rgba(232, 89, 12, 0.12)
        Note over P,DC: 4. Checar
        CHK->>DB: pega check_runs queued (SKIP LOCKED), status checking
        CHK->>GIT: git show: arquivos da main + do PR
        CHK->>CDB: CREATE DATABASE run_#lt;id#gt; TEMPLATE main_#lt;escopo#gt;_#lt;v0#gt;_v#lt;N#gt; (a v0 + as versões do escopo)
        CHK->>CDB: Liquibase: update (o que falta da main), update-sql → lint (Squawk + irreversible)
        CHK->>CDB: update, rollback-count-sql (guarda), rollback-count, update
        CHK->>DB: result + status: awaiting_dba | rejected (+ decisão automática)
    end
    rect rgba(232, 89, 12, 0.12)
        Note over P,DC: 4b. Estado do schema por escopo (checker com a fila vazia)
        CHK->>DB: escopos (cadastrados e de requisições) sem estado, com a main mudada, com v0 nova ou lidos há mais de 24 h (rotina diária dos Diagramas)
        CHK->>GIT: git show main:baselines/#lt;escopo#gt;.sql (a v0) e os arquivos das versões
        CHK->>CDB: baseline_#lt;sha#gt; (a v0) → main_#lt;escopo#gt;_#lt;v0#gt;_v#lt;N#gt;: liquibase update (whitelabel or #lt;cliente#gt;)
        CHK->>CDB: lê o pg_catalog: colunas (tipo, nulo, default, PK), índices, FKs, sequências
        CHK->>DB: UPSERT scope_schema (columns, objects, main_version)
        P->>API: tela Diagramas: GET /scopes/#123;escopo#125;/schema (tabelas e FKs)
    end
    rect rgba(156, 54, 181, 0.12)
        Note over P,DC: 5. Revisão do DBA
        P->>API: POST /migrations/#123;id#125;/decisions (quatro olhos, irreversível pede confirmação)
        API->>DB: INSERT decisions (aprovar exige o check em dia)
        API->>DB: aprovada: a próxima versão da linha do escopo (releases): WL 43 ou flamengo 8
        API->>GIT: push main: merge --no-ff com o changelog.yaml da versão nova
        API->>DB: release_id, version_number, merge_commit_sha, status merged, testa de novo quem partia da main antiga
    end
    rect rgba(12, 133, 153, 0.12)
        Note over P,DC: 6. Deploy (linear: até a versão N)
        P->>API: GET /target-databases/#123;id#125;/pending (prévia: SQL do check e o motivo se fora da ordem)
        P->>API: POST /deployments #123;target_database_id, to_version, override_reason?#125;
        API->>DB: regras: can_deploy_#lt;env#gt;, ordem dev → stg → prod (409 com o motivo, DBA fura com motivo)
        API->>DB: INSERT deployments queued, um por versão (override_reason quando furou a ordem)
        D->>DB: pega deployments queued (SKIP LOCKED + lock do banco), running, decifra a senha
        D->>TDB: databasechangelog: já aplicada?
        D->>GIT: git show #lt;merge_commit_sha#gt;:#lt;arquivo#gt;
        D->>TDB: liquibase update (whitelabel or #lt;cliente#gt;)
        D->>DB: succeeded | failed (+ canceled nas seguintes), log
    end
    rect rgba(95, 61, 196, 0.12)
        Note over P,DC: 7. Reverter uma versão (para a frente)
        P->>API: POST /versions/#123;n#125;/revert
        API->>DB: INSERT requests 'Reverte vN' (SQL = rollback da versão, reverts_version = N)
        API->>API: segue as etapas 3 a 7: vira a versão N+k e vai para os bancos na ordem
    end
    rect rgba(134, 142, 150, 0.12)
        Note over P,DC: 8. Rollback de emergência (só o banco, sem requisição)
        P->>API: POST /target-databases/#123;id#125;/rollback #123;to_version#125; (pede can_deploy_#lt;env#gt;)
        API->>DB: INSERT deployments rollback, da maior para a menor
        D->>TDB: liquibase rollback-count (só o arquivo da versão)
        D->>DB: succeeded | failed, log: a versão volta a ser pendente
    end
    rect rgba(230, 119, 0, 0.12)
        Note over P,DC: 9. Gestão (só gestor: can_manage_users)
        P->>API: GET /users?q&page (8 por página, busca por login ou nome)
        P->>API: PATCH /users #123;changes#125; (cargo e chaves acumuladas, em lote)
        API->>API: regras: cargo aplica as permissões dele, leitor sem escrita, aprovar só dba, gestor não mexe em si
        API->>DB: UPDATE users + INSERT user_permission_changes (uma transação: tudo ou nada)
        P->>API: Gestão → Cargos: GET/POST /cargos, PATCH|DELETE /cargos/#123;key#125;
        API->>DB: UPDATE cargos + todos que têm o cargo (cada campo em user_permission_changes)
    end
    rect rgba(230, 119, 0, 0.12)
        Note over P,DC: 10. Escopos e bancos (só gestor: Gestão → Escopos)
        P->>API: POST /admin/scopes #123;name, sql#125;: o escopo (whitelabel ou cliente) e a v0 (dump só de schema)
        API->>GIT: commit na main: baselines/#lt;escopo#gt;.sql (a v0 é fixa: não há como trocar)
        API->>DB: INSERT scopes + baselines (uma v0 por escopo), scope_schema refeito pelo checker (4b)
        P->>API: POST /admin/target-databases #123;client = escopo, ambiente, host, porta, banco, usuário, senha#125;
        API->>DB: INSERT target_databases (escopo precisa existir, senha cifrada com HUB_SECRETS_KEY)
    end
    rect rgba(88, 101, 242, 0.12)
        Note over P,DC: 11. Alertas no Discord (hub-notifier)
        P->>API: Integrações → Discord: GET /me/discord/link → 302 para o Discord (OAuth2 identify, state assinado)
        P->>API: GET /me/discord/callback?code&state: troca o code, GET /users/@me (token descartado)
        API->>DB: UPDATE users: discord_user_id, discord_username (uma conta do Discord por pessoa)
        P->>API: Gestão → Alertas: GET /alerts/catalog, /alerts/discord (canais, cargos, emojis), POST /alerts/rules
        API->>DB: INSERT alert_rules (evento, filtros, canal, cargos, pessoas, DMs, template da mensagem)
        API->>DB: em cada etapa do fluxo (requisição, deploy, drift, permissões): INSERT alert_events na mesma transação, só se há regra ativa
        N->>DB: pega alert_events não processados (SKIP LOCKED), cruza com as regras e os filtros
        N->>DB: INSERT notifications: uma entrega de canal e uma por DM, com a mensagem pronta
        N->>DC: manda cada entrega (Components V2 ou embed) | DM fechada: só um aviso no canal do sistema, 1x/dia
        N->>DB: sent | nova tentativa com espera (429, rede) | failed (4xx ou depois de 8)
        N->>DB: no horário útil, para cada regra queue.dba_stale: Fila do DBA parada há mais de N h úteis? (lock consultivo)
        N->>DC: lembrete no canal da regra, UPSERT dba_queue_reminders (por regra)
    end
```

Gerado por [`scripts/diagrams/sequencia.py`](../../scripts/diagrams/sequencia.py), que tem as etapas e faz as duas saídas: `--mermaid > docs/img/sequencia.mmd` (este diagrama) e, sem argumento, `> docs/img/sequencia.svg` (a mesma coisa como imagem). Mudou uma etapa? Edite o script, gere os dois e cole o `.mmd` aqui, no mesmo PR da mudança.

## Ciclo de vida de uma requisição

![Ciclo de vida de uma requisição: etapas, serviços e status](../img/ciclo-requisicao.svg)

`awaiting_publish` → `awaiting_checks` → `checking` → `awaiting_dba` → `merged`, com os desvios `generation_failed` e `rejected`. Aprovar já leva a `merged`: a requisição vira a próxima versão da linha do escopo (`flow.releases`: `WL 43`, `flamengo 8`) na mesma transação. A versão de um banco é o par `WL.X` (`flow.target_version`). `approved` só existe em requisição aprovada antes de isso ser um passo só. Um `PATCH` de quem pediu gera um commit novo e volta para `awaiting_publish`. O deploy tem status próprio por versão e banco (`deployments`): `queued` → `running` → `succeeded` ou `failed`, e as versões seguintes de um deploy que falhou ficam `canceled`. O deploy é linear (aplicar até a versão N roda todas as pendentes até N), então desfazer uma versão é revertê-la para a frente: `POST /versions/{n}/revert` cria uma requisição que desfaz a versão e vira uma versão nova. O rollback direto de um banco é só de emergência.

---

[← Arquitetura](../arquitetura.md)
