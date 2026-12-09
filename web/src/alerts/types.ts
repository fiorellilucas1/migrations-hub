/**
 * Tipos da aba Gestão > Alertas, escritos à mão a partir do contrato (backend/app/alerts/template.py e catalog.py).
 * Quando o api-types.ts gerado do openapi tiver as rotas /alerts, troque estes pelos gerados.
 */

export type AlertLayout = "v2" | "embed";
export type AlertEnv = "dev" | "stg" | "prod";
export type AlertKind = "apply" | "rollback";
export type AlertColor = "yellow" | "red";

/** Emoji unicode (`{unicode}`) ou do servidor (`{id, name, animated}`). */
export type AlertEmoji = { unicode?: string | null; id?: string | null; name?: string | null; animated?: boolean };

export type AlertDetailKind = "field" | "text" | "quote" | "code";
export type AlertDetail = { kind: AlertDetailKind; name: string; value: string; inline: boolean };
export type AlertFooter = { text: string; timestamp: boolean };
/** Botão de link: `link` (um link do evento) ou `url` (fixa, https://); um dos dois. */
export type AlertButton = { label: string; emoji: AlertEmoji | null; link: string; url: string };

export type AlertTemplate = {
  layout: AlertLayout;
  color: number | null;
  emoji: AlertEmoji | null;
  content: string;
  title: string;
  title_link: string;
  author: string;
  description: string;
  details: AlertDetail[];
  thumbnail: string;
  image: string;
  footer: AlertFooter;
  item: string;
  buttons: AlertButton[];
};

export type AlertConditions = {
  scopes: string[];
  environments: AlertEnv[];
  kinds: AlertKind[];
  colors: AlertColor[];
  skip_self: boolean;
  requester_without_merge: boolean;
};
export type AlertFilter = keyof AlertConditions;

export type AlertRuleIn = {
  name: string;
  event: string;
  enabled: boolean;
  conditions: AlertConditions;
  channel_id: string | null;
  role_ids: string[];
  user_ids: number[];
  mention_user_ids: number[];
  dm_requester: boolean;
  dm_actor: boolean;
  template: AlertTemplate;
  params: Record<string, number>;
};

export type AlertRule = AlertRuleIn & {
  id: number;
  seed_key: string | null;
  created_at: string;
  updated_at: string;
  updated_by_login: string | null;
};

export type AlertVar = { key: string; label: string; sample: string };
export type AlertEvent = {
  key: string;
  group: string;
  label: string;
  vars: AlertVar[];
  item_vars: AlertVar[];
  links: string[];
  filters: AlertFilter[];
  has_requester: boolean;
  has_actor: boolean;
  periodic: boolean;
};
export type AlertCatalog = {
  events: AlertEvent[];
  links: { key: string; label: string }[];
  /** ID de menção de exemplo → nome mostrado na prévia. */
  sample_names: Record<string, string>;
};

export type DiscordChannel = { id: string; name: string; parent: string | null };
export type DiscordRole = { id: string; name: string; color: number };
export type DiscordEmoji = { id: string; name: string; animated: boolean };
export type AlertDiscord = {
  configured: boolean;
  error: string | null;
  channels: DiscordChannel[];
  roles: DiscordRole[];
  emojis: DiscordEmoji[];
};

export type AlertPerson = { id: number; github_login: string; name: string | null; discord_user_id: string | null };

export type AlertTestTarget = "channel" | "me";
export type AlertTestResult = { sent: { kind: "channel" | "dm"; to: string }[] };
