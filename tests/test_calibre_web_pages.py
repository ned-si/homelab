"""apps/books/web-pages.yaml: the web-sized pages job against a fake library.
web_pages.py is loaded from the ConfigMap and run in-process; metadata.db,
the CBZ files and calibredb are fakes in tmp_path (no real titles). Pillow is
not in CI: web_page() is replaced by a stub that returns a small JPEG header.
"""
import ast
import hashlib
import importlib.util
import io
import sqlite3
import struct
import subprocess
import sys
import time
import types
import zipfile
import pytest
from conftest import REPO

MANIFEST = REPO / "apps/books/web-pages.yaml"
MANGA = REPO / "apps/theater/manga-ingest.yaml"
SHARED = ["copy_info", "remove", "WEB_SIDE", "WEB_PAGE_BYTES", "WEB_QUALITY", "PAGES", "SOF",
          "is_page", "image_size", "over_limits", "needs_web", "web_page", "web_copy"]


def source(manifest, key):
    return subprocess.run(["yq", f'.data["{key}"] | select(. != null)', str(manifest)],
                          capture_output=True, text=True, check=True).stdout


@pytest.fixture(scope="module")
def mod(tmp_path_factory):
    path = tmp_path_factory.mktemp("web-pages") / "web_pages.py"
    path.write_text(source(MANIFEST, "web_pages.py"))
    spec = importlib.util.spec_from_file_location("web_pages", path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def jpeg(w, h, app=b""):
    """A JPEG header: SOI, an APP1 segment of `app`, SOF0 with the size, then SOS."""
    seg = b"\xff\xe1" + struct.pack(">H", len(app) + 2) + app if app else b""
    sof = b"\xff\xc0" + struct.pack(">HBHHB", 17, 8, h, w, 3) + b"\x01\x22\x00\x02\x11\x01\x03\x11\x01"
    return b"\xff\xd8\xff\xe0\x00\x04JF" + seg + sof + b"\xff\xda\x00\x02" + b"\x00" * 16 + b"\xff\xd9"


def png(w, h):
    return b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR" + struct.pack(">II", w, h) + b"\x08\x02\x00\x00\x00"


WEB = jpeg(1692, 2400)
BIG = jpeg(1200, 1600) + b"\x00" * 1_500_001  # small side, over WEB_PAGE_BYTES
COMICINFO = b'<?xml version="1.0"?><ComicInfo><Series>Example Saga</Series></ComicInfo>'


def shared_nodes(text):
    nodes = {}
    for node in ast.parse(text).body:
        if isinstance(node, ast.FunctionDef):
            nodes[node.name] = ast.dump(node)
        elif isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            nodes[node.targets[0].id] = ast.dump(node)
    return {name: nodes.get(name) for name in SHARED}


def test_page_functions_equal_manga_ingest():
    ours = shared_nodes(source(MANIFEST, "web_pages.py"))
    assert None not in ours.values()
    assert ours == shared_nodes(source(MANGA, "ingest.py"))


@pytest.mark.parametrize("data, size", [
    (jpeg(3840, 5453), (3840, 5453)),
    (jpeg(1520, 2400, app=b"E" * 60000), (1520, 2400)),
    (png(7620, 5694), (7620, 5694)),
    (b"GIF89a" + struct.pack("<HH", 640, 480), (640, 480)),
    (b"RIFF\x00\x00\x00\x00WEBPVP8X" + b"\x00" * 8 + (2999).to_bytes(3, "little") + (4499).to_bytes(3, "little"),
     (3000, 4500)),
    (b"RIFF\x00\x00\x00\x00WEBPVP8 " + b"\x00" * 10 + struct.pack("<HH", 2500, 3500), (2500, 3500)),
    (b"RIFF\x00\x00\x00\x00WEBPVP8L\x00\x00\x00\x00\x2f" + (2999 | 3999 << 14).to_bytes(4, "little")
     + b"\x00" * 5, (3000, 4000)),
    (b"\xff\xd8\xff\xe0fake-jpeg", None),
    (b"\xff\xd8\xff\xda\x00\x02", None),
    (b"\x89PNG fake", None),
    (b"", None),
])
def test_image_size(mod, data, size):
    assert mod.image_size(io.BytesIO(data)) == size


def test_image_size_in_a_deflated_entry_past_a_large_segment(mod, tmp_path):
    path = tmp_path / "a.cbz"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("001.jpg", jpeg(3000, 4000, app=b"\x00" * 65000) + b"\x00" * 400_000)
    with zipfile.ZipFile(path) as z, z.open("001.jpg") as f:
        assert mod.image_size(f) == (3000, 4000)


@pytest.mark.parametrize("name, page", [
    ("p/001.jpg", "yes"), ("001.PNG", "yes"), ("x.webp", "yes"), ("ComicInfo.xml", "no"),
    ("__MACOSX/._001.jpg", "no"), ("p/._001.jpg", "no"), ("notes.txt", "no"),
])
def test_is_page(mod, name, page):
    assert mod.is_page(name) == (page == "yes")


def cbz(path, pages, comment=b"", comicinfo=True, compress=zipfile.ZIP_DEFLATED):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(zipfile.ZipInfo("pages/"), b"")
        for name, data in pages:
            z.writestr(name, data, compress_type=compress)
        if comicinfo:
            z.writestr("ComicInfo.xml", COMICINFO)
        z.comment = comment
    return path


@pytest.mark.parametrize("pages, expected", [
    ([("pages/001.jpg", WEB), ("pages/002.jpg", jpeg(1600, 1200))], False),
    ([("pages/001.jpg", WEB), ("pages/002.png", png(2401, 1000))], True),
    ([("pages/001.jpg", BIG)], True),
    ([("__MACOSX/._001.jpg", BIG), ("pages/001.jpg", WEB)], False),
])
def test_needs_web(mod, tmp_path, pages, expected):
    with zipfile.ZipFile(cbz(tmp_path / "a.cbz", pages)) as z:
        assert mod.needs_web(z) is expected


@pytest.fixture
def stub(mod, monkeypatch):
    calls = []

    def web_page(data):
        calls.append(len(data))
        return WEB
    monkeypatch.setattr(mod, "web_page", web_page)
    return calls


def test_web_copy_reencodes_only_pages_over_the_limits(mod, tmp_path, stub):
    src = cbz(tmp_path / "a.cbz", [("pages/001.png", png(3840, 5453)), ("pages/002.jpg", jpeg(3840, 5453)),
                                   ("pages/003.jpg", WEB), ("pages/004.jpg", BIG)], comment=b'{"cbi": 1}')
    pages, encoded = mod.web_copy(src, tmp_path / "b.cbz")
    assert (pages, encoded) == (4, 3)
    with zipfile.ZipFile(tmp_path / "b.cbz") as z:
        assert z.namelist() == ["pages/", "pages/001.jpg", "pages/002.jpg", "pages/003.jpg", "pages/004.jpg",
                                "ComicInfo.xml"]
        assert [z.read(f"pages/00{n}.jpg") for n in (1, 2, 4)] == [WEB] * 3
        assert z.getinfo("pages/001.jpg").compress_type == zipfile.ZIP_STORED
        assert z.read("pages/003.jpg") == WEB
        assert z.getinfo("pages/003.jpg").compress_type == zipfile.ZIP_DEFLATED
        assert z.read("ComicInfo.xml") == COMICINFO
        assert z.comment == b'{"cbi": 1}'


def test_web_copy_refuses_a_page_name_taken(mod, tmp_path, stub):
    src = cbz(tmp_path / "a.cbz", [("001.png", png(3000, 4000)), ("001.jpg", WEB)])
    with pytest.raises(mod.BadArchive):
        mod.web_copy(src, tmp_path / "b.cbz")


FAKE_CALIBREDB = """#!{python}
# calibredb add_format --with-library LIB ID FILE: copies FILE over the book's CBZ. Like
# calibre, it may write under another name (FAKE_RENAME) or folder (FAKE_MOVE), moving the
# old file there first when it exists.
import os, shutil, sqlite3, sys
open(os.environ["FAKE_LOG"], "a").write(" ".join(sys.argv[1:]) + "\\n")
if os.environ.get("FAKE_FAIL"):
    sys.stderr.write("Traceback\\nPermissionError: denied\\n")
    sys.exit(1)
_, _, _, lib, book, src = sys.argv
con = sqlite3.connect(os.path.join(lib, "metadata.db"))
path, name = con.execute("SELECT b.path, d.name FROM books b JOIN data d ON d.book = b.id "
                         "WHERE b.id = ? AND d.format = 'CBZ'", (int(book),)).fetchone()
old = os.path.join(lib, path, name + ".cbz")
path, name = os.environ.get("FAKE_MOVE") or path, os.environ.get("FAKE_RENAME") or name
dest = os.path.join(lib, path, name + ".cbz")
os.makedirs(os.path.dirname(dest), exist_ok=True)
if dest != old:
    try:
        os.replace(old, dest)
    except FileNotFoundError:
        pass
    if os.environ.get("FAKE_LEAVE"):
        open(old, "wb").write(b"PK left")
if os.environ.get("FAKE_TORN"):
    open(dest, "wb").write(b"PK torn")
    sys.exit(1)
shutil.copyfile(src, dest)
if os.environ.get("FAKE_SHORT"):
    open(dest, "r+b").truncate(10)
con.execute("UPDATE books SET path = ? WHERE id = ?", (path, int(book)))
con.execute("UPDATE data SET name = ?, uncompressed_size = ? WHERE book = ?",
            (name, os.path.getsize(dest), int(book)))
con.commit()
sys.exit(int(os.environ.get("FAKE_EXIT") or 0))
"""


@pytest.fixture
def lib(tmp_path, monkeypatch):
    """A library with book 1 and 2 over the limits, 3 web-sized, 4 an EPUB."""
    class Lib:
        root = tmp_path / "data/books/ebooks"
        originals = tmp_path / "data/books/originals"
        work = tmp_path / "data/books/.web-pages"
        log = tmp_path / "calibredb.log"

        def book(self, book):
            return self.root / f"Author {book}/Book {book} ({book})/Book {book}.cbz"

        def original(self, book):
            return self.originals / f"Author {book}/Book {book} ({book})/Book {book}.cbz"

        def calls(self):
            return self.log.read_text().splitlines() if self.log.exists() else []

        def run(self, mod, capsys, **env):
            for k, v in env.items():
                monkeypatch.setenv(k, v)
            code = mod.main()
            return code, capsys.readouterr().out.splitlines()

    b = Lib()
    b.root.mkdir(parents=True)
    con = sqlite3.connect(b.root / "metadata.db")
    con.executescript("CREATE TABLE books (id INTEGER PRIMARY KEY, path TEXT);"
                      "CREATE TABLE data (id INTEGER PRIMARY KEY, book INTEGER, format TEXT, name TEXT,"
                      " uncompressed_size INTEGER);")
    content = {1: [("001.jpg", jpeg(3840, 5453)), ("002.jpg", jpeg(3840, 5453))], 2: [("001.png", BIG)],
               3: [("001.jpg", WEB)]}
    for book in (1, 2, 3, 4):
        con.execute("INSERT INTO books VALUES (?, ?)", (book, f"Author {book}/Book {book} ({book})"))
        fmt = "EPUB" if book == 4 else "CBZ"
        con.execute("INSERT INTO data (book, format, name) VALUES (?, ?, ?)", (book, fmt, f"Book {book}"))
        if book in content:
            b.book(book).parent.mkdir(parents=True)
            cbz(b.book(book), content[book], compress=zipfile.ZIP_STORED)
    con.commit()
    con.close()
    calibredb = tmp_path / "calibredb"
    calibredb.write_text(FAKE_CALIBREDB.format(python=sys.executable))
    calibredb.chmod(0o755)
    for k, v in {"LIBRARY": b.root, "ORIGINALS": b.originals, "WORK_DIR": b.work, "CALIBREDB": calibredb,
                 "FAKE_LOG": b.log}.items():
        monkeypatch.setenv(k, str(v))
    for k in ("LIMIT", "TIME_BUDGET", "BOOK_IDS", "DRY_RUN", "FAKE_FAIL", "FAKE_TORN", "FAKE_MOVE", "FAKE_RENAME",
              "FAKE_SHORT", "FAKE_EXIT", "FAKE_LEAVE"):
        monkeypatch.delenv(k, raising=False)
    return b


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_dry_run_lists_and_writes_nothing(mod, lib, capsys, stub):
    before = {n: sha(lib.book(n)) for n in (1, 2, 3)}
    code, out = lib.run(mod, capsys, DRY_RUN="1")
    assert code == 0
    assert out[:3] == ["book 1 would convert (0.0 MB)", "book 2 would convert (1.4 MB)",
                       "book 3 skipped: web-sized"]
    assert out[-1] == "books 3, would convert 2 (1.4 MB), skipped 1 (web-sized 1), pending 0, originals 0 (0.00 GiB)"
    assert {n: sha(lib.book(n)) for n in (1, 2, 3)} == before
    assert not lib.work.exists() and not lib.originals.exists() and lib.calls() == [] and stub == []


def test_one_batch_then_the_rest(mod, lib, capsys, stub):
    first = lib.book(1).read_bytes()
    code, out = lib.run(mod, capsys, LIMIT="1")
    assert code == 0
    assert out[0].startswith("backup metadata.db -> metadata-") and out[0].endswith("Z.db")
    assert out[1] == "book 1 converted: 2 of 2 pages, 0.0 MB -> 0.0 MB"
    assert out[-1].endswith("skipped 0 (), pending 2, originals 1 (0.00 GiB)")
    assert lib.original(1).read_bytes() == first
    with zipfile.ZipFile(lib.book(1)) as z:
        assert z.read("001.jpg") == WEB and z.read("ComicInfo.xml") == COMICINFO
    assert lib.calls() == [f"add_format --with-library {lib.root} 1 {lib.work}/tmp/1.cbz"]
    assert list((lib.work / "tmp").iterdir()) == []
    backups = list((lib.work / "backups").iterdir())
    assert len(backups) == 1
    con = sqlite3.connect(backups[0])
    assert con.execute("SELECT count(*) FROM data").fetchone() == (4,)
    con.close()

    code, out = lib.run(mod, capsys, LIMIT="0")
    assert code == 0
    assert out[0] == "book 1 skipped: converted"
    assert out[2:4] == ["book 2 converted: 1 of 1 pages, 1.4 MB -> 0.0 MB", "book 3 skipped: web-sized"]
    with zipfile.ZipFile(lib.book(2)) as z:
        assert z.namelist() == ["pages/", "001.jpg", "ComicInfo.xml"]
    assert out[-1].endswith("skipped 2 (converted 1, web-sized 1), pending 0, originals 2 (0.00 GiB)")

    code, out = lib.run(mod, capsys)
    assert code == 0 and len(lib.calls()) == 2
    assert out[-1].startswith("books 3, converted 0 (0.0 MB -> 0.0 MB), skipped 3 (converted 2, web-sized 1)")
    assert not any(line.startswith("backup") for line in out)


def test_book_ids_narrow_the_run(mod, lib, capsys, stub):
    code, out = lib.run(mod, capsys, BOOK_IDS="2, 3")
    assert code == 0
    assert out[1:3] == ["book 2 converted: 1 of 1 pages, 1.4 MB -> 0.0 MB", "book 3 skipped: web-sized"]
    assert out[-1].startswith("books 2, converted 1")
    assert not lib.original(1).exists()


def test_time_budget_leaves_the_rest_pending(mod, lib, capsys, stub):
    code, out = lib.run(mod, capsys, TIME_BUDGET="-1")
    assert code == 0
    assert out == ["books 3, converted 0 (0.0 MB -> 0.0 MB), skipped 0 (), pending 3, originals 0 (0.00 GiB)"]


def test_calibredb_failure_puts_the_original_back_and_stops(mod, lib, capsys, stub):
    first = sha(lib.book(1))
    code, out = lib.run(mod, capsys, FAKE_FAIL="1")
    assert code == 1
    assert out[-1] == ("ERROR book 1 swap failed, original kept in the library: "
                       "calibredb exit 1: PermissionError: denied")
    assert sha(lib.book(1)) == first and not lib.original(1).exists()
    assert len(lib.calls()) == 1 and list((lib.work / "tmp").iterdir()) == []


def test_torn_write_puts_the_original_back(mod, lib, capsys, stub):
    first = sha(lib.book(1))
    code, out = lib.run(mod, capsys, FAKE_TORN="1")
    assert code == 1 and out[-1].startswith("ERROR book 1 swap failed")
    assert sha(lib.book(1)) == first and not lib.original(1).exists()


def accented(lib, book):
    """Gives the book a file name with an accent, which calibre would write as ASCII."""
    path = lib.book(book).with_name(f"Bóok {book}.cbz")
    lib.book(book).rename(path)
    con = sqlite3.connect(lib.root / "metadata.db")
    con.execute("UPDATE data SET name = ? WHERE book = ?", (f"Bóok {book}", book))
    con.commit()
    con.close()
    return path


def cbz_files(folder):
    return sorted(p.name for p in folder.glob("*.cbz"))


@pytest.mark.parametrize("rename", ["", "Book 1"])
def test_accented_name_converts_and_keeps_the_original_under_calibres_name(mod, lib, capsys, stub, rename):
    first = accented(lib, 1).read_bytes()
    code, out = lib.run(mod, capsys, BOOK_IDS="1", FAKE_RENAME=rename)
    assert code == 0
    name = rename or "Bóok 1"
    note = ", renamed by calibredb" if rename else ""
    assert out[1] == f"book 1 converted: 2 of 2 pages, 0.0 MB -> 0.0 MB{note}"
    assert out[-1].endswith("originals 1 (0.00 GiB)")
    assert cbz_files(lib.book(1).parent) == [f"{name}.cbz"]
    with zipfile.ZipFile(lib.book(1).with_name(f"{name}.cbz")) as z:
        assert z.read("001.jpg") == WEB
    assert cbz_files(lib.original(1).parent) == [f"{name}.cbz"]
    assert lib.original(1).with_name(f"{name}.cbz").read_bytes() == first

    code, out = lib.run(mod, capsys, BOOK_IDS="1")
    assert code == 0 and out[0] == "book 1 skipped: converted" and len(lib.calls()) == 1


@pytest.mark.parametrize("fault", ["FAKE_EXIT", "FAKE_SHORT"])
def test_failure_after_a_rename_puts_the_original_at_the_new_name(mod, lib, capsys, stub, fault):
    first = accented(lib, 1).read_bytes()
    code, out = lib.run(mod, capsys, BOOK_IDS="1", FAKE_RENAME="Book 1", **{fault: "1"})
    assert code == 1 and out[-1].startswith("ERROR book 1 swap failed, original kept in the library: ")
    assert cbz_files(lib.book(1).parent) == ["Book 1.cbz"]
    assert lib.book(1).read_bytes() == first
    assert cbz_files(lib.original(1).parent) == []


def test_a_file_left_at_the_old_name_stops_with_the_original_at_the_new_name(mod, lib, capsys, stub):
    first = accented(lib, 1).read_bytes()
    code, out = lib.run(mod, capsys, BOOK_IDS="1", FAKE_RENAME="Book 1", FAKE_LEAVE="1")
    assert code == 1
    assert out[-1] == "ERROR book 1 swap failed, original kept in the library: a file is left at the old name"
    assert lib.book(1).read_bytes() == first
    assert cbz_files(lib.original(1).parent) == []


def test_a_folder_moved_by_calibredb_stops_with_the_original_in_originals(mod, lib, capsys, stub):
    first = lib.book(1).read_bytes()
    code, out = lib.run(mod, capsys, BOOK_IDS="1", FAKE_MOVE="Author 1/Moved (1)")
    assert code == 1
    assert out[-1] == "ERROR book 1 swap failed, original kept in books/originals: calibredb moved the book folder"
    assert lib.original(1).read_bytes() == first
    assert cbz_files(lib.book(1).parent) == [] and not (lib.originals / "Author 1/Moved (1)").exists()
    assert cbz_files(lib.root / "Author 1/Moved (1)") == ["Book 1.cbz"]


@pytest.fixture
def unreadable(mod, monkeypatch):
    """cbz_of fails its first `fails[0]` calls as on a journal a read-only reader cannot roll back."""
    fails, waits, real = [0], [], mod.cbz_of

    def cbz_of(db, book):
        if fails[0]:
            fails[0] -= 1
            raise sqlite3.OperationalError("attempt to write a readonly database")
        return real(db, book)
    monkeypatch.setattr(mod, "cbz_of", cbz_of)
    monkeypatch.setattr(mod, "READ_WAITS", (0, 0, 0))
    # The module's own `time`: patching time.sleep itself also records the polls of
    # subprocess.run(timeout=...) waiting for the calibredb stub.
    monkeypatch.setattr(mod, "time", types.SimpleNamespace(**{**vars(time), "sleep": waits.append}))
    return fails, waits


def test_a_read_error_after_calibredb_is_retried(mod, lib, capsys, stub, unreadable):
    first = lib.book(1).read_bytes()
    unreadable[0][0] = 1
    code, out = lib.run(mod, capsys, BOOK_IDS="1")
    assert code == 0 and out[1] == "book 1 converted: 2 of 2 pages, 0.0 MB -> 0.0 MB"
    assert unreadable[1] == [0]
    assert lib.original(1).read_bytes() == first
    with zipfile.ZipFile(lib.book(1)) as z:
        assert z.read("001.jpg") == WEB


def test_metadata_unreadable_after_calibredb_keeps_its_file_and_the_original(mod, lib, capsys, stub, unreadable):
    first = lib.book(1).read_bytes()
    unreadable[0][0] = 4
    code, out = lib.run(mod, capsys, BOOK_IDS="1")
    assert code == 1
    assert out[-1] == ("ERROR book 1 swap failed, original kept in books/originals: metadata.db unreadable after "
                       "calibredb: OperationalError: attempt to write a readonly database")
    assert unreadable[1] == [0, 0, 0]
    assert lib.original(1).read_bytes() == first
    assert cbz_files(lib.book(1).parent) == ["Book 1.cbz"]
    with zipfile.ZipFile(lib.book(1)) as z:
        assert z.read("001.jpg") == WEB

    code, out = lib.run(mod, capsys, BOOK_IDS="1")
    assert code == 0 and out[0] == "book 1 skipped: converted" and len(lib.calls()) == 1


@pytest.mark.parametrize("left", ["nothing", "torn"])
def test_interrupted_swap_is_restored_then_converted(mod, lib, capsys, stub, left):
    first = lib.book(1).read_bytes()
    lib.original(1).parent.mkdir(parents=True)
    lib.book(1).rename(lib.original(1))
    if left == "torn":
        lib.book(1).write_bytes(b"PK torn")
    code, out = lib.run(mod, capsys, LIMIT="1")
    assert code == 0
    assert out[0] == "book 1 restored its original"
    assert out[2] == "book 1 converted: 2 of 2 pages, 0.0 MB -> 0.0 MB"
    assert lib.original(1).read_bytes() == first


def test_bad_page_skips_the_book_untouched(mod, lib, capsys, monkeypatch):
    def broken(data):
        raise mod.BadArchive("page UnidentifiedImageError")
    monkeypatch.setattr(mod, "web_page", broken)
    first = sha(lib.book(1))
    code, out = lib.run(mod, capsys, BOOK_IDS="1")
    assert code == 0
    assert out[1] == "book 1 skipped: bad-page (page UnidentifiedImageError)"
    assert sha(lib.book(1)) == first and not lib.original(1).exists() and lib.calls() == []


def test_missing_and_bad_archives_are_skipped(mod, lib, capsys, stub):
    lib.book(1).unlink()
    lib.book(2).write_bytes(b"not a zip")
    code, out = lib.run(mod, capsys)
    assert code == 0
    assert out[:3] == ["book 1 skipped: missing", "book 2 skipped: bad-archive", "book 3 skipped: web-sized"]


def test_backups_keep_the_last_seven(mod, lib, capsys, stub):
    folder = lib.work / "backups"
    folder.mkdir(parents=True)
    for n in range(8):
        (folder / f"metadata-2026010{n}T000000Z.db").write_bytes(b"")
    code, out = lib.run(mod, capsys, LIMIT="1")
    assert code == 0
    names = sorted(p.name for p in folder.iterdir())
    assert len(names) == 7 and names[0] == "metadata-20260102T000000Z.db"


def test_a_second_run_waits_for_the_lock(mod, lib, capsys, stub):
    lib.work.mkdir(parents=True)
    holder = subprocess.Popen(
        [sys.executable, "-c", "import fcntl, sys, time\nf = open(sys.argv[1], 'w')\n"
         "fcntl.lockf(f, fcntl.LOCK_EX)\nprint('locked', flush=True)\ntime.sleep(30)", str(lib.work / "lock")],
        stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline().strip() == "locked"
        code, out = lib.run(mod, capsys)
    finally:
        holder.kill()
        holder.wait()
    assert (code, out) == (1, ["ERROR another run holds the lock"])
    assert lib.calls() == []


def test_missing_library_fails(mod, lib, capsys):
    (lib.root / "metadata.db").unlink()
    assert lib.run(mod, capsys) == (1, ["ERROR metadata.db missing"])
