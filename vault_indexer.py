"""Build and refresh the Obsidian-style knowledge graph for a vault directory."""

from __future__ import annotations

import json
import logging
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from vault_parser import ParsedNote, document_to_markdown, parse_markdown_note, slugify_note_id
from vault_search import rebuild_fts_index

log = logging.getLogger(__name__)

GRAPH_SCHEMA = """
CREATE TABLE IF NOT EXISTS nodes (
    id TEXT PRIMARY KEY,
    type TEXT NOT NULL,
    label TEXT,
    path TEXT,
    url TEXT,
    version TEXT,
    source_id TEXT,
    origin TEXT,
    confidence REAL,
    metadata_json TEXT
);
CREATE TABLE IF NOT EXISTS edges (
    id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    target TEXT NOT NULL,
    type TEXT NOT NULL,
    metadata_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_nodes_type ON nodes(type);
CREATE INDEX IF NOT EXISTS idx_nodes_label ON nodes(label);
CREATE INDEX IF NOT EXISTS idx_edges_source ON edges(source);
CREATE INDEX IF NOT EXISTS idx_edges_target ON edges(target);
"""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def ensure_vault_layout(vault_root: Path) -> None:
    (vault_root / "00-sources").mkdir(parents=True, exist_ok=True)
    (vault_root / "jira").mkdir(parents=True, exist_ok=True)
    (vault_root / "confluence").mkdir(parents=True, exist_ok=True)
    (vault_root / "architecture").mkdir(parents=True, exist_ok=True)
    (vault_root / "applications").mkdir(parents=True, exist_ok=True)
    (vault_root / "notes").mkdir(parents=True, exist_ok=True)
    (vault_root / "processes").mkdir(parents=True, exist_ok=True)
    (vault_root / "procedures").mkdir(parents=True, exist_ok=True)
    (vault_root / "_system").mkdir(parents=True, exist_ok=True)
    review_queue = vault_root / "_system" / "review-queue.json"
    if not review_queue.exists():
        review_queue.write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "generated_at": _now_iso(),
                    "items": [],
                },
                indent=2,
            ),
            encoding="utf-8",
        )


def _iter_markdown_files(vault_root: Path) -> Iterable[Path]:
    search_dirs = [
        vault_root,
        vault_root / "00-sources",
        vault_root / "jira",
        vault_root / "confluence",
        vault_root / "architecture",
        vault_root / "applications",
        vault_root / "notes",
        vault_root / "processes",
        vault_root / "procedures",
    ]
    seen: set[Path] = set()
    for directory in search_dirs:
        if not directory.exists():
            continue
        for path in sorted(directory.rglob("*.md")):
            if "_system" in path.parts:
                continue
            resolved = path.resolve()
            if resolved not in seen:
                seen.add(resolved)
                yield path
        for path in sorted(directory.rglob("*.markdown")):
            if "_system" in path.parts:
                continue
            resolved = path.resolve()
            if resolved not in seen:
                seen.add(resolved)
                yield path


def import_documents(
    source_directory: Path,
    vault_root: Path,
    *,
    overwrite: bool = False,
    target_subdir: str = "00-sources",
) -> List[Path]:
    ensure_vault_layout(vault_root)
    imported: List[Path] = []
    if not source_directory.exists():
        raise FileNotFoundError(f"Source directory not found: {source_directory}")

    target_root = vault_root / target_subdir
    target_root.mkdir(parents=True, exist_ok=True)

    for path in sorted(source_directory.rglob("*")):
        if not path.is_file():
            continue
        if path.suffix.lower() not in {".md", ".markdown", ".txt", ".doc", ".docx"}:
            continue
        try:
            relative = path.relative_to(source_directory)
        except ValueError:
            relative = Path(path.name)
        destination = target_root / relative.with_suffix(".md")
        if destination.exists() and not overwrite:
            continue
        destination.parent.mkdir(parents=True, exist_ok=True)
        if path.suffix.lower() in {".md", ".markdown"}:
            destination.write_text(path.read_text(encoding="utf-8", errors="replace"), encoding="utf-8")
        else:
            destination.write_text(document_to_markdown(path), encoding="utf-8")
        imported.append(destination)
    return imported


