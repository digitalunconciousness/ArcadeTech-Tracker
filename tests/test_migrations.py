# Copyright Greybard Diagnostic and Design. AGPL-3.0 with an attribution term: see NOTICE.
"""The migrations build the schema from an empty database, downgrade cleanly, and
match the models."""

import secrets

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from flask_migrate import downgrade, upgrade
from sqlalchemy import create_engine, text

from app.extensions import db


def test_upgrade_downgrade_upgrade_from_empty(app, tdb, monkeypatch):
    name = f"{tdb.name}_mig{secrets.token_hex(2)}"
    tdb.create_database(name)
    url = tdb.url("owner", database=name)
    monkeypatch.setenv("MIGRATE_DATABASE_URL", url)
    engine = create_engine(url)

    def objects():
        with engine.connect() as c:
            t = c.execute(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public' "
                               "ORDER BY 1")).scalars().all()
            f = c.execute(text("SELECT proname FROM pg_proc p JOIN pg_namespace n "
                               "ON n.oid = p.pronamespace WHERE nspname = 'public' ORDER BY 1"
                               )).scalars().all()
        return t, f

    try:
        with app.app_context():
            upgrade()
            tables, functions = objects()
            assert {"app_user", "audit_log", "doc_counter", "shop_setting", "customer", "asset"} \
                <= set(tables)
            assert functions == ["allocation_apply", "allocation_guard", "asset_no_cycle",
                                 "asset_tag_immutable", "audit_log_append_only", "audit_row",
                                 "bank_line_guard", "bank_match_guard",
                                 "bank_reconciliation_guard", "credit_memo_frozen", "credit_memo_line_frozen",
                                 "estimate_child_frozen", "estimate_frozen", "invoice_frozen",
                                 "invoice_line_frozen", "payment_guard",
                                 "payment_reversal_complete", "po_line_guard", "set_updated_at",
                                 "stock_move_lot_guard", "wo_line_billed_guard"]
            with engine.connect() as c:
                assert c.execute(text("SELECT count(*) FROM shop_setting")).scalar() == 1

            downgrade(revision="base")
            assert objects() == (["alembic_version"], [])

            upgrade()
            assert objects() == (tables, functions)
    finally:
        engine.dispose()
        tdb.drop_database(name)


def test_0025_keeps_devices_working_and_its_downgrade_restores_audit_row(app, tdb, monkeypatch):
    """0025 replaces audit_row(), the trigger on every audited table: the replacement keeps
    SECURITY DEFINER, the search_path and the grants, and the downgrade puts back the exact
    function 0024 left. Devices already there keep their jobs; new ones start without."""
    name = f"{tdb.name}_dev{secrets.token_hex(2)}"
    tdb.create_database(name)
    url = tdb.url("owner", database=name)
    monkeypatch.setenv("MIGRATE_DATABASE_URL", url)
    engine = create_engine(url)
    function = text("SELECT pg_get_functiondef(p.oid), p.prosecdef, p.proconfig, "
                    "CAST(p.proacl AS text), p.proowner FROM pg_proc p "
                    "WHERE p.proname = 'audit_row'")
    columns = text("SELECT table_name, column_name, data_type, is_nullable, column_default "
                   "FROM information_schema.columns WHERE table_schema = 'public' "
                   "AND table_name IN ('device', 'audit_log') ORDER BY 1, 2")

    def state():
        with engine.connect() as c:
            return c.execute(function).one(), c.execute(columns).all()

    try:
        with app.app_context():
            upgrade(revision="0024_hardening")
            before = state()
            with engine.begin() as c:
                c.execute(text("INSERT INTO device (name, public_id, token_hash) "
                               "VALUES ('old-pi', 'aaaaaaaaaaaa', 'x')"))
            upgrade(revision="0025_device_actor")
            (body, *settings), _ = state()
            assert "shop.device_id" in body and "device_id, table_name" in body
            assert settings == list(before[0][1:])      # definer, search_path, grants, owner
            with engine.begin() as c:
                assert c.execute(text("SELECT name, jobs, acts_as_user_id FROM device")).all() \
                    == [("old-pi", True, None)]
                c.execute(text("INSERT INTO device (name, public_id, token_hash) "
                               "VALUES ('new-pi', 'bbbbbbbbbbbb', 'x')"))
                assert c.execute(text("SELECT jobs FROM device WHERE name = 'new-pi'")) \
                    .scalar() is False
                c.execute(text("SELECT set_config('shop.device_id', CAST(id AS text), true) "
                               "FROM device WHERE name = 'old-pi'"))
                c.execute(text("UPDATE device SET notes = 'via itself' WHERE name = 'old-pi'"))
                assert c.execute(text(
                    "SELECT d.name FROM audit_log a JOIN device d ON d.id = a.device_id "
                    "WHERE a.table_name = 'device' AND a.action = 'U'")).all() == [("old-pi",)]
            downgrade(revision="0024_hardening")
            assert state() == before
            with engine.connect() as c:               # the log keeps its rows
                assert c.execute(text("SELECT count(*) FROM audit_log WHERE "
                                      "table_name = 'device'")).scalar() == 3
            upgrade()
    finally:
        engine.dispose()
        tdb.drop_database(name)


