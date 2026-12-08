#!/usr/bin/env python3
"""vuln_scan.py scan --out <dir> | classify --dir <dir>

Scans the repository's own dependencies: each Go module with its pinned
govulncheck, the Python requirements, GitHub Actions, OpenTofu providers
and CI tool pins against OSV. Then classes each finding with CISA KEV, the
exposure list of ci/vuln-scan.yaml and Renovate's open updates
(.kiro/specs/own-code-vulnerability-scan/design.md). Run from the
repository root. Exit 0 done (findings or not), 2 fatal.
"""
from __future__ import annotations

import argparse
import datetime as dt
import fnmatch
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import yaml

CONFIG = "ci/vuln-scan.yaml"
CI_WORKFLOW = ".github/workflows/ci.yaml"
CANARY = "tests/fixtures/vuln-scan/canary"
# The canary has no tool directive: it borrows this module's govulncheck.
CANARY_GO_HOST = "dashboard"
FIXTURES = "tests/fixtures/"
GOVULNCHECK = "golang.org/x/vuln/cmd/govulncheck"
OSV = "https://api.osv.dev/v1"
KEV_URL = os.environ.get(
    "KEV_URL", "https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json")
GITHUB_API = "https://api.github.com"
RENOVATE = "renovate[bot]"

# Step names of .github/workflows/vuln-scan.yaml; the alert rules match them.
CLASS_STEPS = {
    "page": "Known exploited or malicious",
    "review": "Untracked findings",
    "info": "Tracked by Renovate",
}
CLASSES = ("page", "review", "info", "listed", "waived")
# The title of the notice that carries the counts; github-exporter parses it
# (docs/observability.md#vulnerability-priority).
COUNTS_TITLE = "vuln-scan counts"
BATCH = 1000
KEV_MIN = 1000
WAIVER_DAYS = 183
PR_MAX_AGE = dt.timedelta(days=7)
TRACKING_SECTIONS = ("Awaiting Schedule", "Rate-Limited", "Pending Status Checks")
RETRIES = (2, 4, 8)
TIMEOUT = 30
LEVELS = {"module": 0, "package": 1, "symbol": 2}

REQ = re.compile(r"^([A-Za-z0-9._-]+)==([^\s;\\]+)")
PIP_GLOBAL = re.compile(
    r"^\s*--?(only-binary|no-binary|require-hashes|prefer-binary|index-url|extra-index-url"
    r"|find-links|trusted-host)\b")
USES = re.compile(r"^\s*(?:-\s+)?uses:\s*(.*)$")
REMOTE = re.compile(r"^([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)(/[A-Za-z0-9_./-]+)?@[0-9a-f]{40}$")
VERSION_COMMENT = re.compile(r"^\s*v(\d[\w.+-]*)")
LOCK_PROVIDER = re.compile(r'^provider\s+"([^"/]+)/([^"/]+)/([^"/]+)"\s*\{')
HCL_VERSION = re.compile(r'^\s*version\s*=\s*"([^"]*)"')
EXACT = re.compile(r"^\d+\.\d+\.\d+$")
PIN = re.compile(r"^  ([A-Z0-9_]+)_VERSION:(.*)$")
PIN_VALUE = re.compile(r'^ "?([^"\s]+)"?$')
WAIVER_ID = re.compile(r"^(GO|GHSA|CVE|PYSEC|MAL)-[\w-]+$")
TITLE = re.compile(
    r"update (?:module |dependency |terraform )?(?P<name>\S+)(?: action| docker tag)?"
    r" to (?P<version>v?\d+(?:\.\d+)+\S*)")
LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
ROW_NAME = re.compile(r"^\|\s*(?:\[([^\]]+)\]|`([^`]+)`)")
PAIR = re.compile(r"`([^`]+)`\s*(?:→|->)\s*`([^`]+)`")
TARGET = re.compile(r"^(?:==|=|\^|~=?|>=)?v?(\d+(?:\.\d+)+)")


class Fatal(Exception):
    """An input or service the scan cannot use: `<file>:<line>: <reason>`."""


def log(msg: str, kind: str = "") -> None:
    if kind and os.environ.get("GITHUB_ACTIONS"):
        print(f"::{kind}::vuln-scan: " + msg.replace("\n", "%0A"), file=sys.stderr)
    else:
        print(f"vuln-scan: {msg}", file=sys.stderr)


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def run(cmd: list[str], cwd: str | None = None) -> subprocess.CompletedProcess:
    """The one subprocess helper (tests replace it)."""
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)


def http_json(url: str, body: object = None, headers: dict | None = None):
    """The one network helper (tests replace it): GET, or POST of `body`.

    Timeouts, connection errors, 429 and 5xx are retried after 2, 4 and 8 s;
    any other HTTP error is fatal at once."""
    data = None if body is None else json.dumps(body).encode()
    hdrs = {"User-Agent": "homelab-vuln-scan", "Accept": "application/json", **(headers or {})}
    if data is not None:
        hdrs["Content-Type"] = "application/json"
    shown = url.split("?", 1)[0]
    reason = ""
    for attempt in range(len(RETRIES) + 1):
        try:
            req = urllib.request.Request(url, data=data, headers=hdrs)
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as e:
            if e.code != 429 and e.code < 500:
                raise Fatal(f"{shown}: HTTP {e.code}") from None
            reason = f"HTTP {e.code}"
        except ValueError:
            raise Fatal(f"{shown}: response is not JSON") from None
        except (urllib.error.URLError, OSError) as e:
            reason = str(getattr(e, "reason", e))
        if attempt < len(RETRIES):
            log(f"{shown}: {reason}, retrying in {RETRIES[attempt]} s")
            time.sleep(RETRIES[attempt])
    raise Fatal(f"{shown}: {reason} after {len(RETRIES)} retries")


