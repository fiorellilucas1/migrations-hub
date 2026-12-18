# Plano: versão do banco pela demanda do Jira

Rascunho de 10/12/2026, para começar em 11/12. Este arquivo ainda não foi commitado.

> **Abandonado em 17/12/2026.** Versão por demanda, fechamento e patch saíram: cada requisição aprovada vira uma versão na linha do escopo dela (`WL 43`, `flamengo 8`), sem depender do Jira. O fluxo atual está em [uso.md, 4.9](uso.md). Este arquivo fica só como histórico.

> **Atualização de 15/12/2026.** Aprovar e mergear viraram um passo só: a requisição aprovada entra na hora na versão aberta da demanda, e o "merge" do modelo do Git é o fechamento. Onde este plano diz "merge", leia "aprovação". Mudou também: o patch fica aberto até alguém fechar (antes fechava no merge), o check da versão no fechamento existe (seção 4.3; só roda se a `main` do escopo mudou), a requisição em andamento aparece na versão e dá para tirar uma requisição da versão aberta. O fluxo atual está em [uso.md, 4.9](uso.md).

## 1. O que muda

Hoje, cada requisição mergeada vira uma versão: o merge dá o `version_number` (sequência global) e inclui o arquivo no `changelogs/changelog.yaml`.

Com a mudança, uma **versão** junta as requisições de uma demanda do Jira (issue ou épico) num escopo:

| Situação | Resultado |
|---|---|
| merge de requisição com demanda DB-301, escopo whitelabel, sem versão aberta | cria a versão aberta (DB-301, whitelabel) e põe a requisição nela |
| outro merge com DB-301, whitelabel | entra na mesma versão aberta |
| alguém fecha a versão | ela ganha o número (1.41) e entra no changelog |
| merge com DB-301, whitelabel, depois de fechada | vira patch 1.41.1, já fechado |
| requisição sem demanda (Jira desligado) | versão própria, fechada no merge (o comportamento de hoje) |

Decisões de 10/12, a confirmar no protótipo:

- quem fecha é uma pessoa;
- a ordem das versões é a de fechamento;
- é uma versão por escopo;
- o teste é o check do hub, na cópia: o dev só recebe versão fechada (opção "c");
- os bancos serão zerados, então não há migração das versões antigas.

## 2. Ideia central: o `version_number` passa a ser dado no fechamento

Hoje o `migrations.version_number` faz três coisas:

- dá a ordem no `changelog.yaml`;
- marca o que está na `main`: `version_number IS NOT NULL` é a regra usada no runner, no deploy, na view `applied_migrations`, na árvore e nas versões;
- é o número que a pessoa vê.

A proposta separa os papéis:

- **`version_number` fica como a ordem interna de aplicação.** Ele passa a ser dado **no fechamento da versão**, um por requisição, na ordem do merge dentro da versão. Uma requisição de versão aberta fica com `version_number` nulo. Assim, o changelog, o deploy, o modelo `main_*` do runner e o `applied_migrations` a ignoram sem nenhuma mudança neles.
- **O número que a pessoa vê** (`1.41`, `1.41.1`) mora numa tabela nova, `hub.releases`.

O merge no Git continua igual: a branch entra na `main`. O que muda é que o `changelog.yaml` só inclui as requisições de versões fechadas, ou seja, com `version_number`.

## 3. Modelo de dados (changeset `0032_releases.sql`)

```sql
CREATE TABLE hub.releases (
    id           bigint GENERATED ALWAYS AS IDENTITY,
    scope        text NOT NULL,
    jira_key     text,                 -- issue ou épico que agrupa; nulo = requisição sem demanda
    jira_summary text,
    status       text NOT NULL DEFAULT 'open',   -- open | closing | closed
    major        int,                  -- preenchidos no fechamento
    minor        int,
    patch        int NOT NULL DEFAULT 0,
    parent_id    bigint,               -- patch: a versão de que ele é ajuste
    created_at   timestamptz NOT NULL DEFAULT now(),
    closed_at    timestamptz,
    closed_by    bigint,
    CONSTRAINT pk_releases PRIMARY KEY (id),
    CONSTRAINT fk_releases_parent FOREIGN KEY (parent_id) REFERENCES hub.releases (id),
    CONSTRAINT fk_releases_closed_by FOREIGN KEY (closed_by) REFERENCES hub.users (id),
    CONSTRAINT ck_releases_status CHECK (status IN ('open', 'closing', 'closed')),
    CONSTRAINT ck_releases_number CHECK ((status = 'closed') = (minor IS NOT NULL))
);
-- uma versão aberta por demanda e escopo
CREATE UNIQUE INDEX uq_releases_open ON hub.releases (jira_key, scope) WHERE status <> 'closed' AND jira_key IS NOT NULL;
CREATE UNIQUE INDEX uq_releases_number ON hub.releases (major, minor, patch) WHERE minor IS NOT NULL;

ALTER TABLE hub.migrations ADD COLUMN release_id bigint REFERENCES hub.releases (id);
```

