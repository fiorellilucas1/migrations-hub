# Ambientes locais

A tela **Ambientes locais** cria e cuida de bancos Postgres no PC de cada pessoa, no schema do whitelabel ou de um
cliente. Uma página não alcança o Docker de quem a abre, então quem faz o trabalho é o **agente local**
([`agent/`](../../agent/)): um container que a pessoa liga uma vez, no PC dela.

```
tela → hub-api → local.local_jobs ← agente (no PC) → Docker do PC → Postgres em 127.0.0.1
```

É sempre o agente que chama o hub, a cada 2 s. O hub nunca conecta no PC, e nenhuma porta é aberta para fora.

## Um pedido

1. A API grava o container em `local_envs` e o pedido em `local_jobs` (`create`, `recreate`, `start`, `stop`, `remove` ou `check`; um por
   container de cada vez). Sem sinal do agente há mais de 20 s, ela recusa (409).
2. O agente pega o pedido em `POST /local-agent/poll`. Se ele cair no meio, recebe o mesmo pedido outra vez: todos podem
   rodar de novo do começo.
3. **Criar:** sobe o Postgres na primeira porta livre a partir de 15200 (a de um container parado conta
   como ocupada), com volume próprio; carrega a v0 do escopo; aplica
   as versões com um `liquibase update`; e confere se todas ficaram registradas no `databasechangelog`.
4. O andamento e a porta vão para a tela. A resposta diz se a pessoa cancelou, e aí o agente para.

**As versões são fixadas na criação** (`local_envs.migration_ids`): todas as do escopo ("última") ou as que estão aplicadas
no banco do cliente ("como dev", "como stg", "como prod"). O que sai depois aparece como "faltam N", e
**Atualizar** aplica: as novas entram no fim da lista e o pedido é o mesmo `create`, que pula o que já está no banco. Se uma
falhar, o container continua usável na última que entrou.

Abrindo o container, a tela lista o que já entrou e o que falta (`GET /local/envs/{id}/versions`); antes de criar, o que vai
entrar (`GET /local/preview`).

**Falhou numa versão:** o banco fica de pé na última que entrou. "Tentar de novo" continua dali, porque o Liquibase pula o que
já está registrado. A v0 entra inteira ou é recarregada num banco novo.

Só escopo com v0 cadastrada na Gestão aparece: a v0 de arquivo (`HUB_BASELINES_DIR`) só existe no checker.

## Segurança

O socket do Docker dá controle do PC. Por isso:

- o agente só sabe essas seis ações, e só sobe a imagem oficial `postgres:<tag>`;
- ele só mexe em container e volume com a label `hub.local-env`, posta por ele;
- a v0 e as versões podem conter comandos (`\!` do psql, `executeCommand` do Liquibase). O `psql` e o Liquibase rodam com
  um usuário sem acesso ao socket nem à chave;
- a chave (`hublocal_...`) é uma por pessoa, só vale em `/local-agent/...`, e o hub guarda o SHA-256. Gerar outra ou
  desconectar invalida a anterior. Pessoa desativada ou fora da org perde o acesso, como na sessão;
- cada pessoa só vê o próprio PC. "Como outra pessoa" dá 409;
- o Postgres só escuta em `127.0.0.1`, com usuário e senha `postgres`.

## Mudou na mão

**Procurar mudanças** compara o container com a v0 mais as versões que ele tem:

1. O agente monta ao lado, no mesmo Postgres, o banco `hub_esperado`, só com a v0 e essas versões. Ele fica para a próxima
   vez, então só a primeira demora.
2. O agente tira o `pg_dump --schema-only` dos dois e manda ao hub.
3. O hub compara com o mesmo código do drift ([`drift.py`](../../backend/app/drift.py)) e guarda em `local_envs.changes` os
   objetos, o SQL de ida e o de volta. O resultado vale até a versão do container mudar.

**Virar requisição** abre a Nova requisição no modo SQL, com o escopo do container, o SQL e o rollback. Nada é enviado antes de
a pessoa conferir e criar.

Se uma versão só entrou no container porque alguém criou algo na mão antes, o esperado não monta, e a comparação diz isso.

Depois que a requisição vira versão, o container onde a mudança nasceu já tem o que ela faz, e ela falha no **Atualizar** ("já
existe"). Antes de desistir, o agente confere:

1. aplica a versão numa cópia do `hub_esperado` (`hub_prova`, apagada no fim) e tira o `pg_dump` de antes e de depois;
2. pergunta ao hub (`POST /local-agent/jobs/{id}/already`) se o container já tem tudo o que ela muda. Outras mudanças feitas na
   mão não atrapalham;
3. se tem, marca como aplicada com o `changelog-sync`, sem rodar, segue para as próximas e avisa na tela. Os dados ficam.

Se não tem (a versão saiu diferente do que foi feito na mão), vale o erro dela. O caminho é **Recriar do zero**, que apaga os dados
e volta com a v0 e as versões de agora, na mesma porta se ela estiver livre. Marcar sem rodar também pula o que a versão mudaria
nos dados: o `UPDATE` que veio junto da coluna, por exemplo, não roda.

## O que ainda não tem

Seed.
