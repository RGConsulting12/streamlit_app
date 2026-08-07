"""Fast full-text search over large knowledge vaults (FTS5-backed)."""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional

FTS_SCHEMA = """
CREATE VIRTUAL TABLE IF NOT EXISTS vault_fts USING fts5(
    note_id UNINDEXED,
    path UNINDEXED,
    node_type UNINDEXED,
    title,
    content,
    tags,
    tokenize='porter unicode61'
);
"""


def graph_database_path(vault_root: Path) -> Path:
    return vault_root / "_system" / "graph.sqlite"


def fts_available(vault_root: Path) -> bool:
    database_path = graph_database_path(vault_root)
    if not database_path.exists():
        return False
    connection = sqlite3.connect(database_path)
    try:
        row = connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='vault_fts'"
        ).fetchone()
        return row is not None
    finally:
        connection.close()


def query_terms(query: str) -> List[str]:
    return [
        token.lower()
        for token in re.findall(r"[A-Za-z0-9_.-]+", query)
        if len(token) >= 2
    ]


def _fts_match_query(query: str) -> str:
    terms = query_terms(query)
    if not terms:
        return ""
    escaped = [f'"{term.replace(chr(34), "")}"' for term in terms[:12]]
    return " OR ".join(escaped)


def rebuild_fts_index(connection: sqlite3.Connection, notes: List[Any]) -> int:
    connection.executescript(FTS_SCHEMA)
    connection.execute("DELETE FROM vault_fts")
    rows = 0
    for note in notes:
        connection.execute(
            """
            INSERT INTO vault_fts (note_id, path, node_type, title, content, tags)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                note.note_id,
                str(note.path),
                note.note_type,
                note.title,
                note.searchable_text,
                " ".join(note.tags),
            ),
        )
        rows += 1
    return rows


def search_vault(
    vault_root: Path,
    query: str,
    *,
    top_k: int = 8,
) -> Dict[str, Any]:
    vault_root = vault_root.resolve()
    top_k = max(1, min(top_k, 100))
    terms = query_terms(query)
    if not terms:
        return {
            "query": query,
            "vault_directory": str(vault_root),
            "result_count": 0,
            "results": [],
            "search_mode": "none",
        }

    if not fts_available(vault_root):
        return {
            "query": query,
            "vault_directory": str(vault_root),
            "result_count": 0,
            "results": [],
            "search_mode": "fts_missing",
            "error": "Vault full-text index is missing. Rebuild the vault graph index.",
        }

    match_query = _fts_match_query(query)
    connection = sqlite3.connect(graph_database_path(vault_root))
    connection.row_factory = sqlite3.Row
    scored_results: List[Dict[str, Any]] = []
    try:
        fts_rows = connection.execute(
            """
            SELECT
                note_id,
                path,
                node_type,
                title,
                snippet(vault_fts, 4, '[', ']', '…', 24) AS excerpt,
                bm25(vault_fts) AS rank
            FROM vault_fts
            WHERE vault_fts MATCH ?
            ORDER BY rank
            LIMIT ?
            """,
            (match_query, top_k * 3),
        ).fetchall()

        for row in fts_rows:
            score = abs(float(row["rank"])) if row["rank"] is not None else 0.0
            path = str(row["path"])
            matching_lines = _matching_lines(path, terms)
            if row["node_type"] == "source" or "00-sources" in path.replace("\\", "/"):
                scored_results.append(
                    {
                        "result_type": "source_note",
                        "score": score,
                        "path": path,
                        "title": row["title"],
                        "excerpt": row["excerpt"],
                        "matches": matching_lines,
                    }
                )
            else:
                node = _lookup_node(connection, str(row["note_id"]))
                if node:
                    scored_results.append(
                        {
                            "result_type": "graph_node",
                            "score": score,
                            "node": node,
                            "excerpt": row["excerpt"],
                        }
                    )

        if len(scored_results) < top_k:
            scored_results.extend(
                _lexical_node_search(connection, terms, top_k - len(scored_results))
            )
    finally:
        connection.close()

    scored_results.sort(key=lambda item: item.get("score", 0), reverse=True)
    deduped = _dedupe_results(scored_results)[:top_k]
    return {
        "query": query,
        "vault_directory": str(vault_root),
        "result_count": len(deduped),
        "results": deduped,
        "search_mode": "fts5",
    }


def _lookup_node(connection: sqlite3.Connection, note_id: str) -> Optional[Dict[str, Any]]:
    row = connection.execute(
        """
        SELECT id, type, label, path, url, version, source_id, origin, confidence, metadata_json
        FROM nodes
        WHERE id = ?
        """,
        (note_id,),
    ).fetchone()
    if row is None:
        return None
    result = dict(row)
    try:
        result["metadata"] = json.loads(result.pop("metadata_json", "{}") or "{}")
    except json.JSONDecodeError:
        result["metadata"] = {"raw": result.pop("metadata_json", "")}
    return result


def _matching_lines(path: str, terms: List[str], limit: int = 5) -> List[Dict[str, Any]]:
    file_path = Path(path)
    if not file_path.exists():
        return []
    try:
        lines = file_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    matches: List[Dict[str, Any]] = []
    for line_number, line in enumerate(lines, start=1):
        lowered = line.lower()
        if any(term in lowered for term in terms):
            matches.append({"line_number": line_number, "text": line[:500]})
        if len(matches) >= limit:
            break
    return matches


def _lexical_node_search(
    connection: sqlite3.Connection,
    terms: List[str],
    limit: int,
) -> List[Dict[str, Any]]:
    if limit <= 0:
        return []
    rows = connection.execute(
        """
        SELECT id, type, label, path, url, version, source_id, origin, confidence, metadata_json
        FROM nodes
        WHERE type IN ('process', 'procedure', 'architecture', 'application', 'note', 'source')
        """
    ).fetchall()
    results: List[Dict[str, Any]] = []
    for row in rows:
        node = dict(row)
        metadata_json = node.pop("metadata_json", "{}")
        try:
            node["metadata"] = json.loads(metadata_json or "{}")
        except json.JSONDecodeError:
            node["metadata"] = {}
        searchable = " ".join(
            [
                str(node.get("id") or ""),
                str(node.get("type") or ""),
                str(node.get("label") or ""),
                json.dumps(node.get("metadata", {}), ensure_ascii=False),
            ]
        ).lower()
        score = sum(1.0 for term in terms if term in searchable)
        if score > 0:
            results.append(
                {
                    "result_type": "graph_node",
                    "score": score,
                    "node": node,
                }
            )
    results.sort(key=lambda item: item["score"], reverse=True)
    return results[:limit]


def _dedupe_results(results: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen: set[str] = set()
    deduped: List[Dict[str, Any]] = []
    for item in results:
        if item.get("result_type") == "source_note":
            key = str(item.get("path"))
        else:
            node = item.get("node", {})
            key = str(node.get("id") or item.get("path") or "")
        if not key or key in seen:
            continue
        seen.add(key)
        deduped.append(item)
    return deduped
