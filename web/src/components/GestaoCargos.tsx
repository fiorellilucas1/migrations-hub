import { useCallback, useEffect, useMemo, useState } from "react";
import { SkeletonRows } from "./Skeleton";
import { api } from "../api";
import { useUnsaved } from "../unsaved";
import { Switch } from "./Switch";
import type { Cargo, CargoPatch } from "../types";

export type CargoFlag = "can_create" | "can_approve" | "can_self_approve" | "can_merge" | "can_deploy_dev" | "can_deploy_stg" | "can_deploy_prod";
export const CARGO_FLAGS: CargoFlag[] = ["can_create", "can_approve", "can_self_approve", "can_merge", "can_deploy_dev", "can_deploy_stg", "can_deploy_prod"];
export const BASE_LABEL: Record<Cargo["base"], string> = { viewer: "leitor", dev: "dev", dba: "dba" };

const COLUMNS: { flag: CargoFlag; label: string; long: string; group?: boolean; tone?: "bad" }[] = [
  { flag: "can_create", label: "Criar", long: "Criar" },
  { flag: "can_approve", label: "Aprovar", long: "Aprovar" },
  { flag: "can_self_approve", label: "Auto-aprovar", long: "Aprovar a própria requisição" },
  { flag: "can_merge", label: "Fechar versão", long: "Fechar versão" },
  { flag: "can_deploy_dev", label: "dev", long: "Deploy em dev", group: true },
  { flag: "can_deploy_stg", label: "stg", long: "Deploy em stg" },
  { flag: "can_deploy_prod", label: "prod", long: "Deploy em prod", tone: "bad" },
];

/** Por que a chave do cargo está travada, ou null. Espelha as regras do PATCH /cargos (e os CHECKs do banco). */
export function cargoLock(c: Pick<Cargo, "base" | "can_approve">, flag: CargoFlag): string | null {
  if (c.base === "viewer") return "Leitor só vê.";
  if ((flag === "can_approve" || flag === "can_self_approve") && c.base !== "dba") return "Só cargo com acesso dba aprova.";
  if (flag === "can_self_approve" && !c.can_approve) return "Auto-aprovar só com Aprovar ligado.";
  return null;
}

type Draft = Partial<Pick<Cargo, CargoFlag | "name">>;

/**
 * Cargos: o pacote de permissões que cada pessoa recebe. Mudar um cargo muda todo mundo que o tem (ao salvar).
 * Os fixos (leitor, dev, dba) só mudam as permissões; os criados também mudam o nome e podem ser apagados sem gente.
 */
