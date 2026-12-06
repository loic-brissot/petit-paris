"""Guard tests with stub AWS clients: never touch the network or AWS."""

from __future__ import annotations

import io
import json
from datetime import UTC, datetime
from typing import Any

import pytest
from guard_lambda._formats._json import FormatError

from guard_lambda import handler
from guard_lambda._formats import manifest

NOW = datetime(2026, 12, 6, 14, 5, tzinfo=UTC)
LIVE_PTR = (
    b'{"schema":2,"world":"2026-12-06T05-00Z-1a2b3c4","transit":"2026-12-06T04-00Z-5d6e7f8"}\n'
)
GIB = handler.GIB


class FakeS3:
    def __init__(self, objects: dict[str, bytes]) -> None:
        self.objects = dict(objects)
        self.puts: dict[str, dict[str, Any]] = {}

    def get_object(self, Bucket: str, Key: str) -> dict:
        return {"Body": io.BytesIO(self.objects[Key])}

    def put_object(self, Bucket: str, Key: str, Body: bytes, **kw: Any) -> None:
        self.objects[Key] = Body
        self.puts[Key] = {"Bucket": Bucket, **kw}


class FakeCW:
    def __init__(self, pages: list[list[float]]) -> None:
        self.pages = pages
        self.calls: list[dict] = []

    def get_metric_data(self, **kw: Any) -> dict:
        i = len(self.calls)
        self.calls.append(kw)
        r: dict[str, Any] = {"MetricDataResults": [{"Id": "bytes", "Values": self.pages[i]}]}
        if i + 1 < len(self.pages):
            r["NextToken"] = f"t{i + 1}"
        return r


class Recorder:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def create_invalidation(self, **kw: Any) -> None:
        self.calls.append(kw)

    def publish(self, **kw: Any) -> None:
        self.calls.append(kw)


def run(s3: FakeS3, cw: FakeCW, threshold: float = 900 * GIB, now: datetime = NOW):
    cf, sns = Recorder(), Recorder()
    r = handler.run(
        s3,
        cw,
        cf,
        sns,
        bucket="b",
        distribution_id="EDIST",
        topic_arn="arn:aws:sns:eu-west-3:1:petit-paris-alerts",
        threshold_bytes=threshold,
        now=now,
    )
    return r, cf, sns


def test_under_threshold_touches_nothing() -> None:
    s3, cw = FakeS3({handler.CURRENT: LIVE_PTR}), FakeCW([[100 * GIB, 200 * GIB]])
    r, cf, sns = run(s3, cw)
    assert r == {"bytes": 300 * GIB, "threshold": 900 * GIB, "action": "ok"}
    assert s3.puts == {} and cf.calls == [] and sns.calls == []


def test_queries_month_to_date_for_this_distribution() -> None:
    cw = FakeCW([[1.0]])
    run(FakeS3({}), cw)
    (call,) = cw.calls
    assert call["StartTime"] == datetime(2026, 12, 1, tzinfo=UTC) and call["EndTime"] == NOW
    (q,) = call["MetricDataQueries"]
    m = q["MetricStat"]["Metric"]
    assert (m["Namespace"], m["MetricName"]) == ("AWS/CloudFront", "BytesDownloaded")
    assert {d["Name"]: d["Value"] for d in m["Dimensions"]} == {
        "DistributionId": "EDIST",
        "Region": "Global",
    }
    assert q["MetricStat"]["Stat"] == "Sum" and q["MetricStat"]["Period"] == 86400


def test_sums_every_page() -> None:
    cw = FakeCW([[400 * GIB], [300 * GIB], [250 * GIB]])
    r, _, _ = run(FakeS3({handler.CURRENT: LIVE_PTR}), cw)
    assert r["bytes"] == 950 * GIB and r["action"] == "paused"
    assert [c.get("NextToken") for c in cw.calls] == [None, "t1", "t2"]


def test_first_minute_of_the_month_reads_zero() -> None:
    cw = FakeCW([])
    r, _, _ = run(FakeS3({}), cw, now=datetime(2027, 1, 1, 0, 0, 30, tzinfo=UTC))
    assert r["bytes"] == 0 and cw.calls == []


