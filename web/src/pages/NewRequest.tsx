import { useLocation, useNavigate } from "react-router-dom";
import { api } from "../api";
import { draftKey, EMPTY, RequestBuilder, type Prefill } from "../components/guided/RequestBuilder";
import { useSession } from "../session";

export function NewRequest() {
  const navigate = useNavigate();
  const { me } = useSession();
  const prefill = (useLocation().state as { prefill?: Prefill } | null)?.prefill;
  const initial = prefill ? { ...EMPTY, title: prefill.title, scope: prefill.scope, mode: "sql" as const,
    input: { sql: prefill.sql, rollback_sql: prefill.rollback_sql } } : EMPTY;
  return (
    <>
      <div className="page-head"><h1>Nova requisição</h1></div>
      <RequestBuilder key={me?.id ?? "anon"} initial={initial} submitLabel="Criar requisição"
        // Já preenchida por outra tela: não usa o rascunho, nem passa por cima dele.
        draft={me && !prefill ? draftKey(me.id) : undefined}
        onSubmit={async (body) => { const r = await api.createRequest(body); navigate(`/requests/${r.id}`); }} />
    </>
  );
}
