"""Os componentes do hub e as conexões de rede entre eles.

    python3 scripts/diagrams/componentes.py > docs/img/componentes.svg

Só as conexões de rede. As montagens (volumes e pastas do host) ficam na tabela de docs/arquitetura.md, para o
desenho não virar um novelo. Mudou um serviço? Mude as listas abaixo e gere de novo.
"""
from html import escape

W, H = 1240, 840
FONT = "-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif"
MONO = "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace"

BG, FRAME, TEXT, MUTED, EDGE = "#0d1117", "#8b949e", "#e6edf3", "#9aa4b2", "#b1bac4"
SERVICE = ("#16213a", "#6b8cff")      # preenchimento, borda
VOLUME = ("#1e1530", "#a78bfa")
EXTERNAL = ("#0d1117", "#c9d1d9")

# (x, y, largura, altura, título, legenda, cor da borda)
REGIONS = [
    (40, 136, 1170, 428, "rede default", "#6b8cff", "top"),
    (40, 450, 440, 330, "rede checks (interna, sem saída)", "#e3b341", "bottom"),
    (940, 600, 270, 180, "fora do compose", "#56d364", "bottom"),
]

# (x, y, w, h, nome, legenda): retângulos arredondados
EXTERNALS = [
    (50, 24, 140, 44, "GitHub"),
    (210, 24, 160, 44, "curl / Swagger"),
    (420, 24, 250, 44, "Navegador · cliente MCP"),
    (1000, 24, 180, 44, "Discord"),
]

# (x, y, w, h, nome, legenda, roda e termina?)
SERVICES = [
    (70, 176, 240, 64, "hub-api", "FastAPI · API e MCP", False),
    (420, 176, 220, 64, "hub-web", "front · React no nginx", False),
    (70, 316, 240, 64, "hub-publisher", "publica no Git", False),
    (980, 316, 220, 64, "hub-notifier", "alertas no Discord", False),
    (70, 486, 240, 64, "hub-checker", "checks · nas duas redes", False),
    (540, 486, 170, 64, "hub-migrate", "schema do hub", True),
    (740, 486, 170, 64, "hub-seed", "seed de dev", True),
    (980, 486, 220, 64, "hub-deployer", "deploy e drift", False),
]

# (x, y, w, h, nome, legenda, estilo)
CYLINDERS = [
    (560, 296, 260, 116, "hub-db", ["Postgres 16 · um schema por assunto", "estado e filas"], SERVICE),
    (90, 650, 200, 84, "check-db", ["run_<id> · modelo por escopo"], SERVICE),
    (560, 660, 260, 84, "hub-git", ["volume · repo bare dos changelogs"], VOLUME),
    (980, 650, 220, 84, "bancos de destino", ["cadastrados em Gestão → Escopos"], SERVICE),
]

# (pontos, rótulo, posição do rótulo, âncora)
EDGES = [
    ([(545, 68), (545, 176)], "127.0.0.1:8080", (553, 90), "start"),
    ([(290, 68), (290, 176)], "127.0.0.1:8000", (298, 90), "start"),
    ([(160, 176), (160, 68)], "login, org e push", (168, 90), "start"),
    ([(70, 348), (26, 348), (26, 46), (50, 46)], "push", (32, 92), "start"),
    ([(420, 208), (310, 208)], "/api", (365, 200), "middle"),
    ([(290, 240), (562, 330)], "SQL", (440, 276), "middle"),
    ([(310, 348), (560, 352)], "SQL", (435, 342), "middle"),
    ([(290, 486), (596, 404)], "SQL", (430, 438), "middle"),
    ([(625, 486), (650, 412)], "schema", (600, 456), "middle"),
    ([(825, 486), (770, 410)], "seed", (826, 452), "start"),
    ([(980, 348), (820, 354)], "SQL", (900, 342), "middle"),
    ([(980, 502), (812, 398)], "SQL", (905, 436), "middle"),
    ([(1090, 316), (1090, 68)], "bot (API REST)", (1098, 90), "start"),
    ([(190, 550), (190, 650)], "cria e apaga run_<id>", (198, 606), "start"),
    ([(1090, 550), (1090, 650)], "liquibase update", (1098, 580), "start"),
]


