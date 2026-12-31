import type { CSSProperties } from "react";
import { Link } from "react-router-dom";
import { fmtTime } from "../components/CheckRunView";
import type { ScopeSchema } from "../types";
import { plural, type Model } from "./model";

/** A faixa embaixo do mapa de pontos: todos os schemas com a cor deles. Passar o mouse acende o schema no mapa; clicar abre. */
export function Schemas({ model: m, source, colors, schema, hint, path, light }: {
  model: Model; source: ScopeSchema; colors: Map<string, string>; schema: string | null; hint: string; path: (target?: string) => string; light: (schema: string | null) => void;
}) {
  return (
    <div className="dg-schemas">
      <ul aria-label="Schemas">
        {[...m.bySchema].sort((a, b) => b[1].length - a[1].length || (a[0] < b[0] ? -1 : 1)).map(([s, ids]) => (
          <li key={s}><Link to={path(s)} aria-current={s === schema ? "true" : undefined} aria-label={`Abrir ${s}, ${plural(ids.length, "tabela", "tabelas")}`} style={{ "--c": colors.get(s) } as CSSProperties}
            onMouseEnter={() => light(s)} onMouseLeave={() => light(null)} onFocus={() => light(s)} onBlur={() => light(null)}>{s}<span className="muted">{ids.length.toLocaleString("pt-BR")}</span></Link></li>
        ))}
      </ul>
      <p className="small">{hint}</p>
      <p className="muted small">{plural(m.relations.length, "FK", "FKs")}{!!m.audit.length && <>, sem contar {m.audit.length.toLocaleString("pt-BR")} de auditoria</>}.
        {" "}Da v0 do escopo mais as versões da main até a v{source.main_version}, lidas em {fmtTime(source.taken_at)}. Mudança feita direto no banco aparece no drift, não aqui.</p>
    </div>
  );
}
