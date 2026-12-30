import type { Box } from "./layout";
import { byDegree, type Model } from "./model";

/**
 * O mapa de pontos, redondo como um planeta: os schemas juntos no meio e uma massa cinza em volta. Só as tabelas são dados: cada
 * uma é um ponto que responde ao mouse. As que não têm nenhuma ligação (`loose`) ficam espalhadas em volta do
 * schema delas. O granulado fino, dentro dos grupos (`grain`) e na massa (`field`), é só desenho: não vem do banco.
 * Função pura, sem DOM: o sorteio tem semente fixa, então o mesmo schema dá sempre o mesmo desenho.
 */
export type Dot = { id: string; x: number; y: number; r: number };
export type XY = { x: number; y: number };
export type CloudGroup = { schema: string; main: boolean; tables: Dot[]; loose: Dot[]; grain: XY[] };
export type Cloud = { groups: CloudGroup[]; field: XY[]; box: Box };

/** `Math.hypot` é bem mais lento, e isto roda milhões de vezes. */
const dist = (x: number, y: number) => Math.sqrt(x * x + y * y);

export const SPECK = 2.4;       // raio de um grão
const GRAIN = 3.4;              // grãos por tabela
const DUST = 6.5;               // pontos da massa cinza por tabela do escopo
const PACK = 5.9;               // espaço entre os pontos de um grupo
const GRID = 9.4;               // espaço entre os pontos cinza
const FILL = 0.6;               // quanto da área cinza tem ponto: o resto são os vãos
const NEAR = 15;                // vão entre dois schemas, fora a folga de cada um
const CLEAR = 26;               // o claro entre os schemas e a massa cinza
const APART = 21;               // entre duas tabelas soltas
const TURN = 2.399963;          // ângulo de ouro

export function layoutCloud(m: Model, main: string[]): Cloud {
  let seed = 7;
  const random = () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647; };

  const total = [...m.bySchema.values()].reduce((n, list) => n + list.length, 0), dust = total < 30 ? 0 : total * DUST;   // com poucas tabelas, a massa cinza vira sujeira
  const dots = (list: string[]) => list.sort(byDegree(m)).map((id): Dot => ({ id, x: 0, y: 0, r: m.degree(id) || !dust ? 3.3 + Math.min(9, 7 * (m.degree(id) / 60) ** 0.75) : 4 }));
  const plan = [...m.bySchema].map(([schema, list]) => {
    // Um schema em que nenhuma tabela se liga fica com todas no miolo: ele também é um grupo no meio dos outros.
    const linked = list.filter((id) => m.degree(id)), inner = dust && linked.length ? linked : [...list], isMain = main.includes(schema), inside = Math.round(inner.length * (1 + GRAIN));
    const loose = dots(list.filter((id) => !inner.includes(id))), r = PACK * Math.sqrt(inside) * 1.12 + (inside < 30 ? 4 : 12);
    return { schema, main: isMain, tables: dots(inner), loose, grain: [] as XY[], inside, r: Math.sqrt(r * r + loose.length * APART * APART * 0.62), x: 0, y: 0 };
  }).sort((a, b) => b.tables.length - a.tables.length || (a.schema < b.schema ? -1 : 1));
  if (!plan.length) return { groups: [], field: [], box: { x: 0, y: 0, x2: 1, y2: 1 } };

  gather(plan, links(m, plan.map((g) => g.schema)), random);
  for (const g of plan) fillGroup(g, random);

  let radius = Math.sqrt((plan.reduce((n, g) => n + Math.PI * (g.r + CLEAR) ** 2, 0) + (dust * GRID * GRID * 0.87) / FILL) / Math.PI), field = mass(plan, dust, radius, CLEAR, random);
  for (let i = 0; i < 20 && !field; i++) { radius *= 1.05; field = mass(plan, dust, radius, CLEAR, random); }
  field ??= [];

  const all = [...field, ...plan.flatMap((g) => [...g.tables, ...g.loose, ...g.grain])], edge = (pick: (a: number, b: number) => number, f: (p: XY) => number) => all.reduce((n, p) => pick(n, f(p)), f(all[0]));
  return { field, groups: plan.map(({ schema, main: isMain, tables, loose, grain }) => ({ schema, main: isMain, tables, loose, grain })),
    box: { x: edge(Math.min, (p) => p.x) - 14, y: edge(Math.min, (p) => p.y) - 14, x2: edge(Math.max, (p) => p.x) + 14, y2: edge(Math.max, (p) => p.y) + 14 } };
}

