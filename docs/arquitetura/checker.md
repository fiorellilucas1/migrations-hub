# Checker: checks e estado do schema

O `hub-checker` pega os checks da fila (`check_runs`) e, com a fila vazia, mantém em dia o estado do schema de cada escopo.

![Fluxo do checker: fila, sete passos e resultado](../img/checker.svg)

## Estado do schema por escopo

Algumas operações do modo guiado precisam saber como a coluna está antes da migration, porque o rollback automático do Liquibase não sabe:

- `set_default`: o rollback automático do `addDefaultValue` é sempre `dropDefaultValue`. Se a coluna já tinha default, o desfazer a deixaria sem default.
- `set_not_null` / `drop_not_null`: se a coluna já está no estado pedido, a operação não muda nada e o rollback inverteria um estado que a migration não criou.
- `add_primary_key`: o Postgres torna NOT NULL as colunas da PK, e o rollback automático (`dropPrimaryKey`) não devolve a nulabilidade. Se alguma coluna aceitava nulo no ponto da requisição (pelos fatos, ou por uma operação anterior que a criou ou mudou), o rollback explícito ganha um `dropNotNullConstraint` dela logo depois do `dropPrimaryKey`.

Com a fila de checks vazia, o checker pega cada escopo (os cadastrados em `scope.scopes` e os de requisições) sem estado em dia, monta ou reaproveita o modelo do escopo (v0 + versões até a vN, ver [Escopos cadastrados e v0](escopos-e-versoes.md#escopos-cadastrados-e-v0)), lê o `pg_catalog` dele e grava em `scope.scope_schema`, com a versão da `main`:

- `columns`: `{"schema.tabela.coluna": {type, default, nullable, identity, pk, pos}}`;
- `objects`: `{indexes, foreign_keys, sequences, schema_order}`.

Refaz quando a `main` muda, quando a baseline do escopo é trocada e uma vez por dia (`HUB_DIAGRAM_INTERVAL_HOURS`); se falhar, tenta de novo em 60 s. O mesmo estado alimenta o modo guiado do front (`GET /scopes/{escopo}/schema`), que navega por schemas, tabelas e colunas e aplica por cima as operações da própria requisição, e a tela [Diagramas](diagramas.md), que não tem coletor nem processo próprio.

Na criação e na correção, a API pega desse estado só as colunas que as operações citam e guarda em `requests.schema_facts` (com `schema_version`). A geração continua pura: recebe os fatos. O publisher e o detalhe geram com os fatos guardados, então o arquivo publicado é o mesmo da criação.

- `set_default` sobre coluna com default: o changeset ganha um bloco `rollback` explícito. Como esse bloco substitui o automático do changeset inteiro, ele traz o inverso de todas as operações, na ordem reversa; o do `set_default` volta ao default anterior.
- `set_not_null` / `drop_not_null` que não mudariam nada: erro de geração.
- Escopo ainda sem estado lido e operação que precisa dele: erro de geração ("tente de novo em instantes").
- Coluna fora do estado (criada na própria requisição): vale o rollback automático.

O estado é o da criação. Se outra versão mudar a coluna antes do deploy, o rollback guardado fica desatualizado; comparar com o estado atual é o card de comparação de schema.

---

[← Arquitetura](../arquitetura.md)
