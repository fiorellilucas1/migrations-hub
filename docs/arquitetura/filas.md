# Filas

Os processos de fundo não se chamam entre si nem são chamados pela API: cada um lê a própria fila, que é uma tabela do
[banco do hub](banco.md) filtrada por status. Este arquivo descreve cada fila: quem põe o trabalho, em que ordem sai,
como o processo pega, o que ele grava no fim e o que acontece quando dá errado ou quando o processo cai no meio.

## O padrão de todas

Todo processo roda o mesmo laço:

```
para sempre:
    numa transação: pega 1 trabalho   (SELECT ... ORDER BY ... LIMIT 1 FOR UPDATE SKIP LOCKED)
    faz o trabalho
    numa transação: grava o resultado + alerts.emit(...)
    fila vazia (ou erro inesperado)? heartbeat "idle" e dorme HUB_WORKER_POLL_SECONDS (padrão 2 s)
```

- **`SKIP LOCKED`**: duas cópias do mesmo processo nunca pegam o mesmo trabalho; a segunda pula a linha travada e
  pega a próxima. Dá para subir mais de um runner, por exemplo.
- **Alertas na mesma transação do resultado**: o evento (`alert_events`) só existe se a mudança foi gravada
  ([Alertas](alertas.md)).
- **Erro inesperado** (bug, banco fora) vai para o log e o laço continua na próxima volta: o processo não cai.
- **Sinal de vida**: cada processo conta o que está fazendo em `process_heartbeats` ([Tela Status](status.md)).

Há dois jeitos de segurar o trabalho, e eles mudam o que acontece quando o processo cai no meio:

| Jeito | Quem usa | Se o processo cai no meio |
| --- | --- | --- |
| **Trava durante o trabalho**: a transação que pegou a linha fica aberta até o fim | worker, notifier | A transação é desfeita e a linha volta para a fila sozinha |
| **Marca `running` e solta**: grava `running`, faz commit, trabalha fora da transação e grava o fim noutra | runner, deployer (deploy e drift) | A linha fica `running`. Precisa de recuperação na subida (ver cada fila) |

O segundo jeito existe porque o trabalho é longo (um `liquibase update` pode levar minutos) e a tela precisa mostrar o
andamento enquanto ele roda.

## Resumo

