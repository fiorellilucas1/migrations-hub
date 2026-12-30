# Desenvolvimento

## Estrutura do repositório

```
api/openapi.yaml            contrato da API (OpenAPI 3.1)
backend/
  app/
    main.py                 app FastAPI, rotas em /api/v1, erros em problem+json
    settings.py             configuração por variáveis de ambiente
    db.py                   pool do psycopg 3 (SQL puro, sem ORM)
    auth.py                 sessão (cookie assinado) e rotas de login
    schemas.py              formato das entradas (Pydantic)
    generation.py           requisição -> arquivo do changelog (função pura)
    views.py                montagem das respostas de migration, check e decisão
    routes/                 me, requests (com a prévia), review (fila, decisões, "testar agora"), versions (com a reversão),
                            deployments (bancos, deploy, rollback de emergência, matriz)
    git/                    GitProvider e os providers: local (volume) e github (GitHub, com o volume de espelho)
    publisher.py            fila de publicação (hub-publisher)
    scaler.py               fila atrasada: sobe instâncias extras do checker e do deployer
    checker/                checks (hub-checker): lint (Squawk + irreversible), house (regras da casa), liquibase, schema, run
    deployer/               fila de deploy (hub-deployer): targets (conexão cadastrada ou variável de ambiente), run,
                            baseline (v0 dos bancos cadastrados), drift_job (comparação de drift com a fila vazia)
    overview.py             a home: etapas, o que espera por cada pessoa (pelas permissões), eventos e bancos
    secrets.py              cifra das senhas dos bancos (Fernet, HUB_SECRETS_KEY)
    baselines.py            baseline (versão 0) de cada escopo no repositório de changelogs
    drift.py                drift (função pura): dois pg_dump -> diferenças por objeto e o SQL de volta e de aceite
    schema_catalog.py       foto do schema pelo catálogo: o juiz do "voltou igual?" na volta de um drift
    discord_oauth.py        OAuth2 do Discord (escopo identify) para o vínculo da conta
    alerts/                 alertas configuráveis: emit (evento na mesma transação), catálogo de eventos e variáveis,
                            template e validação da regra, montagem da mensagem (Components V2 ou embed), engine
    notifier/               hub-notifier: eventos -> entregas pelas regras, envio (canal e DM), lembrete da Fila do
                            DBA, horas úteis
  tests/                    pytest
  Dockerfile                imagem da API e do publisher
  liquibase.Dockerfile      imagem do checker e do deployer (Liquibase + Python + cliente do Postgres)
agent/                      agente dos ambientes locais (roda no PC de cada pessoa): agent.py, só biblioteca padrão, testes e imagem
db/
  changelog/                migrations do próprio hub (Liquibase)
  liquibase/Dockerfile      imagem do hub-migrate
  seed/                     dev_seed.sql (usuários do time, aplicado pelo hub-seed), test_seed.sql (usuários fixos
                            dos testes), a baseline fictícia dos checks e baselines/, a pasta padrão de baselines por escopo
  targets/init.sh           só dos testes: cria os bancos de destino fictícios (clientea_dev e clientea_prod) no target-db
web/                        front (React + Vite + TypeScript)
  src/api-types.ts          tipos gerados do contrato (npm run types); o test.sh confere se estão em dia
  src/api.ts                chamadas à API, erros problem+json viram mensagem
  src/pages/                Requisições, Nova, Corrigir, Detalhe, Fila do DBA, Versões, Uma versão, Bancos, Detalhe do banco (linha do tempo)
  src/components/guided/    construtor da requisição: catálogo das operações do modo guiado e a tela em 3 colunas
  src/diagram/              tela Diagramas: modelo, posições e cores (funções puras) e o palco em SVG
  src/components/           HoldButton (segurar para confirmar), Tabs, Code (SQL e diff com cores), CheckerLog, CheckRunView, DecisionForm
  src/test/                 Vitest + Testing Library, com a API simulada
  Dockerfile, nginx.conf    imagem do hub-web: build servido pelo nginx, /api repassado para a hub-api
scripts/                    test.sh, as provas com o Liquibase, set-baseline.sh (v0 de arquivo) e ddl dos diagramas
docs/                       esta documentação; arquitetura.md é o mapa e arquitetura/ tem um arquivo por parte
```

