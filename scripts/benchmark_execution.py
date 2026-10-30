"""Reproducible local engineering baseline. No external requests or model quality claim."""

import argparse
import asyncio
import json
import math
import statistics
import sys
import tempfile
import time
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--repetitions", type=int, default=3, choices=range(1, 11))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    sys.path.insert(0, str(args.source_root / "backend"))
    from fastapi.testclient import TestClient
    from pydantic import SecretStr
    from sqlalchemy import event, select

    from workbench.config import Settings
    from workbench.db import Database
    from workbench.main import create_app
    from workbench.runtime.models import IssueRun, StepAttempt
    from workbench.runtime.providers import DemoProvider, ModelResult
    from workbench.worker import Worker

    async def deterministic(_self, _request):
        await asyncio.sleep(0.7)
        return ModelResult(
            "完整的固定交付正文：约束、结果与待验证事项已保留。本服务只用于工程时序测量。" * 3,
            {"input_tokens": 100, "output_tokens": 50},
            "fixture",
        )

    DemoProvider.complete = deterministic
    rows = []
    for shape, count in (("single", 1), ("parallel_join", 3)):
        for repetition in range(args.repetitions):
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                settings = Settings(
                    _env_file=None,
                    database_url="sqlite:///" + str(root / "bench.db"),
                    artifact_dir=root / "artifacts",
                    model_api_key=SecretStr(""),
                    model_name="",
                    credential_key_file=root / "key",
                    credential_key=SecretStr(""),
                )
                database = Database(settings.resolved_database_url())
                writes = []

                def record(_conn, _cursor, statement, *_unused, _writes=writes):
                    if statement.lstrip().upper().startswith(("UPDATE", "INSERT", "DELETE")):
                        _writes.append(statement)

                with TestClient(create_app(settings, database, seed=False)) as client:
                    agents = [
                        client.post(
                            "/api/agents",
                            json={
                                "name": "fixture-" + str(i),
                                "config": {"instructions": "完成指定要求"},
                            },
                        ).json()
                        for i in range(count)
                    ]
                    steps = [
                        {
                            "key": "s" + str(i),
                            "agent_id": a["id"],
                            "instruction": "固定步骤",
                            "depends_on": ["s0", "s1"] if i == 2 else [],
                            "input_step_keys": ["s0", "s1"] if i == 2 else [],
                        }
                        for i, a in enumerate(agents)
                    ]
                    item = client.post(
                        "/api/conversations",
                        json={
                            "title": shape,
                            "run_settings": {"steps": steps},
                            "members": [{"agent_version_id": a["version_id"]} for a in agents],
                        },
                    ).json()
                    event.listen(database.engine, "before_cursor_execute", record)
                    started = time.perf_counter()
                    response = client.post(
                        "/api/conversations/" + item["id"] + "/stage",
                        json={"stage": "running", "expected_revision": item["revision"]},
                        headers={"Idempotency-Key": "benchmark"},
                    )
                    if response.status_code != 200:
                        raise RuntimeError(response.text)

                    async def run(database=database, settings=settings):
                        worker = Worker(database, settings)
                        try:
                            async with asyncio.timeout(30):
                                while True:
                                    await worker.tick()
                                    with database.transaction() as db:
                                        runs = list(db.scalars(select(IssueRun)))
                                        done = runs and all(
                                            r.status not in ("queued", "running") for r in runs
                                        )
                                    if done and all(t.done() for t in worker.tasks):
                                        break
                                    await asyncio.sleep(0.025)
                        finally:
                            for task in worker.tasks:
                                task.cancel()
                            await asyncio.gather(*worker.tasks, return_exceptions=True)
                            if clients := getattr(worker, "clients", None):
                                await clients.close()

                    asyncio.run(run())
                    elapsed = time.perf_counter() - started
                    event.remove(database.engine, "before_cursor_execute", record)
                    with database.transaction() as db:
                        run = db.scalar(select(IssueRun))
                        attempts = list(db.scalars(select(StepAttempt)))
                        rows.append(
                            {
                                "shape": shape,
                                "repetition": repetition,
                                "seconds": round(elapsed, 4),
                                "writes": len(writes),
                                "calls": run.used_calls,
                                "status": run.status,
                                "request_bytes": sum(
                                    len(json.dumps(a.request, ensure_ascii=False).encode())
                                    for a in attempts
                                ),
                                "reported_fixture_input_tokens": sum(
                                    a.usage.get("input_tokens", 0) for a in attempts
                                ),
                            }
                        )
                database.close()
    summary = []
    for shape in {r["shape"] for r in rows}:
        group = [r for r in rows if r["shape"] == shape]
        times = sorted(r["seconds"] for r in group)
        summary.append(
            {
                "shape": shape,
                "samples": len(group),
                "p50_seconds": statistics.median(times),
                "p95_seconds": times[math.ceil(0.95 * len(times)) - 1],
                "median_writes": statistics.median(r["writes"] for r in group),
                "all_succeeded": all(r["status"] == "succeeded" for r in group),
            }
        )
    report = {
        "source_root": str(args.source_root.resolve()),
        "provider": "local deterministic fixture; 0.7 seconds per call",
        "external_requests": 0,
        "quality_evaluated": False,
        "p95_method": "nearest rank; small engineering sample",
        "results": rows,
        "summary": summary,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report["summary"], ensure_ascii=False))


if __name__ == "__main__":
    main()
