/**
 * Tipo e default de coluna guiados: o tipo é um select (com o tamanho quando o tipo pede), e o campo do default
 * muda com o tipo: texto, número, data, data e hora ou sim/não. O que vai para a API continua sendo o tipo e o
 * default como SQL (`varchar(20)`, `'texto'`, `now()`), então o formato da requisição não muda.
 */
type Kind = "text" | "number" | "serial" | "bool" | "date" | "datetime" | "time" | "uuid" | "raw";
type TypeDef = { base: string; label: string; kind: Kind; arg?: "length" | "precision" };

export const TYPES: TypeDef[] = [
  { base: "text", label: "text", kind: "text" },
  { base: "varchar", label: "varchar(n)", kind: "text", arg: "length" },
  { base: "char", label: "char(n)", kind: "text", arg: "length" },
  { base: "smallint", label: "smallint", kind: "number" },
  { base: "integer", label: "integer", kind: "number" },
  { base: "bigint", label: "bigint", kind: "number" },
  { base: "smallserial", label: "smallserial", kind: "serial" },
  { base: "serial", label: "serial", kind: "serial" },
  { base: "bigserial", label: "bigserial", kind: "serial" },
  { base: "numeric", label: "numeric(p,s)", kind: "number", arg: "precision" },
  { base: "boolean", label: "boolean", kind: "bool" },
  { base: "date", label: "date", kind: "date" },
  { base: "timestamp", label: "timestamp", kind: "datetime" },
  { base: "timestamptz", label: "timestamptz", kind: "datetime" },
  { base: "time", label: "time", kind: "time" },
  { base: "uuid", label: "uuid", kind: "uuid" },
  { base: "jsonb", label: "jsonb", kind: "raw" },
];
const OTHER = "outro";

const ALIASES: Record<string, string> = {
  "character varying": "varchar", character: "char", "timestamp with time zone": "timestamptz",
  "timestamp without time zone": "timestamp", int: "integer", int4: "integer", int8: "bigint", int2: "smallint",
  bool: "boolean", decimal: "numeric", "time without time zone": "time", serial2: "smallserial", serial4: "serial",
  serial8: "bigserial",
};

/** "varchar(20)" -> { base: "varchar", arg: "20" }; tipo fora da lista -> { base: "outro", arg: o texto todo }. */
export function parseType(t: string | null | undefined): { base: string; arg: string } {
  const s = (t ?? "").trim().toLowerCase();
  if (!s) return { base: "", arg: "" };
  const m = s.match(/^([a-z ]+?)\s*(?:\(([^)]*)\))?$/);
  const base = m ? ALIASES[m[1]] ?? m[1] : "";
  if (m && TYPES.some((x) => x.base === base)) return { base, arg: m[2] ?? "" };
  return { base: OTHER, arg: t ?? "" };
}

export function composeType(base: string, arg: string): string {
  if (base === OTHER) return arg;
  const def = TYPES.find((x) => x.base === base);
  return def?.arg && arg.trim() ? `${base}(${arg.trim()})` : base;
}

/** serial/bigserial: número que a sequência preenche. Sempre obrigatório e sem default (o default é a sequência). */
export const isSerial = (type: string | null | undefined) => kindOf(type) === "serial";
const kindOf = (type: string | null | undefined): Kind => TYPES.find((x) => x.base === parseType(type).base)?.kind ?? "raw";
/** Trocar o tipo mantém o default só se ele ainda é do mesmo jeito (texto para texto): senão sobrava, escondido no
 * campo novo, um valor que o banco recusa. */
export const keepDefault = (from: string, to: string, value: string | null | undefined) =>
  (value != null && kindOf(from) === kindOf(to) ? value : null);
const unquote = (v: string) => (/^'.*'$/s.test(v) ? v.slice(1, -1).replace(/''/g, "'") : null);
const quote = (v: string) => `'${v.replace(/'/g, "''")}'`;