# ---- config


def line_of(text: str, needle: str) -> int:
    for n, line in enumerate(text.splitlines(), 1):
        if needle in line:
            return n
    return 1


def as_date(v: object) -> dt.date | None:
    if isinstance(v, dt.datetime):
        return None
    if isinstance(v, dt.date):
        return v
    try:
        return dt.date.fromisoformat(str(v))
    except ValueError:
        return None


def load_config(today: dt.date, path: str = CONFIG) -> dict:
    """ci/vuln-scan.yaml, validated (design: Validation of external input)."""
    try:
        text = Path(path).read_text()
        cfg = yaml.safe_load(text)
    except OSError as e:
        raise Fatal(f"{path}:1: {e.strerror}") from None
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        raise Fatal(f"{path}:{mark.line + 1 if mark else 1}: not valid YAML") from None

    def bad(needle: str, reason: str) -> Fatal:
        return Fatal(f"{path}:{line_of(text, needle)}: {reason}")

    if not isinstance(cfg, dict):
        raise Fatal(f"{path}:1: not a mapping")
    for key in sorted(set(cfg) - {"not_exposed", "tools", "waivers"}):
        raise bad(f"{key}:", f"unknown key {key}")
    for key in ("not_exposed", "tools", "waivers"):
        if key not in cfg:
            raise Fatal(f"{path}:1: missing key {key}")

    not_exposed = {}
    if not isinstance(cfg["not_exposed"], list):
        raise bad("not_exposed:", "not_exposed is not a list")
    for e in cfg["not_exposed"]:
        if (not isinstance(e, dict) or set(e) != {"component", "reason"} or not isinstance(e["component"], str)
                or not isinstance(e["reason"], str) or not e["reason"].strip()):
            raise bad(str(e.get("component", "not_exposed")) if isinstance(e, dict) else "not_exposed:",
                      "not_exposed entries need exactly a component and a non-empty reason")
        not_exposed[e["component"]] = e["reason"]

    tools = cfg["tools"]
    if not isinstance(tools, dict):
        raise bad("tools:", "tools is not a mapping")
    for name, e in tools.items():
        if not isinstance(name, str) or not re.fullmatch(r"[A-Z0-9_]+", name) or name.endswith("_VERSION"):
            raise bad(f"{name}:", f"tools key {name} is not a pin name without _VERSION")
        ok = isinstance(e, dict) and (
            (set(e) == {"none"} and isinstance(e["none"], str) and e["none"].strip())
            or (set(e) == {"ecosystem", "package"} and e["ecosystem"] in ("Go", "PyPI")
                and isinstance(e["package"], str) and e["package"].strip()))
        if not ok:
            raise bad(f"{name}:", f"tools {name} needs {{ecosystem: Go or PyPI, package}} or {{none: reason}}")

    waivers = []
    if not isinstance(cfg["waivers"], list):
        raise bad("waivers:", "waivers is not a list")
    for w in cfg["waivers"]:
        wid = str(w.get("id")) if isinstance(w, dict) else "waivers:"
        if not isinstance(w, dict) or set(w) != {"id", "component", "reason", "expires"}:
            raise bad(wid, "waivers need exactly id, component, reason and expires")
        if not isinstance(w["id"], str) or not WAIVER_ID.match(w["id"]):
            raise bad(wid, f"waiver id {w['id']} is not an advisory ID")
        if not isinstance(w["component"], str) or not w["component"]:
            raise bad(wid, f"waiver {wid}: component missing")
        if not isinstance(w["reason"], str) or not 1 <= len(w["reason"].strip()) <= 200:
            raise bad(wid, f"waiver {wid}: reason must be 1-200 characters")
        expires = as_date(w["expires"])
        if expires is None:
            raise bad(wid, f"waiver {wid}: expires is not an ISO date")
        if expires > today + dt.timedelta(days=WAIVER_DAYS):
            raise bad(wid, f"waiver {wid}: expires more than {WAIVER_DAYS} days ahead")
        waivers.append({"id": w["id"], "component": w["component"], "reason": w["reason"].strip(),
                        "expires": expires})
    return {"not_exposed": not_exposed, "tools": tools, "waivers": waivers}


def check_components(not_exposed: dict, components: set[str]) -> None:
    for c in not_exposed:
        if c not in components:
            raise Fatal(f"{CONFIG}:{line_of(Path(CONFIG).read_text(), c)}: not_exposed component {c} "
                        "is not a component of the inventory")


# ---- inventory


def component_of(path: str) -> str:
    return path.split("/", 1)[0] if "/" in path else "."


def item(component: str, ecosystem: str, package: str, version: str, where: str,
         osv: tuple[str, str] | None = None, reachable: bool = True) -> dict:
    return {"component": component, "ecosystem": ecosystem, "package": package, "version": version,
            "file": where, "osv": osv or (ecosystem, package), "reachable": reachable}


