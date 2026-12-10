import { useCallback, useEffect, useState } from "react";
import { api } from "../../api";
import type { JiraIssue, JiraPerson, JiraStatus } from "../../types";

/** O ícone do tipo da demanda, o mesmo que o Jira mostra (16 px), servido pelo hub. Sem ícone: um espaço vazio. */
export function JiraTypeIcon({ path, type }: { path?: string | null; type?: string | null }) {
  const [broken, setBroken] = useState(false);
  if (!path || broken) return <span className="jira-type-icon empty" aria-hidden="true" title={type ?? undefined} />;
  return <img className="jira-type-icon" src={api.jiraIconUrl(path)} alt="" title={type ?? undefined}
    width={16} height={16} onError={() => setBroken(true)} />;
}

/** A foto de quem aparece na demanda, como no Jira; sem foto (ou se ela não carrega), as iniciais. */
export function JiraAvatar({ person, size = 24 }: { person: JiraPerson | null | undefined; size?: number }) {
  const [broken, setBroken] = useState(false);
  if (!person) return <span className="jira-avatar empty" style={{ width: size, height: size }} title="Sem responsável" aria-label="Sem responsável" />;
  const initials = person.name.split(/\s+/).filter(Boolean).map((w) => w[0]).filter((_, i, all) => i === 0 || i === all.length - 1)
    .join("").toUpperCase();
  if (!person.avatar || broken) {
    return <span className="jira-avatar" style={{ width: size, height: size, fontSize: size * 0.4 }} title={person.name}
      aria-label={person.name}>{initials}</span>;
  }
  return <img className="jira-avatar" src={api.jiraAvatarUrl(person.avatar)} alt={person.name} title={person.name}
    width={size} height={size} onError={() => setBroken(true)} />;
}

/** O status como o Jira desenha: caixa alta, na cor da categoria (a fazer cinza, em andamento azul, concluído verde). */
export function JiraStatusBadge({ issue }: { issue: Pick<JiraIssue, "status" | "status_category"> }) {
  if (!issue.status) return null;
  const cls = issue.status_category === "done" ? "done" : issue.status_category === "indeterminate" ? "progress" : "todo";
  return <span className={`jira-lozenge ${cls}`}>{issue.status}</span>;
}

/** "há 3 dias", a partir da data de atualização que o Jira manda. */
export function updatedAgo(iso: string, now = Date.now()): string {
  const t = Date.parse(iso);
  if (Number.isNaN(t)) return "";
  const min = Math.max(0, Math.round((now - t) / 60000));
  if (min < 60) return min <= 1 ? "agora há pouco" : `há ${min} min`;
  const h = Math.round(min / 60);
  if (h < 24) return h === 1 ? "há 1 hora" : `há ${h} horas`;
  const d = Math.round(h / 24);
  if (d < 30) return d === 1 ? "há 1 dia" : `há ${d} dias`;
  const m = Math.round(d / 30);
  return m < 12 ? (m === 1 ? "há 1 mês" : `há ${m} meses`) : "há mais de um ano";
}

const OFF: JiraStatus = {
  configured: false, required: false, base_url: null, can_connect: false, can_paste: false, connected: false, account: null,
};

/** O Jira no hub e a conta de quem está usando. `reload` lê de novo (depois de conectar a conta em outra aba). */
export function useJiraStatus(): { status: JiraStatus | null; reload: () => void } {
  const [status, setStatus] = useState<JiraStatus | null>(null);
  const reload = useCallback(() => {
    api.jiraStatus().then(setStatus).catch(() => setStatus((s) => s ?? OFF));
  }, []);
  useEffect(() => { reload(); }, [reload]);
  return { status, reload };
}
