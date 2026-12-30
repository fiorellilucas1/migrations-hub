import { nameOf, shortType, type DiagramTable, type Model, type Relation } from "./model";

/**
 * Onde cada coisa fica no diagrama. Função pura, sem DOM: o foco numa tabela e o mapa de um schema (o mapa de pontos está em cloud.ts).
 * Ninguém arruma nada à mão: as posições saem das FKs, e o mesmo schema dá sempre o mesmo desenho.
 */
export const HEAD = 34, ROW = 22;
const STEP = 13;        // entre duas setas paralelas
const LANE = 20;        // corredor livre na altura da PK
/** `gap`: entre dois cartões empilhados. `gutter`: entre duas colunas de cartões. O schema inteiro tem um pouco mais de folga que o foco. */
type Room = { gap: number; gutter: number };
const TIGHT: Room = { gap: 24, gutter: 46 }, WIDE: Room = { gap: 28, gutter: 54 };
const MAX_ROWS = 18;    // linhas do cartão em foco antes do "+ N colunas"

/** `to`: a FK aponta para uma tabela sem seta à vista; o cartão escreve o nome dela no lugar do tipo. */
export type Row = { name: string; type: string; key: string; linked: boolean; self?: boolean; found?: boolean; to?: string };
export type Card = { id: string; name: string; schema: string; role: "focus" | "neighbor" | "free"; rows: Row[]; hidden: number;
  open: boolean; keyWidth: number; x: number; y: number; w: number; h: number; away?: Away };
/** Coluna FK → a tabela que ela referencia, quando a seta não fica à vista. */
export type Away = Map<string, string>;
export type Point = [number, number];
export type Arrow = { relation: Relation; points: Point[] };
export type Box = { x: number; y: number; x2: number; y2: number };

const offsetOf = (c: Card, column: string) => HEAD + ROW * Math.max(0, c.rows.findIndex((r) => r.name === column)) + ROW / 2;
export const rowY = (c: Card, column: string) => c.y + offsetOf(c, column);
export const boundsOf = (cards: Card[], margin: number): Box => ({
  x: Math.min(...cards.map((c) => c.x)) - margin, y: Math.min(...cards.map((c) => c.y)) - margin,
  x2: Math.max(...cards.map((c) => c.x + c.w)) + margin, y2: Math.max(...cards.map((c) => c.y + c.h)) + margin });

// --- cartões ---------------------------------------------------------------

const pkOf = (t: DiagramTable) => t.columns.filter((c) => c.pk).map((c) => c.name);

function makeRow(t: DiagramTable, name: string, linked: boolean): Row {
  const c = t.columns.find((x) => x.name === name);
  if (!c) return { name, type: "?", key: "FK", linked };
  return { name, type: shortType(c.type), key: [c.pk && "PK", c.fk && "FK"].filter(Boolean).join(" "), linked };
}

function makeCard(t: DiagramTable, rows: Row[], role: Card["role"]): Card {
  const hidden = Math.max(0, t.columns.length - rows.length);
  const longest = (size: (r: Row) => number) => Math.max(0, ...rows.map(size));
  const keyWidth = longest((r) => r.key.length) > 2 ? 46 : 28;
  const w = Math.ceil(Math.max(200, t.name.length * 8 + 40 + t.schema.length * 7,
    12 + keyWidth + longest((r) => r.name.length + (r.self ? 2 : 0)) * 7.25 + 18 + longest((r) => r.type.length) * 6.7 + 12));
  return { id: t.id, name: t.name, schema: t.schema, role, rows, hidden, open: false, keyWidth, x: 0, y: 0, w,
    h: HEAD + ROW * rows.length + (hidden ? ROW : 0) + 5 };
}

/** As colunas FK na ordem do cartão: juntas por tabela referenciada, para as setas não se cruzarem. */
function fkColumns(t: DiagramTable, relations: Relation[], weight: (r: Relation) => number = () => 0): string[] {
  const pk = pkOf(t), groups = new Map<string, string[]>();
  const position = (c: string) => { const i = t.columns.findIndex((x) => x.name === c); return i < 0 ? 999 : i; };
  for (const r of [...relations].sort((a, b) => weight(a) - weight(b) || position(a.column) - position(b.column))) {
    groups.set(r.to, [...(groups.get(r.to) ?? []), r.column]);
  }
  const hasPk = (g: string[]) => (g.some((c) => pk.includes(c)) ? 1 : 0);
  return [...new Set([...groups.values()].sort((a, b) => hasPk(b) - hasPk(a)).flat())].filter((c) => !pk.includes(c));
}