type Body = XY & { r: number };
type Link = { a: number; b: number; n: number };

function links(m: Model, schemas: string[]): Link[] {
  const index = new Map(schemas.map((s, i) => [s, i])), pairs = new Map<string, Link>();
  for (const r of m.relations) {
    const a = index.get(m.tables.get(r.from)!.schema), b = index.get(m.tables.get(r.to)!.schema);
    if (a === undefined || b === undefined || a === b) continue;
    const key = `${Math.min(a, b)}|${Math.max(a, b)}`, l = pairs.get(key);
    if (l) l.n++; else pairs.set(key, { a, b, n: 1 });
  }
  return [...pairs.values()];
}

/** Junta todos os schemas no meio, sem um encostar no outro, com os mais ligados lado a lado. */
function gather(groups: Body[], pairs: Link[], random: () => number) {
  const wide = 1.6 * Math.sqrt(groups.reduce((n, g) => n + g.r ** 2, 0));
  const tied = groups.map((_, i) => pairs.some((l) => l.a === i || l.b === i));   // quem não se liga a ninguém cede o meio
  const part = (P: Body[]) => {
    for (let i = 0; i < P.length; i++) for (let j = i + 1; j < P.length; j++) {
      const p = P[i], q = P[j], dx = q.x - p.x || 0.1, dy = q.y - p.y, d = dist(dx, dy), over = p.r + q.r + NEAR - d;
      if (over > 0) { const v = over / d * 0.45; p.x -= dx * v; p.y -= dy * v; q.x += dx * v; q.y += dy * v; }
    }
  };
  let best: Body[] = [], bestScore = Infinity;
  for (let t = 0; t < 28; t++) {
    const P = groups.map((g) => ({ x: (random() - 0.5) * wide * 2, y: (random() - 0.5) * wide * 2, r: g.r }));
    for (let it = 0; it < 180; it++) {
      const cool = 1 - it / 180;
      for (const l of pairs) {   // o menor dos dois anda mais: é ele que vai até o grande
        const p = P[l.a], q = P[l.b], d = dist(q.x - p.x, q.y - p.y) || 1, v = Math.max(0, d - p.r - q.r - NEAR) / d * 0.07 * Math.max(0.6, Math.min(1.5, Math.log10(l.n + 1))) * cool, share = q.r / (p.r + q.r), dx = (q.x - p.x) * v, dy = (q.y - p.y) * v;
        p.x += dx * share; p.y += dy * share; q.x -= dx * (1 - share); q.y -= dy * (1 - share);
      }
      P.forEach((p, i) => { const pull = (tied[i] ? 0.012 : 0.006) * cool; p.x -= p.x * pull; p.y -= p.y * pull; });
      part(P);
    }
    // Aperta tudo para o meio: os pequenos entram nos vãos entre os grandes, em vez de sobrar na borda.
    for (let it = 0; it < 260; it++) { const pull = 0.035 * (1 - it / 260); for (const p of P) { p.x -= p.x * pull; p.y -= p.y * pull; } part(P); }
    for (let it = 0; it < 30; it++) part(P);
    const c = middle(P);
    for (const p of P) { p.x -= c.x; p.y -= c.y; }
    // Ganha o arranjo mais redondo e compacto; entre os parecidos, o que deixa os ligados mais perto.
    let score = (c.r / wide) * 26;
    for (const l of pairs) score += Math.max(0, dist(P[l.a].x - P[l.b].x, P[l.a].y - P[l.b].y) - P[l.a].r - P[l.b].r) / wide * Math.max(0.6, Math.log10(l.n + 1));
    for (let i = 0; i < P.length; i++) for (let j = i + 1; j < P.length; j++) score += Math.max(0, P[i].r + P[j].r + NEAR * 0.7 - dist(P[i].x - P[j].x, P[i].y - P[j].y));
    if (score < bestScore) { bestScore = score; best = P; }
  }
  best.forEach((p, i) => { groups[i].x = p.x; groups[i].y = p.y; });
}

