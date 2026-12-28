# Escopos, v0 e versões

O escopo de uma requisição é `whitelabel` ou um cliente. O ambiente não é escopo: entra só no deploy.

| Escopo | Vale para os bancos | Label do Liquibase e pasta | Schema do editor e check |
| --- | --- | --- | --- |
| `whitelabel` | de todos os clientes | `whitelabel` | v0 do whitelabel + versões do whitelabel |
| `<cliente>` | do cliente (dev, stg, prod) | `<cliente>` | v0 do cliente + versões do whitelabel e do cliente |

- **Check:** um por migration, no escopo dela (`check_runs.scope`). Uma versão do whitelabel é checada só na v0 do
  whitelabel; quebra num cliente que diverge aparece no deploy.
- **Deploy:** o banco do cliente `c` aplica com o filtro `whitelabel or c` (`generation.target_labels`).
- **Promoção** ([`backend/app/promotion.py`](../../backend/app/promotion.py)): a versão vai de um ambiente para o outro na
  ordem dev → stg → prod, cliente por cliente: o banco espera o banco do mesmo cliente no ambiente anterior (o mais
  próximo abaixo em que ele tem banco), também numa versão do `whitelabel`. O `POST /deployments` recusa
  (409) o que está fora da ordem; um DBA fura com `override_reason`, que fica em `deployments.override_reason`. A
  prévia (`/pending`) e a matriz (`blocked`) mostram o motivo. O rollback não tem trava.

As versões têm um número só, em ordem; cada banco recebe as que valem para ele, e a matriz mostra "não se aplica" no
resto. O modelo segue o nx-feng-db: `@FengDB` é o whitelabel e `src/@custom-db/st-<cliente>-db` é o projeto do
cliente; o ambiente é só a conexão.

## Escopos cadastrados e v0

O gestor cadastra cada escopo em **Gestão → Escopos** (`POST /admin/scopes`, tabela `scope.scopes`): o nome
(`whitelabel` ou o cliente) e a **v0**, num passo só. A v0 é um dump só de schema em SQL puro
(`pg_dump --schema-only --no-owner --no-privileges -Fp`); a do cliente é o dump de prod dele e vale para os três
ambientes. **Débito técnico:** na vida real os ambientes de um cliente diferem; isso fica para quando o sistema for
para o ar.

A v0 vai para `baselines/<escopo>.sql` na `main` do repositório de changelogs, com uma linha em `scope.baselines`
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
schema (`scope.scope_schema`) é lido do mesmo modelo.

---

[← Arquitetura](../arquitetura.md)