def t(x, y, s, size=13, color=TEXT, anchor="middle", weight="normal", family=FONT):
    return (f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" text-anchor="{anchor}" '
            f'font-weight="{weight}" font-family="{family}">{escape(s)}</text>')


def svg() -> str:
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}">',
           "<title>Componentes do migrations-hub</title>",
           "<desc>Os serviços do docker compose e as conexões de rede entre eles. Gerado por "
           "scripts/diagrams/componentes.py.</desc>",
           '<defs><marker id="a" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" '
           f'orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="{EDGE}"/></marker></defs>',
           f'<rect width="{W}" height="{H}" fill="{BG}"/>',
           f'<rect x="10" y="100" width="1220" height="724" rx="14" fill="none" stroke="{FRAME}"/>',
           t(28, 812, "Máquina local · docker compose", 14, TEXT, "start", "bold")]

    for x, y, w, h, label, color, where in REGIONS:
        out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="10" fill="{color}" fill-opacity="0.05" '
                   f'stroke="{color}" stroke-dasharray="6 5"/>')
        ly = y + 20 if where == "top" else y + h - 12
        out.append(t(x + 14, ly, label, 12, color, "start", "bold"))

    for pts, label, (lx, ly), anchor in EDGES:
        d = " ".join(f"{'M' if i == 0 else 'L'}{x},{y}" for i, (x, y) in enumerate(pts))
        out.append(f'<path d="{d}" fill="none" stroke="{EDGE}" stroke-width="1.4" marker-end="url(#a)"/>')
        out.append(t(lx, ly, label, 11, MUTED, anchor, family=MONO if ":" in label or "/" in label else FONT))

    for x, y, w, h, name in EXTERNALS:
        fill, stroke = EXTERNAL
        out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="22" fill="{fill}" stroke="{stroke}" '
                   'stroke-width="1.4"/>')
        out.append(t(x + w / 2, y + h / 2 + 5, name, 14, TEXT, weight="bold"))

    for x, y, w, h, name, sub, oneshot in SERVICES:
        fill, stroke = SERVICE
        dash = ' stroke-dasharray="6 4"' if oneshot else ""
        out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="10" fill="{fill}" stroke="{stroke}" '
                   f'stroke-width="1.6"{dash}/>')
        out.append(t(x + w / 2, y + 27, name, 16, TEXT, weight="bold", family=MONO))
        out.append(t(x + w / 2, y + 47, sub, 12, MUTED))

    for x, y, w, h, name, subs, (fill, stroke) in CYLINDERS:
        ry = 12
        out.append(f'<path d="M{x},{y + ry} A{w / 2},{ry} 0 0 1 {x + w},{y + ry} V{y + h - ry} '
                   f'A{w / 2},{ry} 0 0 1 {x},{y + h - ry} Z" fill="{fill}" stroke="{stroke}" stroke-width="1.6"/>')
        out.append(f'<path d="M{x},{y + ry} A{w / 2},{ry} 0 0 0 {x + w},{y + ry}" fill="none" stroke="{stroke}" '
                   'stroke-width="1.6"/>')
        out.append(t(x + w / 2, y + ry + 30, name, 16, TEXT, weight="bold", family=MONO))
        for i, s in enumerate(subs):
            out.append(t(x + w / 2, y + ry + 50 + i * 17, s, 12, MUTED))

    lx, ly = 520, 806
    out.append(f'<path d="M{lx},{ly - 4} H{lx + 36}" stroke="{EDGE}" stroke-width="1.4" marker-end="url(#a)"/>')
    out.append(t(lx + 46, ly, "conexão de rede", 12, MUTED, "start"))
    out.append(f'<rect x="{lx + 170}" y="{ly - 13}" width="30" height="16" rx="4" fill="{SERVICE[0]}" '
               f'stroke="{SERVICE[1]}" stroke-dasharray="4 3"/>')
    out.append(t(lx + 210, ly, "roda e termina", 12, MUTED, "start"))
    out.append(f'<rect x="{lx + 320}" y="{ly - 13}" width="30" height="16" rx="4" fill="{VOLUME[0]}" '
               f'stroke="{VOLUME[1]}"/>')
    out.append(t(lx + 360, ly, "volume", 12, MUTED, "start"))
    out.append("</svg>")
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    print(svg(), end="")