const selfColumns = (m: Model, id: string) => new Set(m.out(id).filter((r) => r.to === id).flatMap((r) => r.fromColumns));

/** O cartão do centro: PK e FKs sempre; as outras colunas até o limite (ou todas, com `full`). */
function focusCard(m: Model, id: string, full: boolean): Card {
  const t = m.tables.get(id)!, out = m.out(id), refs = m.into(id).map((r) => r.ref), self = selfColumns(m, id);
  const linked = new Set([...out.map((r) => r.column), ...refs]);
  const first = [...new Set([...pkOf(t), ...refs, ...fkColumns(t, out), ...t.columns.filter((c) => c.fk).map((c) => c.name)])];
  const rest = t.columns.map((c) => c.name).filter((c) => !first.includes(c));
  const names = [...first, ...(full ? rest : rest.slice(0, Math.max(0, MAX_ROWS - first.length)))];
  return makeCard(t, names.map((c) => ({ ...makeRow(t, c, linked.has(c)), self: self.has(c) })), "focus");
}

/** Uma vizinha do foco: só a PK, a coluna referenciada e as FKs que têm seta. */
function neighborCard(m: Model, id: string, refs: string[], fks: Relation[], weight?: (r: Relation) => number): Card {
  const t = m.tables.get(id)!, linked = new Set([...refs, ...fks.map((r) => r.column)]);
  const names = [...new Set([...pkOf(t), ...refs, ...fkColumns(t, fks, weight)])];
  return makeCard(t, names.map((c) => makeRow(t, c, linked.has(c))), "neighbor");
}

/** Um cartão do schema inteiro: PK, colunas referenciadas e FKs. `found`: a coluna achada na busca, que aparece também. */
export function freeCard(m: Model, id: string, { full = false, found = null, away }: { full?: boolean; found?: string | null; away?: Away } = {}): Card {
  const t = m.tables.get(id)!, out = m.out(id), refs = m.into(id).map((r) => r.ref), self = selfColumns(m, id);
  const linked = new Set([...out.map((r) => r.column), ...refs]);
  const names = [...new Set([...pkOf(t), ...refs, ...fkColumns(t, out), ...(found ? [found] : []), ...(full ? t.columns.map((c) => c.name) : [])])];
  const card = makeCard(t, names.map((c) => {
    const row = { ...makeRow(t, c, linked.has(c)), self: self.has(c), found: c === found }, to = away?.get(c);
    return to ? { ...row, to, type: `→ ${to.startsWith(`${t.schema}.`) ? nameOf(to) : to}` } : row;
  }), "free");
  return { ...card, away, open: full, h: card.h + (full ? ROW : 0) };
}

/** A curva da linha da FK até a linha referenciada, saindo pelo lado mais perto. Serve para cartões em qualquer posição. */
export function freeCurve(a: Card, b: Card, r: Relation) {
  const y1 = rowY(a, r.column), y2 = rowY(b, r.ref);
  let from: 1 | -1, to: 1 | -1;
  if (b.x > a.x + a.w + 16) { from = 1; to = -1; }
  else if (b.x + b.w + 16 < a.x) { from = -1; to = 1; }
  else from = to = Math.abs(a.x + a.w - b.x - b.w) <= Math.abs(a.x - b.x) ? 1 : -1;
  const x1 = from > 0 ? a.x + a.w : a.x, x2 = to > 0 ? b.x + b.w : b.x;
  const bend = Math.max(42, Math.min(170, Math.abs(x2 - x1) / 2));
  return { x1, y1, x2, y2, side: to, d: `M${x1} ${y1}C${x1 + from * bend} ${y1} ${x2 + to * (bend + 9)} ${y2} ${x2 + to * 9} ${y2}` };
}

// --- foco numa tabela ------------------------------------------------------
// Cada lado é montado em coordenadas próprias: u = distância até a tabela de origem, y = relativo ao topo dela. No fim,
// o lado esquerdo é o espelho do direito.

/** Uma vizinha com o que vier depois dela (2º nível). `above` e `below`: quanto ela ocupa a partir do topo do cartão. */
type Block = { card: Card; relations: Relation[]; sub: Side | null; above: number; below: number; width: number; gap: number };
type Side = { cards: { card: Card; u: number; y: number }[]; arrows: { relation: Relation; points: Point[] }[]; width: number };
/** As setas que dividem um tronco num canal: os y do lado da origem (`near`) e do outro (`far`). */
type Net = { near: number[]; far: number[]; top: number; bottom: number; u: number };

