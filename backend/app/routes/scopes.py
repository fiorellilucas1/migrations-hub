"""Escopos e o schema de cada um (baseline + `main`), lido pelo runner em `scope_schema`.

O modo guiado do front navega por esse schema para escolher tabela e coluna, e a geração usa as mesmas colunas
como fatos (default e nulabilidade anteriores).
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Path
from psycopg import Connection

from ..auth import current_user
from ..db import get_conn
from ..generation import SCOPE
from ..schema_state import KNOWN_SCOPES

router = APIRouter(tags=["scopes"])


@router.get("/scopes")
def list_scopes(user=Depends(current_user), conn: Connection = Depends(get_conn, scope="function")) -> dict[str, Any]:
    """`whitelabel`, `whitelabel:<ambiente>` de cada ambiente com banco, cada cliente com mais de um banco, cada banco
    ativo (`<cliente>:<ambiente>`), os usados em requisições e os com baseline, nessa ordem, cada um dizendo se o
    schema já foi lido. O runner lê o schema desses mesmos escopos."""
    rows = conn.execute(
        f"""SELECT s.scope, ss.main_version
           FROM ({KNOWN_SCOPES}) s
           LEFT JOIN scope_schema ss ON ss.scope = s.scope
           ORDER BY CASE WHEN s.scope = 'whitelabel' THEN 0 WHEN s.scope LIKE 'whitelabel:%%' THEN 1
                         WHEN s.scope NOT LIKE '%%:%%' THEN 2 ELSE 3 END, s.scope""").fetchall()
    return {"items": [{"scope": r["scope"], "schema_ready": r["main_version"] is not None} for r in rows]}


def schema_tree(columns: dict[str, dict[str, Any]], objects: dict[str, Any]) -> list[dict[str, Any]]:
    """Colunas planas ("schema.tabela.coluna") e objetos -> schemas -> tabelas -> colunas, índices e FKs."""
    schemas: dict[str, dict[str, Any]] = {}

    def table(schema: str, name: str) -> dict[str, Any]:
        s = schemas.setdefault(schema, {"name": schema, "tables": {}, "sequences": []})
        return s["tables"].setdefault(name, {"name": name, "columns": [], "indexes": [], "foreign_keys": []})

    for key, c in columns.items():
        schema, tname, cname = key.split(".", 2)
        table(schema, tname)["columns"].append({
            "name": cname, "type": c.get("type"), "nullable": c.get("nullable", True), "default": c.get("default"),
            "primary_key": bool(c.get("pk")), "identity": bool(c.get("identity")), "_pos": c.get("pos", 0)})
    for i in objects.get("indexes", []):
        table(i["schema"], i["table"])["indexes"].append(
            {"name": i["name"], "columns": i["columns"], "unique": i["unique"], "primary": i["primary"]})
    for f in objects.get("foreign_keys", []):
        table(f["schema"], f["table"])["foreign_keys"].append(
            {k: f[k] for k in ("name", "columns", "references_table", "references_columns")})
    for seq in objects.get("sequences", []):
        schema, name = seq.split(".", 1)
        schemas.setdefault(schema, {"name": schema, "tables": {}, "sequences": []})["sequences"].append(name)

    out = []
    for s in sorted(schemas.values(), key=lambda s: s["name"]):
        tables = []
        for t in sorted(s["tables"].values(), key=lambda t: t["name"]):
            t["columns"].sort(key=lambda c: c.pop("_pos"))
            tables.append(t)
        out.append({"name": s["name"], "tables": tables, "sequences": sorted(s["sequences"])})
    return out


@router.get("/scopes/{scope}/schema")
def get_scope_schema(scope: str = Path(pattern=SCOPE.pattern), user=Depends(current_user),
                     conn: Connection = Depends(get_conn, scope="function")) -> dict[str, Any]:
    """O schema do escopo na versão atual da `main`. 404 enquanto o runner ainda não leu o escopo."""
    row = conn.execute("SELECT * FROM scope_schema WHERE scope = %s", (scope,)).fetchone()
    if row is None:
        raise HTTPException(404, f"O schema do escopo {scope} ainda não foi lido. O runner lê com a fila de checks "
                                 "vazia; tente de novo em instantes.")
    return {"scope": scope, "main_version": row["main_version"], "baseline": row["baseline"],
            "taken_at": row["taken_at"], "schemas": schema_tree(row["columns"], row["objects"])}
