#!/usr/bin/env python3
"""Bulk-import Jira markdown exports and Confluence .doc files into the knowledge vault."""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from vault_indexer import ensure_vault_layout, import_documents, index_vault


def main() -> int:
    parser = argparse.ArgumentParser(description="Bulk import documents into the MCP-AG knowledge vault.")
    parser.add_argument(
        "--vault",
        default="knowledge_vault",
        help="Vault directory relative to the project root (default: knowledge_vault)",
    )
    parser.add_argument(
        "--source",
        required=True,
        help="Directory containing Jira .md exports and/or Confluence .doc/.docx files",
    )
    parser.add_argument(
        "--target-subdir",
        default="",
        help="Vault subfolder: jira, confluence, architecture, applications, or 00-sources",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Overwrite existing imported markdown files",
    )
    parser.add_argument(
        "--skip-index",
        action="store_true",
        help="Import files only; do not rebuild graph/FTS index",
    )
    args = parser.parse_args()

    project_root = Path(__file__).resolve().parent
    vault_root = (project_root / args.vault).resolve()
    source_directory = Path(args.source).expanduser().resolve()

    target_subdir = args.target_subdir.strip()
    if not target_subdir:
        lowered = str(source_directory).lower()
        if "jira" in lowered:
            target_subdir = "jira"
        elif "confluence" in lowered:
            target_subdir = "confluence"
        elif "architect" in lowered:
            target_subdir = "architecture"
        else:
            target_subdir = "00-sources"

    ensure_vault_layout(vault_root)
    print(f"Importing from: {source_directory}")
    print(f"Vault: {vault_root}")
    print(f"Target subfolder: {target_subdir}")

    started = time.time()
    imported = import_documents(
        source_directory,
        vault_root,
        overwrite=args.overwrite,
        target_subdir=target_subdir,
    )
    elapsed = time.time() - started
    print(f"Imported {len(imported)} files in {elapsed:.1f}s")

    if args.skip_index:
        return 0

    print("Rebuilding graph and FTS index (this may take several minutes for large vaults)...")
    started = time.time()
    result = index_vault(vault_root)
    elapsed = time.time() - started
    print(
        "Index complete: "
        f"{result.get('notes_indexed', 0)} notes, "
        f"{result.get('node_count', 0)} nodes, "
        f"{result.get('edge_count', 0)} edges, "
        f"{result.get('fts_rows', 0)} FTS rows "
        f"in {elapsed:.1f}s"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