## Variáveis de ambiente

Todas ficam no `.env`, que não vai para o git. O ponto de partida é o [`.env.example`](../.env.example).

| Variável | Para quê | Padrão |
| --- | --- | --- |
| `HUB_DB_NAME`, `HUB_DB_USER`, `HUB_DB_PASSWORD` | Banco do hub | `hub`, `hub_owner`, — |
| `HUB_API_DB_PASSWORD`, `HUB_PUBLISHER_DB_PASSWORD`, `HUB_CHECKER_DB_PASSWORD`, `HUB_DEPLOYER_DB_PASSWORD`, `HUB_NOTIFIER_DB_PASSWORD` | Senha do usuário de cada serviço no banco do hub (papel `hub_app`). Tabela ou sequência nova precisa de `GRANT` para o `hub_app` | — |
| `HUB_DB_PORT` | Porta do banco do hub em `127.0.0.1` | `5440` |
| `HUB_API_PORT` | Porta da API em `127.0.0.1` | `8000` |
| `HUB_WEB_PORT` | Porta do front (`hub-web`) em `127.0.0.1` | `8080` |
| `HUB_SESSION_SECRET` | Segredo que assina o cookie (pelo menos 32 caracteres) | — |
| `HUB_AUTH_MODE` | `github` (login pelo GitHub, o de produção) ou `dev` (login sem GitHub, com seletor de usuário; local e testes) | `dev` no compose |
| `HUB_GITHUB_CLIENT_ID`, `HUB_GITHUB_CLIENT_SECRET` | Do GitHub App do login. Obrigatórias no modo github | — |
| `HUB_GITHUB_ORG` | Org do GitHub exigida no login (membro ativo). Obrigatória no modo github | — |
| `HUB_GITHUB_REDIRECT_URI` | Callback cadastrado no app, ex.: `http://127.0.0.1:8080/api/v1/auth/github/callback`. Obrigatória no modo github | — |
| `HUB_GITHUB_APP_ID` | App ID do GitHub App (página do app, *General*). Obrigatória no modo github | — |
| `HUB_GITHUB_APP_PRIVATE_KEY_FILE` | Caminho, dentro da `hub-api`, da chave privada do app. O compose monta a pasta `secrets/` (fora do Git) em `/run/hub-secrets`: `/run/hub-secrets/github-app.pem`. Obrigatória no modo github | — |
| `HUB_GITHUB_ORG_RECHECK_MINUTES` | De quanto em quanto tempo a API reconfere, durante a sessão, se a pessoa ainda é membro da org | `5` |
| `HUB_DEV_USER_GITHUB_ID` | Usuário do login no modo dev | `1008` |
| `HUB_COOKIE_SECURE` | Flag `Secure` do cookie (`false` só em teste por http) | `true` |
| `HUB_FRONT_URL` | Para onde o login redireciona | `/` |
| `HUB_GIT_PROVIDER` | Onde fica o repositório de changelogs: `local` (Git no volume `hub-git`) ou `github` (no GitHub, com PR por requisição). O checker e o deployer usam sempre o volume | `local` |
| `HUB_GIT_GITHUB_REPO` | Repositório no GitHub, `org/nome`. Obrigatória com `HUB_GIT_PROVIDER=github`, junto com `HUB_GITHUB_APP_ID` e `HUB_GITHUB_APP_PRIVATE_KEY_FILE` | — |
| `HUB_CHECK_DB_PASSWORD` | Senha do Postgres dos checks | — |
| `HUB_BASELINE_FILE` | Baseline dos checks de escopo sem v0 registrada: um `.sql` ou um dump só de schema | `./db/seed/baseline_dev.sql` |
| `HUB_BASELINES_DIR` | Transição: pasta com `<cliente>-<ambiente>.sql\|.dump`, usada enquanto o escopo não tem v0 registrada | `./db/seed/baselines` (só README) |
| `HUB_CHECK_PG_IMAGE` | Imagem do Postgres dos checks | `postgres:16` |
| `HUB_CHECK_STEP_TIMEOUT` | Timeout de cada comando do checker, em segundos | `120` |
| `HUB_DEPLOY_TIMEOUT` | Tempo máximo de um `liquibase update` num banco de destino, em segundos | `300` |
| `HUB_DRIFT_INTERVAL_HOURS` | De quanto em quanto tempo o deployer compara o schema de cada banco com o esperado (drift), em horas. `0` desliga a comparação automática (o "Verificar agora" continua) | `24` |
| `HUB_DIAGRAM_INTERVAL_HOURS` | De quanto em quanto tempo o checker relê o schema de cada escopo para os Diagramas, mesmo sem versão nova, em horas. `0` desliga a rotina (a leitura a cada versão nova continua) | `24` |
| `HUB_DEPLOY_LOCK_TIMEOUT` | `lock_timeout` das conexões do deployer (deploy e rollback): quanto um comando espera por lock numa tabela do banco de destino antes de ser cancelado | `10s` |
| `HUB_SEED_FILE` | Seed que o `hub-seed` aplica a cada `up`. O `scripts/test.sh` troca por `db/seed/test_seed.sql`, com os usuários fixos dos testes | `./db/seed/dev_seed.sql` |
| `HUB_TARGET_ALLOWED` | Os `host:porta` em que o deployer pode conectar, separados por vírgula (porta padrão 5432). Sem nada, nenhum | vazio |
| `HUB_SECRETS_KEY` | Chave (Fernet, 32 bytes em base64 urlsafe) que cifra as senhas dos bancos cadastrados na Gestão. Só a API e o deployer têm. Trocar obriga a cadastrar as senhas de novo | — |
| `HUB_TARGET_<REF>_HOST`, `_PORT`, `_DATABASE`, `_USER`, `_PASSWORD` | Só nos testes (`docker-compose.test.yaml`): a conexão dos bancos fictícios pelo `connection_ref` (`secret/clientea-dev` → `HUB_TARGET_CLIENTEA_DEV_*`) | — |
| `HUB_CHECKER_MAX`, `HUB_DEPLOYER_MAX` | Até quantas instâncias o checker e o deployer chegam com a fila atrasada, contando a principal (ver [Scaling](arquitetura/filas.md#scaling-fila-atrasada-sobe-mais-instâncias)). `1` desliga | `4`, `1` |
| `HUB_SCALE_WAIT_SECONDS`, `HUB_SCALE_IDLE_SECONDS` | Quanto um trabalho espera na fila antes de subir uma instância extra, e quanto a extra fica sem nada para fazer antes de sair, em segundos | `10`, `60` |
| `HUB_POLL_SECONDS` | Intervalo de leitura das filas, em segundos | `2` |
| `HUB_PUBLIC_URL` | Endereço público do hub: links que o MCP devolve e botões das mensagens no Discord (sem ele, sem botão) | vazio |
| `HUB_LOCAL_AGENT_IMAGE` | Imagem do agente dos ambientes locais, no comando que a tela mostra | `ghcr.io/fiorellilucas1/hub-agente:latest` |
| `HUB_LOCAL_PG_IMAGE` | Imagem do Postgres que o agente sobe. Só `postgres:<tag>`: o agente recusa outra | `postgres:16` |
| `HUB_DISCORD_CLIENT_ID`, `HUB_DISCORD_CLIENT_SECRET` | Do app do Discord (OAuth2), para o vínculo da conta. Sem eles, a aba Discord diz que não está configurado | — |
| `HUB_DISCORD_REDIRECT_URI` | Callback cadastrado nos Redirects do app: `<hub>/api/v1/me/discord/callback`, no mesmo host do `HUB_GITHUB_REDIRECT_URI` | — |
| `HUB_DISCORD_BOT_TOKEN` | Token do bot. Sem ele, o `hub-notifier` fica parado e nada é mandado | — |
| `HUB_DISCORD_GUILD_ID` | Servidor do bot: a tela Gestão → Alertas lista os canais, cargos e emojis dele. Sem ele, as regras são montadas sem a lista | — |
| `HUB_DISCORD_ALERT_CHANNEL_ID`, `HUB_DISCORD_DBA_ROLE_ID` | Canal do sistema (aviso de DM fechada). Na primeira subida, canal e cargo também são copiados para a regra de fábrica do lembrete da Fila do DBA; depois, quem manda é a regra | — |
| `HUB_JIRA_BASE_URL`, `HUB_JIRA_CLIENT_ID`, `HUB_JIRA_CLIENT_SECRET`, `HUB_JIRA_REDIRECT_URI` | Jira da FENG (ex.: `https://atendimento-feng.atlassian.net`) e o app OAuth da Atlassian com que cada pessoa conecta a própria conta (Integrações → Jira). Com o Jira ligado, toda requisição nova precisa da demanda. Callback no mesmo host do login do GitHub (local: `http://127.0.0.1:8080/api/v1/me/jira/callback`); em outro host a volta chega sem sessão e dá `jira=state` | — |
| `HUB_JIRA_EMAIL`, `HUB_JIRA_API_TOKEN` | Opcional: conta de serviço que confere a demanda colada por quem ainda não conectou o Jira | — |
| `HUB_BUSINESS_HOURS`, `HUB_BUSINESS_DAYS`, `HUB_BUSINESS_TZ` | Horário útil do lembrete: horas, dias (1 = segunda) e fuso | `09:00-18:00`, `1-5`, `America/Sao_Paulo` |
| `HUB_DBA_STALE_BUSINESS_HOURS` | Horas úteis na Fila do DBA para a requisição entrar no lembrete. Só copiado uma vez para a regra de fábrica do lembrete; depois, vale o que está na regra (Gestão → Alertas) | `6` |
| `HUB_DBA_REMINDER_CHECK_MINUTES`, `HUB_NOTIFIER_POLL_SECONDS` | De quanto em quanto tempo o notifier confere a fila do DBA (minutos) e a fila de avisos (segundos) | `30`, `5` |

## Testes

```bash
scripts/test.sh              # tudo
SKIP_LINT=1 scripts/test.sh  # sem o lint do contrato (npx @redocly/cli)
```

O script sobe uma stack descartável, com `.env` e portas gerados na hora, então não mexe no seu ambiente. Ele usa o `docker-compose.yaml` mais o `docker-compose.test.yaml`, que põe um Postgres de destino fictício (`target-db`, com `clientea_dev` e `clientea_prod`) e a conexão dele no deployer; o seu `targets.env` não vale ali. Aplica as migrations e o `test_seed.sql` (pelo `hub-seed`, com `HUB_SEED_FILE`), roda as etapas abaixo e derruba tudo no fim. Todas as etapas rodam, e o resumo mostra quais passaram.

| Etapa | O que testa |
| --- | --- |
| pytest | Geração (todas as operações do modo guiado), prévia, sessão, schema do banco (cada constraint pelo nome), API, revisão, versões, deploy, reversão e matriz. Toda resposta da API é conferida contra o `openapi.yaml` ([`tests/contract.py`](../backend/tests/contract.py)). Inclui também o provider Git, o publisher (com a espera entre tentativas), a recuperação de checks interrompidos do checker, o lint e a comparação de schema do checker, e mostra a cobertura. |
| checker | Integração do checker dentro do container dele, com Liquibase, Squawk e `check-db` de verdade: o fluxo completo, as reprovações, a baseline por escopo (registrada no Git e em arquivo), o modelo da `main` reaproveitado e refeito, o SQL de rollback guardado e um check com todas as operações do modo guiado. Também a volta de drift ([`tests/test_drift_integration.py`](../backend/tests/test_drift_integration.py)): para cada cenário de [`tests/drift_cases.py`](../backend/tests/drift_cases.py) (DDL rodado fora do hub), o `drift.py` gera o SQL de volta, ele roda numa cópia e o catálogo confere que ficou idêntico ao esperado; os cenários sem volta (tabela apagada com dados, valor novo de enum) têm que falhar |
| deployer | Deploy e rollback dentro do container do deployer, com Liquibase e o `target-db` de verdade: ordem, versão já aplicada (ou já desfeita) fora do hub, falha que cancela as seguintes, timeout, label de outro cliente, secret faltando, deploy interrompido, reaplicar depois do rollback, aviso de irreversível e de emergência no log, `lock_timeout`, e o `changelog.yaml` da `main` vendo como pendente exatamente o que não está aplicado. Também o drift ([`tests/test_deployer_drift.py`](../backend/tests/test_deployer_drift.py)): banco sem drift fica `ok`, coluna nova vazia fica amarela com o SQL de volta, coluna nova com dados, coluna apagada e tabela apagada ficam vermelhas, a auditoria de DDL (schema `auditoria` e event trigger) não conta, o esperado leva as versões aplicadas, a comparação espera o deploy do banco e a fila diária não duplica |
| scaling do checker | Põe 16 requisições de uma vez: o checker sobe até o limite, todas chegam a `awaiting_dba` e as extras saem quando a fila esvazia |
| ponta a ponta | Sobe o `hub-publisher` e o `hub-checker` e leva uma requisição de `awaiting_publish` até `awaiting_dba` |
| seed de dev de novo | O `dev_seed.sql` passa outra vez depois de mudanças na Gestão (auto-aprovar ligado, cargo trocado): ele roda a cada `up`, e se falha a API não sobe |
| changelog do hub | Aplica do zero, não reaplica, desfaz tudo, reaplica e recusa um changeset editado |
| arquivos gerados | Os arquivos que o hub gera (inclusive um com todas as operações do modo guiado) rodam no Liquibase: update, filtro por label e rollback |
| agente local | [`check-local-agent.sh`](../scripts/check-local-agent.sh): no Docker desta máquina, cria um container de verdade, falha numa versão, continua, para, inicia, cancela e apaga. Só mexe no que cria |
| front | Tipos do contrato em dia, `tsc` e Vitest |
| lint | `@redocly/cli lint` no contrato |

Para rodar só o pytest numa stack que já está de pé:

```bash
docker compose exec -e HUB_COOKIE_SECURE=false hub-api pytest
```

**Regra do projeto:** código novo entra com teste, e um card só vai para Feito com testes e um report.

## Mudar o schema do hub

1. Crie um arquivo novo em `db/changelog/changes/`, com o próximo número: `0006_<slug>.sql`.
2. Escreva em SQL formatado do Liquibase, com `--changeset hub:0006-<slug>` e `--rollback`.
3. Inclua o arquivo no fim de [`db.changelog-master.yaml`](../db/changelog/db.changelog-master.yaml).
4. Nunca edite um changeset já aplicado. O Liquibase recusa por checksum, e o `scripts/check-hub-changelog.sh` testa isso.
5. Tabela nova ganha um `COMMENT ON TABLE` na mesma migration. Depois, gere de novo o ERD em [Banco do hub](arquitetura/banco.md) (tabela nova também entra em `SCHEMAS`, no `scripts/diagrams/erd.py`).
6. Tabela nova vai no schema do assunto dela ([Banco do hub](arquitetura/banco.md)), com nome que não existe em nenhum outro, e com `GRANT` para o `hub_app`. Schema novo precisa de `GRANT USAGE` e entra em `SCHEMAS`, no [`db.py`](../backend/app/db.py). O corpo de função cita o schema das tabelas (`flow.releases`): o texto não acompanha o `search_path`.

**Convenções:**
- nomes em inglês, tabelas em `snake_case` e no plural;
- PK `id bigint generated always as identity`;
- FK `<tabela_no_singular>_id`;
- datas em `timestamptz` com sufixo `_at`;
- status em `text` com `CHECK`;
- constraints com nome explícito: `pk_`, `fk_<tabela>_<coluna>`, `uq_`, `ck_`, `ix_`.

## Mudar a API

1. Atualize o [`api/openapi.yaml`](../api/openapi.yaml) primeiro.
2. Implemente a rota.
3. Os testes da API falham se a resposta tiver um status não documentado ou um corpo fora do schema.
4. Rode o lint, de dentro do repositório, para ele ler o `redocly.yaml`:

```bash
npx @redocly/cli@1.25.0 lint api/openapi.yaml
```

## Mudar o lint do checker

O lint fica em [`backend/app/checker/lint.py`](../backend/app/checker/lint.py). O nível de cada regra é lido do banco a cada check ([`lint_rules.py`](../backend/app/lint_rules.py)) e muda em Gestão → Linter. São três partes:

- **[Squawk](https://squawkhq.com)**, um linter de migrations do Postgres. O binário entra na imagem do checker ([`liquibase.Dockerfile`](../backend/liquibase.Dockerfile)) com versão fixa (`SQUAWK_VERSION`) e o sha256 do release conferido no build. Roda pela entrada padrão, com saída JSON, `--pg-version` do `check-db` e `--assume-in-transaction` (o Liquibase aplica cada changeset numa transação, então o Squawk entende a tabela criada na mesma migration). Sem essa flag quando o SQL tem `CONCURRENTLY`, que roda fora de transação.
  - `GROUPS`, em `lint_rules.py`: o catálogo, com o grupo, o texto da tela e o nível de fábrica de cada regra. `lint.lint_levels` só guarda o que foi mudado.
  - `ALLOWED`: os níveis das regras travadas (`irreversible` e `syntax-error`).
- **`irreversible`**, regra própria por regex. Fica porque é ela que liga a confirmação na aprovação (`acknowledge_irreversible`).
- **Regras da casa** (`lint.lint_house_rules`), no motor [`house.py`](../backend/app/checker/house.py): lê os objetos do SQL (com tipo de coluna, chave primária, comentário e restrição sem nome) e confere as regras montadas na tela (`params`) e as de expressão regular (`pattern`). Para uma conferência nova: `KINDS` e `guided_problem` em `house.py`, a frase e o exemplo em [`lint_guided.py`](../backend/app/lint_guided.py), `CHECKS` em `web/src/lint.ts`, o `kind` em `schemas.py`, no contrato e no CHECK da tabela. Um teste confere que o exemplo de cada uma passa e acusa de verdade. Roda num processo à parte, com 2 s por regra, porque a expressão regular é escrita por uma pessoa. A tela de requisição e a prévia do MCP usam o mesmo motor ([`standards.py`](../backend/app/standards.py)); o nome sugerido no guiado sai do padrão em `web/src/standards.ts`.

Se o Squawk ou uma regra da casa não rodar, o check termina em `error` (problema do hub, não reprova), no passo lint, com o nome da regra no log.

Para trocar a versão do Squawk: mude `SQUAWK_VERSION` e `SQUAWK_SHA256` (o sha256 do `squawk-linux-musl-x64` no release) e ponha as regras novas em `GROUPS`; um teste confere que o Squawk da imagem conhece todas as do catálogo. Os testes ficam em `tests/test_checker_unit.py`, `test_lint_house.py` e `test_lint_api.py`; os do Squawk só rodam na imagem do checker (no container da API são pulados).

## Front

O front fica em `web/`. Não precisa de Node na máquina: os comandos rodam num container.

```bash
cd web
docker run --rm -it -v "$PWD/..:/repo" -w /repo/web -u "$(id -u):$(id -g)" -p 127.0.0.1:5173:5173 -e HUB_API_URL=http://host.docker.internal:8000 --add-host host.docker.internal:host-gateway node:22-alpine sh -c "npm ci && npx vite --host 0.0.0.0"
```

- `npm run dev` (Vite em `http://127.0.0.1:5173`) repassa `/api` para a `hub-api`, como o `hub-web` faz.
- Mudou o `api/openapi.yaml`? Rode `npm run types` para gerar `src/api-types.ts` de novo. O `test.sh` falha se eles estiverem diferentes.
- `npm run check` roda o `tsc` e o Vitest.
- Botões de segurar (`HoldButton`): nos testes de tela, `src/test/setup.ts` baixa a duração (`holdConfig.scale`) e o helper `hold(botão)` de `src/test/hold.ts` segura até confirmar. Um clique só não dispara. O próprio `HoldButton` é testado com timers falsos e a duração real.
- Tema: claro e escuro, com paleta mono e um destaque só, o azul-marinho da logo DATA TEAM. As cores são variáveis no topo de `src/styles.css`: o claro em `:root`; o escuro em `:root[data-theme="dark"]` e em `@media (prefers-color-scheme: dark)`, que vale quando não há escolha salva. Uma cor nova entra nos três blocos. O botão de tema (Sistema, Claro, Escuro) fica em `src/components/ThemeToggle.tsx` e salva a escolha no `localStorage` (`src/theme.ts`). Um script no `index.html` aplica o tema antes da primeira pintura, para a tela não piscar em claro. As fontes (Inter e JetBrains Mono) vêm do Google Fonts no `index.html`.
- Depois de mudar o front, `docker compose up -d --build hub-web` atualiza o serviço.
