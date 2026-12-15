import { useEffect, useMemo, useState } from "react";
import { covers, describeScope } from "../scope";
import { Link } from "react-router-dom";
import { api } from "../api";
import { ReleasesPanel } from "../components/ReleasesPanel";
import { Pager } from "../components/Pager";
import { StatusBadge } from "../components/StatusBadge";
import { releaseName } from "../release";
import type { GitBranch, GitCommit, GitTree as Tree, TargetDatabase } from "../types";

/** Quantos commits de uma branch aparecem antes do "+ N commits". */
const SHOWN_COMMITS = 3;
/** Requisições (branches) por página da árvore. */
const PER_PAGE = 50;
const X_MAIN = 18;
const X_BRANCH = 42;
const ROW = 30;

type Row =
  | { kind: "merge"; branch: GitBranch; withCommits: boolean }
  | { kind: "commit"; branch: GitBranch; commit: GitCommit; first: boolean; last: boolean }
  | { kind: "more"; branch: GitBranch; hidden: number };

const short = (sha: string | null | undefined) => (sha ?? "").slice(0, 7);
const when = (s?: string | null) =>
  s ? new Date(s).toLocaleString("pt-BR", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }) : "";
const appliesTo = (b: GitBranch, t: TargetDatabase) => covers(b.scope, t.client);
const isMerged = (b: GitBranch) => b.merged_at != null;
/** A versão da requisição mergeada: 1.2, ou "aberta · DB-290" enquanto a versão não fecha. */
const relOf = (b: GitBranch) => releaseName(b.release_label, b.release_jira_key, b.release_id);

function CheckChip({ c }: { c: GitCommit }) {
  if (!c.check_status) return <span className="badge">sem check</span>;
  if (c.check_status === "succeeded" && c.lint_findings > 0) return <span className="badge warn">! lint</span>;
  const map: Record<string, [string, string]> = {
    succeeded: ["ok", "✓ checks"], failed: ["bad", "✗ checks"], error: ["bad", "erro do hub"],
    queued: ["run", "↻ checks"], running: ["run", "↻ checks"],
  };
  const [cls, label] = map[c.check_status];
  return <span className={`badge ${cls}`}>{label}</span>;
}

/** O pedaço do grafo de uma linha: a main sempre passa; a branch sai da main, desce pelos commits e volta. */
function Graph({ row, open }: { row: Row; open: boolean }) {
  const mid = ROW / 2;
  const color = open ? "var(--brand-2)" : "var(--tree-branch)";
  const parts: JSX.Element[] = [<line key="main" x1={X_MAIN} y1={0} x2={X_MAIN} y2={ROW} stroke="var(--accent)" strokeWidth={3} />];
  if (row.kind === "merge") {
    if (row.withCommits) parts.push(<path key="out" d={`M${X_MAIN} ${mid} C ${X_MAIN} ${ROW}, ${X_BRANCH} ${mid}, ${X_BRANCH} ${ROW}`} fill="none" stroke={color} strokeWidth={2.5} />);
    // Versão fechada: ponto cheio; versão ainda aberta: ponto vazado.
    parts.push(row.branch.release_label
      ? <circle key="v" cx={X_MAIN} cy={mid} r={7} fill="var(--accent)" />
      : <circle key="v" cx={X_MAIN} cy={mid} r={6} fill="var(--panel)" stroke="var(--accent)" strokeWidth={2.5} />);
  } else if (row.kind === "more") {
    parts.push(<line key="b" x1={X_BRANCH} y1={0} x2={X_BRANCH} y2={ROW} stroke={color} strokeWidth={2.5} strokeDasharray="3 4" />);
  } else {
    const fromTop = !(open && row.first);   // a branch aberta começa no commit mais recente
    if (fromTop) parts.push(<line key="in" x1={X_BRANCH} y1={0} x2={X_BRANCH} y2={mid} stroke={color} strokeWidth={2.5} />);
    parts.push(row.last
      ? <path key="base" d={`M${X_BRANCH} ${mid} C ${X_BRANCH} ${ROW}, ${X_MAIN} ${mid}, ${X_MAIN} ${ROW}`} fill="none" stroke={color} strokeWidth={2.5} />
      : <line key="down" x1={X_BRANCH} y1={mid} x2={X_BRANCH} y2={ROW} stroke={color} strokeWidth={2.5} />);
    parts.push(<circle key="c" cx={X_BRANCH} cy={mid} r={5.5} fill="var(--panel)" stroke={color} strokeWidth={2.5} />);
  }
  return <svg width={64} height={ROW} aria-hidden="true" className="tree-graph">{parts}</svg>;
}