def parse_requirements(path: str, text: str, component: str) -> list[dict]:
    items, cont = [], False
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        was_cont, cont = cont, raw.rstrip().endswith("\\")
        if was_cont or not line or line.startswith("#") or PIP_GLOBAL.match(line):
            continue
        m = REQ.match(line)
        if m:
            items.append(item(component, "PyPI", m[1], m[2], f"{path}:{n}"))
        elif line.startswith("-"):
            raise Fatal(f"{path}:{n}: unsupported option {line.split()[0]}")
        else:
            raise Fatal(f"{path}:{n}: not a pinned requirement (name==version)")
    return items


def parse_uses(path: str, text: str, component: str) -> list[dict]:
    items = []
    for n, raw in enumerate(text.splitlines(), 1):
        m = USES.match(raw)
        if not m:
            continue
        ref, _, comment = m[1].partition("#")
        ref = ref.strip().strip("\"'")
        if ref.startswith(("./", "docker://")):
            continue
        r, v = REMOTE.match(ref), VERSION_COMMENT.match(comment)
        if not r:
            raise Fatal(f"{path}:{n}: not pinned to a 40-hex commit SHA: {ref}")
        if not v:
            raise Fatal(f"{path}:{n}: SHA-pinned action without a '# vX.Y.Z' comment: {ref}")
        items.append(item(component, "GitHub Actions", r[1], v[1], f"{path}:{n}"))
    return items


def provider(component: str, source: str, version: str, where: str) -> dict:
    ns, name = source.split("/")[-2:]
    return item(component, "OpenTofu", source, version, where,
                osv=("Go", f"github.com/{ns}/terraform-provider-{name}"))


def parse_lock(path: str, text: str, component: str) -> list[dict]:
    items, cur = [], None
    for n, line in enumerate(text.splitlines(), 1):
        m = LOCK_PROVIDER.match(line)
        if m:
            cur = ("/".join(m.groups()), n, [])
        elif cur and line.startswith("}"):
            source, start, versions = cur
            if len(versions) != 1:
                raise Fatal(f"{path}:{start}: provider {source} needs exactly one version")
            items.append(provider(component, source, versions[0], f"{path}:{start}"))
            cur = None
        elif cur and (v := HCL_VERSION.match(line)):
            cur[2].append(v[1])
    if cur:
        raise Fatal(f"{path}:{cur[1]}: provider block not closed")
    return items


def parse_required_providers(path: str, text: str, component: str) -> list[dict]:
    """Exact `required_providers` pins of a module without a lock file."""
    items, inside, entry = [], False, None
    for n, raw in enumerate(text.splitlines(), 1):
        s = re.split(r"\s(?:#|//)", " " + raw, maxsplit=1)[0].strip()
        if not inside:
            inside = bool(re.match(r"required_providers\s*\{", s))
            continue
        if entry is None:
            if s == "}":
                inside = False
                continue
            if not s:
                continue
            m = re.match(r"([\w-]+)\s*=\s*\{", s)
            if not m:
                raise Fatal(f"{path}:{n}: cannot read the required_providers entry")
            entry = [m[1], n, ""]
        entry[2] += s + "\n"
        if entry[2].count("{") > entry[2].count("}"):
            continue
        name, start, body = entry
        entry = None
        src = re.search(r'\bsource\s*=\s*"([^"]+)"', body)
        ver = re.search(r'\bversion\s*=\s*"([^"]*)"', body)
        if not src or len(src[1].split("/")) not in (2, 3):
            raise Fatal(f"{path}:{start}: provider {name}: source is not <namespace>/<name>")
        if not ver or not EXACT.match(ver[1].strip()):
            got = ver[1] if ver else "no version"
            raise Fatal(f"{path}:{start}: provider {name}: {got} is not one exact version and there is no lock file")
        items.append(provider(component, src[1], ver[1].strip(), f"{path}:{start}"))
    return items


def parse_tool_pins(path: str, text: str, tools: dict) -> tuple[list[dict], list[dict]]:
    items, not_scanned, in_env = [], [], False
    for n, line in enumerate(text.splitlines(), 1):
        if line.strip() and not line.startswith((" ", "#")):
            in_env = line.rstrip() == "env:"
            continue
        m = PIN.match(line) if in_env else None
        if not m:
            continue
        v = PIN_VALUE.match(m[2])
        if not v:
            raise Fatal(f"{path}:{n}: cannot read the value of {m[1]}_VERSION")
        name, version = m[1], v[1]
        if name not in tools:
            raise Fatal(f"{path}:{n}: {name}_VERSION has no entry under tools in {CONFIG}")
        e = tools[name]
        if "none" in e:
            not_scanned.append({"component": "tools", "package": name, "version": version, "reason": e["none"]})
        else:
            items.append(item("tools", e["ecosystem"], e["package"], version, f"{path}:{n}", reachable=False))
    return items, not_scanned


def tracked_files() -> list[str]:
    p = run(["git", "ls-files", "-z"])
    if p.returncode:
        raise Fatal(f"git ls-files: {p.stderr.strip()}")
    return [f for f in p.stdout.split("\0") if f and not f.startswith(FIXTURES)]


