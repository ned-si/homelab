"""apps/books/language-tags.yaml: the lowest volume of each series and language carries "Début de série" (#2854).

series_entry_tags.py is loaded from the ConfigMap and run against a temporary
SQLite file with the tables of Calibre's metadata.db that it touches (no
real titles).
"""
import importlib.util
import sqlite3
import subprocess

import pytest

from conftest import REPO
from test_calibre_genre_tags import SERIES
from test_calibre_language_tags import SCHEMA

MANIFEST = REPO / "apps/books/language-tags.yaml"
TAG = "Début de série"
INDEX = "ALTER TABLE books ADD COLUMN series_index REAL NOT NULL DEFAULT 1.0;"


def load(key, tmp_path_factory):
    source = subprocess.run(["yq", f'.data["{key}"] | select(. != null)', str(MANIFEST)],
                            capture_output=True, text=True, check=True).stdout
    path = tmp_path_factory.mktemp(key.replace("_", "-").removesuffix(".py")) / key
    path.write_text(source)
    spec = importlib.util.spec_from_file_location(key.removesuffix(".py"), path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


@pytest.fixture(scope="module")
def mod(tmp_path_factory):
    return load("series_entry_tags.py", tmp_path_factory)


@pytest.fixture(scope="module")
def genre(tmp_path_factory):
    return load("genre_tags.py", tmp_path_factory)


def add(con, book, series, index, tags):
    con.execute("INSERT INTO books (id, series_index) VALUES (?, ?)", (book, index))
    if series is not None:
        con.execute("INSERT INTO books_series_link (book, series) VALUES (?, ?)", (book, series))
    for tag in tags:
        con.execute("INSERT OR IGNORE INTO tags (name) VALUES (?)", (tag,))
        con.execute("INSERT INTO books_tags_link (book, tag) SELECT ?, id FROM tags WHERE name = ?",
                    (book, tag))


def library(path, books):
    """books: {id: (series id or None, series_index, tags)}."""
    con = sqlite3.connect(path)
    con.executescript(SCHEMA + SERIES + INDEX)
    for book, (series, index, tags) in books.items():
        add(con, book, series, index, tags)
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


def entries(path):
    return {book for book, tags in tags_of(path).items() if TAG in tags}


def dirtied(path):
    con = sqlite3.connect(path)
    out = {r[0] for r in con.execute("SELECT book FROM metadata_dirtied")}
    con.close()
    return out


def run(m, path, monkeypatch, capsys):
    monkeypatch.setattr(m, "DB", str(path))
    assert m.main() == 0
    return capsys.readouterr().out.strip()


def test_first_volume_held_is_the_entry(mod, tmp_path, monkeypatch, capsys):
    # Volume 1 is missing: the lowest volume in the library is the entry.
    db = tmp_path / "metadata.db"
    library(db, {1: (10, 31, ["FR"]), 2: (10, 29, ["FR"]), 3: (10, 30, ["FR"])})
    assert run(mod, db, monkeypatch, capsys) == "series entries 1: tagged 1, untagged 0"
    assert entries(db) == {2}
    assert dirtied(db) == {2}


def test_volume_zero_is_the_only_entry(mod, tmp_path, monkeypatch, capsys):
    db = tmp_path / "metadata.db"
    library(db, {1: (10, 1, ["FR"]), 2: (10, 0, ["FR"])})
    assert run(mod, db, monkeypatch, capsys) == "series entries 1: tagged 1, untagged 0"
    assert entries(db) == {2}


def test_one_entry_per_language(mod, tmp_path, monkeypatch, capsys):
    db = tmp_path / "metadata.db"
    library(db, {
        1: (10, 1, ["FR"]), 2: (10, 2, ["FR"]),
        3: (10, 2, ["EN"]), 4: (10, 3, ["EN"]),
        5: (20, 1, ["fr"]), 6: (20, 2, ["FR"]),     # a tag in another case counts
    })
    assert run(mod, db, monkeypatch, capsys) == "series entries 3: tagged 3, untagged 0"
    assert entries(db) == {1, 3, 5}


def test_equal_indexes_go_to_the_lowest_id(mod, tmp_path, monkeypatch, capsys):
    db = tmp_path / "metadata.db"
    library(db, {5: (10, 1.0, ["EN"]), 3: (10, 1.0, ["EN"])})
    assert run(mod, db, monkeypatch, capsys) == "series entries 1: tagged 1, untagged 0"
    assert entries(db) == {3}


def test_lower_volume_takes_the_tag_over(mod, tmp_path, monkeypatch, capsys):
    db = tmp_path / "metadata.db"
    library(db, {1: (10, 1, ["FR"]), 2: (10, 2, ["FR"])})
    assert run(mod, db, monkeypatch, capsys) == "series entries 1: tagged 1, untagged 0"
    con = sqlite3.connect(db)
    con.execute("DELETE FROM metadata_dirtied")
    add(con, 3, 10, 0.5, ["FR"])
    con.commit()
    con.close()
    assert run(mod, db, monkeypatch, capsys) == "series entries 1: tagged 1, untagged 1"
    assert entries(db) == {3}
    assert tags_of(db)[1] == {"FR"}
    assert dirtied(db) == {1, 3}
    assert run(mod, db, monkeypatch, capsys) == "series entries 1: tagged 0, untagged 0"
    assert entries(db) == {3}


def test_job_owns_the_tag(mod, tmp_path, monkeypatch, capsys):
    db = tmp_path / "metadata.db"
    library(db, {
        1: (None, 1, ["Fiction", TAG]),             # standalone
        2: (10, 1, ["Manga", "FR"]),
        3: (10, 2, ["Manga", "FR", TAG]),           # later volume, tagged by hand
    })
    assert run(mod, db, monkeypatch, capsys) == "series entries 1: tagged 1, untagged 2"
    assert tags_of(db) == {1: {"Fiction"}, 2: {"Manga", "FR", TAG}, 3: {"Manga", "FR"}}
    assert dirtied(db) == {1, 2, 3}


def test_tag_in_another_case_is_reused(mod, tmp_path, monkeypatch, capsys):
    db = tmp_path / "metadata.db"
    library(db, {1: (None, 1, ["début de série"]), 2: (10, 1, ["EN"])})
    assert run(mod, db, monkeypatch, capsys) == "series entries 1: tagged 1, untagged 1"
    assert tags_of(db) == {2: {"EN", "début de série"}}
    con = sqlite3.connect(db)
    assert con.execute("SELECT COUNT(*) FROM tags WHERE name = ?", (TAG,)).fetchone()[0] == 1
    con.close()


def test_language_groups(mod, tmp_path, monkeypatch, capsys):
    db = tmp_path / "metadata.db"
    library(db, {
        1: (10, 1, ["FR"]), 2: (10, 2, ["FR"]),
        3: (10, 3, ["Manga"]),                      # no language tag: its own group
        4: (20, 1, ["EN", "FR"]),                   # lowest in both languages
        5: (20, 2, ["EN"]), 6: (20, 2, ["FR"]),
    })
    assert run(mod, db, monkeypatch, capsys) == "series entries 3: tagged 3, untagged 0"
    assert entries(db) == {1, 3, 4}


def test_new_volume_takes_the_genre_not_the_entry(mod, genre, tmp_path, monkeypatch, capsys):
    db = tmp_path / "metadata.db"
    library(db, {1: (10, 1, ["Manga", "FR", TAG]), 2: (10, 2, ["FR"])})
    assert run(genre, db, monkeypatch, capsys) == "genre-tagged 1 (Manga 1), no genre 0"
    assert run(mod, db, monkeypatch, capsys) == "series entries 1: tagged 0, untagged 0"
    assert tags_of(db) == {1: {"Manga", "FR", TAG}, 2: {"Manga", "FR"}}


def test_failure_rolls_back(mod, tmp_path, monkeypatch):
    # A write that fails half-way (here on book 2) leaves book 1 untagged too.
    db = tmp_path / "metadata.db"
    library(db, {1: (10, 1, ["FR"]), 2: (20, 1, ["FR"])})
    con = sqlite3.connect(db)
    con.execute("CREATE TRIGGER no_2 BEFORE INSERT ON books_tags_link WHEN NEW.book = 2 "
                "BEGIN SELECT RAISE(ABORT, 'test'); END")
    con.commit()
    con.close()
    monkeypatch.setattr(mod, "DB", str(db))
    with pytest.raises(sqlite3.IntegrityError):
        mod.main()
    assert entries(db) == set()
    assert dirtied(db) == set()


def test_output_and_library_path(mod, tmp_path, monkeypatch, capsys):
    assert mod.DB == "/calibre-library/metadata.db"
    db = tmp_path / "metadata.db"
    library(db, {1: (None, 1, ["EN"]), 2: (10, 1, ["EN"]), 3: (20, 1, ["ES"]), 4: (20, 2, ["ES", TAG])})
    assert run(mod, db, monkeypatch, capsys) == "series entries 2: tagged 2, untagged 1"