| Fila | Tabela e status | Quem põe | Quem consome | Ordem |
| --- | --- | --- | --- | --- |
| [Publicação](#publicação-hub-worker) | `requests` em `awaiting_publish` | API | `hub-worker` | `updated_at`, `id` |
| [Checks](#checks-hub-runner) | `check_runs` em `queued` | worker e API | `hub-runner` | `created_at`, `id` |
| [Estado do schema](#estado-do-schema-hub-runner) | escopos sem `scope_schema` em dia | ninguém: o runner acha | `hub-runner` | nome do escopo |
| [Deploy](#deploy-hub-deployer) | `deployments` em `queued` | API | `hub-deployer` | `id`, um banco por vez |
| [Drift](#drift-hub-deployer) | `drift_fixes` em `approved` e `drift_checks` em `queued` | API e o deployer | `hub-deployer` | `id` |
| [Alertas](#alertas-hub-notifier) | `alert_events` sem `processed_at`, depois `notifications` em `pending` | todo o código, depois o notifier | `hub-notifier` | `id`; `next_attempt_at` |

## Publicação (hub-worker)

[`backend/app/worker.py`](../../backend/app/worker.py)

- **Quem põe:** a API, ao gravar uma requisição em `awaiting_publish`: criar, corrigir (`PATCH`), reverter uma versão
  e corrigir um drift pela requisição.
- **Pega:** a requisição mais antiga por `updated_at`, travada durante toda a publicação.
- **Trabalho:** gera o arquivo do changelog (`generation.generate`, com os `schema_facts` guardados na criação), faz o
  commit na branch `migration/<id>-<slug>` e o push (ver [Repositório de changelogs](git.md)).
- **Sucesso:** `INSERT migrations` (um por commit) e o check na fila (`checks.enqueue`); a requisição vai para
  `awaiting_checks`. Se o arquivo gerado é igual a um commit que já existe (uma correção que não mudou nada), não há
  commit novo: vale a decisão ou o check que esse commit já tem.
- **Falha** (`GitError`, `GenerationError`): a transação é desfeita, `requests.publish_error` guarda o erro e só a
  primeira falha seguida vira o alerta `request.publish_failed`. A requisição continua em `awaiting_publish` e é
  tentada de novo. Como `updated_at` muda, ela vai para o fim da fila e não trava as outras.
- **Push feito e commit no banco perdido** (o processo caiu entre os dois): na próxima tentativa o `INSERT migrations`
  tem `ON CONFLICT (request_id, commit_sha) DO NOTHING`, então o commit não é duplicado.
- **Ponto de atenção:** a falha conta como "trabalhou" e o laço não dorme. Uma requisição que sempre falha é tentada de
  novo na hora, sem espera (ver [Pontos em aberto](#pontos-em-aberto)).

## Checks (hub-runner)

[`backend/app/runner/run.py`](../../backend/app/runner/run.py) (`run_check_one`) e [Runner](runner.md) para os passos.

- **Quem põe:** `checks.enqueue`, chamado pelo worker (commit novo), pela API no "testar agora"
  (`POST /migrations/{id}/check-runs`, recusado com 409 se já há check `queued` ou `running` daquele commit) e por
  `releases.recheck` (aprovar uma versão muda a `main` do escopo, e quem partia da `main` antiga é testado de novo).
- **Rodada:** cada `enqueue` abre uma rodada nova (`check_runs.batch`, da sequência `check_run_batch_seq`). Hoje a
  rodada tem um check, no escopo da migration.
- **Pega:** o check mais antigo; marca `running` e, se é o commit mais recente da requisição, ela vai de
  `awaiting_checks` para `checking`.
- **Andamento:** cada passo grava em `check_runs.progress`, que o "check ao vivo" da tela lê.
- **Fim:** numa transação que trava a migration (dois runners terminando a mesma rodada decidem um depois do outro),
  grava `succeeded`, `failed` ou `error` e decide a requisição, se o commit e a rodada são os mais recentes:

  | Rodada | Requisição | Alerta |
  | --- | --- | --- |
  | algum `failed` | `rejected`, com uma decisão automática e o motivo | `request.rejected_auto` |
  | todos `succeeded` | `awaiting_dba` (entra na Fila do DBA, `awaiting_dba_since`) | `request.awaiting_dba` |
  | algum `error` (problema do hub) | volta para `awaiting_checks`, sem decisão; o DBA usa "testar agora" | — |

- **Subida:** apaga os bancos `run_*` e os modelos pela metade que sobraram no `check-db` (`cleanup_leftovers`).
- **Ponto de atenção:** não há recuperação dos `check_runs` em `running`. Se o runner cai no meio, o check fica
  `running` para sempre, a requisição fica em `checking` e o "testar agora" é recusado (ver
  [Pontos em aberto](#pontos-em-aberto)).

## Estado do schema (hub-runner)

[`backend/app/runner/run.py`](../../backend/app/runner/run.py) (`refresh_scope_schema`) e
[Estado do schema por escopo](runner.md#estado-do-schema-por-escopo).

- **Não é uma tabela de fila:** só com a fila de checks vazia, o runner procura escopos (os cadastrados e os de
  requisições) sem linha em `scope_schema` ou com `main_version` diferente da `main` atual (`stale_scopes`).
- **Trabalho:** um escopo por volta: monta ou reaproveita o modelo (v0 + versões), lê o `pg_catalog` e faz o `UPSERT`
  em `scope_schema`.
- **Falha:** vai para o log, e aquele escopo só é tentado de novo depois de 60 s (guardado em memória). Se a v0 muda
  durante a leitura, a leitura é descartada.

## Deploy (hub-deployer)

[`backend/app/deployer/run.py`](../../backend/app/deployer/run.py) (`deploy_one`)

- **Quem põe:** a API: deploy (`POST /deployments`, um `deployments` por versão pedida), mover um banco de versão e o
  rollback de emergência. As regras (permissão por ambiente, ordem dev → stg → prod) são conferidas na API, antes de
  entrar na fila ([Escopos, v0 e versões](escopos-e-versoes.md)).
- **Um banco por vez, em ordem:** só sai o deploy de menor `id` daquele banco, e só se nenhum outro do mesmo banco está
  `running`. Bancos diferentes andam em paralelo se houver mais de um deployer.
- **Lock do banco:** além do `SKIP LOCKED`, o deployer pega um advisory lock por banco
  (`pg_try_advisory_lock(hashtext('hub-deploy'), <id do banco>)`) durante o deploy. Sem o lock, devolve a linha e tenta
  na próxima volta.
- **Trabalho:** marca `running`, decifra a senha (`HUB_SECRETS_KEY`), confere na `databasechangelog` do banco se já
  foi aplicada e roda o Liquibase (`update` ou `rollback-count`) com o arquivo do `merge_commit_sha`. A senha sai do log.
- **Fim:** `succeeded` ou `failed` e o alerta `deploy.<status>`. Falhou: o resto da fila daquele banco vira `canceled`
  (um alerta `deploy.canceled` só para o lote).
- **Subida (`recover_interrupted`):** cada deploy `running` cujo banco está sem lock (ninguém trabalhando nele) ficou
  órfão: vira `failed`, com a dica de conferir a `databasechangelog` e a `databasechangeloglock`, e o resto da fila do
  banco vira `canceled`.

## Drift (hub-deployer)

[`backend/app/deployer/drift_job.py`](../../backend/app/deployer/drift_job.py)

- **Só com a fila de deploy vazia**, e nunca num banco com deploy `queued` ou `running`.
- **Quem põe:**
  - comparação (`drift_checks` em `queued`): a API ("comparar agora") e o próprio deployer, que a cada minuto põe na
    fila os bancos ativos sem comparação nas últimas `HUB_DRIFT_INTERVAL_HOURS` (padrão 24; 0 desliga);
  - correção (`drift_fixes`): o deployer abre uma em `awaiting_dba` quando a comparação dá amarelo; ela entra na fila
    quando o DBA aprova (`approved`).
- **Ordem:** primeiro as correções aprovadas, depois as comparações.
- **Usa o mesmo lock por banco do deploy.** Sem `HUB_CHECK_DB_PASSWORD`, o drift fica desligado (o esperado e a cópia
  ficam no `check-db`).
- **Subida:** comparação `running` sem lock vira `error`; correção `running` sem lock vira `failed`.

## Alertas (hub-notifier)

[`backend/app/notifier/run.py`](../../backend/app/notifier/run.py) e [Alertas no Discord](alertas.md).

São duas filas em sequência, as duas no mesmo laço:

1. **Eventos → entregas (`fan_out`):** pega o evento mais antigo sem `processed_at`, cruza com as regras ativas do
   evento e grava uma `notifications` por destino, com a mensagem pronta. Cada regra roda num savepoint: uma regra com
   template quebrado é pulada sem derrubar as outras, e um evento cujo contexto não dá para montar é descartado. No fim
   marca `processed_at`.
2. **Envio (`send_one`):** pega a entrega `pending` com `next_attempt_at` vencido, travada durante o envio, e manda
   pela API REST do Discord:

   | Resultado | Entrega |
   | --- | --- |
   | enviada | `sent` |
   | sem mensagem, pessoa inativa ou sem Discord vinculado | `skipped` |
   | DM fechada (50007) | `skipped`, e um aviso sem conteúdo no canal do sistema (1x por dia por pessoa) |
   | limite (429) | mesma entrega, `next_attempt_at` = o `retry_after` do Discord |
   | outro 4xx (canal apagado, sem permissão) | `failed` na hora |
   | 5xx ou rede | nova tentativa em `min(30 s × 2^tentativas, 1 h)`; `failed` na 8ª |

- **Lembrete da Fila do DBA:** a cada `HUB_DBA_REMINDER_CHECK_MINUTES`, fora das duas filas, com um advisory lock para
  não sair duplicado com mais de um notifier.
- **Sem `HUB_DISCORD_BOT_TOKEN`:** o notifier fica parado de propósito (heartbeat `disabled`); os eventos continuam
  sendo gravados e saem quando ele for ligado.

## Pontos em aberto

Achados ao escrever este arquivo, ainda não corrigidos:

- **Check preso em `running`:** o runner não recupera, na subida, os `check_runs` que ficaram em `running` quando ele
  caiu. A requisição fica em `checking` e o "testar agora" responde 409. Hoje só se resolve com SQL.
- **Publicação sem espera entre tentativas:** quando a publicação falha, o worker tenta de novo na volta seguinte, sem
  dormir. Com o GitHub fora, isso vira um laço de tentativas seguidas.

---

[← Arquitetura](../arquitetura.md)
