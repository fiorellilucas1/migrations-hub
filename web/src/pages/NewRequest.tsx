import { useNavigate } from "react-router-dom";
import { api } from "../api";
import { EMPTY, RequestBuilder } from "../components/guided/RequestBuilder";

export function NewRequest() {
  const navigate = useNavigate();
  return (
    <>
      <div className="page-head"><h1>Nova requisição</h1></div>
      <RequestBuilder initial={EMPTY} submitLabel="Criar requisição"
        onSubmit={async (body) => { const r = await api.createRequest(body); navigate(`/requests/${r.id}`); }} />
    </>
  );
}
