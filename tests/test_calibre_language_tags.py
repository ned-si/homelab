"""apps/books/language-tags.yaml: the EN/FR/ES tags follow the Calibre language (#2794).

language_tags.py is loaded from the ConfigMap and run against a temporary
SQLite file with the tables and triggers of Calibre's metadata.db that it
touches (no real titles).
"""
import importlib.util
import json
import sqlite3
import subprocess

import pytest

from conftest import REPO

MANIFEST = REPO / "apps/books/language-tags.yaml"
CALIBRE_WEB = REPO / "apps/books/calibre-web.yaml"
SOURCE = subprocess.run(["yq", '.data["language_tags.py"] | select(. != null)', str(MANIFEST)],
                        capture_output=True, text=True, check=True).stdout

# From a Calibre library's metadata.db (`.schema`), the parts the job uses.
SCHEMA = """
CREATE TABLE books (id INTEGER PRIMARY KEY, title TEXT NOT NULL DEFAULT 'Unknown');
CREATE TABLE tags (id INTEGER PRIMARY KEY, name TEXT NOT NULL COLLATE NOCASE,
                   link TEXT NOT NULL DEFAULT '', UNIQUE (name));
CREATE TABLE books_tags_link (id INTEGER PRIMARY KEY, book INTEGER NOT NULL,
                              tag INTEGER NOT NULL, UNIQUE(book, tag));
CREATE TABLE languages (id INTEGER PRIMARY KEY, lang_code TEXT NOT NULL COLLATE NOCASE,
                        link TEXT NOT NULL DEFAULT '', UNIQUE(lang_code));
CREATE TABLE books_languages_link (id INTEGER PRIMARY KEY, book INTEGER NOT NULL,
                                   lang_code INTEGER NOT NULL,
                                   item_order INTEGER NOT NULL DEFAULT 0, UNIQUE(book, lang_code));
CREATE TABLE metadata_dirtied (id INTEGER PRIMARY KEY, book INTEGER NOT NULL, UNIQUE(book));
CREATE TRIGGER fkc_insert_books_tags_link
    BEFORE INSERT ON books_tags_link
    BEGIN
      SELECT CASE
          WHEN (SELECT id from books WHERE id=NEW.book) IS NULL
          THEN RAISE(ABORT, 'Foreign key violation: book not in books')
          WHEN (SELECT id from tags WHERE id=NEW.tag) IS NULL
          THEN RAISE(ABORT, 'Foreign key violation: tag not in tags')
      END;
    END;
"""


