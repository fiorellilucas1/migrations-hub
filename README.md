# migrations-hub

Protótipo do hub de migrations. O hub cuida do processo: requisição, PR, checks, aprovação do DBA, versões e deploy em ondas. O motor que gera, aplica e registra as migrations nos bancos é o **Liquibase**; o **Atlas** é o backup.

## Banco do hub

O schema fica em [`db/schema.sql`](db/schema.sql). Ele cria o schema `hub`, 7 tabelas, a view `applied_migrations` e o papel `hub_app`. Para aplicar num banco vazio (PostgreSQL 16):

```bash
psql -v ON_ERROR_STOP=1 -d <banco> -f db/schema.sql
```

Como rodar as migrations do próprio hub ainda vai ser definido no card "Banco do hub em container".

| Tabela | Para que serve |
| --- | --- |
| `users` | Login com GitHub e papel (`dev`, `dba`, `manager`); só DBA pode ter `can_approve` |
| `target_databases` | Bancos de destino (cliente × ambiente) e onda do deploy |
| `requests` | Pedido do solicitante (modo guiado ou SQL) |
| `migrations` | Uma linha por commit do PR; `version_number` e `scope` |
| `check_runs` | Checks do runner; também é a fila |
| `decisions` | Aprovações e reprovações, com motivo; só insert |
| `deployments` | Aplicar ou desfazer, banco a banco, com quem rodou |

## Convenções

- **Nomes em inglês**, tabelas em snake_case e no plural.
- Constraints com nome explícito: `pk_`, `fk_<tabela>_<coluna>`, `uq_`, `ck_`, `ix_`.
- **Versão:** número global e sequencial, dado no merge. É o mesmo em todos os ambientes.
- **Escopo:** `core` (todos os clientes) ou `client:<nome>`.
- **Estado de cada banco:** é calculado (`hub.applied_migrations`), nunca gravado.
- Para o que o hub gera nos bancos dos clientes:
  - branch `migration/<request_id>-<slug>`;
  - arquivo `changelogs/<scope>/<number>_<slug>.yaml`;
  - changeset com `id` = `<number>-<slug>`;
  - tag `v<number>`.

## Links

- Decisões e modelo: página "Hub de migrations: escolha do motor e modelo de dados" no Notion
- Quadro: [Protótipo hub de migrations](https://trello.com/b/Yrs4tpc2/prototipo-hub-de-migrations)
