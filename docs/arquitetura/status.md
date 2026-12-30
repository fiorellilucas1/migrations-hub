# Tela Status

A tela **Status** (menu Configuração, só gestor) mostra o que cada processo do hub está fazendo agora: um cartão por
processo (checker, publisher, deployer e notifier) com o estado, quanto tem na fila dele e uma barra com os últimos 30
trabalhos (verde rodou, vermelho foi erro do hub). Clicar num cartão abre embaixo o que ele está fazendo, a fila e os
últimos. A tela lê `GET /status` a cada 5 s com a aba à vista.

- **Sinal de vida (`hub.process_heartbeats`, `app/heartbeat.py`):** cada processo liga, na subida, uma thread com
  conexão própria que grava a cada `HUB_HEARTBEAT_SECONDS` (5) quem ele é (serviço e hostname do contêiner) e o que está
  fazendo (`activity` e `ref`: o check, a versão, a requisição, o deploy, o banco do drift). O loop do processo conta o
  que pegou com `heartbeat.doing(...)` e a mudança vai na hora. A thread grava mesmo durante um passo longo, então "sem
  sinal" é o processo que caiu ou travou: mais de 30 s sem sinal. O sinal nunca derruba o processo: erro de banco só vai
  para o log.
- **O que cada um conta:** o checker, o check (com os 6 passos de `check_runs.progress`) e a leitura do estado do
  schema; o publisher, a publicação (arquivo, commit e push, check na
  fila); o deployer, o deploy (o lote pedido de uma vez, por versão) e o drift; o notifier,
  o envio, ou `disabled` sem o token do Discord.
- **Mais de uma instância:** com a [fila atrasada](filas.md#scaling-fila-atrasada-sobe-mais-instâncias), o checker e o
  deployer sobem extras, e cada uma tem o próprio sinal (`<hostname>/2`). O cartão diz quantas estão trabalhando, e o
  detalhe lista o que cada uma faz (`instances` no `GET /status`). A extra que sai porque a fila esvaziou apaga o
  próprio sinal; "sem sinal" só aparece quando nenhuma instância do serviço está viva.
- **Filas e histórico (`app/status.py`):** saem das próprias tabelas: `check_runs` (checker), `requests` em
  `awaiting_publish` (publisher; a que falhou no Git aparece em "Precisa de atenção"), `deployments` em `queued` agrupados por lote, `drift_checks` e `drift_fixes` aprovadas (deployer) e
  `notifications` pendentes (notifier).

---

[← Arquitetura](../arquitetura.md)
