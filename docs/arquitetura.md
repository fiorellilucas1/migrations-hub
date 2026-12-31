# Arquitetura

O hub cuida do **processo** de uma migration: a requisição, a geração do arquivo, o PR, os checks, a aprovação do DBA (que já transforma a requisição na próxima versão do escopo), o deploy nos bancos de destino e a reversão para a frente. Quem gera o SQL, aplica e registra no banco é o **motor**, o [Liquibase](https://www.liquibase.com/) 5 Community.

Este arquivo é o mapa: as peças, como elas conversam e onde está cada uma no código. O detalhe de cada parte está em [`docs/arquitetura/`](arquitetura/). **A fonte de verdade é este repositório.** Se outro lugar (Notion, Trello, um artefato) disser coisa diferente, vale o que está aqui.

## O princípio: os processos só conversam por filas

A `hub-api` e os quatro processos de fundo (publisher, checker, deployer, notifier) **não se chamam entre si**. Cada um lê e grava só em dois lugares compartilhados:

- **o banco do hub (`hub-db`)**: o estado de tudo e as filas. Cada processo pega o próximo trabalho com `SELECT ... FOR UPDATE SKIP LOCKED`, então dá para rodar mais de uma cópia sem pegar o mesmo trabalho duas vezes;
- **o repositório de changelogs (`hub-git`)**: os arquivos das migrations. Ver [Repositório de changelogs](arquitetura/git.md).

Os bancos de fora (o `check-db` dos checks e os bancos de destino) são tocados só pelo processo que é dono deles: o checker no `check-db`, o deployer nos bancos de destino.

Para mudar o fluxo, a pergunta é sempre: qual tabela a etapa anterior grava, e quem a lê.

## Componentes

Tudo roda em Docker, pelo [`docker-compose.yaml`](../docker-compose.yaml).

![Componentes do hub: serviços, redes e conexões](img/componentes.svg)

O desenho mostra só as conexões de rede. Gerado por [`scripts/diagrams/componentes.py`](../scripts/diagrams/componentes.py). Fora dele: a `hub-api` também chama o Discord (vínculo da conta, OAuth2) e o Jira (Atlassian), e o `hub-db` fica exposto em `127.0.0.1:${HUB_DB_PORT}` para um `psql` opcional.

As montagens (volumes e pastas do host):

| Montagem | Quem monta | O que é |
| --- | --- | --- |
| `hub-git` (volume) | `hub-api` e `hub-publisher` (rw), `hub-checker` e `hub-deployer` (ro) | o repo bare dos changelogs (ver [Repositório de changelogs](arquitetura/git.md)) |
| `hub-db-data` (volume) | `hub-db` | os dados do banco do hub |
| `./secrets` | `hub-api` e `hub-publisher` (ro) | a chave privada do GitHub App |
| `./db/changelog` | `hub-migrate` (ro) | as migrations do próprio hub |
| `${HUB_SEED_FILE}` (padrão `db/seed/dev_seed.sql`) | `hub-seed` (ro) | o seed de desenvolvimento |
| `${HUB_BASELINE_FILE}` e `${HUB_BASELINES_DIR}` | `hub-checker` e `hub-deployer` (ro) | a v0 de arquivo, só para escopo sem v0 cadastrada |

| Serviço | O que faz | Imagem |
| --- | --- | --- |
| `hub-web` | Front (React). O nginx serve o build e repassa `/api` para a `hub-api`. Em `127.0.0.1:${HUB_WEB_PORT}`. | `web/Dockerfile` |
| `hub-api` | API HTTP e o servidor MCP da integração com IA (`/api/v1/mcp`): login, requisições (e a prévia do arquivo), revisão, versões (a numeração e a reversão), bancos de destino, deploy, rollback de emergência e a matriz de versões. Em `127.0.0.1:${HUB_API_PORT}`. | `backend/Dockerfile` |
| `hub-publisher` | Publica no Git as requisições em `awaiting_publish`: branch, commit e PR. | `backend/Dockerfile` |
| `hub-checker` | Roda os checks de cada commit (dry-run, lint com o Squawk, aplicar, desfazer, reaplicar). | `backend/liquibase.Dockerfile` |
| `hub-db` | Banco do hub (um schema por assunto: ver [Banco do hub](arquitetura/banco.md)), que também guarda as filas. Em `127.0.0.1:${HUB_DB_PORT}`. | `postgres:16` |
| `check-db` | Postgres só dos checks (um banco `run_<id>` por check), na rede interna `checks`. | `${HUB_CHECK_PG_IMAGE}` |
| `hub-migrate` | Aplica as migrations do próprio hub (`db/changelog`) e termina. | `db/liquibase/Dockerfile` |
| `hub-roles` | Cria um usuário de login por serviço ([`db/roles.sql`](../db/roles.sql)), todos no papel `hub_app`, e termina. Só ele, o `hub-migrate` e o `hub-seed` entram como dono do banco. | imagem `postgres:16` |
| `hub-seed` | Aplica o seed de desenvolvimento (`db/seed/dev_seed.sql`: usuários) a cada subida, depois do `hub-migrate`, e termina. A `hub-api` só sobe depois dele. | imagem `postgres:16` |
| `hub-deployer` | Aplica e desfaz versões nos bancos de destino (fila em `deployments`), com o Liquibase. | `backend/liquibase.Dockerfile` |
| `hub-notifier` | Alertas no Discord pelas regras da Gestão > Alertas: cruza os eventos (`alert_events`) com as regras (`alert_rules`), grava e manda as entregas (`notifications`, canal e DM) e os lembretes periódicos da Fila do DBA. Sem `HUB_DISCORD_BOT_TOKEN`, fica parado. | `backend/Dockerfile` |

O `hub-agente` ([`agent/`](../agent/)) também está no compose, mas só para montar uma imagem em teste: a publicada sai do GitHub Actions, e quem roda é cada pessoa, no PC dela. Ver [Ambientes locais](arquitetura/ambientes-locais.md).

Não há banco de destino no compose: o gestor cadastra os bancos na tela de Gestão (aba Bancos), com a senha cifrada no banco do hub (`HUB_SECRETS_KEY`). Os testes sobem um Postgres de destino fictício (`target-db`, com `clientea_dev` e `clientea_prod`) pelo `docker-compose.test.yaml`.


## As filas

| Fila | Quem consome |
| --- | --- |
| `requests` em `awaiting_publish` | `hub-publisher` |
| `check_runs` em `queued` (e, com ela vazia, os escopos sem `scope_schema` em dia ou lidos há mais de um dia) | `hub-checker` |
| `deployments` em `queued`, depois `drift_fixes` aprovadas e `drift_checks` | `hub-deployer` |
| `alert_events`, depois `notifications` | `hub-notifier` |
| `local_jobs` | o agente local de cada pessoa, pela API |

Quem põe cada trabalho, a ordem, o que acontece quando falha e quando o processo cai no meio estão em [Filas](arquitetura/filas.md). As tabelas e os relacionamentos estão no [Banco do hub](arquitetura/banco.md).

## Tópicos

| Arquivo | O que tem |
| --- | --- |
| [Fluxo em sequência](arquitetura/fluxo.md) | O diagrama de ponta a ponta (login, criar, publicar, checar, aprovar, deploy, reverter, gestão, alertas) e o ciclo de vida da requisição |
| [Banco do hub (ERD)](arquitetura/banco.md) | As tabelas por domínio, com a descrição de cada uma e o diagrama de colunas e relacionamentos |
| [Filas](arquitetura/filas.md) | O padrão comum e cada fila: quem põe, ordem, como pega, sucesso, falha, recuperação na subida e os pontos em aberto |
| [Login e permissões](arquitetura/login.md) | GitHub OAuth, checagem da org, usuário inicial, "entrar como", cargos e permissões |
| [Repositório de changelogs](arquitetura/git.md) | Git local ou GitHub, o que fica em cada caminho e quem escreve |
| [Checker](arquitetura/checker.md) | Os passos do check e o estado do schema por escopo (os fatos das colunas usados na geração) |
| [Escopos, v0 e versões](arquitetura/escopos-e-versoes.md) | Whitelabel e clientes, a v0 de cada escopo, os bancos do `check-db` e a promoção dev → stg → prod |
| [Alertas no Discord](arquitetura/alertas.md) | Regras, catálogo de eventos, envio, DM fechada e o lembrete da Fila do DBA |
| [Demanda do Jira](arquitetura/jira.md) | OAuth da Atlassian, busca, vínculo com a requisição e a gaveta da demanda |
| [Ambientes locais](arquitetura/ambientes-locais.md) | Bancos no PC de cada pessoa: o agente local, os pedidos e os cuidados com o Docker |
| [Tela Diagramas](arquitetura/diagramas.md) | De onde vêm as tabelas e FKs, a releitura diária e como o front desenha |
| [Tela Status](arquitetura/status.md) | Sinal de vida dos processos, filas e histórico |

## Onde está cada parte no código

| Etapa | Código |
| --- | --- |
| Login e sessão | [`backend/app/auth.py`](../backend/app/auth.py) |
| Integração com IA (Integrações → Integrar a IA): chaves pessoais e servidor MCP | [`backend/app/tokens.py`](../backend/app/tokens.py), [`backend/app/routes/tokens.py`](../backend/app/routes/tokens.py), [`backend/app/mcp_server.py`](../backend/app/mcp_server.py), [`web/src/pages/Integrar.tsx`](../web/src/pages/Integrar.tsx), [`plugin/`](../plugin/) |
| Criar e corrigir a requisição, prévia | [`backend/app/routes/requests.py`](../backend/app/routes/requests.py) |
| Versão: numeração por escopo (ao aprovar), base do check e novo teste | [`backend/app/releases.py`](../backend/app/releases.py), [`routes/releases.py`](../backend/app/routes/releases.py) |
| Geração do arquivo (função pura) | [`backend/app/generation.py`](../backend/app/generation.py) |
| Filas: o laço de cada processo | [`backend/app/publisher.py`](../backend/app/publisher.py), [`backend/app/checker/__main__.py`](../backend/app/checker/__main__.py), [`backend/app/deployer/__main__.py`](../backend/app/deployer/__main__.py), [`backend/app/notifier/__main__.py`](../backend/app/notifier/__main__.py) |
| Publicação no Git | [`backend/app/publisher.py`](../backend/app/publisher.py), [`backend/app/git/`](../backend/app/git/) |
| Checks e estado do schema por escopo | [`backend/app/checker/`](../backend/app/checker/), [`backend/app/schema_state.py`](../backend/app/schema_state.py) |
| Tela Gestão: usuários e permissões | [`backend/app/routes/users.py`](../backend/app/routes/users.py), [`web/src/pages/Gestao.tsx`](../web/src/pages/Gestao.tsx) |
| Revisão do DBA e "testar agora" | [`backend/app/routes/review.py`](../backend/app/routes/review.py) |
| Versões, reversão e `changelog.yaml` | [`backend/app/routes/versions.py`](../backend/app/routes/versions.py), [`backend/app/versions.py`](../backend/app/versions.py) |
| Tela Versões: onde cada versão já chegou e a página de uma versão | [`web/src/pages/Versions.tsx`](../web/src/pages/Versions.tsx), [`web/src/pages/VersionDetail.tsx`](../web/src/pages/VersionDetail.tsx), [`web/src/rollout.ts`](../web/src/rollout.ts) |
| Árvore do Git (lida do banco do hub) | [`backend/app/routes/tree.py`](../backend/app/routes/tree.py) |
| Bancos de destino, deploy, rollback de emergência e matriz de versões | [`backend/app/routes/deployments.py`](../backend/app/routes/deployments.py), [`backend/app/deployer/`](../backend/app/deployer/) |
| Drift: diferenças, SQL de volta e conferência pelo catálogo | [`backend/app/drift.py`](../backend/app/drift.py), [`backend/app/schema_catalog.py`](../backend/app/schema_catalog.py) |
| Drift: comparação no deployer (esperado, foto, volta na cópia, cor), correção aprovada pelo DBA, API e aba Drift | [`backend/app/deployer/drift_job.py`](../backend/app/deployer/drift_job.py), [`backend/app/routes/drift.py`](../backend/app/routes/drift.py), [`web/src/components/DriftPanel.tsx`](../web/src/components/DriftPanel.tsx) |
| Alertas no Discord: vínculo da conta, regras (Gestão → Alertas), eventos, montagem da mensagem, envio e lembrete da Fila do DBA | [`backend/app/routes/discord.py`](../backend/app/routes/discord.py), [`backend/app/discord_oauth.py`](../backend/app/discord_oauth.py), [`backend/app/alerts/`](../backend/app/alerts/), [`backend/app/routes/alerts.py`](../backend/app/routes/alerts.py), [`backend/app/notifier/`](../backend/app/notifier/), [`web/src/pages/GestaoAlertas.tsx`](../web/src/pages/GestaoAlertas.tsx), [`web/src/alerts/`](../web/src/alerts/), [`web/src/pages/Integrar.tsx`](../web/src/pages/Integrar.tsx) |
| Demanda do Jira: cliente, OAuth, rotas, modal de busca e cartão dos detalhes | [`backend/app/jira_api.py`](../backend/app/jira_api.py), [`backend/app/jira_oauth.py`](../backend/app/jira_oauth.py), [`backend/app/routes/jira.py`](../backend/app/routes/jira.py), [`web/src/components/jira/`](../web/src/components/jira/) |
| Tela Diagramas: tabelas e FKs de cada escopo | [`web/src/pages/Diagramas.tsx`](../web/src/pages/Diagramas.tsx), [`web/src/diagram/`](../web/src/diagram/), [`backend/app/routes/scopes.py`](../backend/app/routes/scopes.py) |
| Tela Status: sinal de vida dos processos, filas e histórico | [`backend/app/heartbeat.py`](../backend/app/heartbeat.py), [`backend/app/status.py`](../backend/app/status.py), [`backend/app/routes/status.py`](../backend/app/routes/status.py), [`web/src/pages/Status.tsx`](../web/src/pages/Status.tsx) |
| Banco do hub: migrations e o ERD | [`db/changelog/changes/`](../db/changelog/changes/), [`scripts/diagrams/erd.py`](../scripts/diagrams/erd.py) |
| Contrato da API | [`api/openapi.yaml`](../api/openapi.yaml) |
| Front | [`web/`](../web/); o construtor da requisição em [`web/src/components/guided/`](../web/src/components/guided/) |

## Como manter esta documentação

- **Mudou o comportamento, muda o doc no mesmo PR.** O tópico certo está na tabela acima; se a mudança cria uma peça ou uma fila nova, atualize também este mapa.
- **Este arquivo fica curto.** Detalhe (regras, casos, nomes de coluna) vai no arquivo do tópico, não aqui.
- **Diagramas:** o de sequência, o de componentes e o ERD são gerados pelos scripts em [`scripts/diagrams/`](../scripts/diagrams/) (o ERD lê o banco: ver [Banco do hub](arquitetura/banco.md)) (o de sequência também vai colado em Mermaid no [Fluxo em sequência](arquitetura/fluxo.md)). `img/ciclo-requisicao.svg` e `img/checker.svg` não têm gerador: mudou a peça, edite o SVG à mão ou troque por um gerado.
- **O resto dos docs:** [API](api.md) é a referência das rotas (o contrato é o [`openapi.yaml`](../api/openapi.yaml)), [Uso](uso.md) é o passo a passo para subir e testar à mão e [Desenvolvimento](desenvolvimento.md) é como mexer no código. Eles apontam para cá em vez de repetir a arquitetura.
