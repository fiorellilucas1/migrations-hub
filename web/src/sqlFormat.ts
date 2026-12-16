/*
 * Formatador de SQL para leitura, sem biblioteca e focado em migration (os prontos quebram mal ALTER, GRANT e
 * COMMENT). Só troca espaço e quebra de linha entre os pedaços do SQL: texto e comentário saem como entraram, e
 * corpo de função ($$ … $$) só é identado quando é plpgsql escrito numa linha só. O que ele não entende com segurança (aspas ou parêntese sem par, comando do psql,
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

/** Onde quebra o cabeçalho de função/procedure e o de gatilho. */
const ROUTINE_PART = new Set(["RETURNS", "LANGUAGE", "IMMUTABLE", "STABLE", "VOLATILE", "STRICT", "CALLED", "SECURITY", "PARALLEL",
  "COST", "ROWS", "SET", "WINDOW", "SUPPORT", "LEAKPROOF", "NOT"]);
const TRIGGER_PART = new Set(["BEFORE", "AFTER", "INSTEAD", "REFERENCING", "FOR", "WHEN", "EXECUTE"]);

const DOLLAR = /^(\$[^$]*\$)([\s\S]*)\1$/;

/**
 * Identa um corpo plpgsql escrito numa linha só. Com comentário, ou com blocos que não fecham direito, devolve
 * null e o corpo fica como está.
 */
function formatPlpgsql(body: string): string | null {
  const toks = tokenize(body);
  if (!toks?.length || toks.some(isComment)) return null;
  // `inner`: já passou por um WHEN (do CASE ou do EXCEPTION), então o conteúdo fica um nível a mais.
  const stack: { kind: "declare" | "begin" | "if" | "loop" | "case"; base: number; inner: boolean; handlers: boolean }[] = [];
  const lines: string[] = [];
  let line = "";
  let head = "";        // primeira palavra do comando atual
  let depth = 0;
  let cases = 0;        // CASE de expressão ainda aberto
  let done = false;     // o bloco de fora já fechou
  const top = () => stack[stack.length - 1];
  const inside = () => { const t = top(); return t ? t.base + (t.inner ? 2 : 1) : 0; };
  const end = () => { lines.push(line); line = ""; head = ""; };
  const push = (kind: "declare" | "begin" | "if" | "loop" | "case", base: number) =>
    stack.push({ kind, base, inner: false, handlers: false });

  for (let i = 0; i < toks.length; i++) {
    const t = toks[i];
    if (!head) {
      if (done) {
        if (t.text !== ";" || i !== toks.length - 1) return null;
        lines[lines.length - 1] += ";";
        continue;
      }
      let at = inside();
      // Rótulo de bloco ou laço: <<nome>>
      if (t.text === "<" && toks.slice(i, i + 5).map((x) => (x.kind === "word" ? "n" : x.text)).join("") === "<<n>>") {
        lines.push(`${PAD.repeat(at)}<<${toks[i + 2].text}>>`);
        i += 4;
        continue;
      }
      head = t.up;
      if (t.up === "DECLARE") {
        push("declare", at);
        line = PAD.repeat(at) + t.text;
        end();
        continue;
      }
      if (t.up === "BEGIN") {
        if (top()?.kind === "declare") at = stack.pop()!.base;
        push("begin", at);
        line = PAD.repeat(at) + t.text;
        end();
        continue;
      }
      if (!stack.length) return null;
      const b = top();
      if (t.up === "LOOP") {
        line = PAD.repeat(at) + t.text;
        push("loop", at);
        end();
        continue;
      }
      if (t.up === "EXCEPTION" && b.kind !== "declare") {
        if (b.kind !== "begin" || b.handlers) return null;
        b.handlers = true;
        line = PAD.repeat(b.base) + t.text;
        end();
        continue;
      }
      if (t.up === "ELSE") {
        if (b.kind !== "if" && b.kind !== "case") return null;
        line = PAD.repeat(b.kind === "case" ? b.base + 1 : b.base) + t.text;
        end();
        continue;
      }
      if (t.up === "ELSIF" || t.up === "ELSEIF") {
        if (b.kind !== "if") return null;
        at = b.base;
      } else if (t.up === "WHEN") {
        if (b.kind !== "case" && !b.handlers) return null;
        b.inner = true;
        at = b.base + 1;
      } else if (t.up === "END") {
        const what = { if: "IF", loop: "LOOP", case: "CASE", begin: "", declare: null }[b.kind];
        if (what === null || (what && toks[i + 1]?.up !== what)) return null;
        stack.pop();
        at = b.base;
        done = !stack.length;
      }
      line = PAD.repeat(at) + t.text;
      if (done && i === toks.length - 1) end();
      continue;
    }

    if (head === "CASE" && t.up === "WHEN" && !depth && !cases) {
      push("case", inside());
      end();
      i--;   // o WHEN começa a linha seguinte
      continue;
    }
    if (t.text !== ";" && t.text !== "," && (t.ws || toks[i - 1].text === ",")) line += " ";
    line += t.text;
    if (t.text === "(") depth++;
    else if (t.text === ")") { if (--depth < 0) return null; }
    else if (depth) continue;
    else if (t.text === ";") {
      if (cases) return null;
      end();
    } else if (head === "END") continue;
    else if (t.up === "CASE") cases++;
    else if (t.up === "END" && cases) cases--;
    else if (cases) continue;
    else if (t.up === "THEN" && ["IF", "ELSIF", "ELSEIF", "WHEN"].includes(head)) {
      if (head === "IF") push("if", inside());
      end();
    } else if (t.up === "LOOP" && ["FOR", "FOREACH", "WHILE"].includes(head)) {
      push("loop", inside());
      end();
    }
  }
  if (line) { if (!done) return null; end(); }
  return stack.length || !done ? null : "\n" + lines.join("\n") + "\n";
}

