import { useNavigate } from "react-router-dom";
import { api } from "../api";
import { draftKey, EMPTY, RequestBuilder } from "../components/guided/RequestBuilder";
import { useSession } from "../session";

export function NewRequest() {
  const navigate = useNavigate();
  const { me } = useSession();
  return (
    <>
      <div className="page-head"><h1>Nova requisição</h1></div>
      <RequestBuilder key={me?.id ?? "anon"} initial={EMPTY} submitLabel="Criar requisição" draft={me ? draftKey(me.id) : undefined}
        onSubmit={async (body) => { const r = await api.createRequest(body); navigate(`/requests/${r.id}`); }} />
    </>
  );
}