def check_tool_directive(module: str) -> None:
    p = run(["go", "-C", module, "mod", "edit", "-json"])
    if p.returncode:
        raise Fatal(f"{module}/go.mod:1: go mod edit: {(p.stderr.strip().splitlines() or ['failed'])[-1]}")
    try:
        paths = [t.get("Path") for t in json.loads(p.stdout).get("Tool") or []]
    except (ValueError, AttributeError):
        raise Fatal(f"{module}/go.mod:1: go mod edit -json printed no JSON") from None
    if GOVULNCHECK not in paths:
        raise Fatal(f"{module}/go.mod:1: no `tool {GOVULNCHECK}` directive")


def inventory(files: list[str], tools: dict) -> tuple[list[dict], list[str], list[dict]]:
    """(OSV items, Go module dirs, not-scanned pins) from the tracked files."""
    items, not_scanned = [], []
    modules = sorted(str(Path(f).parent) for f in files if Path(f).name == "go.mod")
    tf_dirs, lock_dirs = set(), set()
    for f in files:
        name = Path(f).name
        if fnmatch.fnmatch(name, "requirements*.txt"):
            items += parse_requirements(f, Path(f).read_text(), component_of(f))
        elif re.match(r"^\.github/workflows/[^/]+\.ya?ml$", f) or (
                f.startswith(".github/actions/") and name in ("action.yml", "action.yaml")):
            items += parse_uses(f, Path(f).read_text(), ".github")
        elif name == ".terraform.lock.hcl":
            items += parse_lock(f, Path(f).read_text(), component_of(f))
            lock_dirs.add(str(Path(f).parent))
        elif name.endswith(".tf"):
            tf_dirs.add(str(Path(f).parent))
        if f == CI_WORKFLOW:
            pins, not_scanned = parse_tool_pins(f, Path(f).read_text(), tools)
            items += pins
    for d in sorted(tf_dirs - lock_dirs):
        for f in sorted(x for x in files if str(Path(x).parent) == d and x.endswith(".tf")):
            items += parse_required_providers(f, Path(f).read_text(), component_of(f))
    for m in modules:
        check_tool_directive(m)
    return items, modules, not_scanned


# ---- scanners


def json_stream(text: str) -> list[dict]:
    dec, i, out = json.JSONDecoder(), 0, []
    while True:
        while i < len(text) and text[i].isspace():
            i += 1
        if i >= len(text):
            return out
        obj, i = dec.raw_decode(text, i)
        out.append(obj)


def govulncheck(cmd: list[str], where: str, component: str) -> list[dict]:
    """Raw findings (one per module, version and OSV ID) of a govulncheck run."""
    p = run(cmd)
    if p.returncode != 0:
        tail = "\n".join((p.stderr or p.stdout).strip().splitlines()[-20:])
        raise Fatal(f"{where}: govulncheck exited {p.returncode}\n{tail}")
    try:
        msgs = [m for m in json_stream(p.stdout) if isinstance(m, dict)]
    except ValueError:
        raise Fatal(f"{where}: govulncheck output is not a JSON stream") from None
    records = {m["osv"].get("id"): m["osv"] for m in msgs if isinstance(m.get("osv"), dict)}
    best: dict[tuple, dict] = {}
    for m in msgs:
        f = m.get("finding")
        if not isinstance(f, dict) or not f.get("trace"):
            continue
        t = f["trace"][0]
        level = "symbol" if t.get("function") else "package" if t.get("package") else "module"
        key = (t.get("module"), t.get("version"), f.get("osv"))
        if key not in best or LEVELS[level] > LEVELS[best[key]["level"]]:
            best[key] = {"level": level, "fixed": f.get("fixed_version") or None}
    raw = []
    for (module, version, osv_id), v in sorted(best.items(), key=lambda kv: [str(x) for x in kv[0]]):
        rec = records.get(osv_id) or {}
        raw.append({"component": component, "ecosystem": "Go", "package": module, "version": version,
                    "file": where, "reachable": v["level"] == "symbol", "level": v["level"],
                    "id": osv_id, "aliases": list(rec.get("aliases") or []), "fixed": v["fixed"],
                    "cwes": cwes_of(rec)})
    return raw


def cwes_of(rec: dict) -> list[str]:
    return list((rec.get("database_specific") or {}).get("cwe_ids") or [])


def vkey(v: str) -> tuple[int, ...]:
    """A version as the tuple of its integer runs, trailing zeros dropped."""
    t = tuple(int(x) for x in re.findall(r"\d+", v.lstrip("v")))
    while t and t[-1] == 0:
        t = t[:-1]
    return t


def norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def affected(rec: dict, ecosystem: str, package: str, version: str) -> tuple[bool, str | None]:
    """Whether the record's ranges for the package hold `version`, and the
    lowest fixed version above it."""
    v, hit, fixes = vkey(version), False, []
    for a in rec.get("affected") or []:
        p = a.get("package") or {}
        if p.get("ecosystem") != ecosystem or norm(p.get("name", "")) != norm(package):
            continue
        if version in (a.get("versions") or []) or version.lstrip("v") in (a.get("versions") or []):
            hit = True
        for r in a.get("ranges") or []:
            if r.get("type") not in ("SEMVER", "ECOSYSTEM"):
                continue
            events = sorted((e for e in r.get("events") or [] if isinstance(e, dict) and e),
                            key=lambda e: (vkey(str(next(iter(e.values())))), "introduced" not in e))
            lo = None
            for e in events:
                if "introduced" in e:
                    lo = vkey(str(e["introduced"]))
                elif "fixed" in e:
                    f = str(e["fixed"])
                    if lo is not None and lo <= v < vkey(f):
                        hit = True
                    if vkey(f) > v:
                        fixes.append(f)
                    lo = None
                elif "last_affected" in e:
                    if lo is not None and lo <= v <= vkey(str(e["last_affected"])):
                        hit = True
                    lo = None
            if lo is not None and lo <= v:
                hit = True
    return hit, (min(fixes, key=vkey) if hit and fixes else None)


def osv_records(items: list[dict]) -> dict[tuple, list[dict]]:
    """OSV records per (ecosystem, package, version) of the items."""
    keys = sorted({(*it["osv"], it["version"]) for it in items if it["osv"][0] != "GitHub Actions"})
    actions = sorted({it["osv"][1] for it in items if it["osv"][0] == "GitHub Actions"})
    hits: dict[tuple, set] = {}
    for i in range(0, len(keys), BATCH):
        pending = [(k, None) for k in keys[i:i + BATCH]]
        while pending:
            queries = [{"package": {"ecosystem": k[0], "name": k[1]}, "version": k[2],
                        **({"page_token": tok} if tok else {})} for k, tok in pending]
            resp = http_json(f"{OSV}/querybatch", {"queries": queries})
            results = resp.get("results") if isinstance(resp, dict) else None
            if not isinstance(results, list) or len(results) != len(queries):
                raise Fatal(f"{OSV}/querybatch: the results do not match the {len(queries)} queries")
            nxt = []
            for (k, _), r in zip(pending, results):
                hits.setdefault(k, set()).update(v["id"] for v in (r or {}).get("vulns") or [])
                if (r or {}).get("next_page_token"):
                    nxt.append((k, r["next_page_token"]))
            pending = nxt
    records: dict[str, dict] = {}
    action_ids: dict[str, set] = {}
    for name in actions:
        token = None
        while True:
            q = {"package": {"ecosystem": "GitHub Actions", "name": name}, **({"page_token": token} if token else {})}
            resp = http_json(f"{OSV}/query", q)
            if not isinstance(resp, dict):
                raise Fatal(f"{OSV}/query: not a JSON object for {name}")
            for rec in resp.get("vulns") or []:
                records[rec.get("id")] = rec
                action_ids.setdefault(name, set()).add(rec.get("id"))
            token = resp.get("next_page_token")
            if not token:
                break
    for osv_id in sorted(set().union(*hits.values()) - set(records)):
        records[osv_id] = http_json(f"{OSV}/vulns/{urllib.parse.quote(osv_id)}")
    for osv_id, rec in records.items():
        if not isinstance(rec, dict) or not rec.get("id") or not isinstance(rec.get("affected"), list):
            raise Fatal(f"{OSV}/vulns/{osv_id}: record without id or affected")
    out = {k: [records[i] for i in sorted(ids)] for k, ids in hits.items()}
    for it in items:
        if it["osv"][0] == "GitHub Actions":
            out[(*it["osv"], it["version"])] = [records[i] for i in sorted(action_ids.get(it["osv"][1], ()))]
    return out


def osv_findings(items: list[dict], records: dict[tuple, list[dict]]) -> list[dict]:
    raw = []
    for it in items:
        eco, name = it["osv"]
        for rec in records.get((eco, name, it["version"]), []):
            if rec.get("withdrawn"):
                continue
            hit, fixed = affected(rec, eco, name, it["version"])
            if not hit:
                continue
            raw.append({"component": it["component"], "ecosystem": it["ecosystem"], "package": it["package"],
                        "version": it["version"], "file": it["file"], "reachable": it["reachable"],
                        "level": "module" if it["component"] == "tools" else None, "id": rec["id"],
                        "aliases": list(rec.get("aliases") or []), "fixed": fixed, "cwes": cwes_of(rec)})
    return raw


def display_id(ids: set[str]) -> str:
    for prefix in ("GO-", "GHSA-"):
        pick = sorted(i for i in ids if i.startswith(prefix))
        if pick:
            return pick[0]
    return sorted(ids)[0]


def merge(raw: list[dict]) -> list[dict]:
    """One finding per advisory: IDs that alias each other or share a CVE merge."""
    groups: dict[tuple, list[list]] = {}
    for r in raw:
        sets = groups.setdefault((r["component"], r["ecosystem"], r["package"], r["version"]), [])
        names = {r["id"], *r["aliases"]}
        new = [names, [r]]
        for s in [s for s in sets if s[0] & names]:
            new[0] |= s[0]
            new[1] += s[1]
            sets.remove(s)
        sets.append(new)
    out = []
    for (component, ecosystem, package, version), sets in groups.items():
        for names, rs in sets:
            advisory = display_id({r["id"] for r in rs})
            fixes = [r["fixed"] for r in rs if r["fixed"]]
            levels = [r["level"] for r in rs if r["level"]]
            out.append({
                "component": component, "ecosystem": ecosystem, "package": package, "version": version,
                "advisory": advisory, "aliases": sorted(names - {advisory}),
                "fixed": max(fixes, key=vkey) if fixes else None,
                "level": max(levels, key=LEVELS.get) if levels else None,
                "reachable": any(r["reachable"] for r in rs),
                "cwes": sorted({c for r in rs for c in r["cwes"]}), "file": rs[0]["file"]})
    return sorted(out, key=lambda f: (f["component"], f["package"], f["version"], f["advisory"]))