const emptySide = (): Side => ({ cards: [], arrows: [], width: 0 });
const heightOf = (b: Block) => b.above + b.below + b.gap;
const total = (blocks: Block[]) => blocks.reduce((n, b) => n + heightOf(b), 0);
const straighten = (p: Point[]): Point[] => (p.length === 4 && p[0][1] === p[3][1] ? [p[0], p[3]] : p);

function makeBlock(card: Card, relations: Relation[], sub: Side | null, gap = TIGHT.gap): Block {
  const cards = sub?.cards ?? [];
  return { card, relations, sub, gap, above: Math.max(0, ...cards.map((c) => -c.y)),
    below: Math.max(card.h, ...cards.map((c) => c.y + c.card.h)), width: card.w + (sub?.width ?? 0) };
}

/** Empilha os blocos o mais perto possível do y desejado de cada um, sem sobrepor e sem trocar a ordem. */
function stack(blocks: Block[], wanted: number[], min = -Infinity): number[] {
  const groups: { sum: number; n: number }[] = [];
  let before = 0;
  blocks.forEach((b, i) => {
    groups.push({ sum: wanted[i] - b.above - before, n: 1 });
    before += heightOf(b);
    while (groups.length > 1) {
      const last = groups[groups.length - 1], prev = groups[groups.length - 2];
      if (prev.sum / prev.n <= last.sum / last.n) break;
      prev.sum += last.sum; prev.n += last.n; groups.pop();
    }
  });
  const tops: number[] = [];
  let base = 0, free = min, i = 0;
  for (const g of groups) for (let k = 0; k < g.n; k++, i++) {
    const b = blocks[i], top = Math.max(g.sum / g.n + base, free);
    tops.push(Math.round(top + b.above));
    free = top + heightOf(b);
    base += heightOf(b);
  }
  return tops;
}

/**
 * Escolhe a ordem dos troncos verticais de um canal e devolve a largura dele. Para cada par, compara quantos cruzamentos
 * cada ordem causaria; o primeiro tronco é o mais perto da origem.
 */
function assignLanes(nets: Net[]): number {
  const n = nets.length, inside = (y: number, net: Net) => y > net.top && y < net.bottom;
  for (const net of nets) { net.top = Math.min(...net.near, ...net.far); net.bottom = Math.max(...net.near, ...net.far); }
  const cost = (a: Net, b: Net) =>
    b.near.reduce((sum, y) => sum + (inside(y, a) ? 1 : 0) + a.far.filter((z) => Math.abs(z - y) < 4).length, 0)
    + a.far.reduce((sum, y) => sum + (inside(y, b) ? 1 : 0), 0);
  const after: number[][] = nets.map(() => []), waits: number[] = nets.map(() => 0);
  for (let i = 0; i < n; i++) for (let j = i + 1; j < n; j++) {
    const d = cost(nets[i], nets[j]) - cost(nets[j], nets[i]);
    if (d < 0) { after[i].push(j); waits[j]++; } else if (d > 0) { after[j].push(i); waits[i]++; }
  }
  const width = Math.max(84, 56 + (n - 1) * STEP), margin = (width - (n - 1) * STEP) / 2;
  const left = new Set(nets.keys());
  for (let lane = 0; left.size; lane++) {
    const next = [...left].reduce((best, i) => (waits[i] < waits[best] ? i : best));
    left.delete(next);
    nets[next].u = Math.round(margin + lane * STEP);
    for (const j of after[next]) waits[j]--;
  }
  return width;
}

function place(side: Side, b: Block, u: number, y: number) {
  side.cards.push({ card: b.card, u, y });
  if (!b.sub) return;
  const du = u + b.card.w;
  for (const c of b.sub.cards) side.cards.push({ card: c.card, u: c.u + du, y: c.y + y });
  for (const a of b.sub.arrows) side.arrows.push({ ...a, points: a.points.map(([pu, py]): Point => [pu + du, py + y]) });
}

