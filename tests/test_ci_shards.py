"""Guarantees that CI test sharding never drops or duplicates any test module."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from app.auth.passwords import hash_password, verify_password
from tests.ci_shards import (
    DEFAULT_TESTS_DIR,
    classify_test_files,
    main,
    partition_shards,
    select_files,
)


def test_unit_and_postgres_partition_all_test_files_without_gaps_or_overlap() -> None:
    all_tests = sorted(DEFAULT_TESTS_DIR.glob("test_*.py"))
    unit_files, postgres_files = classify_test_files(DEFAULT_TESTS_DIR)

    unit_set = set(unit_files)
    pg_set = set(postgres_files)

    assert unit_set.isdisjoint(pg_set)
    assert sorted(unit_set | pg_set) == all_tests
    assert unit_files
    assert postgres_files


def test_known_postgres_and_unit_modules_are_classified_accurately() -> None:
    unit_files, postgres_files = classify_test_files(DEFAULT_TESTS_DIR)
    unit_names = {p.name for p in unit_files}
    pg_names = {p.name for p in postgres_files}

    # Direct Postgres users and subprocess startup tests
    assert "test_chapters.py" in pg_names
    assert "test_db_users.py" in pg_names
    assert "test_production_startup.py" in pg_names

    # Transitive Postgres users (import helpers from tests.test_admin_auth)
    assert "test_admin_audit_screen.py" in pg_names
    assert "test_admin_kit.py" in pg_names
    assert "test_admin_responsive.py" in pg_names

    # Pure non-Postgres unit tests
    assert "test_auth_passwords.py" in unit_names
    assert "test_ci_shards.py" in unit_names
    assert "test_jobs_download.py" in unit_names


def test_postgres_shards_cover_exact_postgres_set_for_multiple_shard_counts() -> None:
    _, postgres_files = classify_test_files(DEFAULT_TESTS_DIR)

    for shard_count in (1, 4, 6):
        shards = partition_shards(postgres_files, shard_count)
        assert len(shards) == shard_count
        assert all(shards)

        flattened = [path for bucket in shards for path in bucket]
        assert len(flattened) == len(set(flattened))
        assert set(flattened) == set(postgres_files)

    # Spot-check select_files() 1-indexed slicing against partition_shards().
    six_shards = partition_shards(postgres_files, 6)
    assert select_files(suite="postgres", shard=1, shards=6) == six_shards[0]
    assert select_files(suite="postgres", shard=6, shards=6) == six_shards[5]


def test_cli_run_forwards_pytest_args_after_double_dash(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}

    def fake_run(cmd: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
        captured["cmd"] = cmd
        captured["cwd"] = cwd
        return subprocess.CompletedProcess(cmd, returncode=0)

    monkeypatch.setattr(subprocess, "run", fake_run)
    rc = main(["run", "--suite", "postgres", "--shard", "2", "--shards", "6", "--", "-q", "-x"])
    assert rc == 0
    cmd = captured["cmd"]
    assert isinstance(cmd, list)
    assert cmd[1:5] == ["-m", "pytest", "-q", "-x"]
    assert len(cmd) > 5
    assert all(arg.startswith("tests/test_") for arg in cmd[5:])


def test_transitive_closure_and_lpt_balancing_on_synthetic_directory(tmp_path: Path) -> None:
    (tmp_path / "db_reset.py").write_text("import psycopg\n", encoding="utf-8")
    (tmp_path / "helper_pg.py").write_text("from tests.db_reset import x\n", encoding="utf-8")
    (tmp_path / "test_transitive.py").write_text(
        "from tests.helper_pg import y\ndef test_one(): pass\n", encoding="utf-8"
    )
    (tmp_path / "test_heavy_pg.py").write_text(
        "from tests.db_reset import x\n"
        + "".join(f"def test_{i}(): pass\n" for i in range(6)),
        encoding="utf-8",
    )
    (tmp_path / "test_med_pg.py").write_text(
        "import psycopg\n" + "".join(f"def test_{i}(): pass\n" for i in range(4)),
        encoding="utf-8",
    )
    (tmp_path / "test_pure_unit.py").write_text(
        "# mentions db_reset only in a comment\ndef test_ok(): pass\n", encoding="utf-8"
    )

    unit_files, pg_files = classify_test_files(tmp_path)
    assert [p.name for p in unit_files] == ["test_pure_unit.py"]
    assert [p.name for p in pg_files] == [
        "test_heavy_pg.py",
        "test_med_pg.py",
        "test_transitive.py",
    ]

    shards = partition_shards(pg_files, 2)
    # 6 goes to shard 0; 4 and 1 go to shard 1 (loads: 6 vs 5).
    assert [p.name for p in shards[0]] == ["test_heavy_pg.py"]
    assert [p.name for p in shards[1]] == ["test_med_pg.py", "test_transitive.py"]


def test_fast_bcrypt_fixture_uses_4_rounds_and_verifies_real_hashes() -> None:
    password_hash = hash_password("hunter2pass")
    assert password_hash.startswith("$2b$04$")
    assert verify_password("hunter2pass", password_hash)
    assert not verify_password("wrong-password", password_hash)
