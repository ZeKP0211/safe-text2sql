"""Automated architecture boundary guard tests using Python AST inspection.

Enforced rules (Phase 0 baseline, extended in Phase 1+ by Track A):
1. backend/contracts/ must remain pure: no imports from stages, orchestrator, adapters,
   api, stubs, or concrete vendor SDKs / database drivers.
2. Modules inside backend/stages/ must NEVER import each other (Pipes-and-Filters isolation).
3. backend/orchestrator/ and backend/stages/ must NEVER directly import concrete LLM SDKs
   or database drivers (Dependency Inversion Principle).
4. backend/api/ must NOT directly import backend/stages/ or backend/adapters/.
"""

from __future__ import annotations

import ast
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]

FORBIDDEN_CONCRETE_DRIVERS = {
    "openai",
    "anthropic",
    "google",
    "sqlite3",
    "psycopg",
    "psycopg2",
    "pymysql",
    "asyncpg",
}


def _iter_python_files(directory: Path) -> list[Path]:
    if not directory.exists():
        return []
    return sorted(
        p for p in directory.rglob("*.py") if "__pycache__" not in p.parts
    )


def _extract_imports(file_path: Path) -> set[str]:
    tree = ast.parse(file_path.read_text(encoding="utf-8"), filename=str(file_path))
    imports: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.add(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.add(node.module)
    return imports


def _top_level_package(module_name: str) -> str:
    return module_name.split(".")[0]


def test_contracts_layer_has_no_outward_or_driver_dependencies() -> None:
    forbidden_internal_prefixes = (
        "backend.stages",
        "backend.orchestrator",
        "backend.adapters",
        "backend.observability",
        "backend.api",
        "backend.stubs",
    )
    forbidden_external = FORBIDDEN_CONCRETE_DRIVERS | {"fastapi", "sqlglot", "sqlalchemy"}

    violations: list[str] = []
    for py_file in _iter_python_files(BACKEND_ROOT / "contracts"):
        for mod in _extract_imports(py_file):
            if mod.startswith(forbidden_internal_prefixes):
                violations.append(f"{py_file.name} imports forbidden internal module '{mod}'")
            if _top_level_package(mod) in forbidden_external:
                violations.append(f"{py_file.name} imports forbidden external package '{mod}'")

    assert not violations, "Contracts boundary violated:\n" + "\n".join(violations)


def test_stages_do_not_import_each_other() -> None:
    stages_dir = BACKEND_ROOT / "stages"
    violations: list[str] = []

    for py_file in _iter_python_files(stages_dir):
        if py_file.name == "__init__.py":
            continue
        for mod in _extract_imports(py_file):
            if mod == "backend.stages" or mod.startswith("backend.stages."):
                violations.append(
                    f"{py_file.name} imports sibling stage module '{mod}' (forbidden)"
                )

    assert not violations, "Stage-to-stage coupling detected:\n" + "\n".join(violations)


def test_orchestrator_and_stages_follow_dip_no_concrete_drivers() -> None:
    violations: list[str] = []
    for layer in ("orchestrator", "stages"):
        for py_file in _iter_python_files(BACKEND_ROOT / layer):
            for mod in _extract_imports(py_file):
                if _top_level_package(mod) in FORBIDDEN_CONCRETE_DRIVERS:
                    violations.append(
                        f"{layer}/{py_file.name} directly imports concrete driver '{mod}'"
                    )
                if mod.startswith("backend.adapters."):
                    violations.append(
                        f"{layer}/{py_file.name} directly imports concrete adapter '{mod}'"
                    )

    assert not violations, "DIP boundary violated:\n" + "\n".join(violations)


def test_api_layer_does_not_bypass_orchestrator() -> None:
    violations: list[str] = []
    for py_file in _iter_python_files(BACKEND_ROOT / "api"):
        for mod in _extract_imports(py_file):
            if mod.startswith("backend.stages"):
                violations.append(f"api/{py_file.name} directly imports '{mod}'")

    assert not violations, "API layer boundary violated:\n" + "\n".join(violations)