/** As tabelas que a origem referencia: uma coluna, com um tronco por seta. `under`: ficam abaixo deste y. */
function parentsSide(origin: Card, blocks: Block[], { under = null, dy = 0 }: { under?: number | null; dy?: number } = {}): Side {
  const side = emptySide();
  if (!blocks.length) return side;
  const tops = stack(blocks, blocks.map((b) => offsetOf(origin, b.relations[0].column) - offsetOf(b.card, b.relations[0].ref)),
    under === null ? undefined : under + LANE);
  const nets = blocks.flatMap((b, i) => b.relations.map((relation) => ({ relation, top: 0, bottom: 0, u: 0,
    near: [offsetOf(origin, relation.column) + dy], far: [tops[i] + offsetOf(b.card, relation.ref)] })));
  const width = assignLanes(nets);
  blocks.forEach((b, i) => place(side, b, width, tops[i]));
  for (const { relation, near: [a], far: [z], u } of nets) side.arrows.push({ relation, points: straighten([[0, a], [u, a], [u, z], [width, z]]) });
  side.width = width + Math.max(...blocks.map((b) => b.width));
  return side;
}

/**
 * As tabelas que apontam para a origem: em `columns` colunas, cada uma com seu tronco, ligadas por um corredor livre na altura
 * da PK. `others`: as que apontam para uma segunda coluna da origem; ficam abaixo. `over`: tudo acima do corredor.
 */
function childrenSide(origin: Card, blocks: Block[],
  { columns = 1, over = false, others = [], dy = 0, gutter = TIGHT.gutter }: { columns?: number; over?: boolean; others?: Block[]; dy?: number; gutter?: number } = {}): Side {
  const side = emptySide();
  if (!blocks.length && !others.length) return side;
  const y0 = Math.min(...[...blocks, ...others].flatMap((b) => b.relations.map((r) => offsetOf(origin, r.ref)))) + dy;
  const allOver = over || others.length > 0;
  const cols: Block[][] = [[]], goal = total(blocks) / columns;
  let filled = 0;
  for (const b of blocks) {
    if (cols.length < columns && filled && filled + heightOf(b) / 2 > goal) { cols.push([]); filled = 0; }
    cols[cols.length - 1].push(b); filled += heightOf(b);
  }
  const tops = cols.map((list) => {
    if (cols.length === 1 && !allOver) return stack(list, list.map((b) => y0 - offsetOf(b.card, b.relations[0].column)));
    const half = allOver ? Infinity : total(list) / 2, out: number[] = [];
    let split = 0, sum = 0;
    while (split < list.length && sum + heightOf(list[split]) / 2 <= half) sum += heightOf(list[split++]);
    let y = y0 - LANE;
    for (let i = split - 1; i >= 0; i--) { y -= list[i].below; out[i] = y; y -= list[i].above + list[i].gap; }
    y = y0 + LANE;
    for (let i = split; i < list.length; i++) { y += list[i].above; out[i] = y; y += list[i].below + list[i].gap; }
    return out;
  });
  let free = y0 + LANE;
  const otherTops = others.map((b) => { const y = free + b.above; free = y + b.below + b.gap; return y; });

  // O canal junto da origem: um tronco por coluna referenciada.
  const nets = new Map<number, Net & { items: { relation: Relation; y: number }[] }>();
  const join = (b: Block, top: number) => {
    for (const relation of b.relations) {
      const key = offsetOf(origin, relation.ref) + dy, y = top + offsetOf(b.card, relation.column);
      const net = nets.get(key) ?? { near: [key], far: [], top: 0, bottom: 0, u: 0, items: [] };
      net.far.push(y); net.items.push({ relation, y }); nets.set(key, net);
    }
  };
  cols[0].forEach((b, i) => join(b, tops[0][i]));
  others.forEach((b, i) => join(b, otherTops[i]));
  const width = assignLanes([...nets.values()]);
  for (const [y, net] of nets) for (const item of net.items) {
    side.arrows.push({ relation: item.relation, points: straighten([[width, item.y], [net.u, item.y], [net.u, y], [0, y]]) });
  }
  others.forEach((b, i) => place(side, b, width, otherTops[i]));
  let u = width;
  cols.forEach((list, c) => {
    if (c) u += gutter;
    list.forEach((b, i) => {
      place(side, b, u, tops[c][i]);
      if (c) for (const relation of b.relations) {
        const y = tops[c][i] + offsetOf(b.card, relation.column), trunk = u - gutter / 2;
        side.arrows.push({ relation, points: [[u, y], [trunk, y], [trunk, y0], [0, y0]] });
      }
    });
    u += Math.max(0, ...list.map((b) => b.width), ...(c ? [] : others.map((b) => b.width)));
  });
  side.width = u;
  return side;
}

