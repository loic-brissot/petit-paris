"""Lambda petit-paris-guard (hourly): the kill switch (docs/M2-PLAN.md §7, docs/formats.md §2.1).

Reads the distribution's month-to-date CloudFront `BytesDownloaded` (CloudWatch, us-east-1). Above
the threshold it pauses the site: copies `assets/current.json` to `assets/current.live.json`,
writes `{"schema":2,"paused":true}` to `assets/current.json`, invalidates it, then emails through
SNS. Already paused: does nothing. `bash infra/resume.sh` undoes it.

Test override: invoke with `{"threshold_bytes": 1}` to force a pause whatever the traffic.
"""

from __future__ import annotations

import json
import os
import time
from datetime import UTC, datetime
from typing import Any

from ._formats import manifest

CURRENT = "assets/current.json"
LIVE = "assets/current.live.json"
POINTER_CACHE = "public, max-age=30"  # same as publish (pipeline/src/petit_paris/publish)
GIB = 1024**3  # AWS bills data transfer in GiB


def month_start(now: datetime) -> datetime:
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def bytes_downloaded(cw: Any, distribution_id: str, now: datetime) -> float:
    """Month-to-date BytesDownloaded of one distribution, summed from daily datapoints."""
    start = month_start(now)
    if (now - start).total_seconds() < 60:
        return 0.0
    query = {
        "Id": "bytes",
        "MetricStat": {
            "Metric": {
                "Namespace": "AWS/CloudFront",
                "MetricName": "BytesDownloaded",
                "Dimensions": [
                    {"Name": "DistributionId", "Value": distribution_id},
                    {"Name": "Region", "Value": "Global"},
                ],
            },
            "Period": 86400,
            "Stat": "Sum",
        },
        "ReturnData": True,
    }
    total, token = 0.0, None
    while True:
        kw = {"NextToken": token} if token else {}
        r = cw.get_metric_data(MetricDataQueries=[query], StartTime=start, EndTime=now, **kw)
        for result in r["MetricDataResults"]:
            total += sum(result["Values"])
        token = r.get("NextToken")
        if not token:
            return total


def pause(s3: Any, cf: Any, bucket: str, distribution_id: str, now: datetime) -> bool:
    """Apply the pause contract. False when already paused (nothing written)."""
    raw = s3.get_object(Bucket=bucket, Key=CURRENT)["Body"].read()
    if manifest.load_current(raw).get("paused"):
        return False
    put = {"ContentType": "application/json", "CacheControl": POINTER_CACHE}
    s3.put_object(Bucket=bucket, Key=LIVE, Body=raw, **put)  # verbatim: resume restores it as is
    paused = manifest.dump_pointer({"schema": 2, "paused": True})
    s3.put_object(Bucket=bucket, Key=CURRENT, Body=paused, **put)
    cf.create_invalidation(
        DistributionId=distribution_id,
        InvalidationBatch={
            "Paths": {"Quantity": 1, "Items": [f"/{CURRENT}"]},
            "CallerReference": f"petit-paris-guard-{int(now.timestamp())}",
        },
    )
    return True


def run(
    s3: Any,
    cw: Any,
    cf: Any,
    sns: Any,
    *,
    bucket: str,
    distribution_id: str,
    topic_arn: str,
    threshold_bytes: float,
    now: datetime,
) -> dict:
    used = bytes_downloaded(cw, distribution_id, now)
    result = {"bytes": used, "threshold": threshold_bytes, "action": "ok"}
    if used <= threshold_bytes:
        return result
    if not pause(s3, cf, bucket, distribution_id, now):
        return {**result, "action": "already-paused"}
    sns.publish(
        TopicArn=topic_arn,
        Subject="Petit Paris paused: CloudFront egress over threshold",
        Message=(
            f"Month-to-date CloudFront egress is {used / GIB:.1f} GiB, above the "
            f"{threshold_bytes / GIB:.1f} GiB threshold. The site is paused: "
            f"{CURRENT} now says paused and the live pointer is in {LIVE}.\n\n"
            "To resume: bash infra/resume.sh"
        ),
    )
    return {**result, "action": "paused"}


def threshold_from(event: Any, default: float) -> float:
    if isinstance(event, dict) and "threshold_bytes" in event:
        t = event["threshold_bytes"]
        if isinstance(t, bool) or not isinstance(t, int | float) or t < 0:
            raise ValueError(f"threshold_bytes must be a non-negative number, got {t!r}")
        return float(t)
    return default


def handler(event: Any = None, context: Any = None) -> dict:
    import boto3

    env = os.environ
    result = run(
        boto3.client("s3"),
        boto3.client("cloudwatch", region_name="us-east-1"),  # CloudFront metrics live there
        boto3.client("cloudfront"),
        boto3.client("sns"),
        bucket=env["BUCKET"],
        distribution_id=env["DISTRIBUTION_ID"],
        topic_arn=env["TOPIC_ARN"],
        threshold_bytes=threshold_from(event, float(env["THRESHOLD_GB"]) * GIB),
        now=datetime.fromtimestamp(time.time(), UTC),
    )
    print(json.dumps(result))
    return result