/** `opened`: versões com os commits abertos quando "mostrar commits" está desligado. */
function rowsOf(branches: GitBranch[], showCommits: boolean, opened: Set<number>, expanded: Set<number>): Row[] {
  const rows: Row[] = [];
  for (const b of branches) {
    const merged = isMerged(b);
    const withCommits = showCommits || opened.has(b.request_id);
    if (merged) rows.push({ kind: "merge", branch: b, withCommits });
    if (merged && !withCommits) continue;
    const all = withCommits ? b.commits : b.commits.slice(0, 1);
    const cut = expanded.has(b.request_id) || all.length <= SHOWN_COMMITS + 1 ? all.length : SHOWN_COMMITS;
    const shown = all.slice(0, cut);
    shown.forEach((c, i) => rows.push({
      kind: "commit", branch: b, commit: c, first: i === 0, last: i === shown.length - 1 && cut === all.length,
    }));
    if (cut < all.length) rows.push({ kind: "more", branch: b, hidden: all.length - cut });
  }
  return rows;
}

/**
 * Versões, como a árvore do Git do repositório de changelogs: a main na esquerda e cada requisição como uma branch
 * que sai dela, com os commits (e o check de cada um), e volta no merge. O merge mostra a versão da demanda em que
 * a requisição entrou (1.2; "aberta · DB-290" até alguém fechar). Por padrão, só os merges (e as branches abertas);
 * cada merge abre os commits dela. Clicar numa linha mostra a requisição no painel.
 * O estado de cada versão em cada banco fica na Matriz (aqui, só a contagem).
 */
