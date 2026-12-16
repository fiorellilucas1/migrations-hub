/*
 * Formatador de SQL para leitura, sem biblioteca e focado em migration (os prontos quebram mal ALTER, GRANT e
 * COMMENT). Só troca espaço e quebra de linha entre os pedaços do SQL: texto, comentário e corpo de função
 * ($$ … $$) saem como entraram. O que ele não entende com segurança (aspas ou parêntese sem par, comando do psql,
 * BEGIN ATOMIC) volta igual.
 */

type Kind = "word" | "str" | "line-com" | "block-com" | "punct";
/** `ws` é o espaço que vinha antes do pedaço. */
interface Tok { kind: Kind; text: string; up: string; ws: string }

const PAD = "  ";
const LONG = 100;

/** Fim do trecho que começa em `i`, ou -1 se ele não fecha. */
function endOfQuoted(sql: string, i: number, quote: string, backslash: boolean): number {
  for (let j = i + 1; j < sql.length; j++) {
    if (backslash && sql[j] === "\\") j++;
    else if (sql[j] === quote) {
      if (sql[j + 1] !== quote) return j + 1;
      j++;
    }
  }
  return -1;
}

function endOfBlockComment(sql: string, i: number): number {
  let depth = 0;
  for (let j = i; j < sql.length - 1; j++) {
    const two = sql.slice(j, j + 2);
    if (two === "/*") { depth++; j++; }
    else if (two === "*/") { j++; if (--depth === 0) return j + 1; }
  }
  return -1;
}

function tokenize(sql: string): Tok[] | null {
  const out: Tok[] = [];
  let i = 0;
  while (i < sql.length) {
    const start = i;
    while (i < sql.length && /\s/.test(sql[i])) i++;
    const ws = sql.slice(start, i);
    if (i >= sql.length) break;
    const c = sql[i];
    let end: number;
    let kind: Kind;
    const dollar = c === "$" ? /^\$(?:[A-Za-z_\u0080-￿][\w\u0080-￿]*)?\$/.exec(sql.slice(i, i + 70)) : null;
    if (sql.startsWith("--", i)) {
      kind = "line-com";
      end = sql.indexOf("\n", i);
      if (end < 0) end = sql.length;
    } else if (sql.startsWith("/*", i)) {
      kind = "block-com";
      end = endOfBlockComment(sql, i);
    } else if (c === "'" || c === '"') {
      kind = c === "'" ? "str" : "word";
      end = endOfQuoted(sql, i, c, false);
    } else if (/[eE]/.test(c) && sql[i + 1] === "'") {
      kind = "str";
      end = endOfQuoted(sql, i + 1, "'", true);
    } else if (dollar) {
      kind = "str";
      const close = sql.indexOf(dollar[0], i + dollar[0].length);
      end = close < 0 ? -1 : close + dollar[0].length;
    } else if (/[\w\u0080-￿]/.test(c)) {
      kind = "word";
      end = i + 1;
      while (end < sql.length && /[\w$\u0080-￿]/.test(sql[end])) end++;
    } else if (c === "\\") {
      return null;
    } else {
      kind = "punct";
      end = i + 1;
    }
    if (end < 0) return null;
    const text = sql.slice(i, end);
    out.push({ kind, text, up: kind === "word" ? text.toUpperCase() : text, ws });
    i = end;
  }
  return out;
}

const isComment = (t: Tok) => t.kind === "line-com" || t.kind === "block-com";

/** Começos de ação do ALTER TABLE, e as cláusulas de uma consulta que ganham linha própria. */
const ALTER_ACTION = new Set(["ADD", "ALTER", "DROP", "RENAME", "SET", "RESET", "VALIDATE", "OWNER", "ENABLE", "DISABLE",
  "FORCE", "NO", "ATTACH", "DETACH", "INHERIT", "CLUSTER", "REPLICA"]);
const CLAUSE = new Set(["SELECT", "FROM", "WHERE", "GROUP", "ORDER", "HAVING", "LIMIT", "OFFSET", "UNION", "INTERSECT", "EXCEPT",
  "VALUES", "SET", "RETURNING"]);
const JOIN_START = new Set(["JOIN", "LEFT", "RIGHT", "FULL", "INNER", "CROSS", "NATURAL"]);
const JOIN_BEFORE = new Set(["LEFT", "RIGHT", "FULL", "INNER", "CROSS", "NATURAL", "OUTER"]);