def canary_expected() -> tuple[str, list[dict]]:
    path = f"{CANARY}/expected.yaml"
    try:
        text = Path(path).read_text()
        exp = (yaml.safe_load(text) or {}).get("expected")
    except (OSError, yaml.YAMLError, AttributeError):
        raise Fatal(f"{path}:1: cannot read the expected advisories") from None
    if not isinstance(exp, list) or not all(isinstance(e, dict) and e.get("advisory") and e.get("package")
                                            for e in exp):
        raise Fatal(f"{path}:1: expected is not a list of advisory and package")
    return text, exp


def canary_match(findings: list[dict], e: dict) -> dict | None:
    for f in findings:
        if (e["advisory"] in (f["advisory"], *f["aliases"]) and f["package"] == e["package"]
                and e.get("level") in (None, f["level"])):
            return f
    return None


def cmd_scan(out: Path) -> None:
    cfg = load_config(utcnow().date())
    files = tracked_files()
    items, modules, not_scanned = inventory(files, cfg["tools"])
    components = sorted({it["component"] for it in items} | {component_of(m + "/go.mod") for m in modules})
    check_components(cfg["not_exposed"], set(components))

    canary = []
    for name in ("requirements.txt", "workflow.yaml"):
        path = f"{CANARY}/{name}.fixture"
        parse = parse_requirements if name.startswith("requirements") else parse_uses
        canary += parse(path, Path(path).read_text(), "canary")

    raw = []
    for m in modules:
        raw += govulncheck(["go", "-C", m, "tool", "govulncheck", "-format", "json", "./..."], m,
                           component_of(m + "/go.mod"))
    with tempfile.TemporaryDirectory() as tmp:
        go = Path(tmp) / "go"
        go.mkdir()
        for name in ("go.mod", "go.sum", "main.go"):
            shutil.copyfile(f"{CANARY}/{name}.fixture", go / name)
        canary_raw = govulncheck(["go", "-C", CANARY_GO_HOST, "tool", "govulncheck", "-C", str(go),
                                  "-format", "json", "./..."], f"{CANARY}/go.mod.fixture", "canary")
    records = osv_records(items + canary)
    raw += osv_findings(items, records)
    canary_raw += osv_findings(canary, records)
    findings, canary_findings = merge(raw), merge(canary_raw)

    text, expected = canary_expected()
    for e in expected:
        if not canary_match(canary_findings, e):
            raise Fatal(f"{CANARY}/expected.yaml:{line_of(text, e['advisory'])}: the canary did not report "
                        f"{e['advisory']} for {e['package']}: a scanner went blind")

    commit = run(["git", "rev-parse", "HEAD"]).stdout.strip()
    out.mkdir(parents=True, exist_ok=True)
    doc = {"schema": 1, "commit": commit, "components": components, "findings": findings,
           "canary": canary_findings, "not_scanned": not_scanned}
    (out / "findings.json").write_text(json.dumps(doc, indent=1) + "\n")
    log(f"{len(items)} packages and {len(modules)} Go modules scanned: {len(findings)} findings, "
        f"{len(canary_findings)} canary findings")


# ---- classify


def fetch_kev() -> dict[str, list[str]]:
    d = http_json(KEV_URL)
    vulns = d.get("vulnerabilities") if isinstance(d, dict) else None
    n = len(vulns) if isinstance(vulns, list) else 0
    if n < KEV_MIN:
        raise Fatal(f"{KEV_URL.split('?', 1)[0]}: {n} entries, expected at least {KEV_MIN}: a truncated feed "
                    "would hide known-exploited vulnerabilities")
    return {v["cveID"]: list(v.get("cwes") or []) for v in vulns if isinstance(v, dict) and v.get("cveID")}


def fetch_renovate(repo: str) -> tuple[list[dict], dict | None]:
    """Open pull requests and the Dependency Dashboard issue, if any."""
    hdrs = {"Accept": "application/vnd.github+json"}
    if os.environ.get("GH_TOKEN"):
        hdrs["Authorization"] = f"Bearer {os.environ['GH_TOKEN']}"
    pulls = http_json(f"{GITHUB_API}/repos/{repo}/pulls?state=open&per_page=100", headers=hdrs)
    issues = http_json(f"{GITHUB_API}/repos/{repo}/issues?state=open&creator={urllib.parse.quote(RENOVATE)}"
                       "&per_page=100", headers=hdrs)
    if not isinstance(pulls, list) or not isinstance(issues, list):
        raise Fatal(f"{GITHUB_API}/repos/{repo}: pulls or issues is not a list")
    dash = next((i for i in issues if isinstance(i, dict) and not i.get("pull_request")
                 and i.get("title") == "Dependency Dashboard" and (i.get("user") or {}).get("login") == RENOVATE),
                None)
    return pulls, dash