@pytest.fixture(scope="module")
def mod(tmp_path_factory):
    path = tmp_path_factory.mktemp("language-tags") / "language_tags.py"
    path.write_text(SOURCE)
    spec = importlib.util.spec_from_file_location("language_tags", path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def library(path, books):
    """books: {id: (languages, tags)}."""
    con = sqlite3.connect(path)
    con.executescript(SCHEMA)
    for book, (langs, tags) in books.items():
        con.execute("INSERT INTO books (id) VALUES (?)", (book,))
        for i, code in enumerate(langs):
            con.execute("INSERT OR IGNORE INTO languages (lang_code) VALUES (?)", (code,))
            con.execute("INSERT INTO books_languages_link (book, lang_code, item_order) "
                        "SELECT ?, id, ? FROM languages WHERE lang_code = ?", (book, i, code))
        for tag in tags:
            con.execute("INSERT OR IGNORE INTO tags (name) VALUES (?)", (tag,))
            con.execute("INSERT INTO books_tags_link (book, tag) SELECT ?, id FROM tags WHERE name = ?",
                        (book, tag))
    con.commit()
    con.close()


def tags_of(path):
    con = sqlite3.connect(path)
    rows = con.execute("SELECT bt.book, t.name FROM books_tags_link bt JOIN tags t ON t.id = bt.tag").fetchall()
    con.close()
    out = {}
    for book, name in rows:
        out.setdefault(book, set()).add(name)
    return out


def run(mod, path, monkeypatch, capsys):
    monkeypatch.setattr(mod, "DB", str(path))
    assert mod.main() == 0
    return capsys.readouterr().out.strip()


def test_adds_the_tag_of_each_language(mod, tmp_path, monkeypatch, capsys):
    db = tmp_path / "metadata.db"
    library(db, {
        1: (["eng"], []),
        2: (["fra"], ["Manga"]),
        3: (["spa"], []),
        4: (["eng", "fra"], []),
        5: ([], ["Fantasy"]),       # no language: nothing
        6: (["deu"], []),           # not mapped: nothing
        7: (["fra"], ["FR"]),       # already tagged
    })
    assert run(mod, db, monkeypatch, capsys) == "tagged 5 (EN 2, FR 2, ES 1), untagged 0"
    assert tags_of(db) == {
        1: {"EN"}, 2: {"Manga", "FR"}, 3: {"ES"}, 4: {"EN", "FR"},
        5: {"Fantasy"}, 7: {"FR"},
    }
    con = sqlite3.connect(db)
    dirtied = {r[0] for r in con.execute("SELECT book FROM metadata_dirtied")}
    assert con.execute("SELECT COUNT(*) FROM tags WHERE name = 'FR'").fetchone()[0] == 1
    con.close()
    assert dirtied == {1, 2, 3, 4}


def test_second_run_changes_nothing(mod, tmp_path, monkeypatch, capsys):
    db = tmp_path / "metadata.db"
    library(db, {1: (["eng"], []), 2: (["fra"], [])})
    run(mod, db, monkeypatch, capsys)
    before = tags_of(db)
    assert run(mod, db, monkeypatch, capsys) == "tagged 0, untagged 0"
    assert tags_of(db) == before


def test_tag_case(mod, tmp_path, monkeypatch, capsys):
    # A lower-case "en" counts as EN (COLLATE NOCASE).
    db = tmp_path / "metadata.db"
    library(db, {1: (["ENG"], ["en"])})
    assert run(mod, db, monkeypatch, capsys) == "tagged 0, untagged 0"
    assert tags_of(db) == {1: {"en"}}


def test_tags_follow_a_changed_language(mod, tmp_path, monkeypatch, capsys):
    # CWA imports a French CBZ as eng, the job tags it EN, set_metadata then
    # makes it fra and adds FR: the next run removes EN.
    db = tmp_path / "metadata.db"
    library(db, {1: (["eng"], ["BD"])})
    assert run(mod, db, monkeypatch, capsys) == "tagged 1 (EN 1), untagged 0"
    con = sqlite3.connect(db)
    con.execute("DELETE FROM metadata_dirtied")
    con.execute("UPDATE languages SET lang_code = 'fra' WHERE lang_code = 'eng'")
    con.execute("INSERT INTO tags (name) VALUES ('FR')")
    con.execute("INSERT INTO books_tags_link (book, tag) SELECT 1, id FROM tags WHERE name = 'FR'")
    con.commit()
    con.close()
    assert run(mod, db, monkeypatch, capsys) == "tagged 0, untagged 1 (EN 1)"
    assert tags_of(db) == {1: {"BD", "FR"}}
    con = sqlite3.connect(db)
    assert [r[0] for r in con.execute("SELECT book FROM metadata_dirtied")] == [1]
    con.close()


def test_stale_tags_and_books_without_language(mod, tmp_path, monkeypatch, capsys):
    # A language tag that matches none of the book's languages goes, also on
    # a book in another language; a book with no language keeps its tags.
    db = tmp_path / "metadata.db"
    library(db, {
        1: (["fra"], ["es", "Kids"]),
        2: (["deu"], ["EN"]),
        3: ([], ["FR"]),
        4: (["eng", "fra"], ["EN", "FR"]),
    })
    assert run(mod, db, monkeypatch, capsys) == "tagged 1 (FR 1), untagged 2 (EN 1, ES 1)"
    assert tags_of(db) == {1: {"Kids", "FR"}, 3: {"FR"}, 4: {"EN", "FR"}}


def test_missing_library_fails_without_creating_one(mod, tmp_path, monkeypatch):
    db = tmp_path / "metadata.db"
    monkeypatch.setattr(mod, "DB", str(db))
    with pytest.raises(sqlite3.OperationalError):
        mod.main()
    assert not db.exists()


def test_failure_rolls_back(mod, tmp_path, monkeypatch):
    # A write that fails half-way (here the ES insert) leaves no EN or FR tag.
    db = tmp_path / "metadata.db"
    library(db, {1: (["eng"], []), 2: (["fra"], []), 3: (["spa"], [])})
    con = sqlite3.connect(db)
    con.execute("CREATE TRIGGER no_es BEFORE INSERT ON tags WHEN NEW.name = 'ES' "
                "BEGIN SELECT RAISE(ABORT, 'test'); END")
    con.commit()
    con.close()
    monkeypatch.setattr(mod, "DB", str(db))
    with pytest.raises(sqlite3.IntegrityError):
        mod.main()
    assert tags_of(db) == {}


def test_waits_for_another_writer(mod, tmp_path, monkeypatch):
    # calibredb holding the write lock: the job waits, it does not write
    # beside it (timeout shortened for the test).
    db = tmp_path / "metadata.db"
    library(db, {1: (["eng"], [])})
    other = sqlite3.connect(db, isolation_level=None)
    other.execute("BEGIN IMMEDIATE")
    con = sqlite3.connect(f"file:{db}?mode=rw", uri=True, timeout=0.2, isolation_level=None)
    with pytest.raises(sqlite3.OperationalError, match="locked"):
        mod.tag_books(con)
    other.execute("ROLLBACK")
    assert mod.tag_books(con) == ({"EN": 1}, {})
    con.close()
    other.close()


def yq_json(path, expr):
    out = subprocess.run(["yq", "-o=json", "-I=0", expr, str(path)],
                         capture_output=True, text=True, check=True).stdout
    return [json.loads(line) for line in out.splitlines() if line.strip()]


def test_job_writes_calibre_webs_library(mod):
    # The job's metadata.db is the one Calibre-Web reads: same NFS export and
    # subPath, and the script's default path under the mount.
    job = yq_json(MANIFEST, 'select(.kind == "CronJob")')[0]
    pod = job["spec"]["jobTemplate"]["spec"]["template"]["spec"]
    web = yq_json(CALIBRE_WEB, 'select(.kind == "Deployment")')[0]["spec"]["template"]["spec"]

    def library_mount(spec, container):
        c = next(c for c in spec["containers"] if c["name"] == container)
        m = next(m for m in c["volumeMounts"] if m["name"] == "library" and m["mountPath"] == "/calibre-library")
        v = next(v for v in spec["volumes"] if v["name"] == "library")
        return v["nfs"], m["subPath"]

    assert library_mount(pod, "tags") == library_mount(web, "calibre-web")
    assert mod.DB == "/calibre-library/metadata.db"
    assert job["spec"]["suspend"] is False
    assert job["spec"]["concurrencyPolicy"] == "Forbid"
    active = (REPO / "ci/active-cronjobs.txt").read_text().splitlines()
    assert "books/calibre-language-tags" in active