/** Formata um comando (sem os comentários que vinham antes dele). */
function formatStatement(toks: Tok[]): string {
  const code = toks.filter((t) => !isComment(t));
  const words = code.slice(0, 8).map((t) => t.up);
  const flat = code.reduce((n, t) => n + t.text.length + (t.ws ? 1 : 0), 0);
  const multiline = toks.slice(1).some((t) => t.ws.includes("\n"));

  const isTable = words[0] === "CREATE" && words.slice(1, 4).includes("TABLE");
  const isAlter = words[0] === "ALTER" && (words[1] === "TABLE" || words[1] === "FOREIGN" && words[2] === "TABLE");
  const isIndex = words[0] === "CREATE" && words.slice(1, 3).includes("INDEX");
  const isQuery = ["SELECT", "INSERT", "UPDATE", "DELETE", "WITH"].includes(words[0])
    || words[0] === "CREATE" && words.slice(1, 5).includes("VIEW");
  // Consulta, função, gatilho: quem escreveu em várias linhas já escolheu como quebrar.
  if (multiline && !isTable && !isAlter && !isIndex) return verbatim(toks);

  // ALTER TABLE [IF EXISTS] [ONLY] esquema.tabela [*]: a primeira ação vem logo depois do nome.
  let action = -1;
  if (isAlter) {
    let k = toks.findIndex((t) => t.up === "TABLE") + 1;
    while (k < toks.length && (["IF", "EXISTS", "ONLY"].includes(toks[k].up) || isComment(toks[k]))) k++;
    k++;
    while (toks[k]?.text === "." && k < toks.length) k += 2;
    if (toks[k]?.text === "*") k++;
    if (toks[k] && ALTER_ACTION.has(toks[k].up)) action = k;
  }

  let out = "";
  let depth = 0;
  let list = false;       // dentro da lista de colunas do CREATE TABLE
  let listDone = false;
  let seenAs = false;
  let between = false;
  let prev: Tok | null = null;
  const nl = (pad: string) => { out = out.replace(/[ \t]+$/, "") + "\n" + pad; };

  toks.forEach((t, i) => {
    let brk: string | null = null;   // recuo da quebra antes deste pedaço
    const top = depth === 0;
    if (prev) {
      if (list && depth === 1 && t.text === ")") brk = "";
      else if (list && depth === 1 && (prev.text === "," || prev.text === "(") && !isComment(t)) brk = PAD;
      else if (list && isComment(t) && t.ws.includes("\n")) brk = PAD;
      else if (i === action) brk = PAD;
      else if (action >= 0 && top && prev.text === ",") brk = PAD;
      else if (isIndex && top && flat > LONG && (t.up === "ON" || t.up === "WHERE")) brk = PAD;
      else if (isQuery && top && flat > 60) {
        if (CLAUSE.has(t.up) && !(prev.up === "DISTINCT" && t.up === "FROM") && !(t.up === "SET" && prev.up === "UPDATE")) brk = "";
        else if (t.up === "ON" && toks[i + 1]?.up === "CONFLICT") brk = "";
        else if (JOIN_START.has(t.up) && !JOIN_BEFORE.has(prev.up) && toks[i + 1]?.text !== "(") brk = PAD;
        else if ((t.up === "AND" && !between) || t.up === "OR" && prev.up !== "CREATE") brk = PAD;
      }
    }
    if (t.up === "BETWEEN") between = true;
    else if (t.up === "AND") between = false;

    if (prev) {
      if (prev.kind === "line-com") nl(brk ?? PAD);
      else if (brk !== null) nl(brk);
      // Dois textos em linhas separadas viram um só no Postgres; na mesma linha é erro. A quebra fica.
      else if (prev.kind === "str" && t.kind === "str" && t.ws.includes("\n")) nl(PAD);
      else if (t.ws && t.text !== ";" && t.text !== ",") out += " ";
      else if (prev.text === "," && !t.ws) out += " ";
    }
    out += t.text;

    if (t.text === "(") {
      if (isTable && depth === 0 && !listDone && !seenAs) list = true;
      depth++;
    } else if (t.text === ")") {
      depth--;
      if (list && depth === 0) { list = false; listDone = true; }
    } else if (["AS", "PARTITION", "USING"].includes(t.up) && depth === 0) seenAs = true;
    prev = t;
  });
  return out;
}

/** O comando como veio, só sem espaço sobrando no começo. */
const verbatim = (toks: Tok[]) => toks.map((t, i) => (i ? t.ws : "") + t.text).join("");

const squeeze = (toks: Tok[]) => toks.map((t) => t.text).join("\u0000");

export function formatSql(sql: string): string {
  const toks = tokenize(sql);
  if (!toks?.length) return sql;
  let depth = 0;
  for (let i = 0; i < toks.length; i++) {
    if (toks[i].text === "(") depth++;
    else if (toks[i].text === ")" && --depth < 0) return sql;
    if (toks[i].up === "ATOMIC" && toks[i - 1]?.up === "BEGIN") return sql;
  }
  if (depth) return sql;

  const parts: { text: string; gap: string }[] = [];
  let stmt: Tok[] = [];
  const flush = () => {
    if (stmt.length) parts.push({ text: formatStatement(stmt), gap: stmt[0].ws });
    stmt = [];
  };
  for (const t of toks) {
    const last = parts[parts.length - 1];
    if (!stmt.length && isComment(t)) {
      // Comentário na mesma linha do comando que acabou continua nela.
      if (last && !t.ws.includes("\n")) last.text += (t.ws ? " " : "") + t.text;
      else parts.push({ text: t.text, gap: t.ws });
      continue;
    }
    stmt.push(t);
    if (t.text === ";") flush();
  }
  flush();

  const out = parts.reduce((acc, p, i) => {
    if (!i) return p.text;
    const before = parts[i - 1].text;
    // Linha em branco onde já havia uma e em volta de comando que ocupa mais de uma linha.
    const comment = /^(--|\/\*)/.test(before);
    const blank = /\n\s*\n/.test(p.gap) || !comment && (before.includes("\n") || p.text.includes("\n"));
    return acc + (blank ? "\n\n" : "\n") + p.text;
  }, "");

  // Trava: os pedaços têm de ser os mesmos, na mesma ordem. Se não forem, mostra o original.
  const check = tokenize(out);
  return check && squeeze(check) === squeeze(toks) ? out : sql;
}
