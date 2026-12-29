#!/usr/bin/env python3
"""Load-test helper for GOMROK: seed ~100k cases and simulate concurrent API users.

Run from the repository root with the backend virtualenv (it has SQLAlchemy for
seeding). The HTTP runner itself uses only the Python standard library.

Examples:
    python scripts/load_test.py seed --database-url sqlite:///./load.sqlite3 --cases 100000
    python scripts/load_test.py run --base-url http://127.0.0.1:8000 --users 40 --requests-per-user 50

The run prints latency percentiles, the slowest requests seen by the client, and the
slowest requests recorded by the server's error monitor. Use it only on a staging or
test machine, never against a production database.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import random
import ssl
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

DEFAULT_CASES = 100_000
DEFAULT_USERS = 40
DEFAULT_REQUESTS_PER_USER = 50
SCENARIO_WEIGHTS: tuple[tuple[str, int], ...] = (
    ("health", 5),
    ("dashboard", 20),
    ("cases_page", 35),
    ("cases_search", 10),
    ("case_detail", 5),
    ("report_dashboard", 15),
    ("owner_profit", 5),
    ("expense_summary", 5),
)


def _normalize_database_url(value: str) -> str:
    text = value.strip()
    if text.startswith("postgres://"):
        text = "postgresql://" + text[len("postgres://"):]
    if text.startswith("postgresql://"):
        text = "postgresql+psycopg://" + text[len("postgresql://"):]
    return text


def _safe_database_url(value: str) -> str:
    try:
        parsed = urllib.parse.urlsplit(value)
        if parsed.password:
            host = parsed.hostname or ""
            if parsed.port:
                host = f"{host}:{parsed.port}"
            return urllib.parse.urlunsplit((parsed.scheme, f"{parsed.username or ''}:***@{host}", parsed.path,
                                            parsed.query, parsed.fragment))
    except ValueError:
        pass
    return value


def percentile(sorted_values: list[float], fraction: float) -> float:
    """Linear-interpolated percentile (fraction 0..1) for sorted latency values."""
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return float(sorted_values[0])
    index = (len(sorted_values) - 1) * fraction
    lower, upper = math.floor(index), math.ceil(index)
    if lower == upper:
        return float(sorted_values[lower])
    return float(sorted_values[lower] + (sorted_values[upper] - sorted_values[lower]) * (index - lower))


def seed_cases(database_url: str, username: str = "admin", count: int = DEFAULT_CASES,
               batch_size: int = 5000) -> dict[str, Any]:
    """Insert LOAD-xxxxxx cases directly into the database in bulk batches.

    The existing user only supplies created_by; no API calls and no password are needed.
    Re-running is safe: only the missing number of LOAD- cases is inserted.
    """
    if count < 0:
        raise ValueError("count must be zero or positive")
    from sqlalchemy import create_engine, func, select
    from sqlalchemy.orm import Session
    from app.models import TruckCase, User

    engine = create_engine(_normalize_database_url(database_url))
    try:
        with Session(engine) as db:
            user = db.scalar(select(User).where(func.lower(User.username) == username.strip().lower()))
            if user is None:
                raise ValueError(f"user '{username}' was not found; run the app bootstrap or pass --username")
            existing_numbers = db.scalars(select(TruckCase.case_number)
                                          .where(TruckCase.case_number.like("LOAD-%"))).all()
            highest = 0
            for number in existing_numbers:
                suffix = number.rsplit("-", 1)[-1]
                if suffix.isdigit():
                    highest = max(highest, int(suffix))
            missing = max(0, count - len(existing_numbers))
            result = {"requested": count, "created": 0, "existing_load_cases": len(existing_numbers),
                      "database_url": _safe_database_url(database_url)}
            if missing == 0:
                result["total_load_cases"] = len(existing_numbers)
                return result
            now = datetime.now(timezone.utc)
            statuses = ("OPEN", "IN_PROGRESS", "READY_FOR_ACCOUNTING", "EXPORTED", "CLOSED")
            size = max(1, min(int(batch_size), 20_000))
            total = max(count, 1)
            created = 0
            while created < missing:
                rows = []
                for offset in range(min(size, missing - created)):
                    sequence = highest + 1 + created + offset
                    age_days = (sequence * 400.0 / total) % 400
                    entry_at = now - timedelta(days=age_days, minutes=sequence % 1440)
                    status = statuses[(sequence - 1) % len(statuses)]
                    rows.append({
                        "id": f"load-case-{sequence:012d}",
                        "case_number": f"LOAD-{sequence:06d}",
                        "tractor_plate": f"99-{sequence % 1000:03d}ب{sequence % 100:02d}",
                        "driver_id": None,
                        "cargo_owner_id": None,
                        "entry_at": entry_at,
                        "declaration_number": f"DEC-LOAD-{sequence:06d}",
                        "cargo_type": "LOAD",
                        "cargo_description": "load test case",
                        "notes": None,
                        "status": status,
                        "sent_to_pc": status in ("EXPORTED", "CLOSED"),
                        "created_by": user.id,
                        "created_at": entry_at,
                        "updated_at": entry_at,
                        "version": 1,
                    })
                db.execute(TruckCase.__table__.insert(), rows)
                db.commit()
                created += len(rows)
            result["created"] = created
            result["total_load_cases"] = len(existing_numbers) + created
            return result
    finally:
        engine.dispose()


def _http_request(method: str, url: str, *, payload: dict[str, Any] | None = None,
                  token: str | None = None, timeout: float = 30.0, insecure: bool = False,
                  headers: dict[str, str] | None = None) -> tuple[int, bytes, float, str | None]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(url, data=data, method=method.upper())
    request.add_header("Accept", "application/json")
    if data is not None:
        request.add_header("Content-Type", "application/json")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    for key, value in (headers or {}).items():
        request.add_header(key, value)
    context = ssl._create_unverified_context() if insecure else None
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(request, timeout=timeout, context=context) as response:
            body = response.read()
            status = int(response.status)
        return status, body, (time.perf_counter() - started) * 1000, None
    except urllib.error.HTTPError as exc:
        return int(exc.code), exc.read(), (time.perf_counter() - started) * 1000, None
    except Exception as exc:  # network errors are reported as status 0
        return 0, b"", (time.perf_counter() - started) * 1000, f"{type(exc).__name__}: {exc}"


def _login(base_url: str, username: str, password: str, *, timeout: float, insecure: bool,
           device_id: str) -> tuple[str, float]:
    status, body, elapsed, error = _http_request(
        "POST", urllib.parse.urljoin(base_url.rstrip("/") + "/", "/api/auth/login"),
        payload={"username": username, "password": password}, timeout=timeout, insecure=insecure,
        headers={"X-Device-ID": device_id, "X-App-Version": "load-test"})
    if error or status != 200:
        detail = error or body.decode("utf-8", "replace")[:200]
        raise RuntimeError(f"login failed (status {status}): {detail}")
    token = json.loads(body.decode("utf-8")).get("access_token")
    if not token:
        raise RuntimeError("login response had no access_token")
    return token, elapsed


def _parse_json(body: bytes) -> Any:
    try:
        return json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None


def _case_ids(base_url: str, token: str, timeout: float, insecure: bool) -> list[str]:
    status, body, _elapsed, error = _http_request(
        "GET", base_url.rstrip("/") + "/api/cases?page=1&page_size=20", token=token,
        timeout=timeout, insecure=insecure)
    if error or status != 200:
        return []
    data = _parse_json(body)
    items = data.get("items", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
    return [item["id"] for item in items if isinstance(item, dict) and item.get("id")]


def _pick_weighted(rng: random.Random) -> str:
    total = sum(weight for _name, weight in SCENARIO_WEIGHTS)
    pick = rng.uniform(0, total)
    for name, weight in SCENARIO_WEIGHTS:
        pick -= weight
        if pick <= 0:
            return name
    return SCENARIO_WEIGHTS[-1][0]


def build_scenario_requests(count: int, case_ids: list[str], seed: int) -> list[tuple[str, str, str]]:
    """Return (scenario, method, path) requests spread over the realistic read mix."""
    rng = random.Random(seed)
    today = datetime.now(timezone.utc)
    from_date = (today - timedelta(days=30)).isoformat()
    to_date = today.isoformat()
    requests: list[tuple[str, str, str]] = []
    for _ in range(max(0, count)):
        choice = _pick_weighted(rng)
        if choice == "health":
            path = "/api/health"
        elif choice == "dashboard":
            path = "/api/dashboard"
        elif choice == "cases_page":
            path = f"/api/cases?page={rng.randint(1, 500)}&page_size=50"
        elif choice == "cases_search":
            path = "/api/cases?" + urllib.parse.urlencode(
                {"q": f"LOAD-{rng.randint(1, 99999):06d}", "page": 1, "page_size": 25})
        elif choice == "case_detail" and case_ids:
            path = f"/api/cases/{rng.choice(case_ids)}"
        elif choice == "report_dashboard":
            path = "/api/reports/dashboard?period=month"
        elif choice == "owner_profit":
            path = "/api/reports/owner-profit?" + urllib.parse.urlencode(
                {"from_date": from_date, "to_date": to_date})
        else:
            path = "/api/reports/expense-summary"
        requests.append((choice, "GET", path))
    return requests


def _summarize(results: list[dict[str, Any]], wall_seconds: float, login_results: list[dict[str, Any]]) -> dict[str, Any]:
    latencies = sorted(float(item["elapsed_ms"]) for item in results)
    status_counts: dict[str, int] = {}
    for item in results:
        key = str(item["status"])
        status_counts[key] = status_counts.get(key, 0) + 1
    server_errors = sum(1 for item in results if item["status"] == 0 or item["status"] >= 500)
    client_errors = sum(1 for item in results if 400 <= item["status"] < 500)
    by_scenario: dict[str, dict[str, Any]] = {}
    for name, _weight in SCENARIO_WEIGHTS:
        rows = [item for item in results if item["scenario"] == name]
        if not rows:
            continue
        values = sorted(float(item["elapsed_ms"]) for item in rows)
        by_scenario[name] = {
            "count": len(rows),
            "errors": sum(1 for item in rows if item["status"] == 0 or item["status"] >= 500),
            "client_errors": sum(1 for item in rows if 400 <= item["status"] < 500),
            "avg_ms": round(sum(values) / len(values), 1),
            "p95_ms": round(percentile(values, 0.95), 1),
            "max_ms": round(max(values), 1),
        }
    slowest_local = [
        {key: item[key] for key in ("scenario", "method", "path", "status", "elapsed_ms", "error")}
        for item in sorted(results, key=lambda row: row["elapsed_ms"], reverse=True)[:10]
    ]
    return {
        "users": None,
        "requests": len(results),
        "requests_per_second": round(len(results) / wall_seconds, 1) if wall_seconds > 0 else 0.0,
        "wall_seconds": round(wall_seconds, 2),
        "status_counts": status_counts,
        "server_errors": server_errors,
        "client_errors": client_errors,
        "latency_ms": {
            "p50": round(percentile(latencies, 0.50), 1),
            "p95": round(percentile(latencies, 0.95), 1),
            "p99": round(percentile(latencies, 0.99), 1),
            "max": round(max(latencies), 1) if latencies else 0.0,
        },
        "logins": {"count": len(login_results),
                   "failed": sum(1 for item in login_results if item.get("error")),
                   "avg_ms": round(sum(item["elapsed_ms"] for item in login_results) / len(login_results), 1)
                   if login_results else 0.0},
        "scenarios": by_scenario,
        "slowest_local": slowest_local,
    }


def run_load(base_url: str, *, users: int = DEFAULT_USERS, requests_per_user: int = DEFAULT_REQUESTS_PER_USER,
             username: str = "admin", password: str = "admin", timeout: float = 30.0,
             insecure: bool = False, seed: int = 1, login_concurrency: int = 4) -> dict[str, Any]:
    """Simulate concurrent virtual users against a running API and return a report.

    Logins run with bounded concurrency (default 4) because Argon2 is intentionally
    expensive and a simultaneous login storm would distort the request benchmark.
    """
    users = max(1, int(users))
    requests_per_user = max(0, int(requests_per_user))
    login_slots = threading.Semaphore(max(1, int(login_concurrency)))
    base = base_url.rstrip("/")
    probe_token, probe_login_ms = _login(base, username, password, timeout=timeout, insecure=insecure,
                                         device_id="load-probe")
    case_ids = _case_ids(base, probe_token, timeout, insecure)
    results: list[dict[str, Any]] = []
    login_results: list[dict[str, Any]] = []
    lock = threading.Lock()
    barrier = threading.Barrier(users + 1)

    def worker(index: int) -> None:
        rng = random.Random(seed * 100_003 + index)
        device = f"load-{index}"
        try:
            with login_slots:
                token, login_ms = _login(base, username, password, timeout=timeout, insecure=insecure,
                                         device_id=device)
            with lock:
                login_results.append({"elapsed_ms": login_ms, "error": None})
        except Exception as exc:  # noqa: BLE001 - report failed login and release other waiters
            with lock:
                login_results.append({"elapsed_ms": 0.0, "error": str(exc)})
            barrier.abort()
            return
        try:
            barrier.wait(timeout=max(60.0, timeout))
        except threading.BrokenBarrierError:
            return
        requests = build_scenario_requests(requests_per_user, case_ids, seed * 100_003 + index)
        for scenario, method, path in requests:
            status, _body, elapsed, error = _http_request(
                method, base + path, token=token, timeout=timeout, insecure=insecure,
                headers={"X-Device-ID": device, "X-App-Version": "load-test"})
            with lock:
                results.append({"scenario": scenario, "method": method, "path": path, "status": status,
                                "elapsed_ms": round(elapsed, 2), "error": error})

    started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=users, thread_name_prefix="gomrok-load") as pool:
        futures = [pool.submit(worker, index) for index in range(users)]
        try:
            barrier.wait(timeout=max(120.0, timeout * 2))
        except threading.BrokenBarrierError:
            pass
        for future in futures:
            future.result()
    wall_seconds = time.perf_counter() - started

    summary = _summarize(results, wall_seconds, login_results)
    summary["users"] = users
    summary["requests_per_user"] = requests_per_user
    summary["login_concurrency"] = max(1, int(login_concurrency))
    summary["probe_login_ms"] = round(probe_login_ms, 1)
    # The monitor records requests above SLOW_REQUEST_MS; admins can read the ranking.
    status, body, _elapsed, error = _http_request(
        "GET", base + "/api/admin/errors/slowest?limit=10", token=probe_token,
        timeout=timeout, insecure=insecure)
    summary["monitor_slowest"] = _parse_json(body) if status == 200 and not error else {
        "unavailable": error or f"status {status}"}
    if summary["client_errors"]:
        summary["rate_limit_hint"] = (
            "Some requests returned 4xx. Behind nginx all virtual users share one client IP; "
            "raise RATE_LIMIT_PER_MINUTE on the staging server or call the API directly on loopback.")
    return summary


def _print_run_summary(result: dict[str, Any]) -> None:
    print(f"Load test: {result['users']} concurrent users, {result['requests']} requests in "
          f"{result['wall_seconds']} s ({result['requests_per_second']} req/s)")
    print("Statuses: " + ", ".join(f"{key}={value}" for key, value in sorted(result["status_counts"].items())))
    latency = result["latency_ms"]
    print(f"Latency ms: p50={latency['p50']} p95={latency['p95']} p99={latency['p99']} max={latency['max']}")
    logins = result["logins"]
    print(f"Logins: {logins['count'] - logins['failed']}/{logins['count']} ok, avg={logins['avg_ms']} ms "
          f"(login concurrency {result.get('login_concurrency', 1)})")
    print("Scenarios:")
    for name, row in result["scenarios"].items():
        print(f"  {name:18} count={row['count']:4} avg={row['avg_ms']:7} p95={row['p95_ms']:7} "
              f"max={row['max_ms']:7} errors={row['errors']} 4xx={row['client_errors']}")
    if result["slowest_local"]:
        print("Slowest client requests:")
        for item in result["slowest_local"][:5]:
            print(f"  {item['elapsed_ms']:8} ms  {item['method']} {item['path']}  status={item['status']}")
    monitor = result.get("monitor_slowest", {})
    if isinstance(monitor, dict) and monitor.get("items"):
        print(f"Slowest recorded by server monitor (threshold {monitor.get('threshold_ms')} ms):")
        for item in monitor["items"][:5]:
            print(f"  {item.get('duration_ms')} ms  {item.get('method')} {item.get('path')}  "
                  f"status={item.get('status_code')} ref={item.get('ref')}")
    elif isinstance(monitor, dict) and monitor.get("unavailable"):
        print(f"Server slow-request ranking unavailable: {monitor['unavailable']}")
    else:
        print("Server slow-request ranking is empty (no request crossed SLOW_REQUEST_MS).")
    if result.get("rate_limit_hint"):
        print("Hint: " + result["rate_limit_hint"])


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="GOMROK load test: seed 100k cases and simulate concurrent users.")
    sub = parser.add_subparsers(dest="command", required=True)
    seed_parser = sub.add_parser("seed", help="Insert LOAD-xxxxxx cases directly into a test database.")
    seed_parser.add_argument("--database-url", default=os.getenv("LOAD_TEST_DATABASE_URL") or os.getenv("DATABASE_URL"))
    seed_parser.add_argument("--username", default=os.getenv("LOAD_TEST_USERNAME", "admin"),
                             help="Existing user that owns the seeded cases (default admin).")
    seed_parser.add_argument("--cases", type=int, default=DEFAULT_CASES, help="Target number of LOAD- cases.")
    seed_parser.add_argument("--batch-size", type=int, default=5000)
    seed_parser.add_argument("--json", action="store_true", help="Print the result as JSON.")
    run_parser = sub.add_parser("run", help="Simulate concurrent users against a running API.")
    run_parser.add_argument("--base-url", default=os.getenv("LOAD_TEST_BASE_URL", "http://127.0.0.1:8000"))
    run_parser.add_argument("--users", type=int, default=DEFAULT_USERS, help="Concurrent virtual users (default 40).")
    run_parser.add_argument("--requests-per-user", type=int, default=DEFAULT_REQUESTS_PER_USER)
    run_parser.add_argument("--username", default=os.getenv("LOAD_TEST_USERNAME", "admin"))
    run_parser.add_argument("--password", default=os.getenv("LOAD_TEST_PASSWORD", "admin"))
    run_parser.add_argument("--timeout", type=float, default=30.0)
    run_parser.add_argument("--insecure", action="store_true", help="Do not verify TLS certificates (test servers).")
    run_parser.add_argument("--login-concurrency", type=int, default=4,
                           help="Maximum simultaneous logins before the load phase (default 4).")
    run_parser.add_argument("--seed", type=int, default=1)
    run_parser.add_argument("--json-output", default="", help="Write the complete result as JSON to this file.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "seed":
        if not args.database_url:
            print("Set --database-url or LOAD_TEST_DATABASE_URL/DATABASE_URL for seed.", file=sys.stderr)
            return 2
        try:
            result = seed_cases(args.database_url, username=args.username, count=args.cases,
                                batch_size=args.batch_size)
        except Exception as exc:  # noqa: BLE001 - clear CLI error for operators
            print(f"Seed failed: {exc}", file=sys.stderr)
            return 1
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print(f"Seeded {result['created']} new cases ({result['total_load_cases']} LOAD- cases total) in "
                  f"{result['database_url']}")
        return 0
    try:
        result = run_load(args.base_url, users=args.users, requests_per_user=args.requests_per_user,
                          username=args.username, password=args.password, timeout=args.timeout,
                          insecure=args.insecure, seed=args.seed, login_concurrency=args.login_concurrency)
    except Exception as exc:  # noqa: BLE001 - operator-facing failure
        print(f"Load test failed: {exc}", file=sys.stderr)
        return 1
    _print_run_summary(result)
    if args.json_output:
        Path(args.json_output).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return 1 if result["server_errors"] or result["logins"]["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
