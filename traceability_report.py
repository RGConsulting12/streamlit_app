#!/usr/bin/env python3
"""Generate requirements traceability and coverage reports from the knowledge vault."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from traceability import TraceabilityEngine


def main() -> int:
    parser = argparse.ArgumentParser(description="Analyze requirement coverage and ticket connections.")
    parser.add_argument("vault", nargs="?", default="knowledge_vault")
    parser.add_argument("--ticket", help="Map connections for one ticket")
    parser.add_argument("--requirement", help="Trace one requirement id")
    parser.add_argument("--json", action="store_true", help="Emit JSON instead of text")
    args = parser.parse_args()

    engine = TraceabilityEngine(Path(args.vault))
    engine.rebuild_index()

    if args.ticket:
        payload = engine.map_ticket_connections(args.ticket)
    elif args.requirement:
        payload = engine.trace_requirement(args.requirement)
    else:
        payload = engine.analyze_coverage()

    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 0

    if args.ticket:
        print(f"TICKET: {payload.get('ticket_key')} — {payload.get('title')}")
        print(f"Requirements: {payload.get('requirements_count')}  Verifications: {payload.get('verifications_count')}")
        print("\nOUTGOING LINKS")
        for link in payload.get("outgoing_links", []):
            print(f"- {link['link_type']} -> {link['target_ticket_id']}: {link['evidence'][:120]}")
        print("\nINCOMING LINKS")
        for link in payload.get("incoming_links", []):
            print(f"- {link['link_type']} <- {link['source_ticket_id']}: {link['evidence'][:120]}")
        return 0

    if args.requirement:
        print(f"REQUIREMENT TRACE: {args.requirement.upper()}")
        for match in payload.get("matches", []):
            print(
                f"- {match['coverage_status']} ({match['confidence']:.0%}) "
                f"[{match['ticket_key']}] {match['text'][:160]}"
            )
            if match.get("missing_evidence"):
                for item in match["missing_evidence"]:
                    print(f"    gap: {item}")
        return 0

    print("REQUIREMENTS COVERAGE")
    print(f"Total requirements: {payload.get('requirements_total', 0)}")
    print(f"Coverage met: {payload.get('coverage_percent', 0)}%")
    print("\nSUMMARY")
    for status, count in sorted(payload.get("summary", {}).items()):
        print(f"  {status:10} {count}")
    print("\nGAPS")
    for gap in payload.get("gaps", [])[:25]:
        print(
            f"- [{gap['coverage_status']}] {gap['requirement_id']} "
            f"({gap['ticket_key']}): {gap['text'][:120]}"
        )
    if len(payload.get("gaps", [])) > 25:
        print(f"... and {len(payload['gaps']) - 25} more")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
