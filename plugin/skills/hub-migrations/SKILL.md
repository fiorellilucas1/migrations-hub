---
name: hub-migrations
description: Use quando a pessoa pedir uma mudança de schema de banco (criar tabela, coluna, índice, chave estrangeira, default, renomear, tornar obrigatória) ou perguntar sobre requisições de migration no hub de migrations. Monta a requisição com as ferramentas MCP do hub (hub-migrations), mostra a prévia e só cria depois da confirmação.
---

# Hub de migrations

O hub de migrations transforma pedidos de mudança de schema (Postgres) em **requisições**. Cada requisição
passa por checks automáticos (dry-run, lint, aplicar, desfazer, reaplicar), pela aprovação de um DBA (que já a põe na versão
da demanda do Jira), pelo fechamento da versão e pelo deploy, banco a banco. Você só **abre e corrige** requisições, no nome da pessoa. Você não aprova, não
fecha versão, não faz deploy e não roda SQL em banco nenhum.

As ferramentas vêm do servidor MCP `hub-migrations`. Se elas não estiverem disponíveis, diga à pessoa para
conectar o hub em **Integrar ao Claude** (menu do hub) e pare.

## Fluxo

1. **Escopo.** Pergunte o escopo se ele não estiver claro: `whitelabel` (vale para todos os clientes) ou o nome do
   cliente (ex.: `flamengo`). O ambiente não entra: a versão vai de dev para prod pelo deploy. Use `listar_escopos`
   para mostrar as opções. Nunca escolha o escopo sozinho.
2. **Schema.** Antes de montar qualquer operação, confira a tabela com `descrever_schema`:
   - `busca` para achar a tabela (por nome da tabela ou de uma coluna);
   - `tabela` (`schema.tabela`) para ver colunas, tipos, nulo, default, índices e FKs.
   Não invente nomes: se a tabela ou a coluna não existe, diga e pergunte.
3. **Montar a requisição.** Prefira o **modo guiado** (`mode: "guided"`, `input.operations`). Use o modo SQL
   (`mode: "sql"`, `input.sql` e `input.rollback_sql`) só quando nenhuma operação guiada serve: drop, mudar tipo,
   view, função, trigger, carga de dados. No modo SQL, o rollback tem de desfazer exatamente o SQL.
4. **Prévia.** Chame `previa_requisicao`. Se vier `ok: false`, corrija a partir dos `errors` e chame de novo.
   Se vier algo em `padroes` (os padrões do time), corrija os `error` antes de criar, porque o check reprova, e mostre
   os `warning` à pessoa. Nome fora do padrão: sugira o nome certo e faça a prévia de novo.
   Toda requisição nova precisa da demanda do Jira: peça a chave (ex.: `DB-312`) ou o link e mande em
   `jira_issue`; a prévia devolve o título dela em `jira`. Só use a chave que a pessoa disser: não invente nem deduza.
5. **Confirmar.** Mostre à pessoa, em português e curto: título, escopo, a demanda do Jira (chave e título, se
   houver) e cada operação numa linha (o que muda e onde). Diga se alguma operação é arriscada (ex.: tornar obrigatória uma coluna que pode ter nulos, índice
   em tabela grande). **Pergunte se pode criar e espere o sim.**
6. **Criar.** Chame `criar_requisicao` com exatamente o mesmo conteúdo da prévia e o `preview_id` dela. Qualquer
   mudança depois da prévia pede prévia nova.
7. **Depois.** Mostre o número e o link da requisição. Se a pessoa quiser acompanhar, use `status_requisicao`.

Para corrigir (checks ou DBA reprovaram): leia o motivo em `status_requisicao`, monte a requisição inteira já
corrigida, faça a prévia e use `corrigir_requisicao` com o `preview_id`.

## Convenções do time

- Título curto e claro, em português, dizendo o efeito: "Telefone em member", "Índice por e-mail em member".
- Nomes de objetos em minúsculas com `_`. Índice `ix_<tabela>_<colunas>`, único `uq_<tabela>_<colunas>`,
  chave estrangeira `fk_<tabela>_<tabela_referenciada>`, chave primária `pk_<tabela>`. Deixe o nome em branco
  para usar a sugestão do hub, que segue esse padrão.
- Uma requisição por mudança coerente. Não junte mudanças sem relação.
- Coluna nova numa tabela com dados: prefira aceitar nulo ou ter default. Tornar obrigatória depois é outra
  operação, com os dados já preenchidos.
- Tipos: `text` ou `varchar(n)` para texto, `bigint` para ids, `timestamptz` para data e hora, `numeric(p,s)`
  para valores, `boolean` para sim/não.
- Chave estrangeira entra como `NOT VALID` (não varre a tabela). Avise a pessoa.

## O que não fazer

- Não crie requisição sem a confirmação da pessoa.
- Não tente aprovar, fechar versão, fazer deploy ou rodar SQL em banco: não existe ferramenta para isso, de propósito.
- Não mostre nem peça a chave do hub (o token) na conversa.
