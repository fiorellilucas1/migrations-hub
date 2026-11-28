import { useNavigate } from "react-router-dom";
import { api } from "../api";
import { EMPTY, RequestForm } from "../components/RequestForm";

export function NewRequest() {
  const navigate = useNavigate();
  return (
    <section className="panel">
      <h1>Nova requisição</h1>
      <p className="muted small">
        Guiado: criar tabela ou adicionar coluna (o rollback é automático). SQL: qualquer comando, com o SQL que desfaz.
      </p>
      <RequestForm initial={EMPTY} submitLabel="Criar requisição"
        onSubmit={async (body) => { const r = await api.createRequest(body); navigate(`/requests/${r.id}`); }} />
    </section>
  );
}