/** Troca o corpo $$ … $$ de função, procedure ou DO em plpgsql pelo mesmo corpo identado. */
function withBody(toks: Tok[]): Tok[] {
  const lang = toks.findIndex((t) => t.up === "LANGUAGE");
  const name = lang < 0 ? (toks[0].up === "DO" ? "plpgsql" : "") : (toks[lang + 1]?.text ?? "").replace(/['"]/g, "").toLowerCase();
  if (name !== "plpgsql") return toks;
  return toks.map((t) => {
    const m = t.kind === "str" ? DOLLAR.exec(t.text) : null;
    if (!m || m[2].trim().includes("\n")) return t;
    const body = formatPlpgsql(m[2]);
    if (body === null) return t;
    const text = m[1] + body + m[1];
    return { ...t, text, up: text };
  });
}

/** Formata um comando (sem os comentários que vinham antes dele). */
function formatStatement(original: Tok[]): string {
  const first = original.filter((t) => !isComment(t)).slice(0, 5).map((t) => t.up);
  const isRoutine = first[0] === "CREATE" && first.slice(1, 4).some((w) => w === "FUNCTION" || w === "PROCEDURE");
  const isTrigger = first[0] === "CREATE" && first.slice(1, 5).includes("TRIGGER") && !first.includes("EVENT");
  const toks = isRoutine || first[0] === "DO" ? withBody(original) : original;
  // Corpo em várias linhas com o cabeçalho numa só também é escolha de quem escreveu.
  const ownBody = isRoutine && original.some((t) => t.kind === "str" && t.text.includes("\n"));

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
  if (multiline && !isTable && !isAlter && !isIndex || ownBody) return verbatim(toks);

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

  const triggerName = toks.findIndex((t) => t.up === "TRIGGER") + 1;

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
      else if (isRoutine && top && listDone && t.up === "AS" && toks[i + 1]?.kind === "str") brk = "";
      else if (isRoutine && top && listDone && prev.kind !== "str" && prev.up !== "NOT" && ROUTINE_PART.has(t.up)) brk = PAD;
      else if (isTrigger && top && i > triggerName && TRIGGER_PART.has(t.up)) brk = PAD;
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
      if (depth === 0 && (list || isRoutine)) { list = false; listDone = true; }
    } else if (["AS", "PARTITION", "USING"].includes(t.up) && depth === 0) seenAs = true;
    prev = t;
  });
  return out;
}

/** O comando como veio, só sem espaço sobrando no começo. */
const verbatim = (toks: Tok[]) => toks.map((t, i) => (i ? t.ws : "") + t.text).join("");

/** Os mesmos pedaços, na mesma ordem. Num corpo $$ … $$ que mudou, vale para os pedaços de dentro. */
function sameTokens(a: Tok[], b: Tok[], nested = false): boolean {
  return a.length === b.length && a.every((t, i) => {
    if (t.text === b[i].text) return true;
    const x = DOLLAR.exec(t.text), y = DOLLAR.exec(b[i].text);
    if (nested || !x || !y || x[1] !== y[1]) return false;
    const inA = tokenize(x[2]), inB = tokenize(y[2]);
    return !!inA && !!inB && sameTokens(inA, inB, true);
  });
}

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
  return check && sameTokens(check, toks) ? out : sql;
}