export function GitTree() {
  const [data, setData] = useState<Tree | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [showCommits, setShowCommits] = useState(false);
  const [search, setSearch] = useState("");
  const [scope, setScope] = useState("");
  const [opened, setOpened] = useState<Set<number>>(new Set());
  const [expanded, setExpanded] = useState<Set<number>>(new Set());
  const [selected, setSelected] = useState<number | null>(null);
  const [page, setPage] = useState(1);
  const reload = () => api.gitTree().then(setData).catch((e) => setError(e.message));
  useEffect(() => { reload(); }, []);

  const branches = useMemo(() => {
    const q = search.trim().toLowerCase();
    const sc = scope.trim().toLowerCase();
    if (!data) return [];
    return data.branches.filter((b) => (!sc || b.scope.includes(sc)) && (!q || [`#${b.request_id}`,
      isMerged(b) ? relOf(b) : "", b.release_jira_key ?? "", b.title, b.requester_login].some((s) => s.toLowerCase().includes(q))));
  }, [data, search, scope]);

  if (error) return <div className="alert bad">{error}</div>;
  if (!data) return <p className="muted">Carregando…</p>;

  const pages = Math.max(1, Math.ceil(branches.length / PER_PAGE));
  const at = Math.min(page, pages);
  const visible = branches.slice((at - 1) * PER_PAGE, at * PER_PAGE);
  const rows = rowsOf(visible, showCommits, opened, expanded);
  const toggle = (id: number) => {
    const next = new Set(opened);
    if (next.has(id)) next.delete(id); else next.add(id);
    setOpened(next);
  };
  const current = visible.find((b) => b.request_id === selected) ?? visible[0];
  const openCount = data.branches.filter((b) => !isMerged(b)).length;

  return (
    <>
      <div className="page-head">
        <div className="row" style={{ flexWrap: "wrap" }}>
          <h1 style={{ margin: 0 }}>Versões</h1>
          <span className="muted">
            última versão fechada <strong className="mono">{data.main_release ?? "—"}</strong>
            {" "}· {openCount} {openCount === 1 ? "branch aberta" : "branches abertas"}
          </span>
          <span className="row" style={{ marginLeft: "auto", gap: 12 }}>
            <label className="row small" style={{ gap: 6 }}>
              <input type="checkbox" checked={showCommits} onChange={(e) => setShowCommits(e.target.checked)} /> mostrar todos os commits
            </label>
            <input aria-label="Filtrar por escopo" className="mono" placeholder="whitelabel ou o cliente" value={scope} onChange={(e) => { setScope(e.target.value); setPage(1); }} />
            <input aria-label="Buscar na árvore" placeholder="Buscar: #17, 1.2, DB-290, autor…" value={search} onChange={(e) => { setSearch(e.target.value); setPage(1); }} />
          </span>
        </div>
      </div>

      <ReleasesPanel onChanged={reload} />

      <div className="tree-layout">
        <section className="panel tree" aria-label="Árvore">
          <div className="tree-row tree-head" aria-hidden="true">
            <span>grafo</span><span>commit</span><span>requisição</span><span>versão · checks</span><span>autor</span><span>quando</span>
          </div>
          {!rows.length && <p className="muted" style={{ padding: 14 }}>{data.branches.length ? "Nada encontrado." : "Nenhum commit ainda."}</p>}
          {rows.map((row) => {
            const b = row.branch;
            const open = !isMerged(b);
            const key = row.kind === "commit" ? `c${row.commit.migration_id}` : `${row.kind}${b.request_id}`;
            const isSel = current?.request_id === b.request_id;
            let sha = "", msg: JSX.Element | string = "", tags: JSX.Element | null = null, author = "", time = "";
            if (row.kind === "merge") {
              sha = short(b.merge_commit_sha);
              msg = <strong>#{b.request_id} {b.title}</strong>;
              tags = <>
                <span className={`badge ${b.release_label ? "brand" : ""}`}>{relOf(b)}</span>
                {!showCommits && (
                  <button type="button" className="linklike" aria-expanded={row.withCommits}
                    onClick={(e) => { e.stopPropagation(); toggle(b.request_id); }}>
                    {row.withCommits ? "▾" : "▸"} {b.commits.length} {b.commits.length === 1 ? "commit" : "commits"}
                  </button>
                )}
                {b.reverts_release_id != null && <span className="badge warn">reverte a {b.reverts_release_label}</span>}
                {b.reverted_by_release && <span className="badge">revertida na {b.reverted_by_release}</span>}
              </>;
              author = "hub (merge)";
              time = when(b.merged_at);
            } else if (row.kind === "commit") {
              sha = short(row.commit.commit_sha);
              msg = open && row.first ? <><strong>#{b.request_id} {b.title}</strong> <span className="muted small">· branch aberta</span></> : `migration: ${b.title}`;
              tags = <>
                <CheckChip c={row.commit} />
                {open && row.first && <StatusBadge status={b.status} />}
              </>;
              author = b.requester_login;
              time = when(row.commit.created_at);
            } else {
              msg = <button type="button" className="linklike small" onClick={(e) => {
                e.stopPropagation();
                setExpanded(new Set(expanded).add(b.request_id));
              }}>+ {row.hidden} {row.hidden === 1 ? "commit" : "commits"}</button>;
            }
            return (
              <div key={key} className={`tree-row ${row.kind} ${isSel ? "sel" : ""}`} onClick={() => setSelected(b.request_id)}
                role="button" tabIndex={0} aria-label={`#${b.request_id} ${b.title}`}
                onKeyDown={(e) => { if (e.key === "Enter") setSelected(b.request_id); }}>
                <Graph row={row} open={open} />
                <span className="mono muted small">{sha}</span>
                <span className="tree-msg">{msg}</span>
                <span className="tree-tags">{tags}</span>
                <span className="muted small ellipsis">{author}</span>
                <span className="mono muted small">{time}</span>
              </div>
            );
          })}
          {branches.length > PER_PAGE && <Pager page={at} perPage={PER_PAGE} total={branches.length} onPage={setPage} />}
        </section>

        {current && <BranchPanel b={current} targets={data.targets} />}
      </div>
    </>
  );
}

