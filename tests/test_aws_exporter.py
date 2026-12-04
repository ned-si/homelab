"""platform/aws-exporter/exporter.py: SigV4 and collect() against canned AWS answers."""
from __future__ import annotations

import importlib.util
import json
from datetime import date, datetime, timezone
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "platform" / "aws-exporter" / "exporter.py"

LIST_1 = b"""<?xml version="1.0" encoding="UTF-8"?>
<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">
<IsTruncated>true</IsTruncated><NextContinuationToken>t/2+=</NextContinuationToken>
<Contents><Key>immich/library/data/00/a</Key><Size>100</Size><StorageClass>GLACIER_IR</StorageClass></Contents>
<Contents><Key>immich/library/config</Key><Size>5</Size><StorageClass>STANDARD</StorageClass></Contents>
</ListBucketResult>"""
LIST_2 = b"""<?xml version="1.0" encoding="UTF-8"?>
<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">
<IsTruncated>false</IsTruncated>
<Contents><Key>cnpg/immich-db/wals/1</Key><Size>16</Size><StorageClass>STANDARD</StorageClass></Contents>
<Contents><Key>README</Key><Size>1</Size><StorageClass>STANDARD</StorageClass></Contents>
</ListBucketResult>"""


def day(start: str, s3: float, ce: float) -> dict:
    return {"TimePeriod": {"Start": start}, "Groups": [
        {"Keys": ["Amazon Simple Storage Service"], "Metrics": {"UnblendedCost": {"Amount": str(s3)}}},
        {"Keys": ["AWS Cost Explorer"], "Metrics": {"UnblendedCost": {"Amount": str(ce)}}}]}


COST = {"ResultsByTime": [day("2026-09-30", 1.0, 0.0), day("2026-10-01", 0.5, 0.02), day("2026-10-14", 0.25, 0.02)]}


def load(monkeypatch, **env):
    for k in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "CANARY_USER", "CANARY_INTERVAL"):
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    spec = importlib.util.spec_from_file_location("aws_exporter", SRC)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.calls = []

    def fake(method, host, path, query, headers, body, region, service):
        mod.calls.append((service, headers.get("x-amz-target", ""), query.get("continuation-token")))
        if service == "s3":
            return LIST_2 if query.get("continuation-token") else LIST_1
        target = headers["x-amz-target"]
        return json.dumps(COST if target.endswith("GetCostAndUsage") else {"Total": {"Amount": "3.0"}}).encode()
    mod.request = fake
    return mod


def metrics(text: str) -> dict[str, float]:
    return {line.rsplit(" ", 1)[0]: float(line.rsplit(" ", 1)[1])
            for line in text.splitlines() if line and not line.startswith("#")}


def test_collect(monkeypatch):
    mod = load(monkeypatch, AWS_ACCESS_KEY_ID="AKIDEXAMPLE", AWS_SECRET_ACCESS_KEY="secret")
    m = metrics(mod.collect(date(2026, 10, 15)))
    b = 'bucket="ned-si-homelab-backups"'
    assert m[f'aws_s3_prefix_bytes{{{b},prefix="immich/library",storage_class="GLACIER_IR"}}'] == 100
    assert m[f'aws_s3_prefix_bytes{{{b},prefix="immich/library",storage_class="STANDARD"}}'] == 5
    assert m[f'aws_s3_prefix_objects{{{b},prefix="cnpg/immich-db",storage_class="STANDARD"}}'] == 1
    assert m[f'aws_s3_prefix_bytes{{{b},prefix="(root)",storage_class="STANDARD"}}'] == 1
    s3 = 'service="Amazon Simple Storage Service"'
    assert m[f"aws_cost_yesterday_usd{{{s3}}}"] == 0.25
    assert m[f"aws_cost_month_to_date_usd{{{s3}}}"] == 0.75
    assert m[f"aws_cost_last_month_usd{{{s3}}}"] == 1.0
    assert abs(m['aws_cost_month_forecast_usd{method="cost_explorer"}'] - 3.79) < 1e-9
    assert m['aws_exporter_source_up{source="cost"}'] == 1
    assert m['aws_exporter_source_up{source="s3"}'] == 1


