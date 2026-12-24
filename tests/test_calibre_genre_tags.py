"""apps/books/language-tags.yaml: a new book takes the genre tags of its series (#2828).

genre_tags.py is loaded from the ConfigMap and run against a temporary
SQLite file with the tables of Calibre's metadata.db that it touches (no
real titles).
"""
import importlib.util
import json
import sqlite3
import subprocess

import pytest

from conftest import REPO
from test_calibre_language_tags import SCHEMA

MANIFEST = REPO / "apps/books/language-tags.yaml"
SOURCE = subprocess.run(["yq", '.data["genre_tags.py"] | select(. != null)', str(MANIFEST)],
                        capture_output=True, text=True, check=True).stdout

SERIES = """
CREATE TABLE books_series_link (id INTEGER PRIMARY KEY, book INTEGER NOT NULL,
                                series INTEGER NOT NULL, UNIQUE(book));
"""


@pytest.fixture(scope="module")
def mod(tmp_path_factory):
    path = tmp_path_factory.mktemp("genre-tags") / "genre_tags.py"
    path.write_text(SOURCE)
    spec = importlib.util.spec_from_file_location("genre_tags", path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def library(path, books):
    """books: {id: (series id or None, tags)}."""
    con = sqlite3.connect(path)
    con.executescript(SCHEMA + SERIES)
    for book, (series, tags) in books.items():
        con.execute("INSERT INTO books (id) VALUES (?)", (book,))
        if series is not None:
            con.execute("INSERT INTO books_series_link (book, series) VALUES (?, ?)", (book, series))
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


def dirtied(path):
    con = sqlite3.connect(path)
    out = {r[0] for r in con.execute("SELECT book FROM metadata_dirtied")}
    con.close()
    return out


def run(mod, path, monkeypatch, capsys):
    monkeypatch.setattr(mod, "DB", str(path))
    assert mod.main() == 0
    return capsys.readouterr().out.strip()


def test_new_volumes_take_their_series_genre(mod, tmp_path, monkeypatch, capsys):
    db = tmp_path / "metadata.db"
    library(db, {
        1: (10, ["Manga", "Kids", "FR"]),
        2: (10, ["Manga", "Kids", "EN"]),
        3: (10, ["FR"]),                    # new volume
        4: (10, []),                        # another new volume, same run
        5: (20, ["Fiction"]),
        6: (20, ["EN"]),                    # new volume, adult series
        7: (30, ["BD & comics", "Kids"]),
        8: (30, ["Kids"]),                  # Kids already set by hand
    })
    assert run(mod, db, monkeypatch, capsys) == \
        "genre-tagged 4 (Fiction 1, Manga 2, BD & comics 1, Kids 2), no genre 0"
    assert tags_of(db) == {
        1: {"Manga", "Kids", "FR"}, 2: {"Manga", "Kids", "EN"},
        3: {"Manga", "Kids", "FR"}, 4: {"Manga", "Kids"},
        5: {"Fiction"}, 6: {"Fiction", "EN"},
        7: {"BD & comics", "Kids"}, 8: {"BD & comics", "Kids"},
    }
    assert dirtied(db) == {3, 4, 6, 8}


def test_undecided_books_are_logged(mod, tmp_path, monkeypatch, capsys):
    db = tmp_path / "metadata.db"
    library(db, {
        1: (None, ["EN"]),                  # no series
        2: (10, ["FR"]),                    # series with no genre yet
        3: (10, []),
        4: (20, ["BD & comics", "Kids"]),   # series disagrees on Kids
        5: (20, ["BD & comics"]),
        6: (20, []),
        7: (30, ["Manga"]),                 # series disagrees on the genre
        8: (30, ["BD & comics"]),
        9: (30, ["Kids"]),
    })
    assert run(mod, db, monkeypatch, capsys) == "genre-tagged 0, no genre 5 (1, 2, 3, 6, 9)"
    assert tags_of(db)[9] == {"Kids"}
    assert 6 not in tags_of(db)
    assert dirtied(db) == set()


def test_existing_genre_is_kept(mod, tmp_path, monkeypatch, capsys):
    # A book with a genre is never retagged, even against its series, and a
    # genre tag in another case counts (COLLATE NOCASE).
    db = tmp_path / "metadata.db"
    library(db, {
        1: (10, ["manga"]),
        2: (10, ["Manga"]),
        3: (10, ["BD & comics"]),
        4: (20, ["fiction"]),
        5: (20, []),
    })
    assert run(mod, db, monkeypatch, capsys) == "genre-tagged 1 (Fiction 1), no genre 0"
    tags = tags_of(db)
    assert tags[3] == {"BD & comics"}
    assert {t.lower() for t in tags[5]} == {"fiction"}
    con = sqlite3.connect(db)
    assert con.execute("SELECT COUNT(*) FROM tags WHERE name = 'Fiction'").fetchone()[0] == 1
    con.close()


def test_second_run_changes_nothing(mod, tmp_path, monkeypatch, capsys):
    db = tmp_path / "metadata.db"
    library(db, {1: (10, ["Manga"]), 2: (10, []), 3: (None, [])})
    assert run(mod, db, monkeypatch, capsys) == "genre-tagged 1 (Manga 1), no genre 1 (3)"
    before = tags_of(db)
    assert run(mod, db, monkeypatch, capsys) == "genre-tagged 0, no genre 1 (3)"
    assert tags_of(db) == before


def test_failure_rolls_back(mod, tmp_path, monkeypatch):
    # A write that fails half-way (here on book 3) leaves book 2 untagged too.
    db = tmp_path / "metadata.db"
    library(db, {1: (10, ["Manga", "Kids"]), 2: (10, []), 3: (10, [])})
    con = sqlite3.connect(db)
    con.execute("CREATE TRIGGER no_3 BEFORE INSERT ON books_tags_link WHEN NEW.book = 3 "
                "BEGIN SELECT RAISE(ABORT, 'test'); END")
    con.commit()
    con.close()
    monkeypatch.setattr(mod, "DB", str(db))
    with pytest.raises(sqlite3.IntegrityError):
        mod.main()
    assert tags_of(db) == {1: {"Manga", "Kids"}}
    assert dirtied(db) == set()


def test_job_runs_every_script(mod):
    job = json.loads(subprocess.run(
        ["yq", "-o=json", "-I=0", 'select(.kind == "CronJob")', str(MANIFEST)],
        capture_output=True, text=True, check=True).stdout)
    c = job["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"][0]
    assert c["command"] == ["sh", "-c", "python3 /scripts/language_tags.py && python3 /scripts/genre_tags.py"
                            " && python3 /scripts/series_entry_tags.py"]
    assert mod.DB == "/calibre-library/metadata.db"
