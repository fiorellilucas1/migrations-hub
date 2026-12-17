# Arquitetura (resumo)

O hub cuida do **processo** de uma migration: a requisição, a geração do arquivo, o PR, os checks, a aprovação do DBA (que já põe a requisição na versão da demanda), o fechamento da versão, o deploy nos bancos de destino e a reversão para a frente. Quem gera o SQL, aplica e registra no banco é o **motor**, o [Liquibase](https://www.liquibase.com/) 5 Community.

> **A documentação principal é a página do Notion "Hub de migrations: arquitetura"**
> (https://app.notion.com/p/4265bcd82718813f8976cffb0c05f113). Ela descreve cada etapa do fluxo: quem age, o endpoint, o que é lido e gravado, os status, os erros, as decisões e as nomenclaturas. Este arquivo é só um resumo para quem está no código.

## Componentes

Tudo roda em Docker, pelo [`docker-compose.yaml`](../docker-compose.yaml).

![Componentes do hub: serviços, redes, volumes e montagens](img/componentes.svg)

| Serviço | O que faz | Imagem |
| --- | --- | --- |
| `hub-web` | Front (React). O nginx serve o build e repassa `/api` para a `hub-api`. Em `127.0.0.1:${HUB_WEB_PORT}`. | `web/Dockerfile` |
| `hub-api` | API HTTP e o servidor MCP da integração com IA (`/api/v1/mcp`): login, requisições (e a prévia do arquivo), revisão, versões (entrar, fechar e a reversão), bancos de destino, deploy, rollback de emergência e a matriz de versões. Em `127.0.0.1:${HUB_API_PORT}`. | `backend/Dockerfile` |
| `hub-worker` | Publica no Git as requisições em `awaiting_publish`: branch, commit e PR. | `backend/Dockerfile` |
| `hub-runner` | Roda os checks de cada commit (dry-run, lint com o Squawk, aplicar, desfazer, reaplicar). | `backend/runner.Dockerfile` |
| `hub-db` | Banco do hub (schema `hub`), que também guarda as filas. Em `127.0.0.1:${HUB_DB_PORT}`. | `postgres:16` |
| `check-db` | Postgres só dos checks (um banco `run_<id>` por check), na rede interna `checks`. | `${HUB_CHECK_PG_IMAGE}` |
| `hub-migrate` | Aplica as migrations do próprio hub (`db/changelog`) e termina. | `db/liquibase/Dockerfile` |
| `hub-seed` | Aplica o seed de desenvolvimento (`db/seed/dev_seed.sql`: usuários) a cada subida, depois do `hub-migrate`, e termina. A `hub-api` só sobe depois dele. | imagem `postgres:16` |
| `hub-deployer` | Aplica e desfaz versões nos bancos de destino (fila em `deployments`), com o Liquibase. | `backend/runner.Dockerfile` |
| `hub-notifier` | Alertas no Discord pelas regras da Gestão > Alertas: cruza os eventos (`alert_events`) com as regras (`alert_rules`), grava e manda as entregas (`notifications`, canal e DM) e os lembretes periódicos da Fila do DBA. Sem `HUB_DISCORD_BOT_TOKEN`, fica parado. | `backend/Dockerfile` |

Não há banco de destino no compose: o gestor cadastra os bancos na tela de Gestão (aba Bancos), com a senha cifrada no banco do hub (`HUB_SECRETS_KEY`). Os testes sobem um Postgres de destino fictício (`target-db`, com `clientea_dev` e `clientea_prod`) pelo `docker-compose.test.yaml`.

O repositório de changelogs é um Git bare no volume `hub-git`: o worker (branches e o fechamento das versões testadas) e a API (aprovação e fechamento, na `main`) escrevem; o runner e o deployer só leem.

Com `HUB_GIT_PROVIDER=github` ([`backend/app/git/github.py`](../backend/app/git/github.py)), o repositório fica no GitHub, com um PR por requisição, e o volume é o espelho dele:

- **`main`**: o hub busca do GitHub antes de escrever; o commit vai primeiro para o GitHub e depois para o espelho.
- **Branches das requisições**: só vão do hub para o GitHub. Um push de alguém na branch do PR não entra no merge, que junta o commit que o hub gerou e testou.
- **Runner e deployer**: leem só o espelho. Não têm a chave do GitHub e continuam funcionando se ele cair.
- **Merge**: sempre pelo hub. O GitHub marca o PR como mergeado quando o commit chega na `main`.

A credencial é a do GitHub App (token da instalação, só para esse repositório), na API e no worker.

O worker, o runner, o deployer e o notifier mandam um sinal de vida para a tela **Status** (ver [Tela Status](#tela-status)).

## Login

Só pelo GitHub, sem usuário e senha nem cadastro pelo login ([`backend/app/auth.py`](../backend/app/auth.py), [`backend/app/github_oauth.py`](../backend/app/github_oauth.py)). Em `HUB_AUTH_MODE=github`:

1. **Entrar com GitHub** (`GET /auth/github/login`) manda para a autorização do app do GitHub, com um `state` aleatório num cookie curto (SameSite=Lax, para voltar no redirect do GitHub).
2. No callback, a API confere o `state`, troca o `code` pelo token, lê quem é a pessoa (`GET /user`) e se ela é **membro ativo da org** `HUB_GITHUB_ORG` (`GET /user/memberships/orgs/{org}`). O token é descartado.
3. A pessoa é achada em `hub.users` pelo `github_id` (o login do GitHub pode mudar; o hub atualiza `github_login` e `name`). Se não existe, é criada como **leitor** (`viewer`: só vê) e pede permissão a um DBA ou gestor (`can_manage_users`). Desativada não entra.
4. Tudo certo: cookie `hub_session` (HMAC, 8 h) e volta para o front. Senão, volta para `/login?erro=<state|github|fora_da_org|inativo>` e a tela mostra o motivo.
5. Durante a sessão, a cada `HUB_GITHUB_ORG_RECHECK_MINUTES` (padrão 5), a API reconfere a filiação com a credencial do **próprio GitHub App** ([`backend/app/org_check.py`](../backend/app/org_check.py)): JWT assinado com a chave privada do app, token da instalação na org e `GET /orgs/{org}/members/{login}`. Quem saiu da org (ou foi desativado em `hub.users`) passa a receber 403 e o front volta para o login com o motivo. Se o GitHub não responder, a sessão segue e a API tenta de novo em 1 minuto.

**Usuário inicial:** `hub-inicial` (`is_bootstrap`), criado pela migration `0015` com todas as permissões, para configurar o pessoal numa instalação nova (local ou FENG). Sem conta no GitHub e sem senha: entra por `GET /auth/bootstrap`, que só funciona enquanto ele existir e estiver ativo, e não passa pela checagem da org. O caminho não tem segredo (decisão do time): enquanto o `hub-inicial` existir, quem o conhece entra como superusuário, então ele deve ser excluído assim que o pessoal estiver configurado; cada uso vai para o log. Por ser de uma migration, não volta.

**Entrar como:** quem tem `hub.users.can_impersonate` (quem mantém o hub; dado por SQL) tem no topo o seletor "Entrar como" e usa o hub como outra pessoa, com as permissões dela, com uma faixa "Você está como X · Voltar". O cookie `hub_as` é assinado para a sessão de quem está por trás e só vale enquanto essa pessoa tiver a permissão. Cada troca vai para o log da API.

**Permissões:** cada pessoa tem um cargo (`hub.cargos`, em `users.cargo`), um papel (`viewer` leitor, `dev` ou `dba`) e permissões próprias em `hub.users`: `can_create` (criar e corrigir requisição), `can_approve` (aprovar, só dba), `can_self_approve` (aprovar a própria requisição, só com `can_approve`), `can_merge` (fechar versão), `can_deploy_dev`, `can_deploy_stg`, `can_deploy_prod` (deploy e rollback por ambiente do banco), `can_manage_users` (gestor) e `is_active`. O papel decide a Fila do DBA e a reversão de versão. O cargo é o pacote: tem um acesso de base (que vira o papel) e as permissões; dar um cargo a alguém aplica as dele, e mudar um cargo muda todos que o têm. Leitor, dev e dba são cargos fixos (só as permissões mudam); o gestor cria outros ("dba sênior", "dev deploy"). Quem muda tudo isso é o gestor, na tela **Gestão** (`GET`/`PATCH /users` e `/cargos`, [`backend/app/routes/users.py`](../backend/app/routes/users.py)); cada mudança fica em `hub.user_permission_changes`, e o gestor não muda as próprias permissões. No banco, leitor não pode ter permissão de escrita (`ck_users_viewer_read_only`, `ck_cargos_viewer_read_only`), o papel de quem tem um cargo é o acesso dele (`fk_users_cargo`) e auto-aprovar exige aprovar.

Precisa de um **GitHub App** instalado na org com a permissão *Members: read* (o passo 5 usa a credencial da instalação). Em `HUB_AUTH_MODE=dev` (local e testes) não há GitHub: o login entra direto e o front mostra o seletor de usuário, que não existe no modo github.

## O fluxo em sequência

```mermaid
sequenceDiagram
    autonumber
    participant P as Pessoa / front
    participant AI as Claude (MCP)
    participant API as hub-api
    participant DB as hub-db
    participant W as hub-worker
    participant GIT as hub-git
    participant R as hub-runner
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
        P->>API: GET /me: papel e permissões (can_create, can_merge, can_deploy_*, gestor)
    end
    rect rgba(59, 91, 219, 0.12)
        Note over P,DC: 2. Criar requisição
        P->>API: GET /scopes, /scopes/#123;escopo#125;/schema: escolhe o escopo e navega pelo schema (v0 + versões, lido pelo runner, 4b)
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
        W->>DB: pega requests awaiting_publish (SKIP LOCKED)
        W->>GIT: push branch migration/#lt;id#gt;-#lt;slug#gt; (commit da pessoa)
        W->>DB: INSERT migrations + check_runs queued, status awaiting_checks
    end
    rect rgba(232, 89, 12, 0.12)
        Note over P,DC: 4. Checar
        R->>DB: pega check_runs queued (SKIP LOCKED), status checking
        R->>GIT: git show: arquivos da main + do PR
        R->>CDB: CREATE DATABASE run_#lt;id#gt; TEMPLATE main_#lt;escopo#gt;_#lt;v0#gt;_v#lt;N#gt; (a v0 + as versões do escopo)
        R->>CDB: Liquibase: update (o que falta da main), update-sql → lint (Squawk + irreversible)
        R->>CDB: update, rollback-count-sql (guarda), rollback-count, update
        R->>DB: result + status: awaiting_dba | rejected (+ decisão automática)
    end
    rect rgba(232, 89, 12, 0.12)
        Note over P,DC: 4b. Estado do schema por escopo (runner com a fila vazia)
        R->>DB: escopos (cadastrados e de requisições) sem estado, com a main mudada ou com v0 nova
        R->>GIT: git show main:baselines/#lt;escopo#gt;.sql (a v0) e os arquivos das versões
        R->>CDB: baseline_#lt;sha#gt; (a v0) → main_#lt;escopo#gt;_#lt;v0#gt;_v#lt;N#gt;: liquibase update (whitelabel or #lt;cliente#gt;)
        R->>CDB: lê o pg_catalog: colunas (tipo, nulo, default, PK), índices, FKs, sequências
        R->>DB: UPSERT scope_schema (columns, objects, main_version)
    end
    rect rgba(156, 54, 181, 0.12)
        Note over P,DC: 5. Revisão do DBA
        P->>API: POST /migrations/#123;id#125;/decisions (quatro olhos, irreversível pede confirmação)
        API->>DB: INSERT decisions (aprovar exige o check em dia)
        API->>DB: aprovada: versão da demanda (releases): a aberta, um patch se já fechou, própria sem demanda
        API->>GIT: push main: merge --no-ff (o changelog.yaml só muda sem demanda)
        API->>DB: release_id, merge_commit_sha, status merged; testa de novo as outras da mesma versão
    end
    rect rgba(201, 42, 42, 0.12)
        Note over P,DC: 6. Fechar a versão
        P->>API: POST /releases/#123;id#125;/close (pede can_merge)
        API->>DB: já testada inteira sobre a main de agora? Fecha na hora. Senão, status closing
        R->>CDB: closing: aplica, desfaz e reaplica a versão inteira sobre a main
        R->>DB: checked_main, ou open com close_error
        W->>DB: versão 1.N e um version_number por requisição, na ordem em que entraram
        W->>GIT: commit na main: changelogs/changelog.yaml
        W->>DB: testa de novo as requisições que partiam da main antiga
    end
    rect rgba(12, 133, 153, 0.12)
        Note over P,DC: 7. Deploy (linear: até a versão 1.N, sempre inteira)
        P->>API: GET /target-databases/#123;id#125;/pending (prévia: SQL do check e o motivo se fora da ordem)
        P->>API: POST /deployments #123;target_database_id, to_version, override_reason?#125;
        API->>DB: regras: can_deploy_#lt;env#gt;, ordem dev → stg → prod (409 com o motivo, DBA fura com motivo)
        API->>DB: INSERT deployments queued, um por requisição (409 se partir uma versão; override_reason quando furou a ordem)
        D->>DB: pega deployments queued (SKIP LOCKED + lock do banco), running, decifra a senha
        D->>TDB: databasechangelog: já aplicada?
        D->>GIT: git show #lt;merge_commit_sha#gt;:#lt;arquivo#gt;
        D->>TDB: liquibase update (whitelabel or #lt;cliente#gt;)
        D->>DB: succeeded | failed (+ canceled nas seguintes), log
    end
    rect rgba(95, 61, 196, 0.12)
        Note over P,DC: 8. Reverter uma versão (para a frente)
        P->>API: POST /versions/#123;n#125;/revert
        API->>DB: INSERT requests 'Reverte vN' (SQL = rollback da versão, reverts_version = N)
        API->>API: segue as etapas 3 a 7: vira a versão N+k e vai para os bancos na ordem
    end
    rect rgba(134, 142, 150, 0.12)
        Note over P,DC: 9. Rollback de emergência (só o banco, sem requisição)
        P->>API: POST /target-databases/#123;id#125;/rollback #123;to_version#125; (pede can_deploy_#lt;env#gt;)
        API->>DB: INSERT deployments rollback, da maior para a menor
        D->>TDB: liquibase rollback-count --count=1
        D->>DB: succeeded | failed, log: a versão volta a ser pendente
    end
    rect rgba(230, 119, 0, 0.12)
        Note over P,DC: 10. Gestão (só gestor: can_manage_users)
        P->>API: GET /users?q&page (8 por página, busca por login ou nome)
        P->>API: PATCH /users #123;changes#125; (cargo e chaves acumuladas, em lote)
        API->>API: regras: cargo aplica as permissões dele, leitor sem escrita, aprovar só dba, gestor não mexe em si
        API->>DB: UPDATE users + INSERT user_permission_changes (uma transação: tudo ou nada)
        P->>API: Gestão → Cargos: GET/POST /cargos, PATCH|DELETE /cargos/#123;key#125;
        API->>DB: UPDATE cargos + todos que têm o cargo (cada campo em user_permission_changes)
    end
    rect rgba(230, 119, 0, 0.12)
        Note over P,DC: 11. Escopos e bancos (só gestor: Gestão → Escopos)
        P->>API: POST /admin/scopes #123;name, sql#125;: o escopo (whitelabel ou cliente) e a v0 (dump só de schema)
        API->>GIT: commit na main: baselines/#lt;escopo#gt;.sql (a v0 é fixa: não há como trocar)
        API->>DB: INSERT scopes + baselines (uma v0 por escopo), scope_schema refeito pelo runner (4b)
        P->>API: POST /admin/target-databases #123;client = escopo, ambiente, host, porta, banco, usuário, senha#125;
        API->>DB: INSERT target_databases (escopo precisa existir, senha cifrada com HUB_SECRETS_KEY)
    end
    rect rgba(88, 101, 242, 0.12)
        Note over P,DC: 12. Alertas no Discord (hub-notifier)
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

Gerado por [`scripts/diagrams/sequencia.py`](../scripts/diagrams/sequencia.py), que tem as etapas e faz as duas saídas: `--mermaid > docs/img/sequencia.mmd` (este diagrama, também colado num bloco Mermaid na página do Notion) e, sem argumento, `> docs/img/sequencia.svg` (a mesma coisa como imagem). Mudou uma etapa? Edite o script, gere os dois e cole o `.mmd` aqui e no Notion.

## Ciclo de vida de uma requisição

![Ciclo de vida de uma requisição: etapas, serviços e status](img/ciclo-requisicao.svg)

`awaiting_publish` → `awaiting_checks` → `checking` → `awaiting_dba` → `merged`, com os desvios `generation_failed` e `rejected`. Aprovar já leva a `merged`: a requisição entra na versão da demanda (`hub.releases`, `open` → `closing` → `closed`) na mesma transação. `approved` só existe em requisição aprovada antes de isso ser um passo só. Um `PATCH` de quem pediu gera um commit novo e volta para `awaiting_publish`. O deploy tem status próprio por versão e banco (`deployments`): `queued` → `running` → `succeeded` ou `failed`, e as versões seguintes de um deploy que falhou ficam `canceled`. O deploy é linear (aplicar até a versão N roda todas as pendentes até N), então desfazer uma versão é revertê-la para a frente: `POST /versions/{n}/revert` cria uma requisição que desfaz a versão e vira uma versão nova. O rollback direto de um banco é só de emergência.

## Fluxo do runner

![Fluxo do runner: fila, sete passos e resultado](img/runner.svg)

### Estado do schema por escopo

Algumas operações do modo guiado precisam saber como a coluna está antes da migration, porque o rollback automático do Liquibase não sabe:

- `set_default`: o rollback automático do `addDefaultValue` é sempre `dropDefaultValue`. Se a coluna já tinha default, o desfazer a deixaria sem default.
- `set_not_null` / `drop_not_null`: se a coluna já está no estado pedido, a operação não muda nada e o rollback inverteria um estado que a migration não criou.
- `add_primary_key`: o Postgres torna NOT NULL as colunas da PK, e o rollback automático (`dropPrimaryKey`) não devolve a nulabilidade. Se alguma coluna aceitava nulo no ponto da requisição (pelos fatos, ou por uma operação anterior que a criou ou mudou), o rollback explícito ganha um `dropNotNullConstraint` dela logo depois do `dropPrimaryKey`.

Com a fila de checks vazia, o runner pega cada escopo (os cadastrados em `hub.scopes` e os de requisições) sem estado em dia, monta ou reaproveita o modelo do escopo (v0 + versões até a vN, ver [Escopos cadastrados e v0](#escopos-cadastrados-e-v0)), lê o `pg_catalog` dele e grava em `hub.scope_schema`, com a versão da `main`:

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

O escopo de uma requisição é `whitelabel` ou um cliente. O ambiente não é escopo: entra só no deploy.

| Escopo | Vale para os bancos | Label do Liquibase e pasta | Schema do editor e check |
| --- | --- | --- | --- |
| `whitelabel` | de todos os clientes | `whitelabel` | v0 do whitelabel + versões do whitelabel |
| `<cliente>` | do cliente (dev, stg, prod) | `<cliente>` | v0 do cliente + versões do whitelabel e do cliente |

- **Check:** um por migration, no escopo dela (`check_runs.scope`). Uma versão do whitelabel é checada só na v0 do
  whitelabel; quebra num cliente que diverge aparece no deploy.
- **Deploy:** o banco do cliente `c` aplica com o filtro `whitelabel or c` (`generation.target_labels`).
- **Promoção** ([`backend/app/promotion.py`](../backend/app/promotion.py)): a versão vai de um ambiente para o outro na
  ordem dev → stg → prod. A de um cliente espera o banco do cliente no ambiente anterior (o mais próximo abaixo em que
  ele tem banco); a do `whitelabel` espera todos os bancos ativos do ambiente anterior. O `POST /deployments` recusa
  (409) o que está fora da ordem; um DBA fura com `override_reason`, que fica em `deployments.override_reason`. A
  prévia (`/pending`) e a matriz (`blocked`) mostram o motivo. O rollback não tem trava.

As versões têm um número só, em ordem; cada banco recebe as que valem para ele, e a matriz mostra "não se aplica" no
resto. O modelo segue o nx-feng-db: `@FengDB` é o whitelabel e `src/@custom-db/st-<cliente>-db` é o projeto do
cliente; o ambiente é só a conexão.

## Escopos cadastrados e v0

O gestor cadastra cada escopo em **Gestão → Escopos** (`POST /admin/scopes`, tabela `hub.scopes`): o nome
(`whitelabel` ou o cliente) e a **v0**, num passo só. A v0 é um dump só de schema em SQL puro
(`pg_dump --schema-only --no-owner --no-privileges -Fp`); a do cliente é o dump de prod dele e vale para os três
ambientes. **Débito técnico:** na vida real os ambientes de um cliente diferem; isso fica para quando o sistema for
para o ar.

A v0 vai para `baselines/<escopo>.sql` na `main` do repositório de changelogs, com uma linha em `hub.baselines`
(`scope` único). As linhas `\restrict`/`\unrestrict` do pg_dump (chave aleatória) saem. **A v0 é fixa:** não há rota
nem tela para trocar. Nunca é aplicada nem marcada no banco: é o ponto de partida dos checks e do schema do escopo.
Escopo sem v0 (só os criados pela migration a partir de bancos antigos, ou pelo `scripts/set-baseline.sh`, que registra
num escopo ainda sem v0) usa `<escopo>.*` de `HUB_BASELINES_DIR` e, por fim, `HUB_BASELINE_FILE`.

Depois, o gestor cadastra os bancos do escopo (`POST /admin/target-databases`, com `client` = o escopo, que precisa
existir): ambiente, host, porta, banco, usuário e senha. Eles recebem as versões do whitelabel e as do escopo no
deploy. A senha vai cifrada para `target_databases.password_enc` (Fernet, chave `HUB_SECRETS_KEY`, fora do Git); só a
API (para cifrar) e o deployer (para conectar) têm a chave, e a senha nunca sai pela API. O deployer só conecta nos
`host:porta` de `HUB_TARGET_ALLOWED`.

Bancos no `check-db`:

| Banco | O que é | Quando muda |
| --- | --- | --- |
| `baseline_<sha256>` | a v0 restaurada (modelo, sem conexões) | um por conteúdo de v0 |
| `main_<escopo>_<v0>_v<N>` | a v0 + as versões até a N que valem para o escopo (modelo) | quando entra versão nova ou a v0 muda; o antigo do escopo é apagado |
| `run_<id>` | o banco de um check, copiado do modelo do escopo | apagado no fim do check |

O check copia o modelo e roda `update` das versões mesmo assim: se entrou uma versão depois que o modelo foi montado,
ela é aplicada ali, e o modelo novo é montado na próxima vez. Depois aplica só o changeset da requisição. O estado do
schema (`hub.scope_schema`) é lido do mesmo modelo.

## Alertas no Discord

Os alertas são regras que o gestor monta em **Gestão → Alertas**, sem código: um evento, os destinos e a mensagem. Para receber DMs, a pessoa vincula a conta do Discord em **Integrações → Discord**.

- **Vínculo:** OAuth2 do Discord só com o escopo `identify` (o hub lê o ID e o nome de usuário e descarta o token). O cookie de sessão é `SameSite=Strict` e não volta na navegação que vem do Discord, então quem está vinculando vai no `state`, assinado com o segredo da sessão, num cookie `Lax` próprio. Uma conta do Discord vale para uma pessoa só. Quem está usando "entrar como" não vincula nem desvincula.
- **Catálogo de eventos (`app/alerts/catalog.py`):** 22 eventos cobrindo o fluxo inteiro, em grupos: Requisição (criada, corrigida, falha na geração, falha ao publicar, reprovada nos checks, entrou na Fila do DBA, aprovada, reprovada pelo DBA, entrou na versão), Fila do DBA (parada há N horas úteis, periódico), Deploy (pedido, concluído, falhou, cancelado), Drift (detectado, erro na comparação, correção proposta, aprovada, recusada, aplicada, falhou) e Gestão (permissões alteradas). Cada evento diz as variáveis que a mensagem pode usar (com um exemplo para a prévia), os links possíveis dos botões e os filtros que aceita.
- **Regra (`hub.alert_rules`):** evento; filtros (`conditions`: escopos, ambientes, tipo de deploy, cor do drift, "não avisar quem fez", "só quando quem pediu não pode fechar versão"); destinos: um canal do servidor, cargos e pessoas marcados no canal, DM para pessoas escolhidas, para quem pediu e para quem fez; o template da mensagem; `params` (as horas úteis do lembrete). A validação (`app/alerts/template.py`) recusa regra sem destino, cargo ou pessoa marcada sem canal, variável que o evento não tem, filtro ou link que o evento não aceita.
- **Mensagem (`app/alerts/render.py`):** layout novo (Components V2: bloco com barra de cor, título com emoji e link, descrição, campos, imagem, botões e rodapé com a data e a hora no fuso de quem lê) ou antigo (embed). Cor livre, emoji unicode ou do servidor, `{{variáveis}}` em todo texto, `{{cargos}}` e `{{pessoas}}` para as menções. No canal só são marcados os cargos e as pessoas da regra (`allowed_mentions`); a DM não marca ninguém.
- **Eventos (`hub.alert_events`):** o código chama `alerts.emit` onde a coisa acontece, na mesma transação da mudança, então o alerta nunca se perde nem sai de uma mudança desfeita. Só grava se existe regra ativa para o evento. Para não repetir aviso: drift detectado só quando a cor muda em relação à comparação anterior, erro de drift e falha ao publicar só na primeira vez seguida, deploy pedido e cancelado uma vez por lote.
- **Entregas (`hub-notifier`):** cruza cada evento com as regras ativas, confere os filtros, monta a mensagem e grava as entregas em `hub.notifications` (uma de canal e uma por DM, com a mensagem pronta e a regra de origem). Depois manda cada uma pela API REST do Discord (sem gateway). Limite de envio (429) e erro de rede tentam de novo com espera crescente; erro 4xx do Discord (canal apagado, sem permissão) fica `failed` na hora, e depois de 8 tentativas também.
- **DM fechada (erro 50007):** o conteúdo da DM nunca vai para o canal. O bot só avisa no canal do sistema (`HUB_DISCORD_ALERT_CHANNEL_ID`), marcando a pessoa, que tentou falar com ela, no máximo uma vez por dia.
- **Lembrete da Fila do DBA (`queue.dba_stale`):** a cada `HUB_DBA_REMINDER_CHECK_MINUTES`, dentro do horário útil (`HUB_BUSINESS_HOURS`, `HUB_BUSINESS_DAYS`, `HUB_BUSINESS_TZ`), cada regra desse evento procura requisições na Fila do DBA (a view `hub.dba_queue`) há `params.stale_hours` horas úteis ou mais (contadas desde `requests.awaiting_dba_since`) e manda uma mensagem com até 10 (cada uma com o botão **Abrir**) e "e mais N"; `dba_queue_reminders` guarda, por regra, quando cada uma foi lembrada. Um lock consultivo evita lembrete duplicado com mais de um notifier.
- **Regras de fábrica:** o changeset 0029 cria, editáveis, as regras com o texto dos avisos que existiam antes: as DMs de quem pediu (entrou na Fila do DBA, reprovada nos checks, aprovada, reprovada pelo DBA, falha na geração; a do merge vem desligada desde o changeset 0040, porque a de aprovada já diz a versão) e o lembrete da Fila do DBA (6 h úteis). Na primeira subida, o notifier copia `HUB_DISCORD_ALERT_CHANNEL_ID` e `HUB_DISCORD_DBA_ROLE_ID` para o lembrete, se ele ainda não tem canal.
- **Teste:** no editor, **Enviar teste** manda a mensagem com os valores de exemplo, marcada como teste, para o canal da regra ou para a DM de quem está editando (sempre com confirmação).

## Tela Status

A tela **Status** (menu Configuração, só gestor) mostra o que cada processo do hub está fazendo agora: um cartão por
processo (runner, worker, deployer e notifier) com o estado, quanto tem na fila dele e uma barra com os últimos 30
trabalhos (verde rodou, vermelho foi erro do hub). Clicar num cartão abre embaixo o que ele está fazendo, a fila e os
últimos. A tela lê `GET /status` a cada 5 s com a aba à vista.

- **Sinal de vida (`hub.process_heartbeats`, `app/heartbeat.py`):** cada processo liga, na subida, uma thread com
  conexão própria que grava a cada `HUB_HEARTBEAT_SECONDS` (5) quem ele é (serviço e hostname do contêiner) e o que está
  fazendo (`activity` e `ref`: o check, a versão, a requisição, o deploy, o banco do drift). O loop do processo conta o
  que pegou com `heartbeat.doing(...)` e a mudança vai na hora. A thread grava mesmo durante um passo longo, então "sem
  sinal" é o processo que caiu ou travou: mais de 30 s sem sinal. O sinal nunca derruba o processo: erro de banco só vai
  para o log.
- **O que cada um conta:** o runner, o check (com os 6 passos de `check_runs.progress`), o teste da versão (aplicar,
  desfazer, reaplicar) e a leitura do estado do schema; o worker, a publicação (arquivo, commit e push, check na fila) e
  a gravação da versão na `main`; o deployer, o deploy (o lote pedido de uma vez, por versão) e o drift; o notifier,
  o envio, ou `disabled` sem o token do Discord.
- **Filas e histórico (`app/status.py`):** saem das próprias tabelas: `check_runs` e `releases` em `closing` (runner),
  `requests` em `awaiting_publish` e as versões já testadas (worker; a que falhou no Git aparece em "Precisa de
  atenção"), `deployments` em `queued` agrupados por lote, `drift_checks` e `drift_fixes` aprovadas (deployer) e
  `notifications` pendentes (notifier).

## Demanda do Jira

Toda requisição nova tem a demanda do Jira da FENG de onde ela veio (obrigatória com o Jira ligado no hub). O hub só lê
o Jira, pela API REST v3 (`app/jira_api.py`).

- **Conta de cada pessoa:** Integrações → Jira faz o OAuth 2.0 da Atlassian (3LO, `read:jira-work`,
  `read:jira-user`, `offline_access`; `app/jira_oauth.py`). O hub acha o site da FENG entre os autorizados e guarda
  em `hub.jira_accounts` o `cloud_id` e os tokens, cifrados com `HUB_SECRETS_KEY`. As chamadas vão para
  `api.atlassian.com/ex/jira/<cloud_id>` com o token da pessoa: ela só vê o que já enxerga no Jira. O access token
  vale 1 hora; a renovação trava a linha (`FOR UPDATE`) e grava o refresh token novo numa conexão própria, com commit
  na hora, porque ele gira. Refresh recusado apaga a conta e pede para conectar de novo (409).
- **Busca:** `GET /jira/issues` monta um JQL (`search/jql`, páginas de 20 com `nextPageToken`): "Suas demandas"
  (`currentUser()` como responsável, relator ou observador, sem `Done`), as vistas por último (`issueHistory()`) ou o
  texto: cada palavra como prefixo no `summary` e, sem resultado, no `text` (o cursor marca `t:`); `COB-` vira
  `project = COB` e `COB` vira projeto ou título, com nova tentativa só pelas palavras se o projeto não existe. Ordem
  `lastViewed DESC, updated DESC`: o JQL não tem relevância, e o que a pessoa viu por último é o mais provável. Chave ou
  link colado: a demanda é lida direto.
- **Ícones:** a API devolve o caminho do ícone do tipo no Jira (`type_icon`) e `GET /jira/icon` busca com a conta da
  pessoa, guarda em memória e serve com CSP fechada (o SVG vem de fora).
- **Conta de serviço (opcional):** `HUB_JIRA_EMAIL`/`HUB_JIRA_API_TOKEN`, Basic auth no próprio site. Só confere a
  demanda colada por quem ainda não conectou.
- **Vínculo:** criar e corrigir conferem a chave no Jira antes de gravar e guardam em `requests.jira_issue_key` e
  `requests.jira_issue_summary` (cópia do título, para não chamar o Jira ao listar). Trocar só a demanda não passa
  pela geração: não há commit novo e a aprovação continua.
- **Detalhes:** o cartão lê o status de agora em `GET /jira/issues/{key}` (cache de 60 s por pessoa). Se o Jira não
  responde, fica o título guardado e o link.
- **Gaveta da demanda:** o Jira não deixa ser aberto dentro de outro site (frame-ancestors), então não há iframe: a
  gaveta lê `GET /jira/issues/{key}/details` e desenha com o visual do hub. A descrição e os comentários vêm em ADF
  (o formato de documento do Jira) e o front (`components/jira/Adf.tsx`) monta elementos do React nó a nó, sem HTML,
  com links só http(s). **Épico:** no Jira da FENG o nível da hierarquia diz quem agrupa (Epic 1, TECH - Story 1,
  TECH Epic 2, TECH Initiative 3), e as demandas costumam ficar ligadas ao épico por "Atende / Atendido por", não como
  filhas; o hub usa o pai que está acima na hierarquia ou, sem ele, a primeira demanda ligada que está acima, e as
  demandas do épico vêm de `parent = X OR issue in linkedIssues(X)`. **Fotos:** `GET /jira/avatar` busca só nos
  endereços de foto da Atlassian e do Gravatar (o Gravatar com `d=404`, caindo na imagem padrão da Atlassian que vem
  em `d=`), sem seguir redirecionamento, e serve com CSP fechada.
- **Onde aparece:** só na Nova requisição, no Corrigir e nos detalhes (a lista e a Fila do DBA não mostram), no MCP
  (`jira_issue` e o campo `jira` nas respostas) e na variável `{{demanda}}` dos alertas.

## Onde está cada parte no código

| Etapa | Código |
| --- | --- |
| Login e sessão | [`backend/app/auth.py`](../backend/app/auth.py) |
| Integração com IA (Integrações → Integrar a IA): chaves pessoais e servidor MCP | [`backend/app/tokens.py`](../backend/app/tokens.py), [`backend/app/routes/tokens.py`](../backend/app/routes/tokens.py), [`backend/app/mcp_server.py`](../backend/app/mcp_server.py), [`web/src/pages/Integrar.tsx`](../web/src/pages/Integrar.tsx), [`plugin/`](../plugin/) |
| Criar e corrigir a requisição, prévia | [`backend/app/routes/requests.py`](../backend/app/routes/requests.py) |
| Versão: entrar (aprovar), base do check, novo teste e fechar | [`backend/app/releases.py`](../backend/app/releases.py), [`routes/releases.py`](../backend/app/routes/releases.py) |
| Geração do arquivo (função pura) | [`backend/app/generation.py`](../backend/app/generation.py) |
| Publicação no Git | [`backend/app/worker.py`](../backend/app/worker.py), [`backend/app/git/`](../backend/app/git/) |
| Checks e estado do schema por escopo | [`backend/app/runner/`](../backend/app/runner/), [`backend/app/schema_state.py`](../backend/app/schema_state.py) |
| Tela Gestão: usuários e permissões | [`backend/app/routes/users.py`](../backend/app/routes/users.py), [`web/src/pages/Gestao.tsx`](../web/src/pages/Gestao.tsx) |
| Revisão do DBA e "testar agora" | [`backend/app/routes/review.py`](../backend/app/routes/review.py) |
| Versões, reversão e `changelog.yaml` | [`backend/app/routes/versions.py`](../backend/app/routes/versions.py), [`backend/app/versions.py`](../backend/app/versions.py) |
| Tela Versões: onde cada versão já chegou, a página de uma versão e as em preparo | [`web/src/pages/Versions.tsx`](../web/src/pages/Versions.tsx), [`web/src/pages/VersionDetail.tsx`](../web/src/pages/VersionDetail.tsx), [`web/src/components/OpenReleases.tsx`](../web/src/components/OpenReleases.tsx), [`web/src/rollout.ts`](../web/src/rollout.ts) |
| Árvore do Git (lida do banco do hub) | [`backend/app/routes/tree.py`](../backend/app/routes/tree.py) |
| Bancos de destino, deploy, rollback de emergência e matriz de versões | [`backend/app/routes/deployments.py`](../backend/app/routes/deployments.py), [`backend/app/deployer/`](../backend/app/deployer/) |
| Drift: diferenças, SQL de volta e conferência pelo catálogo | [`backend/app/drift.py`](../backend/app/drift.py), [`backend/app/schema_catalog.py`](../backend/app/schema_catalog.py) |
| Drift: comparação no deployer (esperado, foto, volta na cópia, cor), correção aprovada pelo DBA, API e aba Drift | [`backend/app/deployer/drift_job.py`](../backend/app/deployer/drift_job.py), [`backend/app/routes/drift.py`](../backend/app/routes/drift.py), [`web/src/components/DriftPanel.tsx`](../web/src/components/DriftPanel.tsx) |
| Alertas no Discord: vínculo da conta, regras (Gestão → Alertas), eventos, montagem da mensagem, envio e lembrete da Fila do DBA | [`backend/app/routes/discord.py`](../backend/app/routes/discord.py), [`backend/app/discord_oauth.py`](../backend/app/discord_oauth.py), [`backend/app/alerts/`](../backend/app/alerts/), [`backend/app/routes/alerts.py`](../backend/app/routes/alerts.py), [`backend/app/notifier/`](../backend/app/notifier/), [`web/src/pages/GestaoAlertas.tsx`](../web/src/pages/GestaoAlertas.tsx), [`web/src/alerts/`](../web/src/alerts/), [`web/src/pages/Integrar.tsx`](../web/src/pages/Integrar.tsx) |
| Demanda do Jira: cliente, OAuth, rotas, modal de busca e cartão dos detalhes | [`backend/app/jira_api.py`](../backend/app/jira_api.py), [`backend/app/jira_oauth.py`](../backend/app/jira_oauth.py), [`backend/app/routes/jira.py`](../backend/app/routes/jira.py), [`web/src/components/jira/`](../web/src/components/jira/) |
| Tela Status: sinal de vida dos processos, filas e histórico | [`backend/app/heartbeat.py`](../backend/app/heartbeat.py), [`backend/app/status.py`](../backend/app/status.py), [`backend/app/routes/status.py`](../backend/app/routes/status.py), [`web/src/pages/Status.tsx`](../web/src/pages/Status.tsx) |
| Banco do hub | [`db/changelog/changes/`](../db/changelog/changes/) |
| Contrato da API | [`api/openapi.yaml`](../api/openapi.yaml) |
| Front | [`web/`](../web/); o construtor da requisição em [`web/src/components/guided/`](../web/src/components/guided/) |