def title_update(title: str) -> tuple[str, str] | None:
    m = TITLE.search(LINK.sub(r"\1", title))
    return (m["name"], m["version"]) if m else None


def body_updates(body: str) -> list[tuple[str, str]]:
    out = []
    for line in body.splitlines():
        m, p = ROW_NAME.match(line.strip()), PAIR.search(line)
        if m and p:
            out.append((m[1] or m[2], p[2]))
    return out


def renovate_updates(pulls: list[dict], dashboard: dict | None, now: dt.datetime) -> list[dict]:
    """Updates Renovate is carrying: {name, version, by} (design: Tracked by Renovate)."""
    updates = []
    for pr in pulls:
        if not isinstance(pr, dict) or (pr.get("user") or {}).get("login") != RENOVATE:
            continue
        if "no-automerge" in [lb.get("name") for lb in pr.get("labels") or [] if isinstance(lb, dict)]:
            continue
        try:
            created = dt.datetime.fromisoformat(str(pr.get("created_at")).replace("Z", "+00:00"))
        except ValueError:
            continue
        if now - created > PR_MAX_AGE:
            continue
        pairs = [title_update(str(pr.get("title") or ""))] + body_updates(str(pr.get("body") or ""))
        updates += [{"name": n, "version": v, "by": f"#{pr.get('number')}"} for n, v in filter(None, pairs)]
    section = None
    for line in str((dashboard or {}).get("body") or "").splitlines():
        h = re.match(r"^##\s+(.+?)\s*$", line)
        if h:
            section = h[1]
            continue
        c = re.match(r"^\s*- \[[ xX]\] (.*)$", line) if section in TRACKING_SECTIONS else None
        # The line's branch marker (`<!-- unschedule-branch=... -->`) precedes the title.
        u = c and title_update(c[1].rsplit("-->", 1)[-1])
        if u:
            updates.append({"name": u[0], "version": u[1], "by": "dashboard"})
    return updates


def renovate_names(f: dict) -> set[str]:
    eco, pkg = f["ecosystem"], f["package"]
    if f["component"] == "tools":
        return set()
    names = {pkg}
    if eco == "Go" and pkg in ("stdlib", "toolchain"):
        names |= {"go", "golang"}
    if eco == "OpenTofu":
        parts = pkg.split("/")
        names |= {parts[-1], "/".join(parts[-2:])}
    if eco == "GitHub Actions":
        names.add("/".join(pkg.split("/")[:2]))
    return {norm(n) for n in names}


def target(version: str) -> tuple[int, ...] | None:
    m = TARGET.match(version.strip())
    return vkey(m[1]) if m else None


def classify(finding: dict, kev: dict, not_exposed: dict | set, updates: list[dict], waivers: list[dict],
             today: dt.date) -> dict:
    """The class of one finding, first match wins (design: The priority rules)."""
    ids = {finding["advisory"], *finding["aliases"]}
    kev_hits = sorted(i for i in ids if i in kev)
    malicious = (any(i.startswith("MAL-") for i in ids) or "CWE-506" in finding.get("cwes", [])
                 or any("CWE-506" in kev[c] for c in kev_hits))
    exposed = finding["component"] not in not_exposed
    fixed = finding.get("fixed")
    fixable = bool(fixed) and vkey(fixed) > vkey(finding["version"])
    tracked_by = None
    if fixable:
        names = renovate_names(finding)
        for u in updates:
            t = target(u["version"])
            if norm(u["name"]) in names and t is not None and t >= vkey(fixed):
                tracked_by = u["by"]
                break
    waiver = next((w for w in waivers if w["component"] == finding["component"] and w["id"] in ids
                   and w["expires"] >= today), None)
    if waiver:
        cls = "waived"
    elif not finding["reachable"] and not kev_hits and not malicious:
        cls = "listed"
    elif (kev_hits and exposed) or malicious:
        cls = "page"
    elif kev_hits or (fixable and not tracked_by):
        cls = "review"
    elif fixable:
        cls = "info"
    else:
        cls = "listed"
    applicable = cls != "waived" and (
        malicious or (exposed and (bool(kev_hits) or (fixable and finding["reachable"]))))
    return {"kev": bool(kev_hits), "malicious": malicious, "exposed": exposed, "tracked_by": tracked_by,
            "applicable": applicable,
            "waiver": waiver and {"id": waiver["id"], "reason": waiver["reason"],
                                  "expires": waiver["expires"].isoformat()},
            "class": cls}


def why(f: dict) -> str:
    c = f["class"]
    if c == "waived":
        return f"waived until {f['waiver']['expires']}: {f['waiver']['reason']}"
    if c == "page":
        return "malicious code" if f["malicious"] else "known exploited, exposed"
    if c == "review":
        return "known exploited, not exposed" if f["kev"] else "fixable, not tracked by Renovate"
    if c == "info":
        return f"tracked by {f['tracked_by']}"
    if not f["reachable"] and not f["kev"]:
        return f"not reachable ({f['level'] or 'module'} level)"
    return "no fixed version"


def cell(v: object) -> str:
    return str(v if v not in (None, "") else "-").replace("|", "\\|")