const rowOf = (c: Card, column: string) => c.rows.findIndex((r) => r.name === column);
const parentRow = (b: Block, o: Card) => Math.min(...b.relations.map((r) => rowOf(o, r.column)));
const childRow = (b: Block, o: Card) => b.relations.reduce((n, r) => n + rowOf(o, r.ref), 0) / b.relations.length;
/** Na ordem das linhas do cartão `o`, para as setas não se cruzarem; as do mesmo schema antes das de `home` para fora. */
const sorted = (blocks: Block[], o: Card, key: (b: Block, o: Card) => number, home: string) => {
  const foreign = (b: Block) => (b.card.schema === home ? 0 : 1);
  return blocks.sort((a, b) => key(a, o) - key(b, o) || (b.sub ? 1 : 0) - (a.sub ? 1 : 0) || foreign(a) - foreign(b) || (a.card.id < b.card.id ? -1 : 1));
};
/** Quem aponta para a primeira coluna referenciada e quem aponta para as demais. */
function splitByRef(blocks: Block[], o: Card): [Block[], Block[]] {
  if (!blocks.length) return [[], []];
  const first = Math.min(...blocks.flatMap((b) => b.relations.map((r) => rowOf(o, r.ref))));
  const main = (b: Block) => b.relations.every((r) => rowOf(o, r.ref) === first);
  return [blocks.filter(main), blocks.filter((b) => !main(b))];
}

export type FocusLayout = { cards: Card[]; arrows: Arrow[]; focus: Card };

/** A tabela no centro; à esquerda quem ela referencia, à direita quem aponta para ela. Um lado muito maior divide com o outro. */
export function layoutFocus(m: Model, id: string, { levels = 1, full = false, ratio = 1.9 } = {}): FocusLayout {
  const focus = focusCard(m, id, full);
  const groupBy = (relations: Relation[], end: "from" | "to") => {
    const g = new Map<string, Relation[]>();
    for (const r of relations) g.set(r[end], [...(g.get(r[end]) ?? []), r]);
    return [...g];
  };
  // `skip`: a tabela de onde se veio, que não volta no 2º nível.
  const outOf = (v: string, skip?: string) => m.out(v).filter((r) => r.to !== v && r.to !== skip);
  const intoOf = (v: string, skip?: string) => m.into(v).filter((r) => r.from !== v && r.from !== skip);
  const parents = (o: Card, deep: boolean, skip?: string): Block[] => sorted(groupBy(outOf(o.id, skip), "to").map(([v, relations]) => {
    const next = deep ? outOf(v, o.id) : [], card = neighborCard(m, v, relations.map((r) => r.ref), next);
    return makeBlock(card, relations, next.length ? parentsSide(card, parents(card, false, o.id)) : null);
  }), o, parentRow, focus.schema);
  const children = (o: Card, deep: boolean, skip?: string): Block[] => sorted(groupBy(intoOf(o.id, skip), "from").map(([v, relations]) => {
    const next = deep ? intoOf(v, o.id) : [], card = neighborCard(m, v, next.map((r) => r.ref), relations, (r) => rowOf(o, r.ref));
    if (!next.length) return makeBlock(card, relations, null);
    const [main, others] = splitByRef(children(card, false, o.id), card);
    return makeBlock(card, relations, childrenSide(card, main, { columns: Math.max(1, Math.round(Math.sqrt(main.length / 3.5))), others }));
  }), o, childRow, focus.schema);

  return arrange(focus, parents(focus, levels === 2), children(focus, levels === 2), ratio, TIGHT);
}

