"""Automated architecture boundary guard tests using Python AST inspection.

Enforced rules (Phase 0 frozen baseline, extended in Phase 1+ by Track A):
1. backend/contracts/ must remain pure: no imports from stages, orchestrator, adapters,
   api, stubs, bootstrap, or concrete vendor SDKs / database drivers.
2. Modules inside backend/stages/ must NEVER import each other (including relative imports).
3. backend/orchestrator/ and backend/stages/ must NEVER directly import concrete LLM SDKs,
   database drivers, or backend/adapters/ (Dependency Inversion Principle).
4. backend/api/ must NOT directly import backend/stages/, backend/adapters/, backend/stubs/,
   or concrete SDKs/drivers (assembly belongs in backend/bootstrap.py).
"""

from __future__ import annotations

import ast
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BACKEND_ROOT.parent

FORBIDDEN_CONCRETE_DRIVERS = {
    "openai",
    "anthropic",
    "google",
    "sqlite3",
    "psycopg",
    "psycopg2",
    "pymysql",
    "asyncpg",
    "sqlalchemy",
}


def _iter_python_files(directory: Path) -> list[Path]:
    if not directory.exists():
        return []
    return sorted(
        p for p in directory.rglob("*.py") if "__pycache__" not in p.parts
    )


def _resolve_relative_base(file_path: Path, level: int, root: Path = PROJECT_ROOT) -> list[str]:
    """Resolve the base package segments for a relative import (`level >= 1`)."""
    try:
        rel_parts = list(file_path.resolve().relative_to(root.resolve()).parent.parts)
    except ValueError:
        rel_parts = list(file_path.parent.parts)

    up_levels = level - 1
    if up_levels == 0:
        return rel_parts
    if up_levels >= len(rel_parts):
        return []
    return rel_parts[:-up_levels]


def _extract_imports(file_path: Path, *, root: Path = PROJECT_ROOT) -> set[str]:
    """Extract fully-qualified imported module names, including relative imports."""
    tree = ast.parse(file_path.read_text(encoding="utf-8"), filename=str(file_path))
    imports: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.level > 0:
                base_parts = _resolve_relative_base(file_path, node.level, root=root)
                if node.module:
                    target = ".".join([*base_parts, node.module])
                    imports.add(target)
                    for alias in node.names:
                        if alias.name != "*":
                            imports.add(f"{target}.{alias.name}")
                else:
                    if base_parts:
                        base_mod = ".".join(base_parts)
                        imports.add(base_mod)
                        for alias in node.names:
                            if alias.name != "*":
                                imports.add(f"{base_mod}.{alias.name}")
                    else:
                        for alias in node.names:
                            if alias.name != "*":
                                imports.add(alias.name)
            elif node.module:
                imports.add(node.module)
                for alias in node.names:
                    if alias.name != "*":
                        imports.add(f"{node.module}.{alias.name}")
    return imports


def _top_level_package(module_name: str) -> str:
    return module_name.split(".")[0]


def _matches_module_prefix(module_name: str, prefix: str) -> bool:
    return module_name == prefix or module_name.startswith(f"{prefix}.")


def test_contracts_layer_has_no_outward_or_driver_dependencies() -> None:
    forbidden_internal_prefixes = (
        "backend.stages",
        "backend.orchestrator",
        "backend.adapters",
        "backend.observability",
        "backend.api",
        "backend.stubs",
        "backend.bootstrap",
    )
    forbidden_external = FORBIDDEN_CONCRETE_DRIVERS | {"fastapi", "sqlglot"}

    violations: list[str] = []
    for py_file in _iter_python_files(BACKEND_ROOT / "contracts"):
        for mod in _extract_imports(py_file):
            if any(_matches_module_prefix(mod, pref) for pref in forbidden_internal_prefixes):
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
            if _matches_module_prefix(mod, "backend.stages"):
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
                if _matches_module_prefix(mod, "backend.adapters"):
                    violations.append(
                        f"{layer}/{py_file.name} directly imports concrete adapter '{mod}'"
                    )

    assert not violations, "DIP boundary violated:\n" + "\n".join(violations)


def test_api_layer_does_not_bypass_orchestrator() -> None:
    forbidden_prefixes = ("backend.stages", "backend.adapters", "backend.stubs")
    violations: list[str] = []
    for py_file in _iter_python_files(BACKEND_ROOT / "api"):
        for mod in _extract_imports(py_file):
            if any(_matches_module_prefix(mod, pref) for pref in forbidden_prefixes):
                violations.append(f"api/{py_file.name} directly imports '{mod}'")
            if _top_level_package(mod) in FORBIDDEN_CONCRETE_DRIVERS:
                violations.append(f"api/{py_file.name} directly imports concrete driver '{mod}'")

    assert not violations, "API layer boundary violated:\n" + "\n".join(violations)


def test_adapters_layer_does_not_depend_on_stages_orchestrator_or_api() -> None:
    forbidden_prefixes = ("backend.stages", "backend.orchestrator", "backend.api")
    violations: list[str] = []
    for py_file in _iter_python_files(BACKEND_ROOT / "adapters"):
        for mod in _extract_imports(py_file):
            if any(_matches_module_prefix(mod, pref) for pref in forbidden_prefixes):
                violations.append(f"adapters/{py_file.name} imports forbidden module '{mod}'")

    assert not violations, "Adapters layer boundary violated:\n" + "\n".join(violations)


def test_observability_layer_stays_pure() -> None:
    forbidden_prefixes = (
        "backend.stages",
        "backend.orchestrator",
        "backend.adapters",
        "backend.api",
        "backend.stubs",
        "backend.bootstrap",
    )
    violations: list[str] = []
    for py_file in _iter_python_files(BACKEND_ROOT / "observability"):
        for mod in _extract_imports(py_file):
            if any(_matches_module_prefix(mod, pref) for pref in forbidden_prefixes):
                violations.append(f"observability/{py_file.name} imports forbidden module '{mod}'")
            if _top_level_package(mod) in FORBIDDEN_CONCRETE_DRIVERS:
                violations.append(
                    f"observability/{py_file.name} imports forbidden concrete driver '{mod}'"
                )

    assert not violations, "Observability layer boundary violated:\n" + "\n".join(violations)


def test_architecture_guard_resolves_relative_and_package_imports(tmp_path: Path) -> None:
    """Self-test ensuring relative imports and package-level adapter imports cannot bypass the guard."""
    stages_dir = tmp_path / "backend" / "stages"
    stages_dir.mkdir(parents=True)
    sample = stages_dir / "generator.py"
    sample.write_text(
        "\n".join(
            [
                "from . import validator",
                "from .repairer import SQLRepairer",
                "from ..adapters.database import sqlite_adapter",
                "from backend import adapters",
                "import sqlite3",
            ]
        ),
        encoding="utf-8",
    )

    extracted = _extract_imports(sample, root=tmp_path)
    assert "backend.stages.validator" in extracted
    assert "backend.stages.repairer" in extracted
    assert "backend.adapters.database.sqlite_adapter" in extracted
    assert "backend.adapters" in extracted
    assert "sqlite3" in extracted