def test_cost_explorer_once_per_day(monkeypatch):
    mod = load(monkeypatch, AWS_ACCESS_KEY_ID="AKIDEXAMPLE", AWS_SECRET_ACCESS_KEY="secret")
    mod.collect(date(2026, 10, 15))
    mod.collect(date(2026, 10, 15))
    ce = [c for c in mod.calls if c[0] == "ce"]
    assert len(ce) == 2  # GetCostAndUsage + GetCostForecast, not repeated the same day
    assert 'aws_cost_month_forecast_usd' in mod.collect(date(2026, 10, 15))


def test_no_forecast_on_the_last_day(monkeypatch):
    mod = load(monkeypatch, AWS_ACCESS_KEY_ID="AKIDEXAMPLE", AWS_SECRET_ACCESS_KEY="secret")
    mod.collect(date(2026, 10, 31))
    assert not any(c[1].endswith("GetCostForecast") for c in mod.calls)


def test_linear_estimate_without_forecast_history(monkeypatch):
    import io
    import urllib.error
    mod = load(monkeypatch, AWS_ACCESS_KEY_ID="AKIDEXAMPLE", AWS_SECRET_ACCESS_KEY="secret")
    fake = mod.request

    def no_forecast(method, host, path, query, headers, body, region, service):
        if headers.get("x-amz-target", "").endswith("GetCostForecast"):
            raise urllib.error.HTTPError("https://ce", 400, "Bad Request", {},
                                         io.BytesIO(b'{"__type":"DataUnavailableException"}'))
        return fake(method, host, path, query, headers, body, region, service)
    mod.request = no_forecast
    m = metrics(mod.collect(date(2026, 10, 15)))
    # 0.79 spent in 14 days, 17 days left in October.
    assert abs(m['aws_cost_month_forecast_usd{method="linear"}'] - (0.79 + 0.79 / 14 * 17)) < 1e-3
    assert m['aws_exporter_source_up{source="cost"}'] == 1


def test_pending_key_skips_aws(monkeypatch):
    mod = load(monkeypatch, AWS_ACCESS_KEY_ID="PENDING-AWS_METRICS_ACCESS_KEY_ID", AWS_SECRET_ACCESS_KEY="x")
    m = metrics(mod.collect(date(2026, 10, 15)))
    assert m["aws_exporter_configured"] == 0
    assert not mod.calls


def test_sigv4_matches_the_aws_example(monkeypatch):
    # AWS SigV4 test suite, "get-vanilla" (without x-amz-content-sha256, which sign() always adds,
    # so only the scope and signed-header list are compared, plus a stable signature).
    mod = load(monkeypatch, AWS_ACCESS_KEY_ID="AKIDEXAMPLE",
               AWS_SECRET_ACCESS_KEY="wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY")
    now = datetime(2015, 8, 30, 12, 36, 0, tzinfo=timezone.utc)
    h = mod.sign("GET", "example.amazonaws.com", "/", {}, {}, b"", "us-east-1", "service", now)
    assert h["x-amz-date"] == "20150830T123600Z"
    assert h["authorization"].startswith(
        "AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/20150830/us-east-1/service/aws4_request, "
        "SignedHeaders=host;x-amz-content-sha256;x-amz-date, Signature=")
    assert h == mod.sign("GET", "example.amazonaws.com", "/", {}, {}, b"", "us-east-1", "service", now)


# --- the aws-key canary: CloudTrail LookupEvents ------------------------------

USER = "decoy-user"
NOW = 1_800_000_000.0


def trail(name: str, ip: str, user: str = USER, kind: str = "IAMUser") -> dict:
    return {"EventName": name, "CloudTrailEvent": json.dumps(
        {"eventName": name, "sourceIPAddress": ip, "userIdentity": {"type": kind, "userName": user}})}


def canary(monkeypatch, pages=None, regions=None, fail=None):
    """A CanaryWatch whose AWS answers are canned: `pages` per region, a list of
    LookupEvents answers (the last repeats); `fail` maps a region to an exception."""
    mod = load(monkeypatch, AWS_ACCESS_KEY_ID="AKIDEXAMPLE", AWS_SECRET_ACCESS_KEY="secret")
    mod.THROTTLE_PAUSE = 0
    mod.calls = []
    pages = pages or {}

    def fake(method, host, path, query, headers, body, region, service, timeout=60):
        req = json.loads(body)
        mod.calls.append((service, host, region, headers.get("x-amz-target", ""), req, timeout))
        if service == "account":
            if regions is None:
                raise OSError("unreachable")
            return json.dumps({"Regions": [{"RegionName": r} for r in regions]}).encode()
        if fail and region in fail:
            raise fail[region]
        answers = pages.get(region, [{"Events": []}])
        n = sum(1 for c in mod.calls if c[0] == "cloudtrail" and c[2] == region) - 1
        return json.dumps(answers[min(n, len(answers) - 1)]).encode()
    mod.request = fake
    return mod, mod.CanaryWatch(USER)