/** Põe os blocos em volta do cartão do centro: `up` são as tabelas que ele referencia, `into` as que apontam para ele. */
function arrange(focus: Card, up: Block[], into: Block[], ratio: number, { gutter }: Room): FocusLayout {
  const [down, others] = splitByRef(into, focus);
  const refRow = down.length ? rowOf(focus, down[0].relations[0].ref) : -1, fkAboveRef = up.some((b) => parentRow(b, focus) < refRow);
  const divide = (blocks: Block[], goal: number): [Block[], Block[]] => {
    const a: Block[] = [], b: Block[] = [];
    let sum = 0;
    for (const x of blocks) if (sum + (x.above + x.below) / 2 < goal) { a.push(x); sum += heightOf(x); } else b.push(x);
    return [a, b];
  };
  let upLeft = up, upRight: Block[] = [], downLeft: Block[] = [], downRight = down;
  const upHeight = total(up), downHeight = total(down) + total(others), half = (upHeight + downHeight) / 2;
  if (downHeight > upHeight * 1.4 && down.length > 2 && !(up.length && fkAboveRef)) [downRight, downLeft] = divide(down, half - total(others));
  else if (upHeight > downHeight * 1.4 && up.length > 3 && !others.length && !(down.length && fkAboveRef)) [upLeft, upRight] = divide(up, half);
  // A coluna referenciada também é FK: as duas setas saem um pouco separadas.
  const refIsFk = refRow >= 0 && up.some((b) => b.relations.some((r) => rowOf(focus, r.column) === refRow));
  const y0 = refRow < 0 ? null : HEAD + ROW * refRow + ROW / 2;

  const build = (columns: number) => {
    const half = (p: Block[], c: Block[], o: Block[]) => {
      const both = p.length > 0 && c.length + o.length > 0, dy = both && refIsFk ? 5 : 0;
      return [childrenSide(focus, c, { columns, over: both, others: o, dy: -dy, gutter }), parentsSide(focus, p, { under: both ? y0 : null, dy })];
    };
    const left = half(upLeft, downLeft, []), right = half(upRight, downRight, others), cards = [...left, ...right].flatMap((s) => s.cards);
    const w = focus.w + Math.max(...left.map((s) => s.width)) + Math.max(...right.map((s) => s.width));
    const h = Math.max(focus.h, ...cards.map((c) => c.y + c.card.h)) - Math.min(0, ...cards.map((c) => c.y));
    return { left, right, size: Math.max(w / ratio, h) };
  };
  let best = build(1);
  for (let n = 2; n <= Math.min(16, Math.max(downLeft.length, downRight.length)); n++) {
    const next = build(n);
    if (next.size < best.size * 0.96) best = next;
  }
  const cards = [focus], arrows: Arrow[] = [];
  for (const [sides, dir] of [[best.left, -1], [best.right, 1]] as const) for (const side of sides) {
    for (const { card, u, y } of side.cards) { card.y = Math.round(y); card.x = dir > 0 ? focus.w + u : -u - card.w; cards.push(card); }
    for (const a of side.arrows) arrows.push({ relation: a.relation, points: a.points.map(([u, y]): Point => [dir > 0 ? focus.w + u : -u, y]) });
  }
  return { cards, arrows, focus };
}

// --- schema inteiro --------------------------------------------------------
// Vários focos lado a lado. Cada tabela aparece uma vez, num bloco só, com as setas arrumadas como no foco. A ligação entre
// dois blocos não vira uma linha atravessando a tela: a FK escreve o nome da tabela, e a seta aparece com o mouse em cima.

const HUB = 5;           // ligações para uma tabela puxar um bloco próprio
const MEMBERS = 3;       // tabelas que ela precisa juntar para isso valer
const DEPTH = 3;         // até onde um bloco cresce a partir do centro
const BLOCKS = 60;       // entre dois blocos
const CELL = 34;         // a malha em que os blocos se encaixam
const LOOSE_X = 28, LOOSE_Y = 24, LOOSE_TOP = 150;

export type MapLayout = { cards: Card[]; relations: Relation[]; arrows: Arrow[]; loose: { x: number; y: number; n: number } | null };

