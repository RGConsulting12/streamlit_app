#!/usr/bin/env python3
"""Smoke tests for mcp-ag modules. Run: python3 tests/smoke_test.py"""

from __future__ import annotations

import importlib
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VAULT = ROOT / "knowledge_vault"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

passed = 0
failed = 0
errors: list[tuple[str, str]] = []


def ok(name: str, detail: str = "") -> None:
    global passed
    passed += 1
    print(f"  PASS  {name}" + (f" — {detail}" if detail else ""))


def fail(name: str, exc: Exception | str) -> None:
    global failed
    failed += 1
    errors.append((name, str(exc)))
    print(f"  FAIL  {name}: {exc}")


def section(title: str) -> None:
    print(f"\n=== {title} ===")


def main() -> int:
    os.chdir(ROOT)
    os.environ.setdefault("MO_BOT_PROJECT_ROOT", str(ROOT))
    os.environ.setdefault("MO_BOT_KNOWLEDGE_VAULT", str(VAULT))

    section("Syntax compile")
    for p in sorted(ROOT.glob("*.py")):
        try:
            subprocess.check_output(
                [sys.executable, "-m", "py_compile", str(p)],
                stderr=subprocess.STDOUT,
            )
            ok(p.name)
        except subprocess.CalledProcessError as e:
            fail(p.name, e.output.decode()[:300])

    section("Module imports")
    for mod in [
        "skill_bridge",
        "agent_router",
        "vault_parser",
        "vault_search",
        "vault_indexer",
        "traceability_extract",
        "traceability",
        "tool_functions",
        "memory_store",
        "safety",
        "verification",
        "rag_pipeline",
        "llm_client",
        "corpus_audit",
        "bulk_import",
    ]:
        try:
            importlib.import_module(mod)
            ok(mod)
        except Exception as e:
            fail(mod, e)

    section("skill_bridge")
    try:
        from skill_bridge import SKILLS_ROOT, get_skill_guidance, list_available_skills, resolve_skill_ids

        skills = list_available_skills()
        assert len(skills) >= 8
        assert (SKILLS_ROOT / "spec-driven-development" / "SKILL.md").exists()
        assert str(SKILLS_ROOT).startswith(str(ROOT))
        assert "spec-driven-development" in resolve_skill_ids("FR-1 requirement coverage", "requirements_analyst")
        guidance = get_skill_guidance("trace requirement FR-1", "requirements_analyst")
        assert len(guidance) > 200
        ok("local skills", f"{len(skills)} skills")
    except Exception as e:
        fail("skill_bridge", e)

    section("agent_router")
    try:
        from agent_router import AgentRouter

        router = AgentRouter()
        names = router.get_agent_names()
        assert "requirements_analyst" in names
        assert router.route("analyze requirement coverage gaps for FR-1").key == "requirements_analyst"
        assert router.route("openapi endpoint interface specification").key == "interface_analyst"
        ok("routing", f"{len(names)} agents")
    except Exception as e:
        fail("agent_router", e)

    section("vault_parser")
    try:
        from vault_parser import parse_markdown_note

        sample = ROOT / "tests/fixtures/jira_samples/PROJ-1108-data-diode-ingest.md"
        note = parse_markdown_note(sample)
        assert note.title or note.note_id
        ok("parse fixture", note.title or note.note_id)
    except Exception as e:
        fail("vault_parser", e)

    section("vault_indexer + vault_search")
    try:
        from vault_indexer import index_vault
        from vault_search import search_vault

        result = index_vault(str(VAULT))
        assert result.get("notes_indexed", 0) >= 8, result
        payload = search_vault(VAULT, "data diode ingest", top_k=5)
        assert payload.get("result_count", 0) >= 1, payload
        ok("index + search", f"{result.get('notes_indexed')} notes, {payload['result_count']} hits")
    except Exception as e:
        fail("vault_indexer/search", e)

    section("traceability")
    try:
        from traceability import TraceabilityEngine

        engine = TraceabilityEngine(VAULT)
        rebuild = engine.rebuild_index()
        assert rebuild.get("requirements", 0) >= 1 or rebuild.get("tickets", 0) >= 1, rebuild
        reqs_payload = engine.list_requirements(limit=20)
        reqs = reqs_payload.get("requirements", [])
        assert len(reqs) >= 1
        cov = engine.analyze_coverage()
        assert isinstance(cov, dict)
        trace = engine.trace_requirement(reqs[0]["requirement_id"])
        assert isinstance(trace, dict)
        ok("rebuild + trace", f"{len(reqs)} reqs")
    except Exception as e:
        fail("traceability", e)

    section("CLI traceability_report")
    try:
        out = subprocess.check_output(
            [sys.executable, "traceability_report.py", str(VAULT)],
            cwd=ROOT,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=60,
        )
        assert any(k in out.lower() for k in ("requirement", "coverage", "proj-"))
        ok("traceability_report")
    except Exception as e:
        fail("traceability_report", e)

    section("CLI corpus_audit")
    try:
        out = subprocess.check_output(
            [sys.executable, "corpus_audit.py", str(VAULT)],
            cwd=ROOT,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=60,
        )
        assert "classification" in out.lower() or "files" in out.lower() or "{" in out
        ok("corpus_audit")
    except Exception as e:
        fail("corpus_audit", e)

    section("tool_functions")
    try:
        from tool_functions import ToolRegistry

        registry = ToolRegistry()
        names = registry.list_names()
        assert "search_knowledge" in names
        assert "map_ticket_connections" in names
        search = registry.execute("search_knowledge", query="openapi gateway", top_k=3)
        assert search.get("status") == "success"
        conn = registry.execute("map_ticket_connections", ticket_id="PROJ-1108")
        assert conn.get("status") == "success"
        reqs = registry.execute("list_requirements", limit=5)
        assert reqs.get("status") == "success"
        ok("tool registry", f"{len(names)} tools")
    except Exception as e:
        fail("tool_functions", e)

    section("support modules")
    try:
        from memory_store import MemoryStore

        store = MemoryStore()
        store.set_preference("smoke_test_key", "smoke_test_val")
        assert store.get_preference("smoke_test_key") == "smoke_test_val"
        ok("memory_store")
    except Exception as e:
        fail("memory_store", e)

    try:
        from safety import SafetyGuard

        guard = SafetyGuard()
        blocked = guard.check_tool_call("web_search", {})
        assert blocked is not None and blocked.severity == "blocked"
        ok("safety")
    except Exception as e:
        fail("safety", e)

    try:
        from verification import ResponseVerifier

        verifier = ResponseVerifier()
        result = verifier.verify(
            "Based on PROJ-1108, FR-1 is met with verification evidence.",
            "Is FR-1 met?",
            context="PROJ-1108 defines FR-1 for data diode ingest.",
        )
        assert 0 <= result.score <= 1
        ok("verification", f"score={result.score:.2f}")
    except Exception as e:
        fail("verification", e)

    section("llm_client init")
    try:
        from llm_client import OllamaChatClient

        client = OllamaChatClient()
        assert client.model
        ok("OllamaChatClient init", client.model)
    except Exception as e:
        fail("llm_client", e)

    section("Ollama connectivity (optional)")
    try:
        import requests

        response = requests.get("http://127.0.0.1:11434/api/tags", timeout=3)
        if response.status_code == 200:
            models = [m.get("name") for m in response.json().get("models", [])]
            ok("Ollama reachable", f"{len(models)} models")
        else:
            print(f"  SKIP  Ollama returned {response.status_code}")
    except Exception as e:
        print(f"  SKIP  Ollama not running: {e}")

    print(f"\n{'=' * 40}")
    print(f"RESULTS: {passed} passed, {failed} failed")
    if errors:
        print("\nFailures:")
        for name, exc in errors:
            print(f"  - {name}: {exc}")
        return 1
    print("All smoke tests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