class VaultIndexer:
    def __init__(self, vault_root: Path):
        self.vault_root = vault_root.resolve()
        self.database_path = self.vault_root / "_system" / "graph.sqlite"

    def index(self) -> Dict[str, Any]:
        ensure_vault_layout(self.vault_root)
        note_paths = list(_iter_markdown_files(self.vault_root))
        notes = [parse_markdown_note(path) for path in note_paths]
        alias_map = self._build_alias_map(notes)
        connection = sqlite3.connect(self.database_path)
        try:
            connection.executescript(GRAPH_SCHEMA)
            connection.execute("DELETE FROM nodes")
            connection.execute("DELETE FROM edges")
            node_count = 0
            edge_count = 0
            for note in notes:
                node_count += self._insert_note_nodes(connection, note)
                edge_count += self._insert_note_edges(connection, note, alias_map)
            fts_rows = rebuild_fts_index(connection, notes)
            connection.commit()
        finally:
            connection.close()
        from traceability import rebuild_traceability

        traceability_result = rebuild_traceability(self.vault_root)
        return {
            "status": "success",
            "vault_directory": str(self.vault_root),
            "database_path": str(self.database_path),
            "notes_indexed": len(notes),
            "node_count": node_count,
            "edge_count": edge_count,
            "fts_rows": fts_rows,
            "traceability": traceability_result,
            "indexed_at": _now_iso(),
        }

    def _build_alias_map(self, notes: List[ParsedNote]) -> Dict[str, str]:
        mapping: Dict[str, str] = {}
        for note in notes:
            mapping[note.note_id] = note.note_id
            mapping[slugify_note_id(note.title)] = note.note_id
            for alias in note.aliases:
                mapping[slugify_note_id(alias)] = note.note_id
        return mapping

    def _insert_node(
        self,
        connection: sqlite3.Connection,
        *,
        node_id: str,
        node_type: str,
        label: str,
        path: Optional[str] = None,
        source_id: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        confidence: float = 1.0,
    ) -> None:
        connection.execute(
            """
            INSERT OR REPLACE INTO nodes
            (id, type, label, path, url, version, source_id, origin, confidence, metadata_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                node_id,
                node_type,
                label,
                path,
                None,
                None,
                source_id,
                "vault_indexer",
                confidence,
                json.dumps(metadata or {}, ensure_ascii=False),
            ),
        )

    def _insert_edge(
        self,
        connection: sqlite3.Connection,
        *,
        source: str,
        target: str,
        edge_type: str,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> None:
        connection.execute(
            """
            INSERT OR REPLACE INTO edges
            (id, source, target, type, metadata_json)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                str(uuid.uuid4()),
                source,
                target,
                edge_type,
                json.dumps(metadata or {}, ensure_ascii=False),
            ),
        )

    def _insert_note_nodes(self, connection: sqlite3.Connection, note: ParsedNote) -> int:
        count = 0
        node_type = "source" if note.note_type == "source" else note.note_type
        self._insert_node(
            connection,
            node_id=note.note_id,
            node_type=node_type,
            label=note.title,
            path=str(note.path),
            source_id=note.note_id if node_type == "source" else None,
            metadata={
                "tags": note.tags,
                "aliases": note.aliases,
                "frontmatter": note.frontmatter,
            },
        )
        count += 1
        for tag in note.tags:
            tag_id = f"tag:{tag}"
            self._insert_node(
                connection,
                node_id=tag_id,
                node_type="tag",
                label=tag,
                metadata={"tag": tag},
            )
            count += 1
        for section in note.sections:
            section_id = f"{note.note_id}#l{section.start_line}"
            self._insert_node(
                connection,
                node_id=section_id,
                node_type="section",
                label=section.title,
                path=str(note.path),
                source_id=note.note_id,
                metadata={
                    "start_line": section.start_line,
                    "end_line": section.end_line,
                    "level": section.level,
                },
            )
            count += 1
        return count

    def _insert_note_edges(
        self,
        connection: sqlite3.Connection,
        note: ParsedNote,
        alias_map: Dict[str, str],
    ) -> int:
        count = 0
        for tag in note.tags:
            self._insert_edge(
                connection,
                source=note.note_id,
                target=f"tag:{tag}",
                edge_type="tagged_with",
            )
            count += 1
        for link in note.wikilinks:
            target = alias_map.get(link, link)
            self._insert_edge(
                connection,
                source=note.note_id,
                target=target,
                edge_type="links_to",
                metadata={"wikilink": link},
            )
            count += 1
        for section in note.sections:
            section_id = f"{note.note_id}#l{section.start_line}"
            self._insert_edge(
                connection,
                source=note.note_id,
                target=section_id,
                edge_type="contains_section",
                metadata={"start_line": section.start_line},
            )
            count += 1
        return count


def index_vault(vault_directory: str | Path) -> Dict[str, Any]:
    return VaultIndexer(Path(vault_directory)).index()
