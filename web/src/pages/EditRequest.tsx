import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { SkeletonRows } from "../components/Skeleton";
import { api } from "../api";
import { RequestBuilder, type FormValue } from "../components/guided/RequestBuilder";
import type { RequestDetail } from "../types";

/** Corrigir uma requisição: o mesmo construtor da criação, sem trocar o modo. Gera um commit novo na branch. */
export function EditRequest() {
  const id = Number(useParams().id);
  const navigate = useNavigate();
  const [req, setReq] = useState<RequestDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { api.getRequest(id).then(setReq).catch((e) => setError(e.message)); }, [id]);

  if (error) return <div className="alert bad">{error}</div>;
  if (!req) return <section className="panel list"><SkeletonRows rows={5} /></section>;
  return (
    <>
      <div className="page-head">
        <span className="crumb"><Link to="/requests">Requisições</Link> / <Link to={`/requests/${req.id}`}>#{req.id}</Link> / corrigir</span>
        <h1>Corrigir #{req.id} {req.title}</h1>
        <span className="muted small">A correção gera um commit novo na mesma branch e invalida a aprovação anterior.</span>
      </div>
      <RequestBuilder editing submitLabel="Salvar correção"
        initial={{ title: req.title, scope: req.scope, mode: req.mode, input: req.input, jira: req.jira } as FormValue}
        onSubmit={async (b, jira) => {
          const jiraChanged = (jira?.key ?? null) !== (req.jira?.key ?? null);
          const rest = { title: b.title, scope: b.scope, input: b.input };
          // Só a demanda mudou: manda só ela (não gera commit novo e a aprovação continua valendo).
          const same = JSON.stringify(rest) === JSON.stringify({ title: req.title, scope: req.scope, input: req.input });
          await api.updateRequest(req.id, same && jiraChanged ? { jira_issue: jira?.key ?? null }
            : { ...rest, ...(jiraChanged ? { jira_issue: jira?.key ?? null } : {}) });
          navigate(`/requests/${req.id}`);
        }} />
    </>
  );
}