export function TypeSelect({ value, onChange, label = "Tipo da coluna", bare = false }: { value: string; onChange: (t: string) => void; label?: string; bare?: boolean }) {
  const { base, arg } = parseType(value);
  const def = TYPES.find((x) => x.base === base);
  return (
    <span className="type-field">
      <label>{!bare && "Tipo"}
        <select aria-label={label} value={base} onChange={(e) => {
          const b = e.target.value;
          onChange(b === OTHER ? "" : composeType(b, b === "varchar" ? "255" : ""));
        }}>
          <option value="" disabled>escolha…</option>
          {TYPES.map((t) => <option key={t.base} value={t.base}>{t.label}</option>)}
          <option value={OTHER}>outro…</option>
        </select>
      </label>
      {def?.arg === "length" && (
        <label>{!bare && "Tamanho"}<input type="number" min={1} aria-label="Tamanho do tipo" value={arg} onChange={(e) => onChange(composeType(base, e.target.value))} /></label>
      )}
      {def?.arg === "precision" && (
        <label>{!bare && "Precisão"}<input aria-label="Precisão do tipo" value={arg} placeholder="12,2" onChange={(e) => onChange(composeType(base, e.target.value))} /></label>
      )}
      {base === OTHER && (
        <label>{!bare && "Tipo (SQL)"}<input aria-label="Tipo em SQL" value={arg} placeholder="text[]" onChange={(e) => onChange(e.target.value)} /></label>
      )}
    </span>
  );
}

/** Campo do default de acordo com o tipo. `value` e `onChange` em SQL; vazio = sem default (null). */
export function DefaultInput({ type, value, onChange, label = "Default da coluna", bare = false }: {
  type: string | null | undefined; value: string | null; onChange: (v: string | null) => void; label?: string; bare?: boolean;
}) {
  const title = (t: string) => (bare ? null : t);
  const kind = kindOf(type);
  const v = value ?? "";
  const literal = unquote(v);
  if (kind === "serial") return <span className="muted small" aria-label={label}>{bare ? "automático" : "Default: automático (sequência)"}</span>;
  if (kind === "bool") {
    const cur = v === "true" || v === "false" ? v : "";
    return (
      <fieldset className="choices bool" aria-label={label}>
        {!bare && <legend>Default</legend>}
        {[["", bare ? "sem" : "sem default"], ["true", "true"], ["false", "false"]].map(([val, text]) => (
          <label key={val} className={`chip ${cur === val ? "on" : ""}`}>
            <input type="radio" name={label} checked={cur === val} onChange={() => onChange(val || null)} />{text}
          </label>
        ))}
      </fieldset>
    );
  }
  if (kind === "date" || kind === "datetime" || kind === "time") {
    const now = kind === "date" ? "current_date" : kind === "time" ? "current_time" : "now()";
    // O banco devolve em maiúsculas (CURRENT_DATE), e CURRENT_TIMESTAMP é o mesmo que now().
    const isNow = v.toLowerCase() === now || (kind === "datetime" && v.toLowerCase() === "current_timestamp");
    const inputType = kind === "date" ? "date" : kind === "time" ? "time" : "datetime-local";
    const shown = isNow ? "" : (literal ?? "").replace(" ", "T");
    return (
      <span className="type-field">
        <label>{title("Default")}<input type={inputType} aria-label={label} value={shown} disabled={isNow}
          onChange={(e) => onChange(e.target.value ? quote(e.target.value.replace("T", " ")) : null)} /></label>
        <label className={`chip mono now-toggle ${isNow ? "on" : ""}`}><input type="checkbox" checked={isNow} onChange={(e) => onChange(e.target.checked ? now : null)} />{now}</label>
      </span>
    );
  }
  if (kind === "uuid") {
    const fn = "gen_random_uuid()";
    const isFn = v.toLowerCase() === fn;
    return (
      <span className="type-field">
        <label>{title("Default")}<input aria-label={label} value={isFn ? "" : literal ?? v} disabled={isFn} placeholder="sem default"
          onChange={(e) => onChange(!e.target.value ? null : e.target.value.trim().toLowerCase() === fn ? fn : quote(e.target.value))} /></label>
        <label className={`chip mono now-toggle ${isFn ? "on" : ""}`}><input type="checkbox" checked={isFn} onChange={(e) => onChange(e.target.checked ? fn : null)} />{fn}</label>
      </span>
    );
  }
  if (kind === "number") {
    return <label>{title("Default")}<input type="number" aria-label={label} value={v} onChange={(e) => onChange(e.target.value || null)} /></label>;
  }
  if (kind === "text") {
    // texto puro: o hub põe as aspas; uma expressão (sem aspas) continua aparecendo como está
    const shown = literal ?? v;
    return <label>{title("Default")}<input aria-label={label} value={shown} placeholder={bare ? "sem default" : "texto, sem aspas"}
      onChange={(e) => onChange(e.target.value ? quote(e.target.value) : null)} /></label>;
  }
  if (!type) return <label>{title("Default")}<input aria-label={label} value="" placeholder="escolha o tipo antes" disabled /></label>;
  return <label>{title("Default (SQL)")}<input aria-label={label} value={v} placeholder="expressão SQL" onChange={(e) => onChange(e.target.value || null)} /></label>;
}
