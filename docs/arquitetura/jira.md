# Demanda do Jira

Toda requisição nova tem a demanda do Jira da FENG de onde ela veio (obrigatória com o Jira ligado no hub). O hub só lê
o Jira, pela API REST v3 (`app/jira_api.py`).

- **Conta de cada pessoa:** Integrações → Jira faz o OAuth 2.0 da Atlassian (3LO, `read:jira-work`,
  `read:jira-user`, `offline_access`; `app/jira_oauth.py`). O hub acha o site da FENG entre os autorizados e guarda
  em `auth.jira_accounts` o `cloud_id` e os tokens, cifrados com `HUB_SECRETS_KEY`. As chamadas vão para
  `api.atlassian.com/ex/jira/<cloud_id>` com o token da pessoa: ela só vê o que já enxerga no Jira. O access token
  vale 1 hora; a renovação trava a linha (`FOR UPDATE`) e grava o refresh token novo numa conexão própria, com commit
  na hora, porque ele gira. Refresh recusado apaga a conta e pede para conectar de novo (409).
- **Busca:** `GET /jira/issues` monta um JQL (`search/jql`, páginas de 20 com `nextPageToken`): "Suas demandas"
  (`currentUser()` como responsável, relator ou observador, sem `Done`), as vistas por último (`issueHistory()`) ou o
  texto: cada palavra como prefixo no `summary` e, sem resultado, no `text` (o cursor marca `t:`); `COB-` vira
  `project = COB` e `COB` vira projeto ou título, com nova tentativa só pelas palavras se o projeto não existe. Ordem
  `lastViewed DESC, updated DESC`: o JQL não tem relevância, e o que a pessoa viu por último é o mais provável. Chave ou
  link colado: a demanda é lida direto.
- **Ícones:** a API devolve o caminho do ícone do tipo no Jira (`type_icon`) e `GET /jira/icon` busca com a conta da
  pessoa, guarda em memória e serve com CSP fechada (o SVG vem de fora).
- **Conta de serviço (opcional):** `HUB_JIRA_EMAIL`/`HUB_JIRA_API_TOKEN`, Basic auth no próprio site. Só confere a
  demanda colada por quem ainda não conectou.
- **Vínculo:** criar e corrigir conferem a chave no Jira antes de gravar e guardam em `requests.jira_issue_key` e
  `requests.jira_issue_summary` (cópia do título, para não chamar o Jira ao listar). Trocar só a demanda não passa
  pela geração: não há commit novo e a aprovação continua.
- **Detalhes:** o cartão lê o status de agora em `GET /jira/issues/{key}` (cache de 60 s por pessoa). Se o Jira não
  responde, fica o título guardado e o link.
- **Gaveta da demanda:** o Jira não deixa ser aberto dentro de outro site (frame-ancestors), então não há iframe: a
  gaveta lê `GET /jira/issues/{key}/details` e desenha com o visual do hub. A descrição e os comentários vêm em ADF
  (o formato de documento do Jira) e o front (`components/jira/Adf.tsx`) monta elementos do React nó a nó, sem HTML,
  com links só http(s). **Épico:** no Jira da FENG o nível da hierarquia diz quem agrupa (Epic 1, TECH - Story 1,
  TECH Epic 2, TECH Initiative 3), e as demandas costumam ficar ligadas ao épico por "Atende / Atendido por", não como
  filhas; o hub usa o pai que está acima na hierarquia ou, sem ele, a primeira demanda ligada que está acima, e as
  demandas do épico vêm de `parent = X OR issue in linkedIssues(X)`. **Fotos:** `GET /jira/avatar` busca só nos
  endereços de foto da Atlassian e do Gravatar (o Gravatar com `d=404`, caindo na imagem padrão da Atlassian que vem
  em `d=`), sem seguir redirecionamento, e serve com CSP fechada.
- **Onde aparece:** só na Nova requisição, no Corrigir e nos detalhes (a lista e a Fila do DBA não mostram), no MCP
  (`jira_issue` e o campo `jira` nas respostas) e na variável `{{demanda}}` dos alertas.

---

[← Arquitetura](../arquitetura.md)
