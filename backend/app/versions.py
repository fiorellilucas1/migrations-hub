"""Versões: o número de cada migration mergeada e o changelog.yaml que o hub mantém na `main`."""
from __future__ import annotations

from collections.abc import Iterable

CHANGELOG_PATH = "changelogs/changelog.yaml"
_FOLDER = "changelogs/"


def changelog_yaml(versions: Iterable[tuple[int, int, str]]) -> str:
    """`versions`: (version_number, request_id, file_path), em qualquer ordem.

    Gera o changelog com um `include` por versão, na ordem do número. Com ele, a `main` sozinha diz a ordem
    de aplicação, e dá para rodar o Liquibase sem o hub:
        liquibase update --changelog-file=changelogs/changelog.yaml --label-filter="whitelabel-dev or flamengo-dev"
    """
    lines = [
        "# Gerado pelo hub a cada merge. Não editar à mão.",
        "# A ordem de aplicação é a deste arquivo (ordem interna do hub; a versão é a da linha de cada escopo).",
        "databaseChangeLog:",
    ]
    for number, request_id, file_path in sorted(versions):
        if not file_path.startswith(_FOLDER):
            raise ValueError(f"arquivo fora de {_FOLDER}: {file_path}")
        lines += [
            f"  # ordem {number} (requisição {request_id})",
            "  - include:",
            f"      file: {file_path[len(_FOLDER):]}",
            "      relativeToChangelogFile: true",
        ]
    if len(lines) == 3:
        lines[-1] = "databaseChangeLog: []"
    return "\n".join(lines) + "\n"