def test_canary_lookup_request_and_events(monkeypatch):
    pages = {"eu-central-1": [
        {"Events": [trail("GetCallerIdentity", "203.0.113.7"), trail("CreateUser", "1.2.3.4", "x", "AssumedRole"),
                    {"EventName": "Broken", "CloudTrailEvent": "{not json"}], "NextToken": "n1"},
        {"Events": [trail("GetCallerIdentity", "203.0.113.7"), trail("ListBuckets", "203.0.113.7")]}]}
    mod, w = canary(monkeypatch, pages, regions=["eu-central-1", "us-east-1"])
    w.poll(NOW)
    ct = [c for c in mod.calls if c[0] == "cloudtrail"]
    assert [(c[1], c[2]) for c in ct] == [("cloudtrail.eu-central-1.amazonaws.com", "eu-central-1")] * 2 + [
        ("cloudtrail.us-east-1.amazonaws.com", "us-east-1")]
    assert ct[0][3] == "com.amazonaws.cloudtrail.v20131101.CloudTrail_20131101.LookupEvents"
    assert ct[0][4] == {"LookupAttributes": [{"AttributeKey": "Username", "AttributeValue": USER}],
                        "StartTime": int(NOW - 3600), "MaxResults": 50}
    assert ct[1][4]["NextToken"] == "n1" and ct[0][5] == 10
    m = metrics(w.text())
    ev = 'aws_canary_key_events{canary="aws-key",event_name="%s",region="eu-central-1",source_ip="%s"}'
    assert m[ev % ("GetCallerIdentity", "203.0.113.7")] == 2
    assert m[ev % ("ListBuckets", "203.0.113.7")] == 1
    assert m[ev % ("unparsed", "unknown")] == 1
    assert not any("CreateUser" in k or "us-east-1" in k for k in m if k.startswith("aws_canary_key_events"))
    assert m["aws_canary_configured"] == 1
    assert m["aws_canary_regions_polled"] == 2
    assert m["aws_canary_last_success_timestamp_seconds"] == NOW


def test_canary_signature_scope(monkeypatch):
    mod = load(monkeypatch, AWS_ACCESS_KEY_ID="AKIDEXAMPLE", AWS_SECRET_ACCESS_KEY="secret")
    h = mod.sign("POST", "cloudtrail.eu-central-1.amazonaws.com", "/", {},
                 {"content-type": "application/x-amz-json-1.1", "x-amz-target": mod.LOOKUP_TARGET}, b"{}",
                 "eu-central-1", "cloudtrail", datetime(2026, 12, 3, tzinfo=timezone.utc))
    assert h["authorization"].startswith(
        "AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/20261203/eu-central-1/cloudtrail/aws4_request, "
        "SignedHeaders=content-type;host;x-amz-content-sha256;x-amz-date;x-amz-target, Signature=")


def test_canary_page_cap(monkeypatch):
    pages = {"eu-central-1": [{"Events": [trail("GetCallerIdentity", "203.0.113.7")], "NextToken": "more"}]}
    mod, w = canary(monkeypatch, pages, regions=["eu-central-1"])
    w.poll(NOW)
    assert sum(1 for c in mod.calls if c[0] == "cloudtrail") == 20
    m = metrics(w.text())
    assert m['aws_canary_key_events{canary="aws-key",event_name="GetCallerIdentity",region="eu-central-1",'
             'source_ip="203.0.113.7"}'] == 20
    assert m["aws_canary_last_success_timestamp_seconds"] == NOW