O `label` mostrado é `major.minor` ou `major.minor.patch`. O `major` começa fixo em 1, numa variável (`HUB_RELEASE_MAJOR`), até decidirmos como ele sobe.

## 4. Fluxos

### 4.1 Merge (`POST /requests/{id}/merge`)

O lock `hub-merge` continua. O merge:

1. encontra a demanda que agrupa a requisição: `requests.jira_issue_key` ou, no modo épico, o épico dela (ver 6);
2. faz o merge no Git, como hoje;
3. escolhe a versão da requisição:
   - **existe versão aberta** (demanda, escopo): põe `release_id` nela e deixa o `version_number` nulo. Não mexe no `changelog.yaml`, que fica igual;
   - **não existe versão aberta, mas existe fechada** (demanda, escopo): cria o patch `parent_id = fechada`, com o `patch` seguinte, e **fecha na hora** (4.3);
   - **não existe nenhuma**: cria a versão aberta e põe a requisição nela;
   - **sem demanda**: cria uma versão e fecha na hora (o comportamento de hoje).
4. Status da requisição: `merged`, como hoje. Na tela aparece "na versão aberta DB-301 (whitelabel)".

### 4.2 Check de requisição numa versão aberta

Hoje o modelo do check é `main_<escopo>_<baseline>_v<N>`, com a baseline e a `main` até vN. Agora, se a requisição já tem versão aberta (outras requisições da mesma demanda e escopo foram mergeadas antes), o check parte de:

**baseline → versões fechadas (main até vN) → requisições já mergeadas da versão aberta, na ordem do merge → a requisição.**

No código:

- `_write_changelogs` recebe a lista extra de `migrations.id` da versão aberta;
- o nome do modelo ganha o sufixo da versão aberta (`_r<release_id>_<n requisições>`). Se o custo de montar for alto, a primeira versão do protótipo pode aplicar os arquivos da versão aberta direto na cópia do modelo `main_*`, sem cachear.

Antes do merge, a requisição ainda não sabe a versão. O check procura a versão aberta pela demanda e pelo escopo dela.

### 4.3 Fechar a versão (`POST /releases/{id}/close`)

Quem pode: `can_merge`, por enquanto.

1. `status = closing`.
2. **Check da versão:** um check só com todas as requisições da versão sobre a `main` atual. Isso cobre outra versão que fechou no meio do caminho: sem esse check, as duas nunca teriam sido testadas juntas. No protótipo dá para pular este passo e deixar só o aviso.
3. Com o check ok, sob o lock `hub-merge`:
   - `minor = max(minor) + 1` (ou o `patch` seguinte, num patch);
   - um `version_number = nextval(...)` por requisição, na ordem do merge;
   - o `changelog.yaml` refeito e commitado na `main` com `commit_main` (o provider já tem esse método);
   - `status = closed`, `closed_at`, `closed_by`;
   - alerta `release.closed`.
4. Se o check falha, volta para `open` com o log.

### 4.4 Deploy

Continua por requisição (`deployments.migration_id`). O deploy "até a versão 1.41" vira `to_version = max(version_number)` da versão; um corte no meio de uma versão dá 409 (decisão de 11/12: a versão vai inteira). A promoção (dev → stg → prod) não muda.

Na tela, os pendentes e aplicados ficam agrupados por versão: 1.41, com as requisições dentro. Feito em 11/12: as telas só mostram a versão (1.41, 1.41.1, "aberta · DB-xxx"); o `version_number` é ordem interna.

### 4.5 Rollback e reversão

O rollback de deploy continua por requisição por dentro, mas não parte uma versão (409): a emergência desfaz a versão mais recente inteira.

