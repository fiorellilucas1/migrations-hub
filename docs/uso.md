# Como usar e testar manualmente

Este guia sobe o hub na sua máquina e passa pelos fluxos que já existem. Tudo roda em Docker local, com dados fictícios. Nenhum passo toca em banco da empresa.

## 1. Pré-requisitos

- Docker com o Compose v2 (`docker compose version`).
- `curl`, `openssl` e `python3`. O Python serve só para ler os JSONs nos exemplos.
- As portas `5440` (banco do hub), `8000` (API) e `8080` (front) livres. Dá para trocar no `.env`.

## 2. Subir

```bash
cd ~/repos-github/migrations-hub
cp .env.example .env
```

No `.env`, preencha as senhas. Pode gerar cada uma com `openssl rand -hex 32`:
- `HUB_DB_PASSWORD`
- `HUB_SESSION_SECRET`, com pelo menos 32 caracteres
- `HUB_CHECK_DB_PASSWORD`

E uma senha para o usuário de cada serviço no banco do hub (só letras e números, `openssl rand -hex 16`):
- `HUB_API_DB_PASSWORD`, `HUB_PUBLISHER_DB_PASSWORD`, `HUB_CHECKER_DB_PASSWORD`, `HUB_DEPLOYER_DB_PASSWORD` e `HUB_NOTIFIER_DB_PASSWORD`

E a chave que cifra as senhas dos bancos de destino, que não se troca depois (trocar obriga a cadastrar a senha de cada banco de novo):

```bash
python3 -c "import base64, os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())"   # vai em HUB_SECRETS_KEY
```

