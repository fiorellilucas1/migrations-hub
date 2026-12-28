"""hub-notifier: os alertas do hub no Discord, pelas regras da Gestão > Alertas.

- Eventos: cada mudança grava um evento em `notify.alert_events` (por `app.alerts.emit`, na mesma transação). O
  notifier cruza o evento com as regras ativas e grava as entregas em `notify.notifications`, com a mensagem pronta:
  uma para o canal da regra (marcando cargos e pessoas) e uma DM para cada pessoa.
- Entregas: manda cada uma, com nova tentativa em erro de rede e no limite do Discord. Se a pessoa fechou as DMs,
  vai só um aviso sem o conteúdo no canal do sistema (`HUB_DISCORD_ALERT_CHANNEL_ID`), no máximo um por dia.
- Lembretes: as regras da Fila do DBA (`queue.dba_stale`) listam, no horário útil, as requisições paradas há mais
  de `params.stale_hours` horas úteis. Cada uma só volta a aparecer depois de mais esse tanto de horas úteis.

Sem `HUB_DISCORD_BOT_TOKEN`, fica parado (nada é mandado).

    python -m app.notifier
"""
