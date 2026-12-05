"""Candidate identity and Poe bootstrap contracts for the local V8.1 gate."""
import hashlib
import json
import os
import runpy
import sys
from types import SimpleNamespace

import pytest
import requests

from tools import compact_v80_poe_semantic as old_packager
from tools import v81_release_gate as gate


def test_legacy_packager_rejects_real_v81_before_writing(tmp_path):
    source = gate.ROOT / gate.CANDIDATE
    output = tmp_path / "compact.py"
    with pytest.raises(ValueError, match="Strategy-Signal-V80"):
        old_packager.main(source, output, hashlib.sha256(source.read_bytes()).hexdigest())
    assert not output.exists()


def test_v80_cannot_pass_with_its_own_header_or_a_relabelled_header():
    raw = (gate.ROOT / "mnt_bot V 8.0 plus.py").read_bytes()
    with pytest.raises(ValueError, match="Poe headers"):
        gate.validate_candidate(raw)
    relabelled = raw.replace(b"# poe: name=Strategy-Signal-V80", gate.HEADERS[0].encode(), 1)
    with pytest.raises(ValueError, match="entrypoint"):
        gate.validate_candidate(relabelled)


def test_wrong_main_is_rejected_even_with_v80_header():
    raw = (gate.ROOT / gate.CANDIDATE).read_bytes()
    relabelled = raw.replace(gate.HEADERS[0].encode(), b"# poe: name=Strategy-Signal-V80", 1)
    with pytest.raises(ValueError, match="CombinedStrategyV80 entrypoint"):
        old_packager.compact(relabelled.decode("utf-8"))


@pytest.mark.parametrize("case", ["valid", "no_tests", "other_run", "duplicate", "wrong_artifact"])
def test_child_success_needs_one_matching_test_receipt(case):
    env = {**os.environ, gate.PIN: "candidate-token", gate.RUN_ID: "this-run"}
    report = {"run_id": "other-run" if case == "other_run" else "this-run", "status": "LOCAL_PASS",
              "candidate": "wrong" if case == "wrong_artifact" else gate.CANDIDATE,
              "sha256": env[gate.PIN], "unchanged": True, "missing": [], "rejected": [],
              "inputs": {gate.CANDIDATE: env[gate.PIN]}, "passed_count": len(gate.SUITES),
              "collected": [suite + "::example" for suite in gate.SUITES]}
    line = gate.MARKER + json.dumps(report)
    output = "" if case == "no_tests" else "\n".join([line] * (2 if case == "duplicate" else 1))
    code = gate.run_checked([sys.executable, "-B", "-c", f"print({output!r})"], env)
    assert code == (0 if case == "valid" else 1)


def test_candidate_digest_and_duplicate_headers_are_checked():
    raw = (gate.ROOT / gate.CANDIDATE).read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    assert gate.validate_candidate(raw, digest) == digest
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        gate.validate_candidate(raw + b"\n", digest)
    with pytest.raises(ValueError, match="unique"):
        gate.validate_candidate(raw + b"\n# poe: name=Strategy-Signal-V80\n")


@pytest.mark.parametrize("full_api", [False, True])
def test_exact_file_registers_v81_at_poe_load_without_market_or_llm_calls(monkeypatch, full_api):
    calls = []
    denied = []
    class Host:
        def __getattr__(self, key):
            if key == "BotError":
                denied.append(key)
            raise AttributeError(key)

        def update_settings(self, settings):
            calls.append(settings)

    def unexpected(*args, **kwargs):
        pytest.fail("Poe load phase attempted a runtime request")

    host = Host()
    if full_api:
        host.query = SimpleNamespace(text="信号", attachments=[])
        host.default_chat = []
        host.start_message = unexpected
        host.call = unexpected
    monkeypatch.setattr(requests.sessions.Session, "request", unexpected)
    loaded = runpy.run_path(str(gate.ROOT / gate.CANDIDATE), init_globals={"poe": host},
                            run_name="v81_poe_load")
    assert "CombinedStrategyV81" in loaded and not denied
    assert len(calls) == 1 and calls[0].allow_attachments
    assert "V8.1" in calls[0].introduction_message and "20/40/40" in calls[0].introduction_message