def table(rows: list[dict]) -> list[str]:
    if not rows:
        return ["None.", ""]
    out = ["| Component | Package | Version | Advisory | CVE | Fixed | Why | Applicable |",
           "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for f in rows:
        cves = ", ".join(a for a in f["aliases"] if a.startswith("CVE-"))
        adv = f"[{f['advisory']}](https://osv.dev/vulnerability/{f['advisory']})"
        out.append("| " + " | ".join(cell(x) for x in (f["component"], f["package"], f["version"], adv, cves,
                                                         f["fixed"], why(f), "yes" if f["applicable"] else "no")) + " |")
    return out + [""]


def summary(doc: dict, counts: dict, expired: list[dict], warnings: list[str]) -> str:
    lines = ["# Vulnerability scan", "", f"Commit `{doc.get('commit') or '-'}`.", "",
             f"**Applicable: {counts['applicable']}.** All findings, incl. not applicable: {counts['all']} ("
             + ", ".join(f"{c} {counts[c]}" for c in CLASSES) + ").", "",
             "Applicable: not waived, and malicious, or in a component that runs in the cluster or ships in an "
             "image and either known exploited or fixable and reachable "
             "([definitions](https://github.com/ned-si/homelab/blob/main/docs/observability.md#vulnerability-priority)).",
             ""]
    lines += [f"Warning: {w}" for w in warnings] + ([""] if warnings else [])
    titles = {**CLASS_STEPS, "listed": "Listed (no action)", "waived": "Waived"}
    for c in CLASSES:
        lines += [f"## {titles[c]}", ""] + table([f for f in doc["findings"] if f["class"] == c])
    if expired:
        lines += ["## Expired waivers", ""]
        lines += [f"- `{w['id']}` in `{w['component']}`, expired {w['expires'].isoformat()}: {w['reason']}"
                  for w in expired] + [""]
    lines += ["## Canary", "", "| Advisory | Package | Version | Level | KEV | Malicious |",
              "| --- | --- | --- | --- | --- | --- |"]
    lines += [f"| {f['advisory']} | {f['package']} | {f['version']} | {cell(f['level'])} | "
              f"{'yes' if f.get('kev') else 'no'} | {'yes' if f.get('malicious') else 'no'} |" for f in doc["canary"]]
    lines += ["", "## Not scanned", ""]
    lines += [f"- `{n['package']}` {n['version']} ({n['component']}): {n['reason']}" for n in doc["not_scanned"]]
    return "\n".join(lines) + "\n"


def cmd_classify(d: Path) -> None:
    now = utcnow()
    today = now.date()
    cfg = load_config(today)
    try:
        doc = json.loads((d / "findings.json").read_text())
    except (OSError, ValueError):
        raise Fatal(f"{d}/findings.json:1: missing or not JSON: run scan first") from None
    if not isinstance(doc, dict) or doc.get("schema") != 1:
        raise Fatal(f"{d}/findings.json:1: not schema 1")
    check_components(cfg["not_exposed"], set(doc.get("components") or []))
    repo = os.environ.get("GH_REPO")
    if not repo:
        raise Fatal("GH_REPO is not set (owner/name of the repository)")

    kev = fetch_kev()
    pulls, dash = fetch_renovate(repo)
    warnings = []
    if dash is None:
        warnings.append("no Dependency Dashboard issue by renovate[bot]: only open pull requests track")
        log(warnings[-1], "warning")
    updates = renovate_updates(pulls, dash, now)

    for f in doc["findings"]:
        f.update(classify(f, kev, cfg["not_exposed"], updates, cfg["waivers"], today))
    for f in doc["canary"]:
        c = classify(f, kev, set(), [], [], today)
        f.update(kev=c["kev"], malicious=c["malicious"])
    counts = {c: sum(f["class"] == c for f in doc["findings"]) for c in CLASSES}
    counts.update(applicable=sum(f["applicable"] for f in doc["findings"]), all=len(doc["findings"]))
    expired = [w for w in cfg["waivers"] if w["expires"] < today]

    (d / "classified.json").write_text(json.dumps(doc, indent=1) + "\n")
    text = summary(doc, counts, expired, warnings)
    (d / "summary.md").write_text(text)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as fh:
            fh.write(text)
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as fh:
            fh.write("".join(f"{c}={n}\n" for c, n in counts.items()))
    log(", ".join(f"{c} {n}" for c, n in counts.items()))
    if os.environ.get("GITHUB_ACTIONS"):
        print(f"::notice title={COUNTS_TITLE}::" + " ".join(f"{c}={n}" for c, n in counts.items()), file=sys.stderr)

    etext, expected = canary_expected()
    for e in expected:
        f = canary_match(doc["canary"], e)
        for flag in ("kev", "malicious"):
            if e.get(flag) and not (f and f[flag]):
                raise Fatal(f"{CANARY}/expected.yaml:{line_of(etext, e['advisory'])}: canary {e['advisory']} "
                            f"is not classed {flag}: a feed or the classifier changed")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("scan").add_argument("--out", required=True, type=Path)
    sub.add_parser("classify").add_argument("--dir", required=True, type=Path)
    a = ap.parse_args(argv)
    try:
        if a.cmd == "scan":
            cmd_scan(a.out)
        else:
            cmd_classify(a.dir)
    except Fatal as e:
        log(str(e), "error")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