/** O menor círculo que cabe todos: o centro dele vai no centro do planeta, e a massa cinza fica com a mesma largura em volta. */
function middle(P: Body[]): Body {
  const c = { x: 0, y: 0, r: 0 };
  for (let it = 1; it <= 400; it++) {   // anda em direção ao mais distante, com passos cada vez menores
    const far = P.reduce((a, b) => (dist(b.x - c.x, b.y - c.y) + b.r > dist(a.x - c.x, a.y - c.y) + a.r ? b : a));
    c.x += (far.x - c.x) / (it + 1); c.y += (far.y - c.y) / (it + 1);
  }
  c.r = Math.max(...P.map((p) => dist(p.x - c.x, p.y - c.y) + p.r));
  return c;
}

/** Um schema: um miolo irregular e alguns braços. As tabelas se espalham por ele, e o granulado ocupa o resto. */
function fillGroup(g: Body & { inside: number; tables: Dot[]; loose: Dot[]; grain: XY[] }, random: () => number) {
  const n = g.inside, core = n < 30 ? n : Math.round(n * 0.88), tilt = random() * Math.PI, long = 1 + random() * 0.22, [p2, p3, p5] = [random() * 6.28, random() * 6.28, random() * 6.28];
  const bulge = (a: number) => 1 + 0.13 * Math.sin(2 * a + p2) + 0.09 * Math.sin(3 * a + p3) + 0.05 * Math.sin(5 * a + p5);
  const size = PACK * Math.sqrt(core), at = (a: number, d: number): XY => {
    const u = Math.cos(a) * d * bulge(a) * long, v = Math.sin(a) * d * bulge(a) / long;
    return { x: g.x + u * Math.cos(tilt) - v * Math.sin(tilt), y: g.y + u * Math.sin(tilt) + v * Math.cos(tilt) };
  };
  const spots: XY[] = Array.from({ length: core }, (_, i) => at(i * TURN, PACK * Math.sqrt(i + 0.5)));
  const arms = Array.from({ length: 3 }, (_, i) => ({ a: p2 + i * 2.1 + (random() - 0.5) * 1.1, bend: (random() - 0.5) * 0.9 }));
  for (let i = core; i < n; i++) {
    const arm = arms[i % arms.length], t = (i - core + 1) / (n - core), wide = 11 * (1 - t) + 3;
    const p = at(arm.a + arm.bend * t, size * (1 + 0.26 * t) + 4);
    spots.push({ x: p.x + (random() - 0.5) * wide * 2, y: p.y + (random() - 0.5) * wide * 2 });
  }

  const free = new Set(spots), placed: XY[] = [];
  for (const t of g.tables) {
    let pick: XY | null = null, far = -1;
    for (let k = 0, list = [...free]; k < 9; k++) {
      const p = list[Math.floor(random() * list.length)], d = Math.min(...placed.map((o) => dist(o.x - p.x, o.y - p.y)), 1e6);
      if (d > far) { far = d; pick = p; }
    }
    free.delete(pick!); placed.push(pick!); t.x = pick!.x; t.y = pick!.y;
  }
  g.grain = [...free];

  // Abre espaço em volta das tabelas maiores.
  const all = [...g.tables.map((p) => ({ p, r: p.r + 2.6 })), ...g.grain.map((p) => ({ p, r: SPECK + 2.4 }))];
  for (let it = 0; it < 14; it++) for (let i = 0; i < all.length; i++) for (let j = i + 1; j < all.length; j++) {
    const a = all[i], b = all[j], dx = b.p.x - a.p.x, dy = b.p.y - a.p.y, need = a.r + b.r;
    if (Math.abs(dx) > need || Math.abs(dy) > need) continue;
    const d = dist(dx, dy) || 0.1, over = need - d;
    if (over > 0) { const v = over / d / 2; a.p.x -= dx * v; a.p.y -= dy * v; b.p.x += dx * v; b.p.y += dy * v; }
  }

  // As sem ligação vão em volta do miolo, de dentro para fora, para não parecerem do schema vizinho.
  const least = (p: XY, list: XY[]) => list.reduce((n, o) => Math.min(n, dist(o.x - p.x, o.y - p.y)), Infinity), ink = all.map((o) => o.p);
  g.loose.forEach((t, i) => {
    let far = -Infinity;
    for (let k = 0; k < 70; k++) {
      const a = random() * 2 * Math.PI, d = g.r * Math.sqrt(0.2 + 0.72 * random()), p = { x: g.x + Math.cos(a) * d, y: g.y + Math.sin(a) * d };
      const room = Math.min(least(p, ink) * 1.2, least(p, g.loose.slice(0, i)), APART * 1.2) - d * 0.12;
      if (room > far) { far = room; t.x = p.x; t.y = p.y; }
    }
  });
}