def test_canary_failing_region_keeps_its_last_result(monkeypatch):
    import io
    import urllib.error
    pages = {"eu-central-1": [{"Events": [trail("GetCallerIdentity", "203.0.113.7")]}]}
    mod, w = canary(monkeypatch, pages, regions=["eu-central-1", "us-east-1"])
    w.poll(NOW)
    fake = mod.request

    def failing(method, host, path, query, headers, body, region, service, timeout=60):
        if region == "eu-central-1":
            raise urllib.error.HTTPError("https://ct", 400, "Bad Request", {},
                                         io.BytesIO(b'{"__type":"ThrottlingException"}'))
        return fake(method, host, path, query, headers, body, region, service, timeout)
    mod.request = failing
    w.poll(NOW + 300)
    m = metrics(w.text())
    assert m['aws_canary_key_events{canary="aws-key",event_name="GetCallerIdentity",region="eu-central-1",'
             'source_ip="203.0.113.7"}'] == 1
    assert m['aws_canary_poll_errors_total{code="ThrottlingException",region="eu-central-1"}'] == 1
    assert m["aws_canary_last_success_timestamp_seconds"] == NOW
    assert "# TYPE aws_canary_poll_errors_total counter" in w.text()


def test_canary_one_retry_on_throttling(monkeypatch):
    import io
    import urllib.error
    mod, w = canary(monkeypatch, regions=["eu-central-1"])
    fake = mod.request
    tries = []

    def once(method, host, path, query, headers, body, region, service, timeout=60):
        if service == "cloudtrail" and not tries:
            tries.append(1)
            raise urllib.error.HTTPError("https://ct", 400, "Bad Request", {},
                                         io.BytesIO(b'{"__type":"ThrottlingException"}'))
        return fake(method, host, path, query, headers, body, region, service, timeout)
    mod.request = once
    w.poll(NOW)
    assert w.last_success == NOW and not w.errors


def test_canary_timeout_and_denied_codes(monkeypatch):
    import io
    import urllib.error
    denied = urllib.error.HTTPError("https://ct", 400, "Bad Request", {},
                                    io.BytesIO(b'{"__type":"com.amazon.coral.service#AccessDeniedException"}'))
    mod, w = canary(monkeypatch, regions=["eu-central-1", "us-east-1"],
                    fail={"eu-central-1": TimeoutError("timed out"), "us-east-1": denied})
    w.poll(NOW)
    assert w.errors == {("eu-central-1", "timeout"): 1, ("us-east-1", "AccessDeniedException"): 1}
    assert metrics(w.text())["aws_canary_last_success_timestamp_seconds"] == 0


def test_canary_region_fallback_once_a_day(monkeypatch):
    mod, w = canary(monkeypatch, regions=None)
    w.poll(NOW)
    w.poll(NOW + 300)
    assert len(w.regions) == 17 and "eu-central-1" in w.regions
    assert sum(1 for c in mod.calls if c[0] == "account") == 1
    assert metrics(w.text())["aws_canary_regions_polled"] == 17


def test_canary_list_regions_request(monkeypatch):
    mod, w = canary(monkeypatch, regions=["us-east-1", "eu-central-1", "eu-central-2"])
    w.poll(NOW)
    acct = [c for c in mod.calls if c[0] == "account"]
    assert acct[0][1] == "account.us-east-1.amazonaws.com" and acct[0][2] == "us-east-1"
    assert acct[0][4]["RegionOptStatusContains"] == ["ENABLED", "ENABLED_BY_DEFAULT"]
    assert w.regions == ["eu-central-1", "eu-central-2", "us-east-1"]


def test_canary_not_configured(monkeypatch):
    mod = load(monkeypatch, AWS_ACCESS_KEY_ID="PENDING-X", AWS_SECRET_ACCESS_KEY="x")
    assert metrics(mod.CanaryWatch(USER).text()) == {"aws_canary_configured": 0}
    mod = load(monkeypatch, AWS_ACCESS_KEY_ID="AKIDEXAMPLE", AWS_SECRET_ACCESS_KEY="secret")
    for bad in ("", "has space", "x" * 65):
        assert metrics(mod.CanaryWatch(bad).text()) == {"aws_canary_configured": 0}


def test_canary_interval(monkeypatch):
    for raw, want in (("300", 300), ("60", 60), ("3600", 3600), ("59", 300), ("x", 300), ("3601", 300)):
        mod = load(monkeypatch, CANARY_INTERVAL=raw)
        assert mod.canary_interval() == want, raw


def test_canary_labels_are_cut(monkeypatch):
    pages = {"eu-central-1": [{"Events": [trail("E" * 100, "i" * 100)]}]}
    _, w = canary(monkeypatch, pages, regions=["eu-central-1"])
    w.poll(NOW)
    ((name, ip),) = w.events["eu-central-1"]
    assert len(name) == 64 and len(ip) == 64