def test_0026_adds_the_rom_tables_and_its_downgrade_drops_them(app, tdb, monkeypatch):
    """0026 adds rom_file, rom_dump and rom_burn (GATBOX's ROM images, contract v1 capability
    roms) and nothing else; the downgrade takes the three away and leaves the rest alone."""
    name = f"{tdb.name}_rom{secrets.token_hex(2)}"
    tdb.create_database(name)
    url = tdb.url("owner", database=name)
    monkeypatch.setenv("MIGRATE_DATABASE_URL", url)
    engine = create_engine(url)
    rom_tables = text("SELECT tablename FROM pg_tables WHERE schemaname = 'public' "
                      "AND tablename LIKE 'rom\\_%' ORDER BY 1")

    def present():
        with engine.connect() as c:
            return [r[0] for r in c.execute(rom_tables)]

    try:
        with app.app_context():
            upgrade(revision="0025_device_actor")
            assert present() == []
            upgrade()
            assert present() == ["rom_burn", "rom_dump", "rom_file"]
            downgrade(revision="0025_device_actor")
            assert present() == []
            with engine.connect() as c:                  # the devices table is still there
                assert c.execute(text("SELECT count(*) FROM device")).scalar() == 0
            upgrade()
            assert present() == ["rom_burn", "rom_dump", "rom_file"]
    finally:
        engine.dispose()
        tdb.drop_database(name)


def test_0027_adds_the_library_tables_and_its_downgrade_drops_them(app, tdb, monkeypatch):
    """0027 adds library_record and library_state (the read-only copy of the GATBOX archive's
    games) and nothing else; the downgrade takes the two away and leaves the rest alone."""
    name = f"{tdb.name}_lib{secrets.token_hex(2)}"
    tdb.create_database(name)
    url = tdb.url("owner", database=name)
    monkeypatch.setenv("MIGRATE_DATABASE_URL", url)
    engine = create_engine(url)
    library_tables = text("SELECT tablename FROM pg_tables WHERE schemaname = 'public' "
                          "AND tablename LIKE 'library\\_%' ORDER BY 1")

    def present():
        with engine.connect() as c:
            return [r[0] for r in c.execute(library_tables)]

    try:
        with app.app_context():
            upgrade(revision="0026_rom_files")
            assert present() == []
            upgrade()
            assert present() == ["library_record", "library_state"]
            downgrade(revision="0026_rom_files")
            assert present() == []
            with engine.connect() as c:                  # the ROM tables are still there
                assert c.execute(text("SELECT count(*) FROM rom_file")).scalar() == 0
            upgrade()
            assert present() == ["library_record", "library_state"]
    finally:
        engine.dispose()
        tdb.drop_database(name)


def test_models_match_migrations(app):
    with app.app_context(), db.engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), db.metadata)
    assert diff == []


def test_migrations_refuse_a_non_utf8_database(app, tdb, monkeypatch, capfd):
    """A cluster initialised without a UTF-8 locale gives SQL_ASCII databases; psycopg
    then returns bytes and SQLAlchemy dies with a TypeError. Refuse it, clearly."""
    import pytest
    from psycopg import sql

    name = f"{tdb.name}_ascii"
    with tdb.admin("postgres") as c:
        c.execute(sql.SQL(
            "CREATE DATABASE {} OWNER {} TEMPLATE template0 ENCODING 'SQL_ASCII' LOCALE 'C'"
        ).format(sql.Identifier(name), sql.Identifier(tdb.owner)))
    monkeypatch.setenv("MIGRATE_DATABASE_URL", tdb.url("owner", database=name))
    try:
        # Flask-Migrate turns the RuntimeError into a logged one-line error and exit 1.
        with app.app_context(), pytest.raises(SystemExit) as exc:
            upgrade()
        assert exc.value.code == 1
        assert "has encoding SQL_ASCII; shop-hub needs UTF8" in capfd.readouterr().err
    finally:
        tdb.drop_database(name)


def test_read_only_alembic_commands_work_from_a_fresh_cli(app):
    """`flask db heads/current/history` load the revision files without running env.py.
    deploy.sh relies on them; they once failed with "No module named 'sqlhelpers'"
    because only env.py put migrations/ on sys.path."""
    import os
    import subprocess
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    flask = str(Path(sys.executable).with_name("flask"))
    for cmd, expect in (("heads", "0028_desk_synthwave (head)"),
                        ("current", "0028_desk_synthwave (head)"),
                        ("history", "0001_foundation -> 0002_seed_settings")):
        run = subprocess.run([flask, "--app", "wsgi", "db", cmd], cwd=root, env=dict(os.environ),
                             capture_output=True, text=True, timeout=60)
        assert run.returncode == 0, run.stderr[-800:]
        assert expect in run.stdout, (cmd, run.stdout)