def test_over_threshold_applies_the_pause_contract() -> None:
    s3 = FakeS3({handler.CURRENT: LIVE_PTR})
    r, cf, sns = run(s3, FakeCW([[901 * GIB]]))
    assert r["action"] == "paused"

    assert s3.objects[handler.LIVE] == LIVE_PTR  # verbatim copy
    assert manifest.load_current(s3.objects[handler.CURRENT]) == {"schema": 2, "paused": True}
    for key in (handler.LIVE, handler.CURRENT):
        assert s3.puts[key]["ContentType"] == "application/json"
        assert s3.puts[key]["CacheControl"] == "public, max-age=30"
    assert list(s3.puts) == [handler.LIVE, handler.CURRENT]  # live copy first

    (inv,) = cf.calls
    assert inv["DistributionId"] == "EDIST"
    assert inv["InvalidationBatch"]["Paths"] == {"Quantity": 1, "Items": ["/assets/current.json"]}
    (msg,) = sns.calls
    assert msg["TopicArn"].endswith(":petit-paris-alerts")
    assert "901.0 GiB" in msg["Message"] and "infra/resume.sh" in msg["Message"]


def test_schema_1_pointer_is_kept_verbatim() -> None:
    legacy = (
        b'{"schema":1,"build":"2026-12-06T06-43Z-7a92f37",'
        b'"manifest":"v2026-12-06T06-43Z-7a92f37/manifest.json"}'
    )
    s3 = FakeS3({handler.CURRENT: legacy})
    run(s3, FakeCW([[1.0]]), threshold=0)
    assert s3.objects[handler.LIVE] == legacy


def test_idempotent_when_already_paused() -> None:
    paused = b'{"schema":2,"paused":true}\n'
    s3 = FakeS3({handler.CURRENT: paused, handler.LIVE: LIVE_PTR})
    r, cf, sns = run(s3, FakeCW([[2000 * GIB]]))
    assert r["action"] == "already-paused"
    assert s3.puts == {} and cf.calls == [] and sns.calls == []
    assert s3.objects[handler.LIVE] == LIVE_PTR  # the live pointer is never overwritten


def test_second_run_is_a_no_op() -> None:
    s3 = FakeS3({handler.CURRENT: LIVE_PTR})
    run(s3, FakeCW([[1000 * GIB]]))
    r, cf, sns = run(s3, FakeCW([[1001 * GIB]]))
    assert r["action"] == "already-paused" and cf.calls == [] and sns.calls == []
    assert s3.objects[handler.LIVE] == LIVE_PTR


def test_invalid_pointer_fails_before_writing() -> None:
    s3 = FakeS3({handler.CURRENT: b'{"schema":2}'})
    with pytest.raises(FormatError):
        run(s3, FakeCW([[1000 * GIB]]))
    assert s3.puts == {}


@pytest.mark.parametrize(
    ("event", "expected"),
    [(None, 5.0), ({}, 5.0), ({"threshold_bytes": 1}, 1.0), ({"threshold_bytes": 0}, 0.0)],
)
def test_threshold_override(event: Any, expected: float) -> None:
    assert handler.threshold_from(event, 5.0) == expected


@pytest.mark.parametrize("bad", [-1, "1", True, None])
def test_threshold_override_rejects_garbage(bad: Any) -> None:
    with pytest.raises(ValueError):
        handler.threshold_from({"threshold_bytes": bad}, 5.0)


def test_handler_wires_env_and_event(monkeypatch: pytest.MonkeyPatch) -> None:
    import sys
    import types

    s3 = FakeS3({handler.CURRENT: LIVE_PTR})
    cw = FakeCW([[10.0]])
    clients = {"s3": s3, "cloudwatch": cw, "cloudfront": Recorder(), "sns": Recorder()}
    regions = {}

    def client(name: str, region_name: str | None = None) -> Any:
        regions[name] = region_name
        return clients[name]

    monkeypatch.setitem(sys.modules, "boto3", types.SimpleNamespace(client=client))
    for k, v in {
        "BUCKET": "b",
        "DISTRIBUTION_ID": "E",
        "TOPIC_ARN": "t",
        "THRESHOLD_GB": "900",
    }.items():
        monkeypatch.setenv(k, v)
    assert handler.handler({})["action"] == "ok"
    cw.pages, cw.calls = [[10.0]], []
    assert handler.handler({"threshold_bytes": 1})["action"] == "paused"
    assert regions["cloudwatch"] == "us-east-1"
    assert json.loads(s3.objects[handler.CURRENT]) == {"schema": 2, "paused": True}
