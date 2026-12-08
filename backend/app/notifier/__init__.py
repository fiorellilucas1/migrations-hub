"""hub-notifier: avisos do hub no Discord.

- DM para quem pediu a requisição, a cada aviso em `hub.notifications` (gravado na mesma transação da mudança de
  status, por `app.notify.enqueue`). Se a pessoa fechou as DMs, vai só um aviso no canal, sem o conteúdo, no máximo
  um por dia.
- Lembrete no canal, marcando o cargo do time de banco, das requisições paradas na Fila do DBA há mais de
  `HUB_DBA_STALE_BUSINESS_HOURS` horas úteis. Cada uma só volta a aparecer depois de mais esse tanto de horas úteis.

Sem `HUB_DISCORD_BOT_TOKEN`, fica parado (nada é mandado).

    python -m app.notifier
"""