function BranchPanel({ b, targets }: { b: GitBranch; targets: TargetDatabase[] }) {
  const merged = isMerged(b);
  const closed = !!b.release_label;
  const failed = b.commits.filter((c) => c.check_status === "failed").length;
  return (
    <aside className="stack" aria-label="Selecionado" style={{ gap: 12 }}>
      <section className="panel stack" style={{ gap: 8 }}>
        <p className="eyebrow">Selecionado</p>
        <div className="row" style={{ gap: 8 }}>
          {merged ? <strong className="mono" style={{ fontSize: 18, color: "var(--accent)" }}>{relOf(b)}</strong> : <StatusBadge status={b.status} />}
          {b.reverted_by_release && <span className="badge">revertida na {b.reverted_by_release}</span>}
        </div>
        <Link to={`/requests/${b.request_id}`}><strong>#{b.request_id} {b.title}</strong></Link>
        <dl className="tree-facts">
          <dt>pedido por</dt><dd>{b.requester_login}</dd>
          <dt>aprovado por</dt><dd>{b.approved_by ?? "—"}</dd>
          {merged && <><dt>merge</dt><dd className="mono">{short(b.merge_commit_sha)} · {when(b.merged_at)}</dd></>}
          <dt>commits</dt><dd>{b.commits.length}{failed ? ` (${failed} reprovado${failed > 1 ? "s" : ""} nos checks)` : ""}</dd>
          <dt>branch</dt><dd className="mono small" style={{ wordBreak: "break-all" }}>{b.branch ?? "—"}</dd>
          <dt>arquivo</dt><dd className="mono small" style={{ wordBreak: "break-all" }}>{b.file_path}</dd>
          <dt>escopo</dt><dd className="mono">{b.scope}</dd>
        </dl>
      </section>
      <section className="panel stack" style={{ gap: 6 }}>
        <p className="eyebrow">Bancos</p>
        {!merged ? <span className="muted small">Ainda não mergeada: não vai para banco nenhum.</span>
          : !closed ? <span className="muted small">Na versão aberta{b.release_jira_key ? ` da ${b.release_jira_key}` : ""}: só vai para os bancos depois que a versão fechar.</span> : (() => {
          const where = targets.filter((t) => appliesTo(b, t));
          const done = where.filter((t) => b.applied_on.includes(t.id)).length;
          return <>
            <span>Aplicada em <strong>{done}</strong> de {where.length} {where.length === 1 ? "banco" : "bancos"} ({describeScope(b.scope)}).</span>
            <Link to="/matrix" className="small">Ver na Matriz →</Link>
          </>;
        })()}
      </section>
      {(b.reverts_release_id != null || b.reverted_by_release) && (
        <section className="panel stack" style={{ gap: 6 }}>
          <p className="eyebrow">Reversão</p>
          {b.reverts_release_id != null && <span>Desfaz para a frente a versão <strong className="mono">{b.reverts_release_label}</strong> inteira.</span>}
          {b.reverted_by_release && <span>A versão foi desfeita para a frente pela <strong className="mono">{b.reverted_by_release}</strong>.</span>}
        </section>
      )}
    </aside>
  );
}