A reversão é da versão inteira (decisão de 11/12): `POST /releases/{id}/revert` cria uma requisição no modo SQL com o rollback de cada requisição, da última para a primeira, e a demanda da versão; no merge, ela vira patch (1.41 → 1.41.1). `requests.reverts_release_id` (changeset 0033) guarda qual versão ela desfaz.

## 5. API e front (mínimo do protótipo)

**API**

- `GET /releases?status=open|closed&scope=` traz a versão com a demanda, as requisições, o status e o label.
- `GET /releases/{id}`.
- `POST /releases/{id}/close`.

**Front**

- Página **Versões** com duas listas:
  - **Abertas:** a demanda (com o cartão do Jira do #20), o escopo, as requisições e o botão **Fechar versão**;
  - **Fechadas:** o label, as requisições e quando fechou.
- No detalhe da requisição: "versão aberta DB-301 · whitelabel" ou "versão 1.41".
- Banco → **Versões:** os pendentes agrupados por versão.

## 6. Issue ou épico (o experimento)

Uma variável escolhe o agrupamento: `HUB_RELEASE_GROUP=issue|epic`, com `issue` por padrão.

- **`issue`:** a chave é a própria `jira_issue_key`.
- **`epic`:** a chave é o épico da demanda, usando o `_epic_of` do `jira_api.py`: pai, ou "Atende / Atendido por". Sem épico, cai na issue.
  - A chave é gravada no merge, em `migrations.release_id` → `releases.jira_key`. Se a demanda mudar de épico depois, a versão não muda.

O experimento é simular os dois modos com o épico DB-288 e as demandas dele, e comparar quantas versões e patches saem em cada um.

## 7. Etapas para amanhã

1. Changeset `0032_releases.sql`, com rollback e `test_db_schema`.
2. O merge do 4.1, com testes: versão aberta, a mesma demanda acumulando, patch depois de fechada e o caso sem demanda.
3. O `POST /releases/{id}/close`, sem o check da versão: número, `version_number` e `changelog.yaml`.
4. O check do 4.2, com a versão aberta no modelo.
5. Front: a página Versões com Abertas e Fechadas e o botão Fechar.
6. Deploy agrupado por versão na tela do banco.
7. O check da versão no fechamento (4.3, passo 2).
8. Documentação: `docs/uso.md`, `docs/arquitetura.md` e o Notion.

As etapas 1 a 3 já dão para mostrar o fluxo pela API. Com a 5, ele aparece na tela.

## 8. Cenários de teste

| # | Cenário | Esperado |
|---|---|---|
| 1 | requisição A (DB-301, whitelabel) mergeada | versão aberta; A sem `version_number`; `changelog.yaml` igual |
| 2 | B (DB-301, whitelabel) mergeada | entra na mesma versão; o check de B rodou com A aplicada |
| 3 | fechar | 1.41; A e B com `version_number` em ordem; `changelog.yaml` com as duas |
| 4 | C (DB-301, whitelabel) depois de fechada | patch 1.41.1, fechado, no `changelog.yaml` |
| 5 | D (DB-301, flamengo) | versão aberta própria (outro escopo) |
| 6 | E (DB-305) fecha antes de DB-301 | E é 1.41 e DB-301 é 1.42; a ordem no `changelog.yaml` segue o fechamento |
| 7 | deploy pede uma versão aberta | não aparece nos pendentes |
| 8 | requisição sem demanda (Jira desligado) | versão própria, fechada no merge |
| 9 | DB-301 e DB-305 mexem na mesma tabela, em paralelo | o check da versão no fechamento pega o conflito |
| 10 | modo `epic`: DB-301 e DB-302 no mesmo épico | uma versão só |
| 11 | fechar versão já fechada, ou com requisição em `approved` ainda sem merge | 409 / aviso |

## 9. Em aberto

- Quem pode fechar: só `can_merge` ou também quem pediu?
- O `minor` é global ou por escopo? A proposta é global, porque o changelog é um só.
- Quando o `major` sobe.
- Um patch também deveria poder ficar aberto e juntar ajustes, ou um merge vira um patch?
- Fechar a versão no hub muda alguma coisa no Jira (Fix Version, comentário)? Fica para depois.
- Requisição aprovada mas não mergeada quando a versão fecha: ela vira patch no merge.