export function GestaoCargos() {
  const [items, setItems] = useState<Cargo[]>([]);
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [base, setBase] = useState<Cargo["base"]>("dev");

  const load = useCallback(() => {
    setLoading(true);
    api.listCargos().then((r) => { setItems(r.items); setError(null); })
      .catch((e) => setError(e.message)).finally(() => setLoading(false));
  }, []);
  useEffect(load, [load]);

  const changes = useMemo(() => items.flatMap((c) => {
    const d = drafts[c.key];
    if (!d) return [];
    const diff = Object.fromEntries((Object.keys(d) as (keyof Draft)[]).filter((f) => d[f] !== c[f]).map((f) => [f, d[f]]));
    return Object.keys(diff).length ? [{ cargo: c, body: diff as CargoPatch }] : [];
  }), [items, drafts]);
  const people = changes.filter((x) => CARGO_FLAGS.some((f) => f in x.body)).reduce((n, x) => n + x.cargo.users, 0);

  useUnsaved(changes.length > 0);

  const edit = (c: Cargo, next: Draft) => {
    setNotice(null);
    const fixed = next.can_approve === false ? { ...next, can_self_approve: false } : next;
    setDrafts((cur) => ({ ...cur, [c.key]: { ...cur[c.key], ...fixed } }));
  };

  async function save() {
    setSaving(true);
    try {
      for (const x of changes) await api.patchCargo(x.cargo.key, x.body);
      setDrafts({});
      setError(null);
      setNotice(people ? `Cargos salvos. ${people} ${people === 1 ? "pessoa teve" : "pessoas tiveram"} as permissões atualizadas.` : "Cargos salvos.");
      load();
    } catch (e) { setError((e as Error).message); load(); }
    finally { setSaving(false); }
  }

  async function create() {
    if (!name.trim()) return;
    try {
      await api.createCargo({ name: name.trim(), base });
      setName("");
      setError(null);
      setNotice(`Cargo “${name.trim()}” criado.`);
      load();
    } catch (e) { setError((e as Error).message); }
  }

  async function remove(c: Cargo) {
    try {
      await api.deleteCargo(c.key);
      setNotice(`Cargo “${c.name}” apagado.`);
      setDrafts(({ [c.key]: _, ...rest }) => rest);
      load();
    } catch (e) { setError((e as Error).message); }
  }

  return (
    <section className="stack gestao" style={{ gap: 16 }}>
      <div className="row spread gestao-head">
        <div className="stack" style={{ gap: 4 }}>
          <h1>Cargos</h1>
          <span className="muted small">{items.length} {items.length === 1 ? "cargo" : "cargos"}</span>
        </div>
        <form className="row cargo-new" style={{ gap: 8, alignItems: "flex-end" }} onSubmit={(e) => { e.preventDefault(); create(); }}>
          <label>Novo cargo<input value={name} placeholder="dba sênior" maxLength={40} onChange={(e) => setName(e.target.value)} /></label>
          <label>Acesso
            <select aria-label="Acesso do cargo novo" value={base} onChange={(e) => setBase(e.target.value as Cargo["base"])}>
              {(Object.keys(BASE_LABEL) as Cargo["base"][]).map((b) => <option key={b} value={b}>{BASE_LABEL[b]}</option>)}
            </select>
          </label>
          <button type="submit" disabled={!name.trim()}>Criar cargo</button>
        </form>
      </div>

      {error && <div className="alert bad" role="alert">{error}</div>}
      {notice && <div className="alert ok" role="status">{notice}</div>}

      <div className="panel gestao-table">
        <div className="table-scroll">
          <table>
            <thead>
              <tr className="groups">
                <th colSpan={2} />
                <th colSpan={4} className="group">Requisições</th>
                <th colSpan={3} className="group">Deploy</th>
                <th colSpan={2} className="group" />
              </tr>
              <tr>
                <th scope="col">Cargo</th>
                <th scope="col">Acesso</th>
                {COLUMNS.map((c) => (
                  <th key={c.flag} scope="col" className={`c${c.group || c.flag === "can_create" ? " group" : ""}${c.tone ? " prod" : ""}`}>{c.label}</th>
                ))}
                <th scope="col" className="c group">Pessoas</th>
                <th scope="col" />
              </tr>
            </thead>
            <tbody>
              {items.map((orig) => {
                const c = { ...orig, ...drafts[orig.key] };
                return (
                  <tr key={c.key}>
                    <td>
                      {c.builtin ? <span>{c.name}</span> : (
                        <input aria-label={`Nome do cargo ${orig.name}`} value={c.name} maxLength={40}
                          className={c.name !== orig.name ? "changed" : undefined} onChange={(e) => edit(orig, { name: e.target.value })} />
                      )}
                    </td>
                    <td><span className={`role ${c.base}`}>{BASE_LABEL[c.base]}</span></td>
                    {COLUMNS.map((col) => {
                      const lock = cargoLock(c, col.flag);
                      return (
                        <td key={col.flag} className={`c${col.group || col.flag === "can_create" ? " group" : ""}`}>
                          <Switch checked={!!c[col.flag]} label={`${col.long} — cargo ${orig.name}`} tone={col.tone}
                            disabled={!!lock} title={lock ?? undefined} changed={!!c[col.flag] !== !!orig[col.flag]}
                            onChange={(v) => edit(orig, { [col.flag]: v } as Draft)} />
                        </td>
                      );
                    })}
                    <td className="c group">{c.users}</td>
                    <td className="c">
                      {!c.builtin && (
                        <button type="button" disabled={c.users > 0} onClick={() => remove(orig)}
                          title={c.users > 0 ? "Troque o cargo das pessoas antes de apagar." : undefined}
                          aria-label={`Apagar o cargo ${orig.name}`}>Apagar</button>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          {loading && !items.length && <SkeletonRows rows={4} />}
        </div>
      </div>

      <div className={`savebar${changes.length ? " dirty" : ""}`}>
        <span role="status">
          {changes.length
            ? `${changes.length} ${changes.length === 1 ? "cargo alterado" : "cargos alterados"}${people ? ` · muda as permissões de ${people} ${people === 1 ? "pessoa" : "pessoas"}` : ""}`
            : "Tudo salvo"}
        </span>
        <div className="row" style={{ gap: 8 }}>
          <button type="button" disabled={!changes.length || saving} onClick={() => { setDrafts({}); setNotice(null); }}>Descartar</button>
          <button type="button" className="primary" disabled={!changes.length || saving} onClick={save}>
            {saving ? "Salvando…" : "Salvar alterações"}
          </button>
        </div>
      </div>
    </section>
  );
}
