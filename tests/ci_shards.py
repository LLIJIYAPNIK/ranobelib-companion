"""Deterministic test classification and sharding for parallel CI runs.

Splits ``tests/test_*.py`` into two disjoint suites:
- ``unit``: test modules that do not touch PostgreSQL (run without a DB service).
- ``postgres``: test modules that directly or transitively import PostgreSQL helpers
  (``tests.db_reset``, ``psycopg``, or ``app.db.connection``), partitioned across N
  parallel shards using Longest-Processing-Time (LPT) bin packing by test function count.

Usage:
    uv run python -m tests.ci_shards run --suite unit -- -q
    uv run python -m tests.ci_shards run --suite postgres --shard 1 --shards 6 -- -q
    uv run python -m tests.ci_shards list --suite postgres --shard 1 --shards 6
"""

from __future__ import annotations

import argparse
import ast
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TESTS_DIR = REPO_ROOT / "tests"


def _is_direct_postgres_import(node: ast.AST) -> bool:
    if isinstance(node, ast.ImportFrom) and node.module:
        mod = node.module
        if node.level == 0:
            if mod in ("tests.db_reset", "psycopg", "app.db.connection"):
                return True
            if mod.startswith("psycopg."):
                return True
            if mod == "tests" and any(alias.name == "db_reset" for alias in node.names):
                return True
            if mod == "app.db" and any(alias.name == "connection" for alias in node.names):
                return True
        elif node.level == 1 and (mod == "db_reset" or mod.startswith("db_reset.")):
            return True
    elif isinstance(node, ast.ImportFrom) and node.level == 1 and node.module is None:
        if any(alias.name == "db_reset" for alias in node.names):
            return True
    elif isinstance(node, ast.Import):
        for alias in node.names:
            name = alias.name
            if name in ("tests.db_reset", "psycopg", "app.db.connection") or name.startswith(
                "psycopg."
            ):
                return True
    return False


def _sibling_test_imports(tree: ast.AST) -> set[str]:
    deps: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module:
                if node.module == "tests":
                    deps.update(alias.name for alias in node.names)
                elif node.module.startswith("tests."):
                    deps.add(node.module.split(".")[1])
            elif node.level == 1:
                if node.module is None:
                    deps.update(alias.name for alias in node.names)
                else:
                    deps.add(node.module.split(".")[0])
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("tests."):
                    deps.add(alias.name.split(".")[1])
    return deps


def classify_test_files(tests_dir: Path = DEFAULT_TESTS_DIR) -> tuple[list[Path], list[Path]]:
    """Return ``(unit_files, postgres_files)`` for all ``test_*.py`` in ``tests_dir``.

    Uses AST import inspection + transitive closure across sibling modules in ``tests/``,
    so a test file that imports fixtures/helpers from a Postgres test module (e.g.
    ``tests.test_admin_auth``) is automatically placed in ``postgres_files``.
    """
    all_py = sorted(p for p in tests_dir.glob("*.py") if p.is_file())
    direct_pg: set[str] = set()
    deps_by_mod: dict[str, set[str]] = {}

    for path in all_py:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        mod = path.stem
        deps_by_mod[mod] = _sibling_test_imports(tree)
        if any(_is_direct_postgres_import(node) for node in ast.walk(tree)):
            direct_pg.add(mod)

    pg_mods = set(direct_pg)
    changed = True
    while changed:
        changed = False
        for mod, deps in deps_by_mod.items():
            if mod not in pg_mods and (deps & pg_mods):
                pg_mods.add(mod)
                changed = True

    test_files = sorted(p for p in all_py if p.name.startswith("test_"))
    unit_files = [p for p in test_files if p.stem not in pg_mods]
    postgres_files = [p for p in test_files if p.stem in pg_mods]
    return unit_files, postgres_files


def estimate_test_weight(path: Path) -> int:
    """Count ``def test_*`` / ``async def test_*`` definitions in ``path`` (min 1)."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    count = sum(
        1
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name.startswith("test_")
    )
    return max(count, 1)


def partition_shards(files: Sequence[Path], shard_count: int) -> list[list[Path]]:
    """Distribute ``files`` across ``shard_count`` balanced shards via LPT bin packing."""
    if shard_count < 1:
        raise ValueError("shard_count must be >= 1")

    weighted = sorted(
        ((estimate_test_weight(p), p) for p in files),
        key=lambda item: (-item[0], item[1].as_posix()),
    )
    bins: list[list[Path]] = [[] for _ in range(shard_count)]
    loads = [0] * shard_count

    for weight, path in weighted:
        target = min(range(shard_count), key=lambda idx: (loads[idx], idx))
        bins[target].append(path)
        loads[target] += weight

    return [sorted(bucket, key=lambda p: p.as_posix()) for bucket in bins]


def select_files(
    *,
    suite: str,
    shard: int | None = None,
    shards: int = 1,
    tests_dir: Path = DEFAULT_TESTS_DIR,
) -> list[Path]:
    unit_files, postgres_files = classify_test_files(tests_dir)
    if suite == "unit":
        pool = unit_files
    elif suite == "postgres":
        pool = postgres_files
    else:
        raise ValueError(f"Unknown suite: {suite!r}")

    if shard is None:
        if shards != 1:
            raise ValueError("--shards requires --shard")
        return pool

    if shards < 1 or not (1 <= shard <= shards):
        raise ValueError(f"--shard must be between 1 and {shards}, got {shard}")

    return partition_shards(pool, shards)[shard - 1]


def _display_path(path: Path) -> str:
    try:
        return path.relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return path.as_posix()


def main(argv: Sequence[str] | None = None) -> int:
    argv_list = list(sys.argv[1:] if argv is None else argv)
    if "--" in argv_list:
        sep = argv_list.index("--")
        cli_args, pytest_args = argv_list[:sep], argv_list[sep + 1 :]
    else:
        cli_args, pytest_args = argv_list, []

    parser = argparse.ArgumentParser(description="Select and run CI test shards.")
    parser.add_argument("action", choices=("list", "run"))
    parser.add_argument("--suite", required=True, choices=("unit", "postgres"))
    parser.add_argument("--shard", type=int, default=None, help="1-indexed shard number")
    parser.add_argument("--shards", type=int, default=1, help="Total number of shards")

    args = parser.parse_args(cli_args)
    selected = select_files(suite=args.suite, shard=args.shard, shards=args.shards)
    rel_paths = [_display_path(p) for p in selected]

    if args.action == "list":
        for p in rel_paths:
            print(p)
        return 0

    est_weight = sum(estimate_test_weight(p) for p in selected)
    shard_label = f" shard {args.shard}/{args.shards}" if args.shard is not None else ""
    print(
        f"[ci_shards] {args.suite}{shard_label}: "
        f"{len(rel_paths)} files (~{est_weight} test functions)",
        flush=True,
    )
    if not rel_paths:
        print("[ci_shards] No test files matched this shard.", flush=True)
        return 0

    cmd = [sys.executable, "-m", "pytest", *pytest_args, *rel_paths]
    return subprocess.run(cmd, cwd=REPO_ROOT).returncode


if __name__ == "__main__":
    raise SystemExit(main())
