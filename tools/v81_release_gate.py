"""Run the local candidate checks on the canonical V8.1 Poe source."""
import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
CANDIDATE = "mnt_bot V 8.1 plus.py"
HEADERS = ["# poe: name=Strategy-Signal-V81", "# poe: privacy_shield=half"]
SUITES = (
    "tests/test_v81_release_identity.py",
    "tests/test_v81_abc_portfolio.py",
    "tests/test_v81_signal_reconciliation.py",
    "tests/test_v81_portfolio_integrity.py",
)
INPUTS = (
    "mnt_bot V 8.0 plus.py",  # Negative identity control.
    "tools/v81_release_gate.py",
    "tools/compact_v80_poe_semantic.py",
    "tests/test_v80_reporting_repairs_20261015.py",
    "mnt_strategy_data_cn.csv",
    "mnt_strategy_data_us.csv",
    "outputs/v80_recert_20260926/l5/cn_a_daily_rebalance.csv",
    "outputs/v80_recert_20260926/repair_20260930/bc_floor_daily.csv.gz",
)
MAIN = """if __name__ == '__main__':
    CombinedStrategyV81().run()
"""
PIN = "V81_LOCAL_GATE_EXPECTED_SHA256"
RUN_ID = "V81_LOCAL_GATE_RUN_ID"
MARKER = "V81_LOCAL_RESULT "


def validate_candidate(raw, expected=None):
    digest = hashlib.sha256(raw).hexdigest()
    if expected is not None and digest != expected.lower():
        raise ValueError(f"V8.1 candidate SHA-256 mismatch: {digest}")
    source = raw.decode("utf-8")
    lines = source.splitlines()
    if lines[:2] != HEADERS or [line for line in lines if line.startswith("# poe:")] != HEADERS:
        raise ValueError("Expected unique Strategy-Signal-V81 and privacy_shield=half Poe headers")
    tree = ast.parse(source, feature_version=(3, 11), type_comments=True)
    classes = [node.name for node in tree.body if isinstance(node, ast.ClassDef)]
    if classes.count("CombinedStrategyV81") != 1 or ast.dump(tree.body[-1]) != ast.dump(ast.parse(MAIN).body[0]):
        raise ValueError("Expected the V8.1 class and the guarded CombinedStrategyV81().run() entrypoint")
    compile(tree, CANDIDATE, "exec")
    return digest


def manifest():
    result = {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in (*SUITES, *INPUTS)}
    result[CANDIDATE] = validate_candidate((ROOT / CANDIDATE).read_bytes(), os.environ[PIN])
    return result


# The launcher registers this module as a pytest plugin only for the V8.1 gate.
_collected = set()
_passed = set()
_rejected = set()
_initial = {}


def pytest_sessionstart(session):
    _initial.update(manifest())


def pytest_collection_finish(session):
    _collected.update(item.nodeid.replace("\\", "/") for item in session.items)
    for suite in SUITES:
        if not any(node.startswith(suite + "::") for node in _collected):
            _rejected.add("uncollected suite: " + suite)


def pytest_deselected(items):
    _rejected.update(item.nodeid.replace("\\", "/") for item in items)


def pytest_runtest_logreport(report):
    node = report.nodeid.replace("\\", "/")
    if report.failed or report.skipped or hasattr(report, "wasxfail"):
        _rejected.add(node)
    elif report.when == "call" and report.passed:
        _passed.add(node)


def pytest_sessionfinish(session, exitstatus):
    error = None
    try:
        unchanged = manifest() == _initial
    except (ValueError, OSError, SyntaxError) as exc:
        unchanged = False
        error = str(exc)
    complete = bool(_collected) and not _rejected and _passed == _collected and unchanged and exitstatus == 0
    record = {
        "run_id": os.environ[RUN_ID],
        "status": "LOCAL_PASS" if complete else "BLOCKED",
        "candidate": CANDIDATE, "sha256": _initial.get(CANDIDATE), "inputs": _initial,
        "collected": sorted(_collected), "passed_count": len(_passed), "missing": sorted(_collected - _passed),
        "rejected": sorted(_rejected), "unchanged": unchanged, "error": error,
    }
    terminal = session.config.pluginmanager.get_plugin("terminalreporter")
    terminal.write_line("")  # Quiet pytest progress may leave its final line open.
    terminal.write_line(MARKER + json.dumps(record, ensure_ascii=True, sort_keys=True))
    if not complete:
        session.exitstatus = 1


def run_checked(command, env):
    results = []
    with subprocess.Popen(command, cwd=ROOT, env=env, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace") as child:
        for line in child.stdout:
            print(line, end="", flush=True)
            if line.startswith(MARKER):
                try:
                    results.append(json.loads(line[len(MARKER):]))
                except ValueError:
                    results.append(None)
        exit_code = child.wait()
    if exit_code:
        return exit_code
    if len(results) == 1 and isinstance(results[0], dict):
        record = results[0]
        nodes = record.get("collected") or []
        if (record.get("run_id") == env[RUN_ID] and record.get("candidate") == CANDIDATE
                and record.get("sha256") == env[PIN] and record.get("status") == "LOCAL_PASS"
                and record.get("unchanged") is True and record.get("passed_count") == len(nodes)
                and all(any(node.startswith(suite + "::") for node in nodes) for suite in SUITES)
                and record.get("missing") == [] and record.get("rejected") == []
                and (record.get("inputs") or {}).get(CANDIDATE) == env[PIN]):
            return 0
    print("V8.1 BLOCKED: missing, duplicate or mismatched local test receipt", file=sys.stderr)
    return 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sha256", help="Require an independently recorded SHA-256 of the local V8.1 candidate")
    args = parser.parse_args()
    digest = validate_candidate((ROOT / CANDIDATE).read_bytes(), args.sha256)
    env = {**os.environ, PIN: digest, RUN_ID: uuid.uuid4().hex, "PYTHONDONTWRITEBYTECODE": "1",
           "PYTHONIOENCODING": "utf-8"}
    env.pop("PYTEST_ADDOPTS", None)
    options = ["-p", "tools.v81_release_gate", "-q", "--tb=short", *SUITES]
    controllers = (
        (Path(r"E:\Codex\Runtime\Python314\python.exe"), Path(r"E:\Codex\test-lifecycle\test_lifecycle.py")),
        (Path(r"C:\Python314\python.exe"), Path(r"D:\Codex\test-lifecycle\test_lifecycle.py")),
    )
    for python, lifecycle in controllers:
        if python.is_file() and lifecycle.is_file():
            command = [str(python), "-B", str(lifecycle), "run", "--workspace", str(ROOT),
                       "--label", "v81-local-gate", "--pytest", "--", sys.executable, *options]
            break
    else:
        command = [sys.executable, "-B", "-m", "pytest", "-p", "no:cacheprovider", *options]
    return run_checked(command, env)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, OSError, SyntaxError) as exc:
        raise SystemExit(f"V81_LOCAL_RESULT BLOCKED: {exc}")
