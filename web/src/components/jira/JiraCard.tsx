import { useEffect, useState } from "react";
import { api } from "../../api";
import type { JiraIssue, RequestJira } from "../../types";
import { JiraStatusBadge, JiraTypeIcon } from "./JiraBits";
import { JiraDrawer } from "./JiraDrawer";

/**
 * Detalhes da requisição, coluna da direita: a demanda do Jira vinculada, com o status de agora. "Ver demanda" abre
 * a gaveta com a demanda inteira, sem sair do hub; o botão ao lado abre no Jira. Se o Jira não responde, mostra o
 * título de quando foi vinculada.
 */
export function JiraCard({ jira, baseUrl }: { jira: RequestJira; baseUrl: string | null }) {
  const [live, setLive] = useState<JiraIssue | null>(null);
  const [failed, setFailed] = useState(false);
  const [drawer, setDrawer] = useState(false);
  useEffect(() => {
    let alive = true;
    setLive(null); setFailed(false);
    api.jiraIssue(jira.key).then((i) => alive && setLive(i)).catch(() => alive && setFailed(true));
    return () => { alive = false; };
  }, [jira.key]);

  const url = live?.url ?? (baseUrl ? `${baseUrl}/browse/${jira.key}` : null);
  return (
    <section className="panel jira-card" aria-label="Demanda no Jira">
      <p className="eyebrow">Demanda no Jira</p>
      <div className="row" style={{ gap: 8 }}>
        <JiraTypeIcon path={live?.type_icon} type={live?.type} />
        <code className="jira-key">{jira.key}</code>
        {live && <JiraStatusBadge issue={live} />}
      </div>
      <span>{live?.summary ?? jira.summary}</span>
      {live && <span className="muted small">{[live.project, live.type].filter(Boolean).join(" · ")}</span>}
      {failed && <span className="muted small">Não deu para ler o status agora no Jira.</span>}
      <div className="jira-card-actions">
        <button type="button" className="primary" onClick={() => setDrawer(true)}>Ver demanda</button>
        {url && <a className="button" href={url} target="_blank" rel="noopener noreferrer" aria-label="Abrir no Jira"
          title="Abrir no Jira"><img src="/jira.svg" alt="" width={18} height={18} /></a>}
      </div>
      {drawer && <JiraDrawer issueKey={jira.key} onClose={() => setDrawer(false)} />}
    </section>
  );
}
