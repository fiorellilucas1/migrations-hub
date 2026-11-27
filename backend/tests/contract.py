"""Confere respostas da API contra o contrato (api/openapi.yaml).

Para cada resposta: o caminho e o método precisam existir no contrato, o status precisa estar
documentado e, se o contrato define um corpo para esse status, o JSON precisa validar no schema
(JSON Schema 2020-12, que é o dialeto do OpenAPI 3.1).
"""
from __future__ import annotations

import os
import re
from functools import lru_cache
from pathlib import Path

import yaml
from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

SPEC_PATH = Path(os.environ.get("HUB_OPENAPI", Path(__file__).resolve().parents[2] / "api" / "openapi.yaml"))
BASE = "/api/v1"
URN = "urn:hub-openapi"


@lru_cache
def _spec() -> dict:
    return yaml.safe_load(SPEC_PATH.read_text())


@lru_cache
def _registry() -> Registry:
    return Registry().with_resource(URN, Resource(contents=_spec(), specification=DRAFT202012))


@lru_cache
def _routes() -> list[tuple[re.Pattern, str]]:
    out = []
    for template in _spec()["paths"]:
        pattern = "^" + re.sub(r"\{[^/]+\}", r"[^/]+", re.escape(template).replace(r"\{", "{").replace(r"\}", "}")) + "$"
        out.append((re.compile(pattern), template))
    # caminho fixo antes de caminho com parâmetro
    return sorted(out, key=lambda r: r[1].count("{"))


def _pointer(*parts: str) -> str:
    return "/".join(p.replace("~", "~0").replace("/", "~1") for p in parts)


class ContractError(AssertionError):
    pass


def check(method: str, url_path: str, status: int, content_type: str | None, body) -> None:
    if not url_path.startswith(BASE):
        return
    path = url_path[len(BASE):] or "/"
    template = next((t for rx, t in _routes() if rx.match(path)), None)
    if template is None:
        raise ContractError(f"{method} {path}: caminho não está no contrato")
    op = _spec()["paths"][template].get(method.lower())
    if op is None:
        raise ContractError(f"{method} {template}: método não está no contrato")
    responses = op["responses"]
    key = str(status)
    if key not in responses:
        raise ContractError(f"{method} {template}: status {status} não está documentado (tem {sorted(responses)})")
    resp = responses[key]
    pointer = ["paths", template, method.lower(), "responses", key]
    if "$ref" in resp:  # #/components/responses/X
        ref = resp["$ref"].lstrip("#/").split("/")
        resp = _spec()
        for part in ref:
            resp = resp[part]
        pointer = ref
    content = resp.get("content")
    if not content:
        return
    media = (content_type or "").split(";")[0].strip()
    if media not in content:
        raise ContractError(f"{method} {template} {status}: content-type '{media}' não está no contrato ({list(content)})")
    schema_ref = {"$ref": f"{URN}#/{_pointer(*pointer, 'content', media, 'schema')}"}
    validator = Draft202012Validator(schema_ref, registry=_registry())
    errs = sorted(validator.iter_errors(body), key=lambda e: list(e.absolute_path))
    if errs:
        detail = "; ".join(f"{'/'.join(map(str, e.absolute_path)) or '(raiz)'}: {e.message}" for e in errs[:5])
        raise ContractError(f"{method} {template} {status}: corpo fora do contrato: {detail}")