/** `ratio`: largura / altura da tela. `outside`: traz também as tabelas de outros schemas que este referencia. */
export function layoutMap(m: Model, schema: string, { ratio = 1.6, outside = false } = {}): MapLayout {
  const ids = m.bySchema.get(schema) ?? [], shown = new Set(ids);
  if (outside) for (const id of ids) for (const r of m.out(id)) shown.add(r.to);
  const relations = ids.flatMap((id) => m.out(id)).filter((r) => shown.has(r.to));
  const near = new Map([...shown].map((id) => [id, new Set<string>()]));
  for (const r of relations) if (r.from !== r.to) { near.get(r.from)!.add(r.to); near.get(r.to)!.add(r.from); }

  const { roots, kids } = grow(near), drawn = new Set<Relation>(), between = new Map<string, Relation[]>();
  for (const [o, list] of kids) for (const v of list) {
    const both = relations.filter((r) => (r.from === v && r.to === o) || (r.from === o && r.to === v)), into = both.filter((r) => r.from === v), used = into.length ? into : both;
    between.set(v, used);
    for (const r of used) drawn.add(r);
  }
  const cardOf = (id: string) => freeCard(m, id, { away: new Map(m.out(id).filter((r) => r.to !== id && !drawn.has(r)).map((r) => [r.column, r.to])) });

  /** As tabelas penduradas em `o`, separadas em quem ela referencia e quem aponta para ela. */
  const around = (o: Card): { up: Block[]; into: Block[] } => {
    const blocks = (kids.get(o.id) ?? []).map((v) => {
      const card = cardOf(v), next = around(card);
      return makeBlock(card, between.get(v)!, branch(card, next.up, next.into), WIDE.gap);
    }), points = (b: Block) => b.relations[0].from === b.card.id;
    return { up: sorted(blocks.filter((b) => !points(b)), o, parentRow, schema), into: sorted(blocks.filter(points), o, childRow, schema) };
  };
  const pieces = roots.map((id) => { const card = cardOf(id), { up, into } = around(card); return arrange(card, up, into, 1.5, WIDE); });
  const cards = pieces.flatMap((p) => p.cards), arrows = pieces.flatMap((p) => p.arrows);

  // As tabelas sem ligação ficam numa grade embaixo, para a busca também chegar nelas.
  const loose = [...shown].filter((id) => !near.get(id)!.size).sort().map(cardOf), n = loose.length;
  if (!n) { pack(pieces, ratio); return { cards, relations, arrows, loose: null }; }
  const w = Math.max(...loose.map((c) => c.w)) + LOOSE_X, h = Math.max(...loose.map((c) => c.h)) + LOOSE_Y;
  /** Os blocos arrumados para uma tela `wide` vezes mais larga e a grade embaixo, com quantas por linha o desenho fica maior na tela. */
  const plan = (wide: number) => {
    if (cards.length) pack(pieces, ratio * wide);
    const b = cards.length ? boundsOf(cards, 0) : { x: 0, y: 0, x2: 0, y2: -LOOSE_TOP };
    const size = (perRow: number) => Math.max(Math.max(b.x2 - b.x, perRow * w - LOOSE_X) / ratio, b.y2 - b.y + LOOSE_TOP + Math.ceil(n / perRow) * h);
    const perRow = Array.from({ length: n }, (_, i) => i + 1).reduce((best, x) => (size(x) < size(best) ? x : best));
    return { wide, perRow, size: size(perRow), left: b.x, top: b.y2 + LOOSE_TOP };
  };
  const plans = cards.length ? [1, 1.4, 2, 3].map(plan) : [plan(1)], best = plans.reduce((a, b) => (b.size < a.size ? b : a)), { left, top, perRow } = plan(best.wide);
  loose.forEach((c, i) => { c.x = left + (i % perRow) * w; c.y = top + Math.floor(i / perRow) * h; c.w = w - LOOSE_X; });
  return { cards: [...cards, ...loose], relations, arrows, loose: { x: left, y: top - 44, n } };
}

/** O que pende de um cartão que não é o centro: quem aponta para ele em cima e quem ele referencia embaixo. */
function branch(o: Card, up: Block[], into: Block[]): Side | null {
  if (!up.length && !into.length) return null;
  const both = up.length > 0 && into.length > 0, refs = into.flatMap((b) => b.relations.map((r) => offsetOf(o, r.ref)));
  const a = childrenSide(o, into, { over: both, gutter: WIDE.gutter }), b = parentsSide(o, up, { under: both ? Math.max(...refs) : null });
  return { cards: [...a.cards, ...b.cards], arrows: [...a.arrows, ...b.arrows], width: Math.max(a.width, b.width) };
}

/**
 * Reparte as tabelas ligadas em blocos. Uma tabela com muitas ligações é o centro de um; as outras vão para a vizinha mais
 * específica (a que tem menos ligações): `conta_receber` fica com `contrato`, não com `pessoa`, que se liga a tudo.
 */