/** Ruído suave e fixo, de 0 a 1: é ele que abre os vãos e junta os montinhos da massa cinza. */
function noise(x: number, y: number): number {
  const hash = (i: number, j: number) => { const h = Math.sin(i * 127.1 + j * 311.7) * 43758.5453; return h - Math.floor(h); };
  const i = Math.floor(x), j = Math.floor(y), u = x - i, v = y - j, s = u * u * (3 - 2 * u), t = v * v * (3 - 2 * v);
  return (hash(i, j) * (1 - s) + hash(i + 1, j) * s) * (1 - t) + (hash(i, j + 1) * (1 - s) + hash(i + 1, j + 1) * s) * t;
}

/** Os lugares da massa cinza: o disco menos os claros dos grupos. `null` se não couberam `count` pontos. */
function mass(groups: (Body & { tables: Dot[]; loose: Dot[]; grain: XY[] })[], count: number, radius: number, open: number, random: () => number): XY[] | null {
  const inks = groups.map((g) => ({ g, points: [...g.tables, ...g.loose, ...g.grain] })), found: { x: number; y: number; score: number }[] = [];
  const rows = Math.ceil(radius / (GRID * 0.87));
  for (let j = -rows; j <= rows; j++) for (let i = -Math.ceil(radius / GRID); i <= radius / GRID; i++) {
    const x = (i + (j % 2 ? 0.5 : 0)) * GRID + (random() - 0.5) * 7, y = j * GRID * 0.87 + (random() - 0.5) * 7, rim = dist(x, y) / radius + noise(x / 60 + 9, y / 60) * 0.02;
    if (rim > 1) continue;
    const clear = open * (0.55 + 0.9 * noise(x / 70, y / 70 + 40));
    if (inks.some(({ g, points }) => dist(x - g.x, y - g.y) < g.r * 1.6 + clear && points.some((p) => (p.x - x) ** 2 + (p.y - y) ** 2 < clear * clear))) continue;
    found.push({ x, y, score: noise(x / 40, y / 40) * 0.5 + noise(x / 17 + 3, y / 17) * 0.36 + noise(x / 120 + 5, y / 120 + 5) * 0.3 + rim ** 4 * 0.34 + random() * 0.2 });
  }
  return found.length < count ? null : found.sort((a, b) => b.score - a.score).slice(0, count);
}
