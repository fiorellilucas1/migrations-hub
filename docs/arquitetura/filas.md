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
    fila vazia (ou erro inesperado)? heartbeat "idle" e dorme HUB_POLL_SECONDS (padrão 2 s)
```

- **`SKIP LOCKED`**: duas cópias do mesmo processo nunca pegam o mesmo trabalho; a segunda pula a linha travada e
  pega a próxima. É o que permite o [scaling](#scaling-fila-atrasada-sobe-mais-instâncias).
- **Alertas na mesma transação do resultado**: o evento (`alert_events`) só existe se a mudança foi gravada
  ([Alertas](alertas.md)).
- **Erro inesperado** (bug, banco fora) vai para o log e o laço continua na próxima volta: o processo não cai.
- **Sinal de vida**: cada processo conta o que está fazendo em `process_heartbeats` ([Tela Status](status.md)).

Há dois jeitos de segurar o trabalho, e eles mudam o que acontece quando o processo cai no meio:

| Jeito | Quem usa | Se o processo cai no meio |
| --- | --- | --- |
| **Trava durante o trabalho**: a transação que pegou a linha fica aberta até o fim | publisher, notifier | A transação é desfeita e a linha volta para a fila sozinha |
| **Marca `running` e solta**: grava `running`, faz commit, trabalha fora da transação e grava o fim noutra | checker, deployer (deploy e drift) | A linha fica `running`. Um advisory lock de sessão, preso enquanto o processo trabalha, separa o órfão (lock livre) do que outra cópia está rodando; a recuperação na subida só mexe no órfão (ver cada fila) |

O segundo jeito existe porque o trabalho é longo (um `liquibase update` pode levar minutos) e a tela precisa mostrar o
andamento enquanto ele roda.

## Scaling: fila atrasada sobe mais instâncias

[`backend/app/scaler.py`](../../backend/app/scaler.py)

O checker e o deployer sobem cópias de si mesmos quando não dão conta da fila. As cópias são processos no mesmo
contêiner, não contêineres novos: criar contêiner pediria o socket do Docker, que é root na máquina.

- **Sobe:** a instância principal olha a fila a cada 5 s. Cada trabalho parado há mais de `HUB_SCALE_WAIT_SECONDS`
  (10) pede uma instância extra, até o limite do serviço, que conta a principal. No deployer conta o banco, não o
  deploy, porque um banco roda um deploy por vez.
- **Desce:** a extra sai sozinha depois de `HUB_SCALE_IDLE_SECONDS` (60) sem nada para fazer. Ninguém a mata, então
  descer nunca corta um trabalho no meio.
- **Se uma extra cai:** a principal recupera na hora o que ela deixou, com as mesmas regras da subida, e aquela vaga
  espera 60 s antes de ser usada de novo.
- **O que fica só com a principal:** a recuperação na subida, o estado do schema e o drift.

| Serviço | Limite | Padrão | Por quê |
| --- | --- | --- | --- |
| checker | `HUB_CHECKER_MAX` | 4 | Cada check roda num banco próprio do `check-db`. Cada instância roda um Liquibase (Java): suba o limite conforme a CPU e a memória da máquina |
| deployer | `HUB_DEPLOYER_MAX` | 1 (desligado) | Com mais de 1, bancos de destino diferentes recebem deploy ao mesmo tempo. A ordem dev → stg → prod não muda: a API a confere antes de o deploy entrar na fila |
| publisher | não tem | — | No GitHub, as escritas no repositório já são uma de cada vez (lock do volume `hub-git`): mais cópias só esperariam |
| notifier | não tem | — | Quem limita o envio é o Discord |

**Modelos do `check-db`:** os checkers (e o drift) dividem os bancos modelo. Quem monta, copia ou lê um modelo segura
um advisory lock dele no `check-db` (`template_lock`, um por escopo e um por baseline); os outros esperam e
reaproveitam o que ficou pronto.

## Resumo

| Fila | Tabela e status | Quem põe | Quem consome | Ordem |
| --- | --- | --- | --- | --- |
| [Publicação](#publicação-hub-publisher) | `requests` em `awaiting_publish`, fora da espera depois de uma falha | API | `hub-publisher` | `updated_at`, `id` |
| [Checks](#checks-hub-checker) | `check_runs` em `queued` | publisher e API | `hub-checker` | `created_at`, `id` |
| [Estado do schema](#estado-do-schema-hub-checker) | escopos sem `scope_schema` em dia | ninguém: o checker acha | `hub-checker` | nome do escopo |
| [Deploy](#deploy-hub-deployer) | `deployments` em `queued` | API | `hub-deployer` | `id`, um banco por vez |
| [Drift](#drift-hub-deployer) | `drift_fixes` em `approved` e `drift_checks` em `queued` | API e o deployer | `hub-deployer` | `id` |
| [Ambientes locais](ambientes-locais.md) | `local_jobs` em `queued` ou `running`, por pessoa | API | o agente no PC da pessoa, pela API | `id` |
| [Alertas](#alertas-hub-notifier) | `alert_events` sem `processed_at`, depois `notifications` em `pending` | todo o código, depois o notifier | `hub-notifier` | `id`; `next_attempt_at` |

## Publicação (hub-publisher)

[`backend/app/publisher.py`](../../backend/app/publisher.py)

- **Quem põe:** a API, ao gravar uma requisição em `awaiting_publish`: criar, corrigir (`PATCH`), reverter uma versão
  e corrigir um drift pela requisição.
- **Pega:** a requisição mais antiga por `updated_at` entre as que não estão esperando depois de uma falha
  (`publish_retry_at` nulo ou já passado), travada durante toda a publicação.
- **Trabalho:** gera o arquivo do changelog (`generation.generate`, com os `schema_facts` guardados na criação), faz o
  commit na branch `migration/<id>-<slug>` e o push (ver [Repositório de changelogs](git.md)).
- **Sucesso:** `INSERT migrations` (um por commit) e o check na fila (`checks.enqueue`); a requisição vai para
  `awaiting_checks`. Se o arquivo gerado é igual a um commit que já existe (uma correção que não mudou nada), não há
  commit novo: vale a decisão ou o check que esse commit já tem.
- **Falha** (`GitError`, `GenerationError`): a transação é desfeita, `requests.publish_error` guarda o erro e só a
  primeira falha seguida vira o alerta `request.publish_failed`. A requisição continua em `awaiting_publish`, soma uma
  falha em `publish_failures` e só volta à fila em `publish_retry_at`: 30 s depois da primeira falha seguida, o dobro
  a cada nova falha, até 10 min (`publisher.retry_delay`). Enquanto ela espera, as outras seguem. Publicar com sucesso
  zera as duas colunas.
- **Laço:** a falha conta como "trabalhou", então o publisher passa logo para a próxima da fila; a que falhou já está fora
  dela. Sem nada para tentar agora (fila vazia ou só requisições esperando), o laço dorme. Com o GitHub fora, cada
  requisição é tentada no máximo a cada 10 min, não sem parar.
- **Push feito e commit no banco perdido** (o processo caiu entre os dois): na próxima tentativa o `INSERT migrations`
  tem `ON CONFLICT (request_id, commit_sha) DO NOTHING`, então o commit não é duplicado.

## Checks (hub-checker)

[`backend/app/checker/run.py`](../../backend/app/checker/run.py) (`run_check_one`) e [Checker](checker.md) para os passos.

- **Quem põe:** `checks.enqueue`, chamado pelo publisher (commit novo), pela API no "testar agora"
  (`POST /migrations/{id}/check-runs`, recusado com 409 se já há check `queued` ou `running` daquele commit) e por
  `releases.recheck` (aprovar uma versão muda a `main` do escopo, e quem partia da `main` antiga é testado de novo).
- **Rodada:** cada `enqueue` abre uma rodada nova (`check_runs.batch`, da sequência `check_run_batch_seq`). Hoje a
  rodada tem um check, no escopo da migration.
- **Pega:** o check mais antigo. Na mesma transação, antes de marcar `running`, pega um advisory lock de sessão do
  check (`hashtext('hub-check')`, id) e só o solta depois de gravar o resultado: nenhum outro checker vê o check
  `running` sem o lock preso. Se é o commit mais recente da requisição, ela vai de `awaiting_checks` para `checking`.
- **Andamento:** cada passo grava em `check_runs.progress`, que o "check ao vivo" da tela lê.
- **Fim:** numa transação que trava a migration (dois checkers terminando a mesma rodada decidem um depois do outro),
  grava `succeeded`, `failed` ou `error` (só se o check ainda está `running`) e decide a requisição, se o commit e a
  rodada são os mais recentes:

  | Rodada | Requisição | Alerta |
  | --- | --- | --- |
  | algum `failed` | `rejected`, com uma decisão automática e o motivo | `request.rejected_auto` |
  | todos `succeeded` | `awaiting_dba` (entra na Fila do DBA, `awaiting_dba_since`) | `request.awaiting_dba` |
  | algum `error` (problema do hub) | volta para `awaiting_checks`, sem decisão; o DBA usa "testar agora" | — |

- **Subida, e quando uma extra cai (`recover_interrupted`):** cada check `running` cujo lock está livre ficou órfão: o checker que o rodava
  caiu, e o Postgres soltou o lock ao fechar a conexão. Ele vira `error` ("o checker parou no meio deste check") e a
  rodada fecha pelas regras da tabela acima: sendo o commit e a rodada mais recentes, sem check faltando, a requisição
  volta a `awaiting_checks` e o "testar agora" funciona de novo. Um check com o lock preso está sendo rodado agora por
  outro checker e fica como está. O lock, e não um tempo limite, é o que decide: um check lento nunca é confundido com
  um morto.
- **Depois da recuperação:** apaga os bancos `run_*`, `state_*` e os modelos pela metade que sobraram no `check-db`
  (`cleanup_leftovers`), menos o do check e o do modelo com o lock preso: outro checker está neles.

## Estado do schema (hub-checker)

[`backend/app/checker/run.py`](../../backend/app/checker/run.py) (`refresh_scope_schema`) e
[Estado do schema por escopo](checker.md#estado-do-schema-por-escopo).

- **Não é uma tabela de fila:** só com a fila de checks vazia, o checker procura escopos (os cadastrados e os de
  requisições) sem linha em `scope_schema` ou com `main_version` diferente da `main` atual (`stale_scopes`).
- **Rotina diária ([Diagramas](diagramas.md)):** entram também, por último, os escopos lidos há mais de `HUB_DIAGRAM_INTERVAL_HOURS`
  (padrão 24; 0 desliga), mesmo sem versão nova.
- **Trabalho:** um escopo por volta: monta ou reaproveita o modelo (v0 + versões), lê o `pg_catalog` e faz o `UPSERT`
  em `scope_schema`. Guarda também a ordem em que cada schema apareceu (`objects.schema_order`): é dela que sai a cor
  dos Diagramas, e um schema novo entra no fim sem trocar a cor dos outros.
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
- **Subida, e quando uma extra cai (`recover_interrupted`):** cada deploy `running` cujo banco está sem lock (ninguém trabalhando nele) ficou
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

---

[← Arquitetura](../arquitetura.md)
