import sqlite3

import pytest

from mp.db import SCHEMA_VERSION, Database


def columns(path, table):
    conn = sqlite3.connect(path)
    try:
        return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    finally:
        conn.close()


def test_a_new_database_has_the_current_schema(tmp_path):
    path = tmp_path / "new.db"
    Database(path)
    conn = sqlite3.connect(path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    conn.close()
    assert {"total_results", "total_at"} <= columns(path, "feeds")


@pytest.mark.skipif(sqlite3.sqlite_version_info < (3, 35), reason="needs ALTER TABLE DROP COLUMN")
def test_a_version_1_database_is_upgraded_and_keeps_its_data(tmp_path):
    path = tmp_path / "old.db"
    Database(path)
    conn = sqlite3.connect(path)
    conn.execute("INSERT INTO feeds (key, query) VALUES ('k', 'fiets')")
    conn.execute("ALTER TABLE feeds DROP COLUMN total_results")
    conn.execute("ALTER TABLE feeds DROP COLUMN total_at")
    conn.execute("ALTER TABLE results DROP COLUMN price_known")
    conn.execute("ALTER TABLE users DROP COLUMN email")
    conn.execute("ALTER TABLE searches DROP COLUMN link")
    conn.execute("ALTER TABLE searches DROP COLUMN filters")
    conn.execute("ALTER TABLE feeds DROP COLUMN filters")
    conn.execute("ALTER TABLE results DROP COLUMN details")
    conn.execute("ALTER TABLE results DROP COLUMN price_before")
    conn.execute("ALTER TABLE results DROP COLUMN price_dropped_at")
    conn.execute("PRAGMA user_version = 1")
    conn.commit()
    conn.close()
    assert "total_results" not in columns(path, "feeds")

    Database(path)  # opening it upgrades it, all the way

    assert {"total_results", "total_at"} <= columns(path, "feeds")
    assert "price_known" in columns(path, "results")
    assert "email" in columns(path, "users")
    conn = sqlite3.connect(path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    assert conn.execute("SELECT query FROM feeds").fetchone()[0] == "fiets"
    conn.close()


def test_a_newer_database_is_refused(tmp_path):
    path = tmp_path / "future.db"
    Database(path)
    conn = sqlite3.connect(path)
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    conn.commit()
    conn.close()
    with pytest.raises(RuntimeError):
        Database(path)


@pytest.mark.skipif(sqlite3.sqlite_version_info < (3, 35), reason="needs ALTER TABLE DROP COLUMN")
def test_upgrade_to_3_marks_listings_without_a_real_price(tmp_path):
    path = tmp_path / "v2.db"
    Database(path)
    conn = sqlite3.connect(path)
    conn.execute("INSERT INTO users (id, name, created_at) VALUES (1, 'u', 0)")
    conn.execute("INSERT INTO searches (id, user_id, query, kind, interval_minutes, created_at) "
                 "VALUES (1, 1, 'q', 'follow', 30, 0)")
    for number, text in enumerate(["€ 25.00", "€ 0.00", "Gratis", "Bieden", "Zie omschrijving", "Ruilen"]):
        conn.execute("INSERT INTO results (search_id, listing_id, price_text, first_seen_at) VALUES (1, ?, ?, 0)",
                     (f"m{number}", text))
    conn.execute("INSERT INTO results (search_id, listing_id, first_seen_at, state) VALUES (1, 'gone', 0, 'hidden')")
    conn.execute("ALTER TABLE results DROP COLUMN price_known")
    conn.execute("ALTER TABLE users DROP COLUMN email")
    conn.execute("ALTER TABLE searches DROP COLUMN link")
    conn.execute("ALTER TABLE searches DROP COLUMN filters")
    conn.execute("ALTER TABLE feeds DROP COLUMN filters")
    conn.execute("ALTER TABLE results DROP COLUMN details")
    conn.execute("ALTER TABLE results DROP COLUMN price_before")
    conn.execute("ALTER TABLE results DROP COLUMN price_dropped_at")
    conn.execute("PRAGMA user_version = 2")
    conn.commit()
    conn.close()

    Database(path)

    conn = sqlite3.connect(path)
    flags = dict(conn.execute("SELECT price_text, price_known FROM results WHERE price_text IS NOT NULL"))
    assert flags == {"€ 25.00": 1, "€ 0.00": 1, "Gratis": 1, "Bieden": 0, "Zie omschrijving": 0, "Ruilen": 0}
    # A tombstone has no text; it is never shown, so the default is fine.
    assert conn.execute("SELECT price_known FROM results WHERE listing_id = 'gone'").fetchone()[0] == 1
    conn.close()


@pytest.mark.skipif(sqlite3.sqlite_version_info < (3, 35), reason="needs ALTER TABLE DROP COLUMN")
def test_upgrade_to_4_adds_the_profile_email(tmp_path):
    path = tmp_path / "v3.db"
    Database(path)
    conn = sqlite3.connect(path)
    conn.execute("INSERT INTO users (id, name, created_at) VALUES (1, 'u', 0)")
    conn.execute("ALTER TABLE users DROP COLUMN email")
    conn.execute("ALTER TABLE searches DROP COLUMN link")
    conn.execute("ALTER TABLE searches DROP COLUMN filters")
    conn.execute("ALTER TABLE feeds DROP COLUMN filters")
    conn.execute("ALTER TABLE results DROP COLUMN details")
    conn.execute("ALTER TABLE results DROP COLUMN price_before")
    conn.execute("ALTER TABLE results DROP COLUMN price_dropped_at")
    conn.execute("PRAGMA user_version = 3")
    conn.commit()
    conn.close()

    Database(path)

    conn = sqlite3.connect(path)
    assert conn.execute("SELECT name, email FROM users").fetchone() == ("u", None)
    conn.close()


@pytest.mark.skipif(sqlite3.sqlite_version_info < (3, 35), reason="needs ALTER TABLE DROP COLUMN")
def test_upgrade_to_5_adds_the_search_link(tmp_path):
    path = tmp_path / "v4.db"
    Database(path)
    conn = sqlite3.connect(path)
    conn.execute("ALTER TABLE searches DROP COLUMN link")
    conn.execute("ALTER TABLE searches DROP COLUMN filters")
    conn.execute("ALTER TABLE feeds DROP COLUMN filters")
    conn.execute("ALTER TABLE results DROP COLUMN details")
    conn.execute("ALTER TABLE results DROP COLUMN price_before")
    conn.execute("ALTER TABLE results DROP COLUMN price_dropped_at")
    conn.execute("PRAGMA user_version = 4")
    conn.commit()
    conn.close()

    Database(path)

    assert {"link", "filters"} <= columns(path, "searches")
    assert "filters" in columns(path, "feeds")


@pytest.mark.skipif(sqlite3.sqlite_version_info < (3, 35), reason="needs ALTER TABLE DROP COLUMN")
def test_upgrade_to_6_adds_details_and_price_drops(tmp_path):
    path = tmp_path / "v5.db"
    Database(path)
    conn = sqlite3.connect(path)
    conn.execute("ALTER TABLE results DROP COLUMN details")
    conn.execute("ALTER TABLE results DROP COLUMN price_before")
    conn.execute("ALTER TABLE results DROP COLUMN price_dropped_at")
    conn.execute("PRAGMA user_version = 5")
    conn.commit()
    conn.close()

    Database(path)

    assert {"details", "price_before", "price_dropped_at"} <= columns(path, "results")