Em `HUB_TARGET_ALLOWED`, liste os `host:porta` dos bancos de destino que o hub pode alcançar (ver [6](#6-escopos-v0-e-bancos)).

Depois suba tudo. A primeira vez demora alguns minutos, porque as imagens são construídas:

```bash
docker compose up -d --build
```

Confira os serviços:

```bash
docker compose ps
```

O `hub-migrate` e o `hub-seed` devem aparecer como `exited (0)`: o primeiro aplica as migrations do hub e o segundo carrega o seed de desenvolvimento ([`db/seed/dev_seed.sql`](../db/seed/dev_seed.sql): os usuários), e os dois terminam. Os outros sete devem estar `running`: `hub-db`, `hub-api`, `hub-web`, `hub-publisher`, `check-db`, `hub-checker` e `hub-deployer`.

**Atualizando um hub que já estava de pé:** pare os serviços antes, com o `down` (os dados ficam nos volumes), e suba de novo:

```bash
docker compose down --remove-orphans
```

```bash
docker compose up -d --build
```

Antes, confira na tela Status que nenhum deploy está rodando. Nesta atualização, o `down` é obrigatório, por dois motivos:
- o `hub-runner` virou `hub-checker` e o `hub-worker` virou `hub-publisher`: o Compose não tira sozinho o container com o nome antigo, e ele continuaria de pé com o código velho;
- as tabelas do banco do hub saíram do schema `hub` e foram cada uma para o schema do assunto dela (`flow`, `auth`, `scope`...): os serviços da versão anterior não acham mais as tabelas depois da migration. Consulta salva com `hub.requests` passa a ser `flow.requests` (ver [Banco do hub](arquitetura/banco.md)).

O `hub-seed` roda a cada `docker compose up`. Para mudar os usuários, edite o `dev_seed.sql` e suba de novo (`docker compose up -d`): o seed atualiza quem já existe (`ON CONFLICT DO UPDATE`), sem zerar o hub. Por isso, o que você muda na tela **Gestão** para esses usuários volta ao que está no seed no próximo `up`. Os testes usam outro arquivo, o `test_seed.sql`.

**Usuários do seed:**

| `github_id` | Login | Papel |
| --- | --- | --- |
| 1001 | `dba-miguel-goncalves` | dba |
| 1002 | `dba-matheus-alves` | dba com `can_approve` |
| 1003 | `dba-matheus-moreira` | dba |
| 1004 | `dba-yuri-feital` | dba |
| 1005 | `dba-lucas-fiorelli` | dba com `can_approve` |
| 1006 | `dba-mariana-pacheco` | dba com `can_approve` |
| 1007 | `dba-jean-lima` | dba com `can_approve` e gestor (vê a tela Gestão) |
| 1008 | `dev-igor-matos` | dev |

Os DBAs do seed têm todas as permissões de escrita (criar e deploy em dev, stg e prod). O dev só cria.

Os exemplos de `curl` abaixo usam o dev `1008` (Igor) e o DBA `1002` (Matheus Alves).

**Escopos e bancos:** o compose não traz escopo nem banco de destino. O gestor cadastra cada escopo com a v0 dele e os bancos do escopo em **Gestão → Escopos** (ver [6](#6-escopos-v0-e-bancos)). O escopo de uma requisição é `whitelabel` (vale para todos os clientes) ou um cliente (por exemplo `teste`); o ambiente não é escopo, só entra no deploy. Os exemplos abaixo usam um escopo `teste` com um banco em dev.

**Baseline dos checks:** cada banco tem a v0 dele, tirada no cadastro. Escopo sem v0 usa a baseline fictícia [`db/seed/baseline_dev.sql`](../db/seed/baseline_dev.sql), que tem o schema `iam` com as tabelas `member` e `member_login`. Os exemplos abaixo usam essas tabelas; com a v0 de um banco de verdade, troque pelas tabelas dele.

## 3. Entrar

### Pelo front (navegador)

1. Abra `http://127.0.0.1:8080` (serviço `hub-web`). Sem sessão, aparece a tela de login: a logo, **Entrar com GitHub** e, só no modo dev, **Entrar como (dev)**. O botão de tema (Sistema, Claro, Escuro) fica no canto da tela de login e no pé do menu, ao lado do **Sair**; a escolha fica salva no navegador.
2. No modo dev (o padrão do `.env.example`), escolha o usuário em **Entrar como (dev)** ou, depois de entrar, no pé do menu: por exemplo `dev-igor-matos` (dev) ou `dba-matheus-alves` (DBA que aprova). A troca é na hora, sem mexer no `.env`. Para entrar pelo GitHub de verdade, veja [Login pelo GitHub](#login-pelo-github).
3. **Início** é a primeira tela. No topo, a faixa com quanto há em cada etapa, da requisição ao banco (em checks, esperando o DBA, esperando deploy); cada número leva à tela dele. Embaixo, **Esperando você**: o que só anda se você agir, conforme as suas permissões (corrigir uma reprovada, revisar, decidir uma correção de drift, deploy que já pode ir), com o botão da ação. Ao lado, as suas últimas requisições e o que aconteceu há pouco; no fim, a versão de cada banco. Uma reprovada há mais de 30 dias sai da lista.

   O menu fica na lateral (no celular, no topo, rolando de lado), e o número ao lado de **Fila do DBA** é quantas requisições esperam decisão.

   **Requisições** lista tudo, com atalhos por status e quantas há em cada um, busca (título, `#17`, `DB-290` ou autor), filtro por qualquer status e "só as minhas"; os filtros ficam no endereço da página, então dá para mandar o link e voltar para a mesma lista. **Nova requisição** cria uma. No **modo guiado**, a tela navega pelo schema do escopo (baseline + `main`, lido pelo checker):
   - **cascata à esquerda:** os schemas e, ao lado, as tabelas do schema escolhido (e as sequências), cada lista com um **+ Criar** no cabeçalho. A busca acha a tabela pelo nome dela ou de uma coluna;
   - **tabela aberta:** as ações da tabela (+ Coluna, + Índice, + Único, + Chave estrangeira, + Chave primária, Renomear tabela), as colunas com tipo, nulo e default, e os índices e FKs. Clicar numa coluna abre, na própria linha, a mesma grade do "+ Coluna", com o nome, a obrigatoriedade e o default atuais. O que você muda vira as operações guiadas (tornar obrigatória ou opcional, definir default e, por último, renomear), e a tela diz quais vai gerar antes de aplicar. O tipo só muda no modo SQL, e tirar um default também (não há operação guiada para isso). Nos índices e na FK, as colunas são caixas de seleção, e a tabela referenciada é um select com as tabelas do escopo;
   - o que não faz sentido fica travado, com o motivo: "Obrigatória" numa chave primária ou identity, "+ Chave primária · já tem";
   - o que a requisição cria ou muda aparece no schema, marcado como **nova** ou **alterada**: a coluna criada na operação 1 já pode entrar no índice da operação 2;
   - **direita:** título, escopo (o whitelabel e os clientes, com busca e quantos bancos cada um cobre), a lista **Nesta requisição** (cada operação numa linha com a frase do que faz; clicar abre os campos, ↑ ↓ mudam a ordem e ✕ remove) e **Criar requisição**. Enquanto você preenche, o front pede a geração ao `POST /requests/preview` e mostra os erros acima do botão; o arquivo gerado fica no detalhe da requisição (aba **Arquivo gerado**).

   Se o schema do escopo ainda não foi lido (escopo novo, ou o checker ainda lendo depois de uma versão fechar), a tela avisa e volta para a paleta de operações por categoria, com os campos de tabela e coluna digitados.

   No **modo SQL**, o centro vira um editor grande, da altura da tela, com abas **SQL** e **Rollback** (cada uma com o número de linhas), números de linha e o SQL colorido enquanto você digita; Tab insere dois espaços. **Lado a lado** mostra os dois editores juntos, para conferir que o rollback desfaz o SQL. O arquivo gerado é um YAML com o SQL e o rollback em changes `sql` separados (ver `api.md`). A tela só valida o SQL depois que o SQL e o rollback têm conteúdo; em branco, nada de aviso, e **Criar requisição** diz o que falta.

   As 13 operações do modo guiado têm rollback automático: criar e renomear tabela; adicionar e renomear coluna, tornar obrigatória ou opcional, definir default; índice (único ou não), chave estrangeira (sempre `NOT VALID`), unique e chave primária; criar e renomear sequência. Índice, FK, unique e PK precisam de nome (o rollback usa); em branco, vai o nome sugerido, que aparece no campo. Definir default sobre uma coluna que já tem default gera o rollback com o default anterior, lido do estado do escopo; chave primária sobre colunas que aceitavam nulo gera o rollback que, depois de tirar a PK, volta essas colunas a aceitar nulo (o Postgres as torna NOT NULL ao criar a PK); tornar obrigatória uma coluna que já é NOT NULL (ou opcional uma que já aceita nulo) é recusado. O resto (drops, mudar tipo, views) é pelo modo SQL.

   Os tipos de coluna incluem `smallserial`, `serial` e `bigserial`: a coluna fica obrigatória, sem default, e numerada sozinha. No banco ela vira `smallint`, `integer` ou `bigint` com `GENERATED BY DEFAULT AS IDENTITY` (o Liquibase, no Postgres 10+, gera identity no lugar do serial; o efeito é o mesmo). Com default, a geração recusa.

   **Rascunho:** o que você preenche em **Nova** (título, escopo, demanda do Jira, operações ou SQL) fica guardado no navegador, por pessoa (localStorage), e volta se você sair da tela e voltar. Some ao criar a requisição ou em **Limpar**, ao lado do botão. Trocar de **Guiado** para **SQL** e voltar também não apaga nada enquanto você está na tela. Com uma operação aberta que ainda não foi adicionada, **Criar requisição** avisa em vez de enviar sem ela.
4. O detalhe da requisição se atualiza sozinho enquanto ela está em geração ou nos checks; com um check rodando, o **check ao vivo** mostra cada passo terminando (o lint com achado já aparece como aviso) e, no fim, desce para a barra **Passos e log**:
   - **esquerda, a linha do tempo:** a história da requisição, da mais recente para a mais antiga: criada, cada commit, cada check, cada decisão (do DBA ou automática) e a entrada na versão. Cada check é um cartão com o banco, uma barrinha por passo (verde passou, âmbar lint com aviso, vermelho falhou, cinza pulado) e um resumo (quem disparou, a hora, os achados do lint). Clicar num check o escolhe; o padrão é o da rodada mais recente que reprovou (ou o que está rodando). **Rodar checks** fica no topo (DBA; roda os checks de novo no commit mais recente, o "testar agora" da API) e some depois de aprovada;
   - **centro:** os avisos (check desatualizado, erros, a versão em que entrou); as abas **SQL do dry-run**, **Diff do schema** e **Arquivo gerado**; numa caixa de altura fixa que rola por dentro (um diff grande não empurra a página); e, embaixo, **Passos e log** do check escolhido, recolhido numa barra com o resumo (quantos passos passaram ou qual falhou, o tempo e a barrinha dos passos). Clicando, abre um passo por linha (status, comando, tempo), que abre a saída do Liquibase daquele passo e o detalhe (o lint mostra o comando do Squawk e os achados). Os passos que falharam e o lint com achado já abrem;
   - **direita:** as ações e as decisões. Quem pediu vê **Corrigir**, que abre o mesmo construtor em `/requests/<id>/edit` (sem trocar o modo) e volta para o detalhe ao salvar. O DBA vê o formulário de decisão quando a requisição está aguardando. Aprovar já a transforma na próxima versão do escopo; com o check desatualizado, o botão de aprovar fica travado até o novo teste. **Segure para virar versão** só aparece em requisição aprovada antes de isso ser um passo só.
5. **Confirmar segurando.** Aprovar, aplicar e voltar só disparam depois de segurar o botão (mouse, toque, ou Espaço/Enter) até encher: 2 segundos, ou 3 no aprovar com operação irreversível. Soltar antes zera. Com operação irreversível, o botão de aprovar fica vermelho e só libera depois de marcar a confirmação. Reprovar é um clique, com o motivo obrigatório.
6. **Fila do DBA** (só para DBA) lista à esquerda o que está pronto para revisar, 7 por página (Anterior, Próxima e os números das páginas), com um badge por aviso. À direita fica o resumo da escolhida, com os avisos em cards do mesmo tamanho, lado a lado: **Feita por IA** (azul, quando a requisição veio do MCP), **Operação irreversível**, **N aviso(s) de lint** e **check desatualizado** (amarelos). A decisão é tomada no detalhe.
7. **Versões** mostra cada ambiente como uma coluna, que sobe até onde ele chegou. Cada linha é uma versão, da mais nova para a mais antiga. Escolha o **cliente** na lista (abre no último escolhido): o topo de cada coluna diz a versão, o par `WL.X` (`42.5`: a última whitelabel e a última do cliente aplicadas), quantas faltam, e leva ao banco. A busca acha por `WL 43`, `#17` ou título. O cliente e a busca ficam no endereço (dá para mandar o link). **Subir ou desfazer** abre o primeiro banco do cliente com versão faltando.

   **Deploy**, no menu, vai direto para a tela do banco: abre o último banco que você abriu ou, na primeira vez, o primeiro com versão faltando.

   Clicar numa versão abre a página dela (`/versions/WL%2043`): quanto já chegou em dev, stg e prod, os bancos em que falta (pendente, rodando, falhou ou "espera dev", com o motivo inteiro no hover), 12 por página e com busca por cliente, e os bancos em que já foi aplicada. Clicar num banco que falta abre o deploy dele com essa versão como alvo. Ao lado, quem aprovou, a requisição, as reversões e, para DBA, **Reverter…** (pede confirmação e cria a requisição que desfaz a versão; ver 4.11). Os commits, a branch e os checks ficam no detalhe da requisição. O endereço antigo da Matriz (`/matrix`) leva para cá.
8. **Um banco** tem as duas linhas dele lado a lado, whitelabel e cliente. A lista e os botões no topo trocam de cliente e de ambiente:
   - **esquerda, as linhas:** clicar numa versão diz até onde aquela linha deve ir. Acima da atual, aplica; abaixo, desfaz. "Nenhuma versão desta linha" tira todas. Uma versão de cliente só fica com a WL de que precisa: escolher uma que precisa de WL maior leva a WL junto, e baixar a WL baixa a linha do cliente. O **Histórico de deploys** fica embaixo, fechado, com o log de cada um ao clicar;
   - **direita** (quem pode fazer deploy no ambiente): o que vai rodar, na ordem, com de onde para onde ("42.5 → 43.8"), cada versão com o link para a requisição dela (onde está o SQL), os avisos (fora da ordem de aprovação, fora da ordem de promoção, desfazer pode apagar dados) e o botão de segurar para confirmar;
   A lista de todos os bancos, com a versão e o drift de cada um, está no fim do **Início** e em `/databases`.
   - enquanto há algo na fila ou rodando, a tela se atualiza sozinha e mostra, em cima das versões, uma barra dividida por versão, com quantas requisições já foram e qual está rodando. Se uma falha, a barra fica vermelha, diz onde parou e abre o log em **Ver o log**; ela fica ali até o próximo deploy do banco.

O Swagger continua em `http://localhost:8000/docs`.

### Login pelo GitHub

Com `HUB_AUTH_MODE=github`, a tela de login só tem **Entrar com GitHub**. Entra quem é membro ativo da org de `HUB_GITHUB_ORG` **e** está ativo em `auth.users`. Para testar sem o app da FENG, use uma org de teste:

1. No GitHub, crie uma organização gratuita (ex.: `feng-hub-teste`) com a sua conta. Para testar a recusa, deixe outra conta fora dela.
2. Na org: **Settings → Developer settings → GitHub Apps → New GitHub App**:
   - *Callback URL*: `http://127.0.0.1:8080/api/v1/auth/github/callback`;
   - desmarque *Webhook → Active*;
   - *Permissions → Organization permissions → Members*: **Read-only**;
   - salve, gere um **client secret** e, em **Install App**, instale na própria org;
   - ainda na página do app (**General**): anote o **App ID** e, em **Credentials → Key pairs**, clique em **New key**. O navegador baixa um `.pem`: salve como `secrets/github-app.pem` na raiz do repositório (a pasta fica fora do Git). A API usa essa chave para reconferir, durante a sessão, se a pessoa ainda é membro da org.

   Precisa ser um **GitHub App**: a reconferência da org durante a sessão usa a credencial do app instalado na org.
3. No `.env`:

   ```bash
   HUB_AUTH_MODE=github
   HUB_GITHUB_CLIENT_ID=<Client ID do app>
   HUB_GITHUB_CLIENT_SECRET=<o client secret>
   HUB_GITHUB_ORG=feng-hub-teste
   HUB_GITHUB_REDIRECT_URI=http://127.0.0.1:8080/api/v1/auth/github/callback
   HUB_GITHUB_APP_ID=<App ID>
   HUB_GITHUB_APP_PRIVATE_KEY_FILE=/run/hub-secrets/github-app.pem
   ```

4. `docker compose up -d hub-api` e entre em `http://127.0.0.1:8080`. No primeiro login você é criado como **leitor** (só vê). Para dar permissão, entre como o usuário inicial (abaixo), abra a aba **Gestão** e troque o seu perfil e as permissões (veja [Gestão de usuários](#gestão-de-usuários)).

### Repositório de changelogs no GitHub

O padrão (`HUB_GIT_PROVIDER=local`) guarda as migrations num Git no volume `hub-git`, sem GitHub: é o uso na sua máquina. Para um ambiente publicar num repositório do GitHub, com um PR por requisição:

1. Na org, crie um repositório **privado e vazio** (sem README, licença nem `.gitignore`), ex.: `hub-changelogs-teste`. Privado porque a v0 de cada cliente também vai para lá.
2. No GitHub App do login, em *Permissions → Repository permissions*, ponha **Contents: Read and write** e **Pull requests: Read and write**. Depois, na org, aceite as permissões novas (**Settings → GitHub Apps → Configure**) e dê ao app acesso a esse repositório (**Only select repositories**).
3. Faça uma cópia do volume antes da troca:

   ```bash
   docker compose exec -T hub-publisher tar -C /var/lib/hub-git -cf - changelogs.git > hub-git-backup.tar
   ```

4. No `.env` (com `HUB_GITHUB_APP_ID` e `HUB_GITHUB_APP_PRIVATE_KEY_FILE` já preenchidos, como no login):

   ```bash
   HUB_GIT_PROVIDER=github
   HUB_GIT_GITHUB_REPO=Feng-Teste/hub-changelogs-teste
   ```

5. `docker compose up -d --build`. Na primeira publicação, aprovação ou v0, o hub leva o histórico do volume para o GitHub com os mesmos commits. Para levar logo e conferir a credencial:

   ```bash
   docker compose exec hub-publisher python -c "from app.git import make_provider; make_provider().ensure_repo(); print('ok')"
   ```

Cuidados:

- **O merge é só pelo hub.** Um PR mergeado pelo GitHub não muda nada no hub, e a requisição continua esperando aprovação. Se o plano da org permitir, crie uma regra na `main` em que só o app pode dar push.
- **Não dê push nas branches `migration/*`.** O commit de fora não entra no merge do hub, e a próxima correção da requisição falha até ele sair da branch.
- **Deixe desligado *Automatically delete head branches*.** Não quebra o hub, mas a correção de uma requisição tirada da versão recria a branch.
- Requisições publicadas antes da troca ficam sem PR até uma correção; a aprovação funciona igual.
- O repositório não pode ser trocado por outro com histórico diferente: o hub recusa, para não perder o do volume.

### Usuário inicial (configurar uma instalação nova)

O hub nasce com o usuário `hub-inicial`, com todas as permissões (DBA que aprova, gestor e "entrar como"), para configurar o pessoal na aba **Gestão**. Ele não tem conta no GitHub nem senha. Para entrar como ele, abra:

```
http://127.0.0.1:8080/api/v1/auth/bootstrap
```

Na FENG, é o mesmo caminho no endereço do hub. O caminho só funciona enquanto o `hub-inicial` existir e estiver ativo em `auth.users`, e cada uso vai para o log da `hub-api`.

> **Atenção:** o caminho não tem segredo. Enquanto o `hub-inicial` existir, **qualquer pessoa que alcance o hub e conheça o caminho entra como superusuário**. Configure o pessoal (dê o acesso de gestor a pelo menos uma pessoa de verdade) e **desative** o usuário logo em seguida, pela chave **Ativo** dele na tela Gestão, ou exclua por SQL:
>
> ```bash
> docker compose exec -T hub-db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "DELETE FROM auth.users WHERE is_bootstrap"'
> ```
>
> Se ele já fez alguma ação registrada (requisição, decisão, deploy), as chaves estrangeiras recusam o `DELETE`. Nesse caso, desative com `UPDATE auth.users SET is_active = false WHERE is_bootstrap`, que também fecha o caminho. Como ele vem de uma migration, não volta.

| Na tela de login | Motivo |
| --- | --- |
| "não é membro da organização" | A conta não é membro ativo da org (ou o convite não foi aceito), ou o app não está instalado na org |
| "O usuário inicial não existe mais" | `/auth/bootstrap` depois que o `hub-inicial` foi excluído ou desativado |
| "Seu acesso ao hub está desativado" | `is_active = false` em `auth.users` |
| "O login expirou ou foi interrompido" | O `state` não bateu: login aberto há mais de 10 min, ou o callback chamado direto |
| "Não deu para falar com o GitHub" | Client id/secret errado, callback diferente do cadastrado no app, ou o GitHub fora do ar. O motivo fica no log da `hub-api` |

**Entrar como (modo github):** quem tem `can_impersonate` vê no pé do menu o seletor **Entrar como** e usa o hub como outra pessoa, com as permissões dela; uma faixa âmbar mostra "Você está como X" e o botão **Voltar para <você>**. A tela Gestão ainda não mostra essa permissão; para dar ou tirar:

```bash
docker compose exec -T hub-db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "UPDATE auth.users SET can_impersonate = true WHERE github_login = '"'"'<login>'"'"'"'
```

### Gestão de usuários

Quem tem o acesso de **gestor** (`can_manage_users`) vê **Gestão** no menu. Para os outros não aparece, e abrir `/gestao` direto volta para o Início. Ela tem cinco abas: **Usuários** (abaixo), **Cargos** (abaixo), **Escopos**, o cadastro dos escopos, com a v0 e os bancos de cada um (ver [6](#6-escopos-v0-e-bancos)), **Alertas**, as regras dos alertas no Discord (ver [Alertas](#alertas-gestão--alertas)), e **Linter**, as regras do passo lint do check (ver [Linter](#linter-gestão--linter)).

A aba Usuários lista todos os usuários, 8 por página, com busca por login ou nome. Cada linha tem:

| Coluna | O que libera |
| --- | --- |
| Cargo | Um dos cargos da aba Cargos. Trocar o cargo aplica o acesso (leitor, dev ou dba) e as permissões dele |
| Ler | Fixo: todo usuário ativo vê o hub |
| Criar | Criar e corrigir requisições (`can_create`) |
| Aprovar | Aprovar ou reprovar na Fila do DBA (`can_approve`). Só para dba |
| Auto-aprovar | Aprovar a própria requisição (`can_self_approve`). Só com Aprovar; nenhum cargo fixo tem |
| Fechar versão | Sem efeito: era a permissão de fechar versão (`can_merge`), passo que não existe mais |
| Deploy dev / stg / prod | Deploy e rollback de emergência nos bancos daquele ambiente (`can_deploy_dev`, `_stg`, `_prod`) |
| Gestor | Ver esta tela e mudar as permissões dos outros (`can_manage_users`) |
| Ativo | Desativado não entra no hub |

As chaves acumulam as mudanças (marcadas em âmbar) e **Salvar alterações** grava tudo de uma vez: se uma mudança é recusada, nenhuma é gravada. Leitor não pode ter permissão de escrita, e a sua própria linha fica travada: você não muda o seu cargo nem as suas permissões (outro gestor muda). Cada mudança fica em `auth.user_permission_changes`, com quem mudou e quando:

```bash
docker compose exec -T hub-db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT u.github_login, c.field, c.old_value, c.new_value, g.github_login AS por, c.changed_at FROM auth.user_permission_changes c JOIN auth.users u ON u.id = c.user_id JOIN auth.users g ON g.id = c.changed_by ORDER BY c.changed_at DESC LIMIT 20"'
```

A aba **Cargos** tem os pacotes de permissão. Cada cargo tem um **acesso** (leitor, dev ou dba: o que entra na Fila do DBA e reverte versões é o dba), escolhido ao criar e fixo depois, e as mesmas chaves de Criar a Deploy prod. Os cargos fixos **leitor**, **dev** e **dba** só mudam as permissões; os criados em **Novo cargo** (nome e acesso; começam com as permissões do fixo do mesmo acesso) também mudam de nome e podem ser apagados quando ninguém tem. Mudar as chaves de um cargo e salvar muda as permissões de **todos** que o têm (a barra mostra quantas pessoas), cada campo no histórico de cada uma. O ajuste de uma pessoa só continua na aba Usuários.

Quem sai da org com a sessão aberta perde o acesso em até `HUB_GITHUB_ORG_RECHECK_MINUTES` (padrão 5): a tela volta para o login com "não é mais membro da organização". Quem é desativado em `auth.users` perde na requisição seguinte.

Para a FENG, troque as variáveis pelas do GitHub App da organização FENG (instalado nela com *Members: read*) e a chave dele em `secrets/`. O que conferir na virada está no [checklist abaixo](#checklist-da-virada-para-a-feng).

### Linter (Gestão → Linter)

Cada regra tem um nível: **Erro** reprova o check, **Aviso** só aparece para o DBA e **Desligada** não roda. As mudanças de nível se acumulam nas duas subabas e vão juntas em **Salvar alterações**. Valem a partir do próximo check; os já feitos não mudam.

**Padrões da casa.** As regras do time, por objeto. **Nova regra** monta uma passo a passo, sem código: escolha o objeto, o que conferir e os detalhes. Ao lado aparecem a regra em português (que vira o nome dela), um SQL que passa e um que ela acusa, com o motivo.

| Objeto | O que dá para conferir |
| --- | --- |
| Tabela | Ter certas colunas, ter chave primária, ter comentário, nome |
| Coluna | Tipo conforme o fim do nome (`_at` é `timestamptz`), tipos proibidos, nome |
| Constraint | Ter o nome escrito; nome de chave primária, chave estrangeira, restrição única e check |
| View | Não usar `SELECT *`, nome |
| Function, function de trigger e procedure | Blocos que precisa ter (`search_path`, `EXCEPTION`, comentário no topo), o que não pode ter (`SECURITY DEFINER`, `EXECUTE`, `COMMIT`), nome |
| Índice, trigger, sequence, schema e tipo | Nome |
| Qualquer comando | O que não pode aparecer (`GRANT` para `PUBLIC`, `UPDATE` e `DELETE` sem `WHERE`, `TRUNCATE`, `DISABLE TRIGGER`) |

Nas listas dá para escrever um item que não está nas sugestões. O formato do nome é o começo (um ou mais, como `ix` e `uq`) e, em índice, constraint e trigger, o nome da tabela. Colunas, chave primária e comentário valem pela migration inteira: uma coluna que entra num `ALTER` depois conta. **Testar num SQL seu** roda a regra num SQL colado.

Para o que não couber aí, **Escrever uma expressão** abre o editor de expressão regular, com nome, trecho obrigatório ou trecho proibido. Nele `{tabela}` vira o nome da tabela em coluna, índice, constraint e trigger, e nos trechos maiúsculas não importam. As regras que já eram de expressão continuam valendo e aparecem na lista com a expressão.

Criar, editar e apagar uma regra vale na hora, sem o Salvar dos níveis. O hub já vem com 15 sugestões **desligadas** (prefixos, minúsculas e blocos de function): ajuste ao padrão do time antes de ligar.

O que as regras da casa não veem: o que já existe no banco e a migration não toca, o SQL montado por `DO` ou `EXECUTE` e o nome de índice que não foi escrito (o Postgres escolhe). Para as restrições, há a regra “Precisa ter o nome escrito”. `CREATE OR REPLACE` de um objeto antigo fora do padrão acusa. No modo guiado, a chave primária da tabela nova sai como `<tabela>_pkey`: o formato montado na tela aceita esse nome; uma expressão que não aceite, em Erro, impede o modo guiado de criar tabela. O mesmo vale para “Precisa ter comentário” em Erro, porque o modo guiado não escreve comentário.

**Na hora de pedir.** Quem cria ou corrige uma requisição vê as regras ligadas antes de enviar. No modo SQL, o painel **Padrões do time** mostra as que valem para o que está escrito, cada uma como Ok, Aviso ou Erro (**Ver todos** mostra as outras). No modo guiado, o nome do índice, da restrição única, da chave primária e da chave estrangeira sai pronto no padrão, e cada operação fora dele ganha o aviso na lista, com o botão que põe o nome certo. Coluna que falta, tipo errado e tabela sem chave primária também aparecem ali; o que depende do texto do SQL fica para o check. O hub só monta o nome quando o padrão é simples (letras, `{tabela}`, alternativas como `(ix|uq)` e um trecho livre); nos outros fica a sugestão de sempre e o aviso. Nada disso bloqueia o envio: quem reprova é o check, que também roda o Squawk. Pela integração com o Claude, a prévia traz os mesmos avisos.

**Proteções prontas.** As regras do Squawk, em grupos, com busca: a chave liga e desliga, e ao lado se escolhe Aviso ou Erro. Duas são travadas: `irreversible` não desliga, porque é ela que pede a confirmação do DBA em `DROP` e `TRUNCATE`, e `syntax-error` é sempre erro.

A correção automática de drift usa os níveis do Squawk como aviso, sem as regras da casa. Toda mudança fica em `lint.lint_rule_changes`:

```bash
docker compose exec -T hub-db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT c.rule_key, c.old, c.new, u.github_login AS por, c.changed_at FROM lint.lint_rule_changes c JOIN auth.users u ON u.id = c.changed_by ORDER BY c.id DESC LIMIT 20"'
```

### Status (o que cada processo está fazendo)

Quem tem o acesso de **gestor** vê **Status** no menu, abaixo de Integrações. A página mostra um cartão para cada processo do hub (checker, publisher, deployer e notifier): se ele está trabalhando, em dia ou sem sinal, quanto tem na fila dele e uma barra com os últimos 30 trabalhos (verde rodou, vermelho foi erro do hub). Clique num cartão para ver embaixo o que ele está fazendo agora (o check rodando com os passos, a requisição sendo publicada, o deploy com o andamento por versão), a fila dele e os últimos. A página se atualiza sozinha a cada 5 s.

Um processo **sem sinal** há mais de 30 s caiu ou travou: veja os logs dele (`docker compose logs hub-checker`, por exemplo) e suba de novo. O notifier aparece **desligado** quando não há `HUB_DISCORD_BOT_TOKEN`.

### Diagramas

Menu → **Diagramas**, para qualquer papel: as tabelas e FKs de cada escopo cadastrado em Gestão → Escopos. O escopo abre num mapa de pontos, com um grupo para cada schema e os mais ligados perto um do outro. Cada tabela é um ponto que acende com o mouse: quanto mais ligações, maior o ponto. As tabelas sem nenhuma ligação ficam em volta do schema delas, e os pontinhos apagados são só desenho. Cada schema tem a sua cor, e um schema novo ganha sozinho uma cor sorteada, diferente das que já existem. As colunas aparecem ao abrir a tabela.

Passe o mouse num schema da faixa de baixo para acender tudo o que é dele, ou num ponto para ver com quem a tabela se liga. Clique num schema para aproximar e num ponto para abrir a tabela; a busca (`/` ou Ctrl+F) vai direto para ela. Dentro de um schema dá para trocar entre **Mapa de pontos**, **Foco na tabela** e **Schema inteiro**. O Schema inteiro separa os cartões em blocos, cada um com uma tabela central e as ligadas a ela. A FK que vai para outro bloco mostra o nome da tabela (`→ base_pessoa`): clique nele para ir até lá, ou no cartão para ver todas as ligações. O **Foco na tabela** abre com pelo menos 50% de zoom, para dar para ler as colunas; **Ver tudo** encaixa o desenho inteiro na tela. O painel **Detalhes**, à direita, começa recolhido, com as listas de tabelas e de colunas fechadas; o hub lembra no navegador se você deixou ele aberto.

**Esconder tabelas** tira do diagrama e da busca as temporárias, as de backup, migração, teste e log, e as sem nenhuma ligação. O tipo sai do nome da tabela, então uma com nome fora do padrão continua aparecendo. As ligações são só as FKs que existem no banco: o hub não deduz nada pelo nome da coluna, então uma tabela sem FK aparece solta mesmo que a coluna sugira uma ligação. A busca mostra schemas, tabelas e colunas, e uma coluna que se repete vira uma linha só, com a lista de tabelas dentro.

O endereço de cada tela pode ser compartilhado, e o ícone de download baixa o que está aberto em **PNG** ou **SVG**. **Voltar** leva à tela anterior e **Início**, ao mapa com todos os schemas.

O desenho sai da v0 do escopo mais as versões que valem para ele, então requisição sem merge não aparece, e o que foi mudado direto no banco aparece no drift, não aqui. Não há nada para iniciar: o checker relê o schema a cada versão nova e uma vez por dia (`HUB_DIAGRAM_INTERVAL_HOURS`), sempre com a fila de checks vazia. A data da última leitura fica embaixo do mapa de pontos.

### Checklist da virada para a FENG

O que o front, o login e os avisos precisam para funcionar fora da máquina local. Os quatro primeiros itens quebram o hub se esquecidos; os demais são conferências.

**Quebram se não configurar**

- [ ] **`HUB_AUTH_MODE=github`.** O padrão do compose é `dev`, que mostra um seletor de usuário e deixa qualquer pessoa entrar como qualquer outra. Confira no `.env` de produção e, depois de subir, abra o hub numa aba anônima: a tela de login deve ter só **Entrar com GitHub**.
- [ ] **HTTPS na frente do hub.** O cookie de sessão sai com `Secure` (`HUB_COOKIE_SECURE=true`, o padrão). Servido por http, o navegador descarta o cookie e o login parece funcionar, mas volta para a tela de login. Não desligue `HUB_COOKIE_SECURE` em produção.
- [ ] **`HUB_GITHUB_REDIRECT_URI` igual ao callback do GitHub App.** Use o endereço público da FENG, `https://<endereço do hub>/api/v1/auth/github/callback`, exatamente igual ao *Callback URL* cadastrado no app (esquema, domínio e caminho). Se diferir em um caractere, o login falha na volta do GitHub.
- [ ] **Resolver do nginx (`web/nginx.conf`).** A linha `resolver 127.0.0.11` é o DNS interno do Docker Compose e o `hub-web` chama a API pelo nome `hub-api`. Em Docker Compose, nada a fazer. Em outro orquestrador (Kubernetes, ECS), troque o resolver pelo DNS de lá e o nome pelo do serviço da API; senão todo `/api` responde 502.

**Avisos no Discord** (sem isso o hub funciona, mas ninguém recebe aviso; veja [Alertas no Discord](#alertas-no-discord))

- [ ] **Bot e canal da FENG.** Crie o app e o bot no servidor da FENG, convide o bot com *View Channels* e *Send Messages* e preencha `HUB_DISCORD_BOT_TOKEN`, `HUB_DISCORD_ALERT_CHANNEL_ID` e `HUB_DISCORD_DBA_ROLE_ID` (o cargo do time de banco). Sem o token, o `hub-notifier` fica parado e não manda nada.
- [ ] **`HUB_DISCORD_REDIRECT_URI` no mesmo host do login do GitHub.** `https://<endereço do hub>/api/v1/me/discord/callback`, igual ao *Redirect* cadastrado no app do Discord (OAuth2) e com o mesmo endereço de `HUB_GITHUB_REDIRECT_URI`. Com hosts diferentes (por exemplo localhost e 127.0.0.1), o vínculo volta para o login. `HUB_DISCORD_CLIENT_ID` e `HUB_DISCORD_CLIENT_SECRET` são os do mesmo app.
- [ ] **`HUB_PUBLIC_URL`.** O endereço público do hub, usado nos botões **Abrir** das mensagens. Sem ele, o botão some e o título vira texto.
- [ ] **Horário útil do lembrete.** Ajuste `HUB_BUSINESS_HOURS`, `HUB_BUSINESS_DAYS` e `HUB_BUSINESS_TZ` para o expediente da FENG; o lembrete da Fila do DBA só sai nesse horário e depois de `HUB_DBA_STALE_BUSINESS_HOURS` horas úteis paradas.
- [ ] **Quem recebe DM vincula a conta.** Cada pessoa faz o vínculo em **Integrações → Discord**; quem não vinculou não recebe DM (o aviso fica `skipped`).

**Demanda do Jira** (com o Jira ligado, toda requisição nova precisa da demanda; veja [Demanda do Jira](#demanda-do-jira))

- [ ] **App OAuth da Atlassian.** Em developer.atlassian.com, crie um app **OAuth 2.0 integration** com *Access type* **Resource-level** (só o site que a pessoa escolher). Em **Permissions → Jira API → Classic scopes → Edit Scopes**, marque só `read:jira-work` e `read:jira-user` (o hub só lê; `offline_access` ele pede sozinho). Crie o app numa conta da FENG, não na de uma pessoa: quem é dono do app administra o segredo.
- [ ] **Distribuição do app em "Sharing".** Em **Distribution**, deixe o app compartilhado. Sem isso, só quem criou o app consegue conectar; os outros recebem erro na tela da Atlassian.
- [ ] **`HUB_JIRA_REDIRECT_URI` no mesmo host do login do GitHub.** `https://<endereço do hub>/api/v1/me/jira/callback`, igual à *Callback URL* em **Authorization** e com o mesmo endereço de `HUB_GITHUB_REDIRECT_URI`. Com hosts diferentes (por exemplo localhost e 127.0.0.1), a volta chega sem a sessão e dá `jira=state`. Preencha também `HUB_JIRA_BASE_URL` (`https://atendimento-feng.atlassian.net`), `HUB_JIRA_CLIENT_ID` e `HUB_JIRA_CLIENT_SECRET` (em **Settings** do app) e suba de novo a `hub-api`. Passo a passo no [`.env.example`](../.env.example).
- [ ] **Saída para a Atlassian.** A `hub-api` precisa alcançar `auth.atlassian.com`, `api.atlassian.com`, `atendimento-feng.atlassian.net` e, para as fotos de perfil, `*.prod.public.atl-paas.net` e `secure.gravatar.com`. Com firewall de saída, libere esses endereços.
- [ ] **Avisar o time.** Com o Jira ligado, toda requisição nova precisa da demanda. Cada pessoa conecta a própria conta em **Integrações → Jira** antes de pedir migrations e, na tela da Atlassian, escolhe o site **atendimento-feng** (outro site dá `jira=sem_acesso`). As requisições antigas ficam sem demanda.
- [ ] **(Opcional) Conta de serviço.** `HUB_JIRA_EMAIL` e `HUB_JIRA_API_TOKEN` de uma conta da FENG (não a de uma pessoa): deixa quem ainda não conectou vincular colando o link da demanda e ver a gaveta da demanda nos detalhes.

**Conferir**

- [ ] **Front e API no mesmo endereço.** O cookie é `SameSite=Strict`: o front não pode ficar num domínio e a API em outro. O `hub-web` já repassa `/api`; um proxy a mais na frente deve manter isso.
- [ ] **Proxy na frente do `hub-web`.** O nginx repassa só o `X-Forwarded-For`, não o `X-Forwarded-Proto`. Teste o login atrás do proxy real antes da virada.
- [ ] **Logo.** A de `web/public/logo-data-team.svg` é provisória: troque pelo arquivo oficial, com o mesmo nome.
- [ ] **Usuário `hub-inicial`.** Entra sem segredo: cadastre o pessoal na aba **Gestão** e exclua o usuário em seguida (veja [Usuário inicial](#usuário-inicial-configurar-uma-instalação-nova)).

O tema (Sistema, Claro ou Escuro) fica no navegador de cada pessoa; não há nada para configurar no servidor.

### Integração com IA (Claude Code, Cursor, VS Code)

O hub tem um servidor MCP em `/api/v1/mcp`. Com ele, um dev ou DBA pede uma migration em linguagem natural no
Claude Code (ou em outro cliente MCP). A IA consulta o schema do escopo, monta a requisição (de preferência no
modo guiado), mostra a prévia e, com a confirmação da pessoa, cria a requisição no nome dela. A IA não aprova, não
faz deploy e não roda nada em banco: a requisição segue o fluxo normal, com o selo **via IA** na
lista e no detalhe.

**Conectar (uma vez por pessoa)**: no menu, **Integrações**, aba **Integrar a IA** (a aba só aparece para quem tem a
permissão de criar requisições; o link direto é `/integrar?aba=ia`):

1. **Gerar a sua chave**: nome (onde vai usar) e validade (30 dias, 90 dias, 1 ano ou sem validade). A chave
   (`hub_...`) aparece uma vez só; o hub guarda só o hash dela.
2. **Conectar a ferramenta**: a página mostra um comando só, já com a chave e o endereço do hub, para colar no
   terminal uma vez por computador. Ele conecta o Claude Code ao hub e instala o plugin (a skill do time e o
   comando `/hub-req`):

   ```bash
   claude mcp add --transport http --scope user hub-migrations https://<hub>/api/v1/mcp --header "Authorization: Bearer hub_..." && claude plugin marketplace add fiorellilucas1/migrations-hub && claude plugin install hub-migrations@migrations-hub
   ```

   Depois, use no **Claude Code**: no terminal (`claude`) ou na aba **Code** do app do Claude. A aba de chat do
   Claude (e o claude.ai) não enxerga essa conexão. Para o Cursor e o VS Code, a página mostra o JSON de configuração.
3. **Testar**: no Claude Code, pedir "use a ferramenta listar_escopos do hub-migrations". A página mostra
   **Conectado** quando a primeira chamada de ferramenta chega (só conectar não conta como uso).

Quem desenvolve o hub e tem mais de um (o local e o do servidor) conecta cada um com um nome diferente no
`claude mcp add` (ex.: `hub-migrations` e `hub-prod`) e diz ao Claude qual usar. O plugin é um só, por computador.

Em **Conexões ativas** ficam as chaves da pessoa (nome, começo da chave, criação, último uso, validade), com
**Desconectar** (revoga). O gestor vê e revoga as chaves de todos pela API (`GET /tokens`, `DELETE /tokens/{id}`).

**Usar**: por exemplo, `/hub-req adiciona uma coluna telefone varchar(20) opcional em iam.member e um índice nela`.
O Claude pergunta o escopo, confere a tabela, mostra as operações da prévia e pergunta se pode criar. Depois,
"como está a #57?" e "corrige a #57 conforme o DBA pediu" também funcionam.

**Regras que valem em qualquer cliente** (no servidor, não só na skill):

- a chave age como o dono, com as permissões dele (ativo, `can_create`, e no modo github ainda na org), conferidas
  a cada chamada; não existe "entrar como" por chave;
- criar e corrigir exigem o `preview_id` que a prévia devolveu para exatamente o mesmo conteúdo, sem erros;
- só quem pediu corrige a própria requisição.

`HUB_PUBLIC_URL` (no `.env`) é o endereço do hub nos links que o MCP devolve (ex.: `https://hub-migrations.ngrok.dev`).

### Ambientes locais

Bancos Postgres no seu PC, no schema do whitelabel ou de um cliente. Só precisa do Docker.

1. Em **Ambientes locais**, clique em **Gerar o comando** e rode-o no terminal. O Docker baixa a imagem do agente sozinho,
   e a tela abre quando ele responde. Com `HUB_PUBLIC_URL`, o comando já sai com o endereço do hub.
2. Escolha o escopo e a versão e clique em **Criar container**. **copiar URL** dá a conexão do `psql`; **copiar JDBC**, a do
   DataGrip e do DBeaver.

O log do agente: `docker logs hub-agente`. Para atualizar o agente, rode `docker rm -f hub-agente` e gere o comando de
novo. Para tirar tudo do PC, apague os containers na tela e rode
`docker rm -f hub-agente`.

### Alertas no Discord

Os alertas são regras que o gestor monta em **Gestão → Alertas** (ver [Alertas](#alertas-gestão--alertas)). O hub já
vem com as regras dos avisos de sempre, editáveis: a pessoa recebe por DM os avisos das próprias requisições (entrou na
Fila do DBA, reprovada no teste automático, aprovada ou reprovada pelo DBA, e falha na geração), e o canal do time recebe um lembrete das requisições paradas na Fila do DBA há mais de 6
horas úteis. As cores de fábrica seguem uma regra só: azul (ℹ️) é informativo, vermelho (❌) é erro ou reprovação,
verde (✅) é deu certo.

**Vincular (uma vez por pessoa, qualquer papel)**: no menu, **Integrações**, aba **Discord** → **Vincular Discord**.
O Discord pede a autorização (só o nome de usuário) e volta para a aba com o resultado. **Desvincular** para os
avisos. Quem está usando "entrar como" precisa voltar a ser si mesmo para vincular.

- A pessoa precisa estar no servidor do bot e aceitar DMs dele. Se as DMs estiverem fechadas, o bot só avisa no
  canal que tentou falar com ela (uma vez por dia), sem o conteúdo.
- Os botões das mensagens abrem o hub em `HUB_PUBLIC_URL`. Sem ele, as mensagens vão sem botão.

**Configurar o bot (uma vez por instalação)**: o passo a passo está no [`.env.example`](../.env.example), na parte do
Discord: criar o app e o bot, convidar o bot para o servidor, cadastrar o Redirect do OAuth2 e preencher
`HUB_DISCORD_*`. O Redirect tem que usar o mesmo endereço do `HUB_GITHUB_REDIRECT_URI` (`127.0.0.1` nos dois ou
`localhost` nos dois): para o navegador são sites diferentes, e a volta do Discord chegaria sem a sessão do hub
(sintoma: `/integrar?discord=state` e a tela de login). Depois de mudar o `.env`:
`docker compose up -d hub-api hub-notifier`.

Para a tela de Alertas listar os canais, os cargos e os emojis do servidor, preencha também `HUB_DISCORD_GUILD_ID`
(o ID do servidor: no Discord, com o modo de desenvolvedor ligado, botão direito no servidor → Copiar ID). Sem ele dá
para montar as regras, mas sem a lista.

**Testar**: vincular a conta e criar uma requisição; quando os checks passarem, chega a DM "entrou na Fila do DBA".
Para ver uma regra sem esperar o evento, use **Enviar teste** no editor dela.
Para ver o lembrete sem esperar 6 horas úteis, deixe uma requisição na fila e, só no ambiente local, adiante a entrada
dela: `UPDATE flow.requests SET awaiting_dba_since = now() - interval '3 days' WHERE id = <id>;`. O notifier confere a
fila a cada `HUB_DBA_REMINDER_CHECK_MINUTES` (30) dentro do horário útil. Os avisos ficam em
`SELECT id, rule_id, kind, channel_id, recipient_user_id, status, attempts, last_error FROM notify.notifications ORDER BY id DESC;`
e os eventos em `SELECT id, event, request_id, processed_at FROM notify.alert_events ORDER BY id DESC;`.

### Demanda do Jira

Toda requisição nova vem de uma demanda do Jira (com o Jira ligado no hub): sem ela, **Criar requisição** fica
desligado. Antes da primeira vez, conecte a sua conta em **Integrações → Jira** (você entra com a conta da Atlassian
da empresa e volta para o hub). O hub só lê o Jira, e só o que a sua conta já enxerga.

Na **Nova requisição** (e no **Corrigir**), o painel da direita tem **Demanda no Jira**, abaixo do escopo.
**+ Vincular demanda do Jira** abre o modal:

- **Suas demandas** (abre nela): as que estão com você no Jira (responsável, relator ou observador), sem as
  concluídas, das que mudaram por último.
- **Todas**: sem texto, as que você abriu por último no Jira; com texto, a busca em todos os projetos.
- A busca aceita parte do título (`telef` acha "Telefone…"; se nada bater no título, procura na descrição e nos
  comentários), a chave (`DB-312`), o projeto (`COB-` traz só as do projeto COB; `COB` traz o projeto e os títulos) e
  o **link da demanda colado** do Jira. Primeiro vêm as que você viu por último no Jira.
- Cada resultado mostra o ícone do tipo e o status como no Jira, o projeto e quando a demanda mudou. Rolando até o fim
  (ou descendo com a seta), vêm mais resultados.
- Setas escolhem, Enter vincula, Esc fecha.

Depois de vincular, **Trocar** abre o modal de novo. A demanda não sai (é obrigatória), mas dá para trocar no
**Corrigir**, sem gerar commit novo: a aprovação continua valendo.

- Uma demanda por requisição. O hub confere no Jira que ela existe e guarda o título de quando foi vinculada.
- Nos **detalhes da requisição**, o cartão **Demanda no Jira** (coluna da direita) mostra o status de agora, o botão
  **Ver demanda** e, ao lado, o que abre no Jira; a linha abaixo do título também tem o link. A lista de requisições e
  a Fila do DBA não mostram a demanda.
- **Ver demanda** abre uma gaveta pela direita com a demanda inteira, sem sair do hub: responsável e relator (com a
  foto do Jira), prioridade, rótulos, datas, a descrição e os últimos comentários. Se ela faz parte de um épico (filha
  ou ligada por "Atende / Atendido por"), o épico aparece logo abaixo do título; clicando, ele abre na própria gaveta
  com o progresso e as demandas dele, filtráveis por status. "←" volta, Esc fecha. A borda da esquerda arrasta para
  mudar a largura (o navegador lembra; clique duplo volta ao padrão) e o botão ⤢ põe a gaveta em tela cheia. Anexos e imagens da descrição
  ficam no Jira. Vale vincular qualquer tipo de demanda, épico também.
- Sem a conta conectada, o modal convida a conectar. Se o hub tiver a conta de serviço, dá para colar o link (ou a
  chave) e vincular mesmo assim.
- Pela IA (MCP), `jira_issue` é obrigatório: a IA pede a chave ou o link à pessoa, e a prévia mostra o título da
  demanda para conferir.
- Os alertas do Discord podem usar `{{demanda}}` (a chave).
- Requisições antigas, sem demanda, continuam como estão.

**Configurar (uma vez por instalação)**: veja o checklist da virada acima e o [`.env.example`](../.env.example).

#### Alertas (Gestão → Alertas)

Só o gestor vê a aba. A lista mostra as regras (busca pelo nome ou evento, 8 por página) com uma chave para ligar e
desligar cada uma. **Nova regra** abre o editor em três passos:

1. **Quando:** o evento, escolhido numa lista com busca, agrupada (Requisição, Fila do DBA, Deploy, Drift, Gestão), e
   os filtros que o evento aceita: escopos, ambientes, tipo de deploy, cor do drift, "não avisar quem fez a ação". No
   lembrete da Fila do DBA, quantas horas úteis parada.
2. **Para onde:** um canal do servidor; cargos marcados no canal; pessoas, cada uma marcada no canal e/ou por DM; e,
   quando o evento tem, DM para quem pediu e para quem fez. Marcar cargo e pessoa juntos no mesmo canal vale. A DM
   só chega para quem vinculou o Discord.
3. **Mensagem:** à esquerda, a prévia do card como vai aparecer no Discord, com os valores de exemplo; clique numa
   parte (título, descrição, campos, botões, rodapé) para editar. À direita, **Aparência** (layout novo ou antigo,
   cor, emoji, inclusive os do servidor) e o painel da parte escolhida. Os textos aceitam `{{variáveis}}` (a lista mostra
   as do evento); `{{cargos}}` e `{{pessoas}}` viram as menções dos destinos.

**Enviar teste** manda a mensagem com os valores de exemplo, marcada como teste, para o canal da regra ou para a sua
DM; o hub pergunta antes. **Salvar** recusa regra sem destino, cargo ou pessoa marcada sem canal e variável que o
evento não tem.

### Pelo terminal (`curl`)

Os exemplos usam estas variáveis e dois atalhos:

```bash
API=http://127.0.0.1:8000/api/v1
json() { python3 -m json.tool; }
campo() { python3 -c 'import json,sys
d=json.load(sys.stdin)
for k in sys.argv[1].split("."): d=d[int(k)] if k.isdigit() else d[k]
print(d)' "$1"; }
```

Faça login como o dev (o usuário de `HUB_DEV_USER_GITHUB_ID`, `1008` no `.env.example`), guardando o cookie em `dev.txt`:

```bash
curl -s -c dev.txt -o /dev/null "$API/auth/github/login"
curl -s -b dev.txt "$API/me" | json
```

### Como entrar como DBA

No `curl`, o jeito mais simples é passar o usuário no login (só funciona em `HUB_AUTH_MODE=dev`):

```bash
curl -s -c dba.txt -o /dev/null "$API/auth/github/login?github_id=1002"
```

Sem o `github_id`, o modo dev entra com o usuário de `HUB_DEV_USER_GITHUB_ID`. Também dá para trocar por ele:
1. troque a variável para o DBA;
2. recrie a API;
3. faça login de novo, guardando outro cookie.

Os dois cookies continuam valendo ao mesmo tempo:

```bash
sed -i 's/^HUB_DEV_USER_GITHUB_ID=.*/HUB_DEV_USER_GITHUB_ID=1002/' .env
docker compose up -d hub-api
curl -s -c dba.txt -o /dev/null "$API/auth/github/login"
curl -s -b dba.txt "$API/me" | campo github_login      # dba-matheus-alves
```

Para voltar o padrão depois: `sed -i 's/^HUB_DEV_USER_GITHUB_ID=.*/HUB_DEV_USER_GITHUB_ID=1008/' .env && docker compose up -d hub-api`.

## 4. Cenários

Cada cenário cria uma requisição como o Igor (dev). O publisher e o checker trabalham sozinhos em segundo plano; um check leva poucos segundos. Dois atalhos para acompanhar:

```bash
status() { curl -s -b dev.txt "$API/requests/$1" | campo status; }
# espera a requisição chegar ao status pedido (até 60 s)
espera() { for _ in $(seq 1 60); do s=$(status "$1"); [ "$s" = "$2" ] && { echo "$s"; return 0; }; sleep 1; done; echo "ainda em $s"; return 1; }
```

### 4.1 Caminho feliz: criar, checar e aprovar

Primeiro, crie a requisição como o Igor (dev):

```bash
ID=$(curl -s -b dev.txt -H 'content-type: application/json' "$API/requests" -d '{
  "title": "Adicionar email em member", "mode": "guided", "scope": "whitelabel",
  "input": {"operations": [{"type": "add_column", "table": "iam.member",
    "column": {"name": "email", "data_type": "varchar(255)"}}]}}' | campo id)
espera $ID awaiting_dba
```

O status começa em `awaiting_publish` (gerada, esperando o publisher), passa para `awaiting_checks` (publicada, check na fila) e `checking` (o checker rodando) e chega a `awaiting_dba`.

Veja o que o hub gerou e o resultado dos checks:

```bash
curl -s -b dev.txt "$API/requests/$ID" | campo generated_file.content
curl -s -b dev.txt "$API/requests/$ID" | campo migrations.0.generated_sql
curl -s -b dev.txt "$API/requests/$ID" | campo migrations.0.check_runs.0.result.steps
```

Veja também o commit no repositório de changelogs. O autor é o Igor e o committer é `hub[bot]`:

```bash
docker compose exec hub-publisher git --git-dir=/var/lib/hub-git/changelogs.git log --all --format='%h %an <%ae> | %cn | %s'
```

Agora, como DBA, veja a fila e aprove:

```bash
curl -s -b dba.txt "$API/review-queue" | json
MIG=$(curl -s -b dev.txt "$API/requests/$ID" | campo migrations.0.id)
curl -s -b dba.txt -H 'content-type: application/json' "$API/migrations/$MIG/decisions" \
  -d '{"decision": "approved", "reason": "Revisado, ok"}' | json
status $ID                                                  # merged: já está na versão (4.9)
```

### 4.2 Reprovação automática e correção

Um `NOT NULL` sem default numa tabela que já existe é reprovado pelo lint (regra `adding-required-field` do Squawk):

```bash
ID=$(curl -s -b dev.txt -H 'content-type: application/json' "$API/requests" -d '{
  "title": "Coluna obrigatória", "mode": "guided", "scope": "whitelabel",
  "input": {"operations": [{"type": "add_column", "table": "iam.member",
    "column": {"name": "documento", "data_type": "text", "nullable": false}}]}}' | campo id)
```

Espere o status chegar a `rejected`. Depois veja o motivo da reprovação automática:

```bash
espera $ID rejected
curl -s -b dev.txt "$API/requests/$ID" | campo migrations.0.decisions.0.reason
```

Corrija: com um default, a coluna passa no lint. A correção gera um commit novo na mesma branch:

```bash
curl -s -b dev.txt -X PATCH -H 'content-type: application/json' "$API/requests/$ID" -d '{
  "input": {"operations": [{"type": "add_column", "table": "iam.member",
    "column": {"name": "documento", "data_type": "text", "nullable": false, "default": "'"''"'"}}]}}' | campo status
```

Depois do `PATCH`, o status é `awaiting_publish`. Em seguida ele passa por `awaiting_checks` e `checking` e chega a `awaiting_dba`. A requisição agora tem dois commits, e o mais novo vem primeiro:

```bash
espera $ID awaiting_dba
curl -s -b dev.txt "$API/requests/$ID" | python3 -c 'import json,sys; [print(m["commit_sha"][:10], m["is_latest_commit"], m["latest_check_status"]) for m in json.load(sys.stdin)["migrations"]]'
```

### 4.3 Erro de geração

Um `default` com SQL extra não chega a ser gerado. A requisição já nasce em `generation_failed`, com o motivo:

```bash
curl -s -b dev.txt -H 'content-type: application/json' "$API/requests" -d '{
  "title": "Default perigoso", "mode": "guided", "scope": "whitelabel",
  "input": {"operations": [{"type": "add_column", "table": "iam.member",
    "column": {"name": "x", "data_type": "text", "default": "now()); DROP TABLE iam.member; --"}}]}}' \
  | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d["status"]); print(d["generation_error"])'
```

Para corrigir, mande um `PATCH` com um `input` válido, como no cenário 4.2.

### 4.4 Operação irreversível exige confirmação

```bash
ID=$(curl -s -b dev.txt -H 'content-type: application/json' "$API/requests" -d '{
  "title": "Remover logged_at", "mode": "sql", "scope": "whitelabel",
  "input": {"sql": "ALTER TABLE iam.member_login DROP COLUMN logged_at;",
            "rollback_sql": "ALTER TABLE iam.member_login ADD COLUMN logged_at timestamptz NOT NULL;"}}' | campo id)
```

Espere chegar a `awaiting_dba` e pegue o id da migration. Ela tem um aviso `irreversible`:

```bash
espera $ID awaiting_dba
MIG=$(curl -s -b dev.txt "$API/requests/$ID" | campo migrations.0.id)
curl -s -b dev.txt "$API/migrations/$MIG" | campo warnings
```

Aprovar sem confirmar é recusado com 409:

```bash
curl -s -b dba.txt -H 'content-type: application/json' "$API/migrations/$MIG/decisions" \
  -d '{"decision": "approved", "reason": "ok"}' | campo detail
```

Com a confirmação, a aprovação passa:

```bash
curl -s -b dba.txt -H 'content-type: application/json' "$API/migrations/$MIG/decisions" \
  -d '{"decision": "approved", "reason": "Coluna sem uso, confirmado", "acknowledge_irreversible": true}' | campo decision
```

### 4.5 Rollback que não desfaz

O check reprova no passo **Desfazer**: depois do rollback, o schema não volta igual. O passo **Reaplicar** é pulado. O detalhe do passo e o motivo da reprovação trazem um resumo (quantas linhas e quais objetos mudaram); o diff completo fica no log do checker, na seção "desfazer (diff)".

```bash
ID=$(curl -s -b dev.txt -H 'content-type: application/json' "$API/requests" -d '{
  "title": "Tabela sem rollback de verdade", "mode": "sql", "scope": "whitelabel",
  "input": {"sql": "CREATE TABLE iam.extra (id int);", "rollback_sql": "SELECT 1;"}}' | campo id)
```

Espere chegar a `rejected` e veja os passos:

```bash
espera $ID rejected
curl -s -b dev.txt "$API/requests/$ID" | campo migrations.0.check_runs.0.result.steps
```

### 4.6 "Testar agora"

O DBA roda os checks de novo no commit da requisição do cenário 4.5, que foi reprovada:

```bash
MIG=$(curl -s -b dev.txt "$API/requests/$ID" | campo migrations.0.id)
curl -s -b dba.txt -X POST "$API/migrations/$MIG/check-runs" | campo status   # queued
status $ID                                                                   # awaiting_checks
curl -s -b dba.txt -X POST "$API/migrations/$MIG/check-runs" | campo status   # 409 enquanto o outro está na fila
espera $ID rejected
```

O commit não tinha decisão de DBA, então a requisição voltou para `awaiting_checks`, e o resultado do check novo passou a valer para ela. Como o rollback continua sem desfazer, ela foi reprovada de novo.

### 4.7 Quatro olhos: quem pediu não aprova

Crie uma requisição como o Matheus Alves (DBA). Espere chegar a `awaiting_dba` e pegue o id da migration:

```bash
ID=$(curl -s -b dba.txt -H 'content-type: application/json' "$API/requests" -d '{
  "title": "Pedido do DBA", "mode": "guided", "scope": "whitelabel",
  "input": {"operations": [{"type": "add_column", "table": "iam.member",
    "column": {"name": "apelido", "data_type": "text"}}]}}' | campo id)
espera $ID awaiting_dba
MIG=$(curl -s -b dba.txt "$API/requests/$ID" | campo migrations.0.id)
```

Aprovar a própria requisição é recusado com 403 (a não ser para quem tem **Auto-aprovar**, `can_self_approve`, dado na Gestão):

```bash
curl -s -b dba.txt -H 'content-type: application/json' "$API/migrations/$MIG/decisions" \
  -d '{"decision": "approved", "reason": "ok"}' | campo detail
```

Para aprovar, é preciso outro DBA com `can_approve`, por exemplo a Mariana (`1006`):

```bash
curl -s -c dba2.txt -o /dev/null "$API/auth/github/login?github_id=1006"
curl -s -b dba2.txt -H 'content-type: application/json' "$API/migrations/$MIG/decisions" \
  -d '{"decision": "approved", "reason": "Revisado por outro DBA"}' | campo decision
```

### 4.8 Escopos: whitelabel ou um cliente

Cada requisição vale para um escopo. Com `"scope": "teste"`, ela vale para os bancos do cliente teste (dev, stg e prod): o arquivo vai para `changelogs/teste/`, o check roda na v0 do teste com as versões do whitelabel e do teste (filtro `whitelabel or teste`), e o deploy leva a versão de dev para prod. Com `"scope": "whitelabel"`, ela vale para todos os clientes: o check roda na v0 do whitelabel. Uma quebra num cliente que diverge do whitelabel aparece no deploy.

```bash
ID=$(curl -s -b dev.txt -H 'content-type: application/json' "$API/requests" -d '{
  "title": "Coluna do banco teste", "mode": "guided", "scope": "teste",
  "input": {"operations": [{"type": "add_column", "table": "iam.member",
    "column": {"name": "codigo_teste", "data_type": "text"}}]}}' | campo id)
espera $ID awaiting_dba
curl -s -b dev.txt "$API/requests/$ID" | campo generated_file.file_path
curl -s -b dev.txt "$API/requests/$ID" | campo migrations.0.check_runs.0.log | grep -m1 label-filter
```

### 4.9 Versão: aprovar cria

Cada requisição aprovada vira uma versão, na linha do escopo dela:

| Escopo | Versões | O que conta |
|---|---|---|
| whitelabel | `WL 1`, `WL 2`, … | vale para todos os clientes |
| um cliente | `flamengo 1`, `flamengo 2`, … | só os bancos dele |

- O número só se compara dentro do mesmo escopo: a `flamengo 8` e a `WL 8` não têm relação.
- A versão de um banco é o par `WL.X`: a última whitelabel e a última do cliente aplicadas nele. `42.5` é a WL 42 com a flamengo 5. O X não zera quando a WL sobe.
- A versão não depende do Jira: duas requisições da mesma demanda são duas versões. A demanda fica só na requisição.
- Para mudar algo depois de aprovado, reverta a versão (4.11) ou crie outra requisição: as duas saídas viram a próxima versão.

Pelo `curl`:

```bash
status $ID                                                                               # merged (aprovada)
curl -s -b dev.txt "$API/releases" | json                                                # da mais nova para a mais antiga
REL=$(curl -s -b dev.txt "$API/releases" | campo items.0.id)
curl -s -b dev.txt "$API/releases/$REL" | campo label                                    # WL 1
curl -s -b dev.txt "$API/releases?scope=teste" | json                                    # só a linha de um cliente
```

O `version_number` das migrations é a ordem interna de aplicação, única no hub: é ela que diz se a `flamengo 7` roda antes ou depois da `WL 43`. Ela não aparece nas telas.

Veja a `main` do repositório de changelogs: o commit de cada aprovação (`WL 1: requisição 12`) e o `changelog.yaml`, com uma entrada por versão, na ordem.

```bash
docker compose exec hub-publisher git -C /var/lib/hub-git/changelogs.git log --graph --format='%h %an | %s' main
docker compose exec hub-publisher git -C /var/lib/hub-git/changelogs.git show main:changelogs/changelog.yaml
```

**Check desatualizado.** Todo check guarda a base em que rodou, a `main` do escopo. Quando entra uma versão nova, não dá para aprovar com aquele check, e o hub testa de novo sozinho as requisições afetadas: as do mesmo escopo, ou todas, se a versão é do whitelabel. Enquanto o teste roda, a requisição sai da Fila do DBA e aparece como **testando de novo** (conta em checks no menu, na home e na lista); se reprovar, vai para `rejected`. Uma requisição que depende de outra só passa no check depois que a outra for aprovada.

### 4.10 Deploy

Depois de aprovada (4.9), a versão pode ir para os bancos de destino. O `to_version` é a ordem interna (`version_number`) da última versão a aplicar: o deploy roda todas as pendentes do banco até ela. Pelo front, como DBA: **Versões** → o cliente → o topo da coluna do ambiente → clique até onde cada linha deve ir → segure o botão. Pelo `curl`:

```bash
curl -s -b dba.txt "$API/target-databases" | json                       # versão atual e pendentes de cada banco
DEV=$(curl -s -b dba.txt "$API/target-databases?environment=dev" | campo items.0.id)
PROD=$(curl -s -b dba.txt "$API/target-databases?environment=prod" | campo items.0.id)
N=$(curl -s -b dba.txt "$API/versions" | campo items.0.version_number)   # a última versão
curl -s -b dba.txt "$API/target-databases/$DEV/pending?to_version=$N" | json   # prévia: release_label e o SQL de cada requisição
```

A versão vai de um ambiente para o outro na ordem dev → stg → prod: cada cliente anda sozinho: o banco dele só recebe a versão depois do banco do mesmo cliente no ambiente anterior (o stg depois do dev, o prod depois do stg, ou do dev, se o cliente não tiver stg), também numa versão do whitelabel. Na tela do banco, a versão travada mostra o motivo ("⏸ espera dev: falta em teste/dev"), e a **Matriz** marca a célula como "espera a ordem". Um DBA pode furar a ordem com um motivo (hotfix): o motivo fica no deploy e aparece no histórico como "fora da ordem". O rollback de emergência não tem trava.

Antes do deploy em dev, o de prod dá 409:

```bash
curl -s -b dba.txt -X POST "$API/deployments" -H 'Content-Type: application/json' \
  -d "{\"target_database_id\": $PROD, \"to_version\": $N}" | json        # 409: "espera dev: falta em teste/dev"
curl -s -b dba.txt -X POST "$API/deployments" -H 'Content-Type: application/json' \
  -d "{\"target_database_id\": $DEV, \"to_version\": $N}" | json         # 202: um deploy por requisição, em queued
curl -s -b dba.txt "$API/deployments?target_database_id=$DEV" | json      # depois de alguns segundos: succeeded
curl -s -b dba.txt "$API/deployments/<id>" | campo log                    # saída do Liquibase
curl -s -b dba.txt -X POST "$API/deployments" -H 'Content-Type: application/json' \
  -d "{\"target_database_id\": $PROD, \"to_version\": $N}" | json        # agora 202
# DBA furando a ordem (fica em override_reason no deploy):
curl -s -b dba.txt -X POST "$API/deployments" -H 'Content-Type: application/json' \
  -d "{\"target_database_id\": $PROD, \"to_version\": $N, \"override_reason\": \"hotfix do pagamento\"}" | json
```

Para conferir no banco de destino:

```sql
SELECT id, filename, labels, deployment_id FROM databasechangelog ORDER BY orderexecuted;  -- no banco de destino
```

Se uma requisição falha, ela fica `failed` com a saída do Liquibase no `log`, e as seguintes do mesmo deploy ficam `canceled`. Se a versão já está na `databasechangelog` do banco (aplicada fora do hub), o deploy fica `succeeded` sem rodar o Liquibase, e o `log` diz isso.

### 4.11 Reverter uma versão (para a frente)

O deploy é linear: aplicar até a versão M roda todas as pendentes até M, em ordem. Por isso, desfazer uma versão é criar uma requisição nova que a desfaz, e não voltar o banco: se a 1.2 só fosse desfeita num banco, o próximo deploy a aplicaria de novo.

Pelo front, como DBA: **Versões** → a versão → **Reverter…** → **Criar**. Pelo `curl`:

```bash
curl -s -b dba.txt -X POST "$API/releases/$REL/revert" | campo id      # a requisição "Reverte WL 2: Telefone no membro"
```

A reversão é uma requisição no modo SQL que desfaz a versão: `sql` = o rollback dela e `rollback_sql` = o SQL dela. Passa pelo check e pela aprovação (por outro DBA, se quem reverteu foi você) e vira a próxima versão da mesma linha. Daí em diante é deploy normal: um banco que tinha a WL 2 recebe a WL 5, que a desfaz; um que não tinha recebe as duas, na ordem.

- No modo SQL, o rollback vem da própria requisição. No modo guiado, vem do check (`result.rollback_sql`, que o checker guarda com `liquibase rollback-count-sql` antes do passo desfazer). Requisições guiadas checadas antes disso não têm o rollback guardado: o endpoint responde 409, e a reversão é feita à mão, no modo SQL.
- Uma versão só tem uma reversão: com uma aberta ou mergeada, o endpoint responde 409 com o número dela.
- `POST /versions/{n}/revert`, o caminho antigo pela ordem interna, continua na API, mas a tela não usa mais.

**Desfazer só num banco.** Quando prod está quebrado e não dá para esperar o check e a aprovação, escolha na tela do banco uma versão abaixo da atual e segure o botão. Só aquela linha volta, mesmo que a outra tenha andado depois. A versão volta a ficar pendente só naquele banco, e pode ser aplicada de novo; para tirar a mudança de vez, reverta a versão. Desfazer pode apagar os dados das tabelas e colunas que ela criou, e não segue a ordem de promoção.

```bash
curl -s -b dba.txt -X POST "$API/target-databases/$DEV/rollback" -H 'Content-Type: application/json' \
  -d '{"to_version": 4}' | json        # 202: um rollback por requisição acima da ordem 4 (409 se partir uma versão)
```

A versão desfeita volta a ser pendente, e o próximo deploy a aplica de novo; o `log` do rollback avisa isso. Para desfazer de vez, reverta a versão.

### 4.12 Drift: o schema do banco diferente do esperado

O deployer compara o schema de cada banco com o que ele deveria ter: a v0 do escopo + as versões aplicadas nele (montado no `check-db`). Roda sozinho uma vez por dia (`HUB_DRIFT_INTERVAL_HOURS`) e quando alguém pede, sempre com a fila de deploys do banco vazia. No banco de destino ele só lê: `pg_dump --schema-only` e, quando a volta apagaria uma tabela ou coluna, um `SELECT EXISTS` para ver se ela tem dados. O schema `auditoria` e os event triggers (auditoria de DDL) ficam fora.

Com diferença, ele gera o SQL que volta ao esperado e testa numa cópia descartável (a foto do banco restaurada no `check-db`):

- **amarelo**: a cópia fica igual ao esperado (conferido pelo catálogo) e a volta não perde dados;
- **vermelho**: a volta falha, não fica igual, não tem SQL para algum objeto, ou perde dados (tabela ou coluna apagada no banco, a volta apagaria uma tabela ou coluna com dados, ou mudaria o tipo de uma coluna cortando ou arredondando algum valor). Também é vermelho quando a volta falharia no banco: linhas que não passam no `NOT NULL`, `UNIQUE`, `CHECK` ou chave estrangeira que voltam, ou função usada por um event trigger. Os motivos aparecem na tela; um DBA analisa.

Banco de escopo sem v0 registrada não é comparado (**sem v0**): sem ela não há esperado, e a baseline padrão de desenvolvimento daria drift falso. Registre a v0 em Gestão → Escopos.

Para ver: num banco local cadastrado na Gestão (só banco local, com dados fictícios), rode um DDL fora do hub e peça a comparação.

```bash
psql -h localhost -p "$PORTA" -U postgres -d "$BANCO" -c "ALTER TABLE iam.member ADD COLUMN phone varchar(20);"
```

Pelo front: **Versões** → o cliente → o banco → aba **Drift** → **Verificar agora** (pede permissão de deploy no ambiente do banco ou `can_approve`). A lista de bancos mostra a cor da última comparação. Na aba, à esquerda fica **O que está diferente**: uma mudança por linha (**a mais no banco**, sai ao desfazer; **falta no banco**, volta ao desfazer), tirada das linhas do DDL que não existem do outro lado. O DDL inteiro, com essas linhas marcadas, fica em **DDL completo**. Pelo `curl`:

```bash
curl -s -b dba.txt -X POST "$API/target-databases/$DEV/drift" | json        # 202: na fila
curl -s -b dba.txt "$API/target-databases/$DEV/drift" | json                # latest (cor, itens, SQL de volta, motivos) e history
```

**Correção (amarelo).** Quando a comparação dá amarelo, o deployer abre sozinho uma correção só para aquele banco (não vira versão nem entra no changelog). Ela aparece na **Fila do DBA** (Correções de drift) e no painel à direita da aba Drift do banco: **Desfazer no banco?**, com o que vai rodar em frases tiradas do SQL ("apagar o índice …", "apagar a coluna …"), as conferências (testado numa cópia, sem perda de dados, avisos do lint) e três escolhas para um DBA com `can_approve`:

- **Segure para desfazer no banco** (`decision: approved` na API);
- **Manter no banco…** (ver abaixo);
- **Ignorar…** com motivo (`decision: rejected`): nada muda no banco e o drift continua aparecendo.

No vermelho, o mesmo painel mostra por que um DBA precisa analisar, e também oferece **Manter no banco…**.

**Manter no banco.** O que mudou fora do hub vira uma requisição no modo SQL, no escopo do cliente do banco: `sql` = o que leva o esperado até o banco (o `accept_sql` de cada item) e `rollback_sql` = o que volta ao esperado. A demanda do Jira é opcional (a versão não depende dela). A correção que esperava o DBA fica recusada com "Mantido no banco: requisição #N" (e o hub não abre outra nem deixa desfazer enquanto a requisição vale), e a aba mostra **Drift mantido** com a requisição até ela chegar ao banco. A requisição segue o caminho normal (check, aprovação, versão) e o deploy leva a mudança aos outros bancos do escopo; no banco de onde o drift veio, o deploy só registra o changeset (`liquibase changelog-sync`, sem rodar o SQL), e o drift some na comparação seguinte. Se o hub não gera o SQL de algum item, a API responde 409 e a requisição é feita à mão.

```bash
curl -s -b dba.txt -X POST "$API/target-databases/$DEV/drift/keep" -H 'Content-Type: application/json' \
  -d '{"jira_issue": "DB-312"}' | campo id                       # a requisição "Mantém o drift de teste/dev: ..."
```

Aprovada, o deployer, com a fila de deploys do banco vazia:

1. compara de novo; se o SQL de volta mudou ou o banco já voltou ao esperado, a correção fica `superseded` e não roda;
2. roda o SQL no banco numa transação (`lock_timeout` do deploy, `application_name=hub-deployer`);
3. compara depois: `applied` se o banco ficou no esperado, senão `failed`. Essa comparação aparece no histórico da aba.

Uma correção aberta por banco. Se o drift muda antes da aprovação, a correção que esperava o DBA é trocada por uma nova; se o banco volta ao esperado ou passa a dar vermelho, ela deixa de valer. Pelo `curl`:

```bash
curl -s -b dba.txt "$API/drift-fixes" | json                                             # aguardando o DBA
curl -s -b dba.txt -X POST "$API/drift-fixes/$ID/decision" -H 'Content-Type: application/json' \
  -d '{"decision": "approved"}' | json
```

O alerta para o time (amarelo e vermelho) fica para depois.

## 5. Onde olhar

| O quê | Como |
| --- | --- |
| Logs | `docker compose logs -f hub-api hub-publisher hub-checker hub-deployer hub-notifier` |
| Avisos no Discord | `SELECT id, event, request_id, status, attempts, last_error FROM notify.notifications ORDER BY id DESC;` |
| Banco do hub | `docker compose exec hub-db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'` e depois, por exemplo, `SELECT id, status, branch, publish_error FROM flow.requests ORDER BY id;` |
| Checks | `SELECT id, migration_id, status, result->'steps' FROM flow.check_runs ORDER BY id DESC LIMIT 5;` |
| Decisões | `SELECT migration_id, decision, origin, reason FROM flow.decisions ORDER BY id DESC;` |
| Deploys e rollbacks | `SELECT id, kind, migration_id, target_database_id, status, liquibase_deployment_id FROM flow.deployments ORDER BY id DESC;` |
| Banco de destino | O `psql` (ou o DBeaver) do banco que você cadastrou |
| Repositório de changelogs | `docker compose exec hub-publisher git --git-dir=/var/lib/hub-git/changelogs.git log --all --stat` |
| Arquivo de um commit | `docker compose exec hub-publisher git --git-dir=/var/lib/hub-git/changelogs.git show <sha>` |

## 6. Escopos, v0 e bancos

O gestor monta cada escopo em **Gestão → Escopos** (só gestor). Nunca cadastre banco real.

1. **Novo escopo:** o nome (`whitelabel` ou o cliente, minúsculas, números, `_` e `-`) e o arquivo da **v0**, o dump só de schema em SQL puro. Do cliente, use o dump de prod: ele vale para os três ambientes (débito técnico: na vida real os ambientes diferem).

   ```bash
   pg_dump --schema-only --no-owner --no-privileges -Fp -h <host> -U <usuario> <banco> > teste.sql
   ```

   **Cadastrar escopo** grava a v0 em `baselines/<escopo>.sql` na `main` do repositório de changelogs (`GET /baselines` lista) e o checker lê o schema do escopo. **A v0 é fixa:** não há como trocar.
2. **Bancos do escopo:** no cartão do escopo, **+ Banco**: ambiente, host, porta, banco, usuário e senha. Antes, libere o `host:porta` em `HUB_TARGET_ALLOWED` no `.env` e recrie a API e o deployer (`docker compose up -d hub-api hub-deployer`); num banco fora da lista o deploy fica `failed`, sem o hub tocar nele. Para um banco numa porta da sua máquina, use `host.docker.internal` e a porta do host. A senha é cifrada no banco do hub (`HUB_SECRETS_KEY`) e nunca volta para a tela. **Editar** muda a conexão (a senha só se for preenchida); **Desativar** tira o banco das listas e dos deploys.
3. **Próximo escopo:** a mesma coisa.

- **Cada check** mostra a v0 que usou (`baselines/<escopo>.sql@<commit>`): no front, nos passos e log; na API, em `result.baseline`. O log do check diz o modelo copiado (`### modelo: main_..._v<N>`).
- **Modelo por escopo:** o primeiro check de um escopo restaura a v0 num banco modelo e aplica as versões em cima, o que leva cerca de 14 s para 782 tabelas. Os seguintes copiam esse modelo e preparam em cerca de 1 s. O modelo é refeito quando entra uma versão nova.
- **Escopo sem v0** (só os que já tinham banco antes da migration 0025) usa `<escopo>.sql|.dump` da pasta `HUB_BASELINES_DIR` e, por fim, a `HUB_BASELINE_FILE`. Pelo terminal, `scripts/set-baseline.sh <escopo> <arquivo.sql|arquivo.dump>` registra a v0 de um escopo que ainda não tem.

Cuidados:
- **A trava não sabe o que está atrás de uma porta liberada.** Não libere a porta de um túnel para banco real (`tsh proxy db` e parecidos).
- **Usuário:** o deploy precisa de um usuário que altere o schema.
- **No primeiro deploy num banco**, o Liquibase cria a `databasechangelog` e a `databasechangeloglock` nele.

## 6.2 Testes de ponta a ponta (Playwright)

A pasta [`e2e/`](../e2e/) tem testes com o navegador de verdade contra o hub de pé (`docker compose up -d`, em `http://127.0.0.1:8080`). Hoje cobrem a tela Gestão: a aba depois de Bancos, 8 por página, busca, salvar e descartar, as travas e quem não é gestor. Eles entram como o `hub-inicial` (`/api/v1/auth/bootstrap`), então ele precisa existir e estar ativo. O teste de salvar muda uma permissão do `dev-igor-matos` e desfaz no fim.

```bash
cd e2e
npm install
npx playwright install chromium   # só na primeira vez
npm test                           # outro endereço: HUB_E2E_URL=http://... npm test
```

Se falhar, `npx playwright show-report` abre o relatório com o trace e o print da falha.

## 7. Limpar

| Comando | O que faz |
| --- | --- |
| `docker compose down` | Para tudo e mantém os dados |
| `docker compose down -v` | Para tudo e apaga os dados: banco do hub, repositório de changelogs, bancos de check e bancos de destino |

## 8. Problemas comuns

| Sintoma | Causa e solução |
| --- | --- |
| 404 depois do login | Esperado: o login redireciona para `/`, que ainda não existe. O cookie foi gravado. |
| 401 em tudo | Faltou o cookie (`-b arquivo.txt`) ou a sessão expirou (8 h). Faça login de novo. |
| 403 em `/me` | O usuário de `HUB_DEV_USER_GITHUB_ID` não está em `auth.users`. Confira o `dev_seed.sql` e suba de novo (`docker compose up -d`), que o `hub-seed` aplica. |
| Requisição parada em `awaiting_publish` | Olhe o `publish_error` da requisição e o log do `hub-publisher`. Depois de uma falha de Git, o publisher espera antes de tentar de novo (30 s, dobrando a cada falha seguida, até 10 min): `publish_failures` e `publish_retry_at` dizem quantas falhas e quando é a próxima tentativa. |
| Requisição parada em `awaiting_checks` | O checker não está pegando a fila: veja se o `hub-checker` está de pé e o log dele. Se o último check deu `error`, o problema é do hub (baseline, `check-db`): corrija e use "Rodar checks" (o "testar agora" da API). |
| Requisição parada em `checking` | O checker está no meio do check (uns poucos segundos), ou parou no meio dele. Olhe o log do `hub-checker`. Se ele caiu, ao subir de novo marca o check interrompido como `error` e a requisição volta a `awaiting_checks`: use "Rodar checks". |
| `hub-runner` ou `hub-worker` no `docker ps` | Sobraram de antes da troca de nome (hoje `hub-checker` e `hub-publisher`) e não funcionam com o banco atual. Tire com `docker compose down --remove-orphans` e suba de novo. |
| Deploy parado em `queued` | O `hub-deployer` não está de pé, ou há outro deploy `running` no mesmo banco. Olhe o log do `hub-deployer`. |
| Deploy `failed` com "lock timeout" | Outra sessão segurava a tabela no banco de destino por mais que `HUB_DEPLOY_LOCK_TIMEOUT` (padrão `10s`). O comando foi cancelado e nada ficou aplicado; faça o deploy de novo quando a tabela estiver livre. |
| Deploy `failed` com TIMEOUT | O `liquibase update` passou de `HUB_DEPLOY_TIMEOUT`. Se o banco ficou com a `databasechangeloglock` presa, confira que nada está rodando nele e libere com `liquibase release-locks`. |
| v0 ou deploy com "não está em HUB_TARGET_ALLOWED" | O `host:porta` do banco não está liberado. Libere no `.env` e rode `docker compose up -d hub-deployer`. |
| Cadastro de banco recusado com "HUB_SECRETS_KEY" | Falta a chave no `.env` (ver 2. Subir). Depois, `docker compose up -d hub-api hub-deployer`. |
| `docker compose up` falha com porta ocupada | Troque `HUB_DB_PORT` ou `HUB_API_PORT` no `.env`. |
| `/docs` mostra erros 422 | É a documentação gerada pelo FastAPI. A API responde 400, como está no contrato. |