function grow(near: Map<string, Set<string>>): { roots: string[]; kids: Map<string, string[]> } {
  const links = (id: string) => near.get(id)!.size, most = (a: string, b: string) => links(b) - links(a) || (a < b ? -1 : 1);
  const linked = [...near.keys()].filter(links).sort(most), hubs = new Set(linked.filter((id) => links(id) >= HUB));
  const closest = (id: string, among: (x: string) => boolean) => [...near.get(id)!].filter(among).sort(most).pop();
  let owner = new Map<string, string>();
  for (;;) {
    const members = new Map([...hubs].map((h) => [h, 0]));
    owner = new Map();
    for (const id of linked) {
      const hub = hubs.has(id) ? undefined : closest(id, (x) => hubs.has(x));
      if (hub) { owner.set(id, hub); members.set(hub, members.get(hub)! + 1); }
    }
    const weak = [...members].filter(([, n]) => n < MEMBERS).sort((a, b) => a[1] - b[1] || most(b[0], a[0]))[0];
    if (!weak) break;
    hubs.delete(weak[0]);
  }
  const roots = [...hubs], depth = new Map<string, number>([...roots.map((id): [string, number] => [id, 0]), ...[...owner.keys()].map((id): [string, number] => [id, 1])]);
  for (;;) {
    // Quem ainda está sozinho se pendura numa tabela já posta; se nenhuma serve, a mais ligada das que sobraram começa outro bloco.
    let found = false;
    for (const id of linked) {
      if (depth.has(id)) continue;
      // Sem ninguém livre para começar outro bloco com ela, entra mesmo além do limite: sozinha ela perderia a seta.
      const alone = [...near.get(id)!].every((x) => depth.has(x)), at = closest(id, (x) => depth.has(x) && (alone || depth.get(x)! < DEPTH));
      if (at) { owner.set(id, at); depth.set(id, depth.get(at)! + 1); found = true; }
    }
    if (found) continue;
    const start = linked.find((id) => !depth.has(id));
    if (!start) break;
    roots.push(start); depth.set(start, 0);
  }
  const kids = new Map<string, string[]>();
  for (const [id, at] of owner) kids.set(at, [...(kids.get(at) ?? []), id]);
  return { roots, kids };
}

/**
 * Encaixa os blocos, do maior para o menor, no lugar livre que deixa o desenho menor e mais perto da proporção da tela. Olha
 * cada cartão e cada seta, não o retângulo do bloco: um bloco pequeno cabe no canto vazio de um grande.
 */
function pack(pieces: FocusLayout[], ratio: number) {
  const area = (b: Box) => (b.x2 - b.x) * (b.y2 - b.y), key = (i: number, j: number) => i * 65536 + j, at = (v: number) => Math.floor(v / CELL);
  const list = pieces.map((p) => ({ p, b: boundsOf(p.cards, 0) })).sort((a, b) => area(b.b) - area(a.b)), taken = new Set<number>();
  let right = 0, bottom = 0;
  for (const { p, b } of list) {
    /** As casas da malha que o bloco ocupa, com `margin` de folga em volta. */
    const cells = (margin: number) => {
      const out = new Set<number>(), fill = (x: number, y: number, x2: number, y2: number) => {
        for (let i = at(x - b.x - margin); i <= at(x2 - b.x + margin); i++) for (let j = at(y - b.y - margin); j <= at(y2 - b.y + margin); j++) out.add(key(i, j));
      };
      for (const c of p.cards) fill(c.x, c.y, c.x + c.w, c.y + c.h);
      for (const { points } of p.arrows) for (let i = 1; i < points.length; i++) {
        const [[x1, y1], [x2, y2]] = [points[i - 1], points[i]];
        fill(Math.min(x1, x2), Math.min(y1, y2), Math.max(x1, x2), Math.max(y1, y2));
      }
      return [...out];
    };
    const wanted = cells(BLOCKS), w = Math.ceil((b.x2 - b.x) / CELL), h = Math.ceil((b.y2 - b.y) / CELL);
    let best = [0, 0], cost = Infinity;
    for (let i = 0; i <= right + 4; i++) for (let j = 0; j <= bottom + 4; j++) {
      const c = Math.max(Math.max(right, i + w) / ratio, Math.max(bottom, j + h)) * 1000 + i / ratio + j;
      if (c < cost && !wanted.some((k) => taken.has(k + key(i, j)))) { cost = c; best = [i, j]; }
    }
    const [i, j] = best, dx = Math.round(i * CELL - b.x), dy = Math.round(j * CELL - b.y);
    for (const k of cells(0)) taken.add(k + key(i, j));
    right = Math.max(right, i + w); bottom = Math.max(bottom, j + h);
    for (const c of p.cards) { c.x += dx; c.y += dy; }
    for (const a of p.arrows) a.points = a.points.map(([x, y]): Point => [x + dx, y + dy]);
  }
}
