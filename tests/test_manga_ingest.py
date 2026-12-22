"""apps/theater/manga-ingest.yaml: the manga ingest job against a fake qBittorrent.

ingest.py is loaded from the ConfigMap and run in-process; CBZ and EPUB fixtures
are built in tmp_path (no real titles). No network beyond 127.0.0.1.
"""
import ast
import hashlib
import http.server
import importlib.util
import json
import os
import socket
import subprocess
import threading
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile

import pytest

from conftest import REPO

MANIFEST = REPO / "apps/theater/manga-ingest.yaml"
SOURCE = subprocess.run(["yq", '.data["ingest.py"] | select(. != null)', str(MANIFEST)],
                        capture_output=True, text=True, check=True).stdout
OPF = "http://www.idpf.org/2007/opf"
DC = "http://purl.org/dc/elements/1.1/"
JPEG = b"\xff\xd8\xff\xe0fake-jpeg"


@pytest.fixture(scope="module")
def mod(tmp_path_factory):
    path = tmp_path_factory.mktemp("manga-ingest") / "ingest.py"
    path.write_text(SOURCE)
    spec = importlib.util.spec_from_file_location("manga_ingest", path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class Fake:
    """qBittorrent: login, categories, torrents/info by tag, addTags."""

    def __init__(self):
        self.torrents = []
        self.categories = {"tv-shows": {"name": "tv-shows", "savePath": "tv-shows"}}
        self.tag_failing = False
        self.calls = []

    def posts(self, path):
        return [c[2] for c in self.calls if c[0] == "POST" and c[1] == path]

    def start(self):
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def reply(self, status, body=None):
                data = b"" if body is None else json.dumps(body).encode()
                self.send_response(status)
                if self.path.startswith("/api/v2/auth/login"):
                    self.send_header("Set-Cookie", "SID=fake; path=/")
                self.end_headers()
                if status != 204:
                    self.wfile.write(data)

            def handle_any(self, method):
                url = urllib.parse.urlsplit(self.path)
                query = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
                form = {k: v[0] for k, v in urllib.parse.parse_qs(raw).items()}
                fake.calls.append((method, url.path, form or query))
                if url.path == "/api/v2/auth/login":
                    return self.reply(204)
                if "SID=fake" not in (self.headers.get("Cookie") or ""):
                    return self.reply(403)
                if url.path == "/api/v2/torrents/categories":
                    return self.reply(200, fake.categories)
                if method == "POST" and url.path == "/api/v2/torrents/createCategory":
                    fake.categories[form["category"]] = {"name": form["category"], "savePath": form["savePath"]}
                    return self.reply(200)
                if url.path == "/api/v2/torrents/info":
                    tag = query.get("tag")
                    return self.reply(200, [t for t in fake.torrents
                                            if tag in [s.strip() for s in t["tags"].split(",")]])
                if method == "POST" and url.path == "/api/v2/torrents/addTags":
                    if fake.tag_failing:
                        return self.reply(500)
                    for t in fake.torrents:
                        if t["hash"] == form["hashes"]:
                            t["tags"] = ", ".join([s for s in t["tags"].split(", ") if s] + [form["tags"]])
                    return self.reply(200)
                return self.reply(404)

            def do_GET(self):
                self.handle_any("GET")

            def do_POST(self):
                self.handle_any("POST")

            def log_message(self, *args):
                pass

        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", self.port), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def fake():
    f = Fake()
    f.start()
    yield f
    f.server.shutdown()


@pytest.fixture
def box(tmp_path, monkeypatch, fake):
    """Folders and environment for one job; box.run() returns (exit code, stdout lines)."""
    class Box:
        ingest = tmp_path / "ingest"
        work = tmp_path / "work"
        torrents = tmp_path / "torrents"

        def run(self, mod, capsys):
            code = mod.main()
            return code, capsys.readouterr().out.splitlines()

        def files(self):
            return sorted(p.name for p in self.ingest.iterdir())

        def state(self, h):
            return json.loads((self.work / "state" / f"{h}.json").read_text())

    b = Box()
    b.ingest.mkdir()
    b.torrents.mkdir()
    monkeypatch.setenv("QBITTORRENT_URL", f"http://127.0.0.1:{fake.port}")
    monkeypatch.setenv("QBITTORRENT_USER", "ingest")
    monkeypatch.setenv("QBITTORRENT_PASS", "x")
    monkeypatch.setenv("INGEST_DIR", str(b.ingest))
    monkeypatch.setenv("WORK_DIR", str(b.work))
    return b


def torrent(fake, box, n, name="Example Saga Pack", tags="manga-en", progress=1, single=None):
    """A torrent whose content folder is torrents/pack-<n> (or one file, `single`)."""
    folder = box.torrents / f"pack-{n}"
    folder.mkdir(exist_ok=True)
    t = {"hash": f"{n:040x}", "name": name, "tags": tags, "progress": progress,
         "completion_on": 1_700_000_000 + n, "content_path": str(folder / single if single else folder)}
    fake.torrents.append(t)
    return t, folder


def cbz(path, comicinfo=None, images=True):
    with zipfile.ZipFile(path, "w") as z:
        if images:
            z.writestr("001.jpg", JPEG)
            z.writestr("002.png", b"\x89PNG fake")
        else:
            z.writestr("readme.txt", "no pages")
        if comicinfo is not None:
            fields = "".join(f"<{k}>{v}</{k}>" for k, v in comicinfo.items())
            z.writestr("ComicInfo.xml", f'<?xml version="1.0"?><ComicInfo>{fields}</ComicInfo>')
    return path


def epub(path, lang="en", series=None):
    """An EPUB as Calibre writes it: default OPF namespace, dc and opf prefixes on <metadata>.
    `mimetype` comes second and deflated, so the copy has to fix it."""
    extra = f'<meta name="calibre:series" content="{series}"/>' if series else ""
    opf = (f'<?xml version="1.0" encoding="utf-8"?>'
           f'<package xmlns="{OPF}" version="2.0" unique-identifier="id">'
           f'<metadata xmlns:dc="{DC}" xmlns:opf="{OPF}">'
           f'<dc:title>Example Saga 1</dc:title><dc:creator opf:role="aut">Jane Doe</dc:creator>'
           f'<dc:language>{lang}</dc:language><dc:identifier id="id">x</dc:identifier>{extra}'
           f'</metadata><manifest><item id="c" href="c.xhtml" media-type="application/xhtml+xml"/>'
           f'<item id="i" href="p.jpg" media-type="image/jpeg"/></manifest>'
           f'<spine><itemref idref="c"/></spine></package>')
    container = ('<?xml version="1.0"?><container version="1.0" '
                 'xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
                 '<rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
                 '</rootfiles></container>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("META-INF/container.xml", container)
        z.writestr("mimetype", "application/epub+zip")
        z.writestr("OEBPS/content.opf", opf)
        z.writestr("OEBPS/c.xhtml", "<html><body>page</body></html>")
        z.writestr(zipfile.ZipInfo("OEBPS/p.jpg"), JPEG, compress_type=zipfile.ZIP_STORED)
    return path


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def calibre(comment):
    """Calibre's parse_comic_comment rules: the ComicBookInfo key, series, index, authors."""
    cbi = json.loads(comment.decode("utf-8"))
    data = cbi[next(k for k in cbi if k.startswith("ComicBookInfo"))]
    authors = []
    for c in data.get("credits", []):
        if c.get("role") in ("Writer", "Artist", "Cartoonist", "Creator"):
            person = c["person"]
            if "," in person:
                last, first = (p.strip() for p in person.split(",", 1))
                person = f"{first} {last}"
            authors.append(person)
    return data.get("series"), data.get("volume") or data.get("issue"), authors


def grimmory(path):
    """The fields of the archive's one ComicInfo.xml, which Grimmory and Komga read."""
    with zipfile.ZipFile(path) as z:
        names = [n for n in z.namelist() if n.rsplit("/", 1)[-1].lower() == "comicinfo.xml"]
        assert names == ["ComicInfo.xml"]
        root = ET.fromstring(z.read("ComicInfo.xml"))
    assert root.tag == "ComicInfo"
    return {e.tag: e.text for e in root}


def lang_guard_tags():
    source = subprocess.run(
        ["yq", 'select(.data["lang-guard.py"] != null) | .data["lang-guard.py"]',
         str(REPO / "apps/theater/lazylibrarian.yaml")],
        capture_output=True, text=True, check=True).stdout
    return next(ast.literal_eval(n.value) for n in ast.walk(ast.parse(source))
                if isinstance(n, ast.Assign) and any(getattr(t, "id", "") == "TAGS" for t in n.targets))


def test_tags_are_lang_guard_plus_japanese_and_media_pick(mod):
    assert mod.TAGS == {**lang_guard_tags(), "ja": {"jpn", "japanese", "raw"}}
    spec = importlib.util.spec_from_file_location("media_pick", REPO / "scripts" / "media_pick.py")
    mp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mp)
    assert mod.TAGS == mp.TAGS


def test_nothing_tagged_prints_the_zero_line_and_creates_the_category(mod, fake, box, capsys):
    code, out = box.run(mod, capsys)
    assert code == 0
    assert out == ["torrents 0, copied 0, skipped 0 (), pending 0"]
    assert fake.posts("/api/v2/torrents/createCategory") == [{"category": "manga", "savePath": "manga"}]
    box.run(mod, capsys)
    assert len(fake.posts("/api/v2/torrents/createCategory")) == 1


def test_cbz_with_comicinfo(mod, fake, box, capsys):
    t, folder = torrent(fake, box, 1)
    src = cbz(folder / "file-03.cbz", {"Series": "Example Saga", "Volume": "3", "Writer": "Doe, Jane",
                                       "LanguageISO": "en"})
    before = sha(src)
    code, out = box.run(mod, capsys)
    assert code == 0
    assert box.files() == ["Example Saga, Vol. 3 - Doe, Jane.cbz"]
    assert out[-1] == "torrents 1, copied 1, skipped 0 (), pending 0"
    assert f"{t['hash']} 1 copied" in out
    assert "Example" not in "\n".join(out)
    with zipfile.ZipFile(box.ingest / box.files()[0]) as z:
        comment = z.comment
        assert sorted(z.namelist()) == ["001.jpg", "002.png", "ComicInfo.xml"]
    envelope = json.loads(comment)
    assert envelope["appID"] == "manga-ingest" and envelope["lastModified"].endswith("+00:00")
    assert envelope["ComicBookInfo/1.0"] == {
        "series": "Example Saga", "volume": 3, "title": "Example Saga, Vol. 3", "language": "en",
        "credits": [{"person": "Doe, Jane", "role": "Writer", "primary": True}]}
    assert calibre(comment) == ("Example Saga", 3, ["Jane Doe"])
    assert grimmory(box.ingest / box.files()[0]) == {
        "Title": "Example Saga, Vol. 3", "Series": "Example Saga", "Number": "3", "Writer": "Jane Doe",
        "Genre": "EN", "LanguageISO": "en"}
    assert sha(src) == before
    assert box.state(t["hash"]) == {"file-03.cbz": "done"}


def test_cbz_old_comicinfo_is_replaced_and_pages_copied_as_they_are(mod, fake, box, capsys):
    _, folder = torrent(fake, box, 1, tags="manga-fr")
    src = folder / "Example Saga T02.cbz"
    with zipfile.ZipFile(src, "w") as z:
        z.writestr(zipfile.ZipInfo("pages/"), b"")
        z.writestr(zipfile.ZipInfo("pages/001.jpg"), JPEG, compress_type=zipfile.ZIP_STORED)
        z.writestr(zipfile.ZipInfo("pages/002.png"), b"\x89PNG fake", compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("pages/comicinfo.xml", "<ComicInfo><Series>Example Saga</Series><Summary>s</Summary></ComicInfo>")
    before = sha(src)
    box.run(mod, capsys)
    assert box.files() == ["Example Saga, Tome 2.cbz"]
    with zipfile.ZipFile(box.ingest / box.files()[0]) as z:
        assert z.testzip() is None
        assert [(i.filename, i.compress_type) for i in z.infolist()] == [
            ("pages/", zipfile.ZIP_STORED), ("pages/001.jpg", zipfile.ZIP_STORED),
            ("pages/002.png", zipfile.ZIP_DEFLATED), ("ComicInfo.xml", zipfile.ZIP_DEFLATED)]
        assert z.read("pages/001.jpg") == JPEG
        assert calibre(z.comment) == ("Example Saga", 2, [])
    assert grimmory(box.ingest / box.files()[0]) == {
        "Title": "Example Saga, Tome 2", "Series": "Example Saga", "Number": "2", "Genre": "FR",
        "LanguageISO": "fr"}
    assert sha(src) == before
    assert "manga-ingested" in fake.torrents[0]["tags"]


@pytest.mark.parametrize("file, tags, expected", [
    ("Example Saga v01.cbz", "manga-en", "Example Saga, Vol. 1.cbz"),
    ("[Group] Example Saga - Vol. 12 (Digital).cbz", "manga-en", "Example Saga, Vol. 12.cbz"),
    ("Example_Saga_Volume_007.cbz", "manga-en", "Example Saga, Vol. 7.cbz"),
    ("Example Saga - Tome 01.cbz", "manga-fr", "Example Saga, Tome 1.cbz"),
    ("Example Saga T01.cbz", "manga-fr", "Example Saga, Tome 1.cbz"),
])
def test_cbz_without_comicinfo_takes_the_file_name(mod, fake, box, capsys, file, tags, expected):
    _, folder = torrent(fake, box, 1, tags=tags)
    cbz(folder / file)
    assert box.run(mod, capsys)[0] == 0
    assert box.files() == [expected]
    with zipfile.ZipFile(box.ingest / expected) as z:
        series, index, authors = calibre(z.comment)
    assert (series, index, authors) == ("Example Saga", int(expected.split()[-1][:-4]), [])
    lang = tags[-2:]
    assert grimmory(box.ingest / expected) == {
        "Title": expected[:-4], "Series": "Example Saga", "Number": str(index), "Genre": lang.upper(),
        "LanguageISO": lang}


def test_author_from_the_torrent_tag(mod, fake, box, capsys):
    _, folder = torrent(fake, box, 1, tags="manga-fr, manga-author:Jane Doe")
    cbz(folder / "Example Saga T02.cbz")
    box.run(mod, capsys)
    assert box.files() == ["Example Saga, Tome 2 - Jane Doe.cbz"]
    with zipfile.ZipFile(box.ingest / box.files()[0]) as z:
        assert calibre(z.comment) == ("Example Saga", 2, ["Jane Doe"])
    assert grimmory(box.ingest / box.files()[0])["Writer"] == "Jane Doe"


def test_comicinfo_escapes_markup(mod):
    xml = mod.comic_info_xml("A & B <x>", 1, "A & B <x>, Vol. 1", "en", "O'Doe, J & K")
    root = ET.fromstring(xml)
    assert xml.startswith(b"<?xml")
    assert [(e.tag, e.text) for e in root] == [
        ("Title", "A & B <x>, Vol. 1"), ("Series", "A & B <x>"), ("Number", "1"),
        ("Writer", "J & K O'Doe"), ("Genre", "EN"), ("LanguageISO", "en")]


def test_epub_gets_series_index_and_language_in_its_opf(mod, fake, box, capsys):
    t, folder = torrent(fake, box, 1)
    src = epub(folder / "Example Saga v04.epub")
    before = sha(src)
    assert box.run(mod, capsys)[0] == 0
    assert box.files() == ["Example Saga, Vol. 4.epub"]
    assert sha(src) == before
    with zipfile.ZipFile(box.ingest / box.files()[0]) as z:
        first = z.infolist()[0]
        assert (first.filename, first.compress_type) == ("mimetype", zipfile.ZIP_STORED)
        assert z.read("mimetype") == b"application/epub+zip"
        assert z.getinfo("OEBPS/p.jpg").compress_type == zipfile.ZIP_STORED
        assert z.getinfo("OEBPS/c.xhtml").compress_type == zipfile.ZIP_DEFLATED
        assert z.read("OEBPS/c.xhtml") == b"<html><body>page</body></html>"
        opf = z.read("OEBPS/content.opf")
    assert b"<dc:title>" in opf
    md = ET.fromstring(opf).find(f"{{{OPF}}}metadata")
    metas = {m.get("name"): m.get("content") for m in md.iter(f"{{{OPF}}}meta")}
    assert metas == {"calibre:series": "Example Saga", "calibre:series_index": "4"}
    assert [e.text for e in md.iter(f"{{{DC}}}language")] == ["en"]
    assert md.find(f"{{{DC}}}creator").get(f"{{{OPF}}}role") == "aut"
    assert box.state(t["hash"]) == {"Example Saga v04.epub": "done"}


def test_epub_series_meta_is_replaced_not_doubled(mod, fake, box, capsys):
    _, folder = torrent(fake, box, 1, tags="manga-fr")
    epub(folder / "Example Saga T05.epub", lang="fr-FR", series="Other")
    box.run(mod, capsys)
    with zipfile.ZipFile(box.ingest / "Example Saga, Tome 5.epub") as z:
        md = ET.fromstring(z.read("OEBPS/content.opf")).find(f"{{{OPF}}}metadata")
    assert [m.get("content") for m in md.iter(f"{{{OPF}}}meta") if m.get("name") == "calibre:series"] == ["Example Saga"]
    assert [e.text for e in md.iter(f"{{{DC}}}language")] == ["fr"]


@pytest.mark.parametrize("name, file, tags, maker", [
    ("Example Saga Pack", "Example Saga v01.epub", "manga-en", lambda p: epub(p, lang="fr")),
    ("Example Saga (French)", "Example Saga v01.cbz", "manga-en", cbz),
    ("Example Saga Pack", "Example Saga v01 [VF].cbz", "manga-en", cbz),
    ("Example Saga English", "Example Saga T01.cbz", "manga-fr", cbz),
    ("Example Saga RAW", "Example Saga v01.cbz", "manga-en", cbz),
    ("Example Saga RAW", "Example Saga v01.cbz", "manga-fr", cbz),
    ("Example Saga Pack", "Example Saga v01.cbz", "manga-fr", lambda p: cbz(p, {"LanguageISO": "en"})),
])
def test_language_mismatch_is_skipped(mod, fake, box, capsys, name, file, tags, maker):
    t, folder = torrent(fake, box, 1, name=name, tags=tags)
    maker(folder / file)
    code, out = box.run(mod, capsys)
    assert code == 0
    assert box.files() == []
    assert out[-1] == "torrents 1, copied 0, skipped 1 (language 1), pending 0"
    assert box.state(t["hash"]) == {file: "skipped:language"}
    assert "manga-ingested" in fake.torrents[0]["tags"]


def test_language_word_of_the_tag_and_of_the_series_pass(mod, fake, box, capsys):
    # "French" is part of the series name, so it is not a language word here.
    _, folder = torrent(fake, box, 1, name="French Example (English) Pack")
    cbz(folder / "French Example v01.cbz")
    box.run(mod, capsys)
    assert box.files() == ["French Example, Vol. 1.cbz"]


@pytest.mark.parametrize("file, content, reason", [
    ("Example Saga c001.cbz", None, "no-volume"),
    ("Example Saga v000.cbz", None, "no-volume"),
    ("[Group] v01.cbz", None, "no-series"),
    ("Example Saga v02.cbz", b"not a zip", "bad-archive"),
    ("Example Saga v03.cbz", "no-images", "bad-archive"),
    ("Example Saga v04.epub", b"PK\x05\x06" + bytes(18), "bad-archive"),
])
def test_invalid_files_are_skipped(mod, fake, box, capsys, file, content, reason):
    t, folder = torrent(fake, box, 1)
    if content is None:
        cbz(folder / file)
    elif content == "no-images":
        cbz(folder / file, images=False)
    else:
        (folder / file).write_bytes(content)
    code, out = box.run(mod, capsys)
    assert code == 0
    assert box.files() == []
    assert box.state(t["hash"]) == {file: f"skipped:{reason}"}
    assert out[-1] == f"torrents 1, copied 0, skipped 1 ({reason} 1), pending 0"


def test_epub_without_container_is_a_bad_archive(mod, fake, box, capsys):
    t, folder = torrent(fake, box, 1)
    with zipfile.ZipFile(folder / "Example Saga v01.epub", "w") as z:
        z.writestr("mimetype", "application/epub+zip")
    box.run(mod, capsys)
    assert box.state(t["hash"]) == {"Example Saga v01.epub": "skipped:bad-archive"}


def test_second_run_copies_nothing_again(mod, fake, box, capsys):
    _, folder = torrent(fake, box, 1)
    cbz(folder / "Example Saga v01.cbz")
    fake.tag_failing = True
    code, out = box.run(mod, capsys)
    assert code == 0 and f"WARNING tag {1:040x}" in out
    (box.ingest / "Example Saga, Vol. 1.cbz").unlink()  # Calibre-Web imported it
    fake.tag_failing = False
    code, out = box.run(mod, capsys)
    assert code == 0
    assert out == ["torrents 1, copied 0, skipped 0 (), pending 0"]
    assert box.files() == []
    assert "manga-ingested" in fake.torrents[0]["tags"]
    assert box.run(mod, capsys)[1] == ["torrents 0, copied 0, skipped 0 (), pending 0"]


def test_incomplete_torrent_is_untouched(mod, fake, box, capsys):
    t, folder = torrent(fake, box, 1, progress=0.5)
    cbz(folder / "Example Saga v01.cbz")
    assert box.run(mod, capsys)[1] == ["torrents 0, copied 0, skipped 0 (), pending 0"]
    assert box.files() == []
    assert not (box.work / "state" / f"{t['hash']}.json").exists()
    assert fake.posts("/api/v2/torrents/addTags") == []


def test_both_language_tags_are_skipped(mod, fake, box, capsys):
    _, folder = torrent(fake, box, 1, tags="manga-en, manga-fr")
    cbz(folder / "Example Saga v01.cbz")
    code, out = box.run(mod, capsys)
    assert code == 0
    assert out == [f"WARNING {1:040x} skipped: both language tags",
                   "torrents 0, copied 0, skipped 0 (), pending 0"]
    assert box.files() == []


def test_twenty_files_a_run_in_natural_order_oldest_torrent_first(mod, fake, box, capsys):
    _, newer = torrent(fake, box, 2)
    cbz(newer / "Example Saga v99.cbz")
    _, folder = torrent(fake, box, 1)
    for n in range(1, 21):
        cbz(folder / f"Example Saga v{n}.cbz")
    code, out = box.run(mod, capsys)
    assert code == 0
    assert out[-1] == "torrents 2, copied 20, skipped 0 (), pending 1"
    assert [line.split()[1] for line in out[:-1]] == [str(n) for n in range(1, 21)]
    assert sorted(box.files()) == sorted(f"Example Saga, Vol. {n}.cbz" for n in range(1, 21))
    assert "manga-ingested" in fake.torrents[1]["tags"]
    assert "manga-ingested" not in fake.torrents[0]["tags"]
    code, out = box.run(mod, capsys)
    assert out[-1] == "torrents 1, copied 1, skipped 0 (), pending 0"
    assert "manga-ingested" in fake.torrents[0]["tags"]


def test_single_file_torrent(mod, fake, box, capsys):
    t, folder = torrent(fake, box, 1, single="Example Saga v08.cbz")
    cbz(folder / "Example Saga v08.cbz")
    box.run(mod, capsys)
    assert box.files() == ["Example Saga, Vol. 8.cbz"]
    assert box.state(t["hash"]) == {"Example Saga v08.cbz": "done"}


def test_existing_name_gets_a_number(mod, fake, box, capsys):
    _, folder = torrent(fake, box, 1)
    (box.ingest / "Example Saga, Vol. 1.cbz").write_bytes(b"other")
    cbz(folder / "Example Saga v01.cbz")
    box.run(mod, capsys)
    assert box.files() == ["Example Saga, Vol. 1 (2).cbz", "Example Saga, Vol. 1.cbz"]


def test_write_error_fails_the_run_without_a_partial_file(mod, fake, box, capsys, monkeypatch):
    t, folder = torrent(fake, box, 1)
    cbz(folder / "Example Saga v01.cbz")

    def full(fd):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(mod.os, "fsync", full)
    code, out = box.run(mod, capsys)
    assert code == 1
    assert out == [f"ERROR write {t['hash']} 1: No space left on device"]
    assert box.files() == []
    assert list((box.work / "tmp").iterdir()) == []
    assert not (box.work / "state" / f"{t['hash']}.json").exists()
    assert fake.posts("/api/v2/torrents/addTags") == []


def test_missing_content_fails_the_run_and_others_proceed(mod, fake, box, capsys):
    gone, _ = torrent(fake, box, 1, single="missing.cbz")
    _, folder = torrent(fake, box, 2)
    cbz(folder / "Example Saga v01.cbz")
    code, out = box.run(mod, capsys)
    assert code == 1
    assert f"ERROR {gone['hash']} content missing" in out
    assert box.files() == ["Example Saga, Vol. 1.cbz"]
    assert "manga-ingested" not in fake.torrents[0]["tags"]


def test_missing_ingest_folder_copies_nothing(mod, fake, box, capsys):
    _, folder = torrent(fake, box, 1)
    cbz(folder / "Example Saga v01.cbz")
    box.ingest.rmdir()
    assert box.run(mod, capsys) == (1, ["ERROR ingest folder"])
    assert not box.work.exists()


def test_qbittorrent_unreachable(mod, box, capsys, monkeypatch):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    monkeypatch.setenv("QBITTORRENT_URL", f"http://127.0.0.1:{port}")
    code, out = box.run(mod, capsys)
    assert code == 1
    assert out[0].startswith("ERROR qbittorrent")
    assert not box.work.exists()


def test_credentials_required(mod, box, capsys, monkeypatch):
    monkeypatch.delenv("QBITTORRENT_PASS")
    assert box.run(mod, capsys) == (2, ["ERROR QBITTORRENT_USER and QBITTORRENT_PASS required"])


def test_leftover_temp_files_are_removed(mod, fake, box, capsys):
    (box.work / "tmp").mkdir(parents=True)
    (box.work / "tmp" / f"{1:040x}-1").write_bytes(b"partial")
    box.run(mod, capsys)
    assert list((box.work / "tmp").iterdir()) == []


@pytest.mark.parametrize("stem, volume, series", [
    ("Example Saga v01", 1, "Example Saga"),
    ("Example Saga Vol.3", 3, "Example Saga"),
    ("Example Saga Volume 10", 10, "Example Saga"),
    ("Example Saga - Tome 027", 27, "Example Saga"),
    ("Example Saga (2004) (Digital) v05 [Group]", 5, "Example Saga"),
    ("GT Example 20th v02", 2, "GT Example 20th"),
    ("Example Saga c012", None, ""),
])
def test_name_parsing(mod, stem, volume, series):
    got_series, got_volume = mod.from_name(stem)
    assert got_volume == volume
    if volume:
        assert got_series == series


def test_output_name_is_safe_and_short(mod, tmp_path):
    stem = mod.UNSAFE.sub("_", "A/B\\C:D\x01" + "é" * 150)
    path = mod.target(str(tmp_path), stem, ".cbz")
    name = os.path.basename(path)
    assert name.startswith("A_B_C_D_") and name.endswith(".cbz")
    assert len(name.encode()) <= 200
