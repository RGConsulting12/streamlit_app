"""Session-scoped RAG pipeline using Ollama embeddings."""

from __future__ import annotations

import json
import logging
import math
import os
import sqlite3
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

import requests

log = logging.getLogger(__name__)


def _cosine_similarity(left: Sequence[float], right: Sequence[float]) -> float:
  if not left or not right or len(left) != len(right):
    return 0.0
  dot = sum(a * b for a, b in zip(left, right))
  left_norm = math.sqrt(sum(a * a for a in left))
  right_norm = math.sqrt(sum(b * b for b in right))
  if left_norm == 0 or right_norm == 0:
    return 0.0
  return dot / (left_norm * right_norm)


class RagPipeline:
  def __init__(
    self,
    vector_base_dir: str,
    embedding_model: str = "nomic-embed-text",
    ollama_base_url: str = "http://127.0.0.1:11434",
    chunk_size: int = 900,
    chunk_overlap: int = 120,
  ) -> None:
    self.vector_base_dir = Path(vector_base_dir)
    self.vector_base_dir.mkdir(parents=True, exist_ok=True)
    self.embedding_model = embedding_model
    self.ollama_base_url = ollama_base_url.rstrip("/")
    self.chunk_size = chunk_size
    self.chunk_overlap = chunk_overlap

  def _database_path(self, session_id: str) -> Path:
    return self.vector_base_dir / f"{session_id}.sqlite"

  def _connect(self, session_id: str) -> sqlite3.Connection:
    connection = sqlite3.connect(self._database_path(session_id))
    connection.execute(
      """
      CREATE TABLE IF NOT EXISTS chunks (
        id TEXT PRIMARY KEY,
        source_path TEXT,
        chunk_index INTEGER,
        content TEXT NOT NULL,
        embedding_json TEXT NOT NULL
      )
      """
    )
    return connection

  def _embed(self, text: str) -> List[float]:
    response = requests.post(
      f"{self.ollama_base_url}/api/embeddings",
      json={"model": self.embedding_model, "prompt": text},
      timeout=120,
    )
    response.raise_for_status()
    payload = response.json()
    embedding = payload.get("embedding")
    if not isinstance(embedding, list):
      raise RuntimeError("Ollama embeddings response did not include a vector.")
    return [float(value) for value in embedding]

  def _chunk_text(self, text: str) -> List[str]:
    normalized = text.strip()
    if not normalized:
      return []
    chunks: List[str] = []
    start = 0
    while start < len(normalized):
      end = min(len(normalized), start + self.chunk_size)
      chunk = normalized[start:end].strip()
      if chunk:
        chunks.append(chunk)
      if end >= len(normalized):
        break
      start = max(end - self.chunk_overlap, start + 1)
    return chunks

  def ensure_index(self, session_id: str, source_directory: str) -> Dict[str, Any]:
    source_root = Path(source_directory)
    if not source_root.exists():
      raise FileNotFoundError(f"Source directory not found: {source_root}")

    from vault_parser import extract_document_text

    connection = self._connect(session_id)
    indexed_chunks = 0
    indexed_files = 0
    try:
      connection.execute("DELETE FROM chunks")
      for path in sorted(source_root.rglob("*")):
        if not path.is_file():
          continue
        if path.suffix.lower() not in {".md", ".markdown", ".txt", ".doc", ".docx"}:
          continue
        try:
          text = extract_document_text(path)
        except Exception as exc:
          log.warning("Skipping unreadable file %s: %s", path, exc)
          continue
        chunks = self._chunk_text(text)
        if not chunks:
          continue
        indexed_files += 1
        for index, chunk in enumerate(chunks):
          embedding = self._embed(chunk)
          connection.execute(
            """
            INSERT INTO chunks (id, source_path, chunk_index, content, embedding_json)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
              str(uuid.uuid4()),
              str(path),
              index,
              chunk,
              json.dumps(embedding),
            ),
          )
          indexed_chunks += 1
      connection.commit()
    finally:
      connection.close()
    return {
      "status": "success",
      "session_id": session_id,
      "indexed_files": indexed_files,
      "indexed_chunks": indexed_chunks,
    }

  def retrieve(self, session_id: str, query: str, top_k: int = 6) -> List[str]:
    if not query.strip():
      return []
    database_path = self._database_path(session_id)
    if not database_path.exists():
      return []
    query_embedding = self._embed(query)
    connection = self._connect(session_id)
    scored: List[tuple[float, str, str]] = []
    try:
      rows = connection.execute(
        "SELECT source_path, content, embedding_json FROM chunks"
      ).fetchall()
      for source_path, content, embedding_json in rows:
        embedding = json.loads(embedding_json)
        score = _cosine_similarity(query_embedding, embedding)
        scored.append((score, str(source_path), str(content)))
    finally:
      connection.close()
    scored.sort(key=lambda item: item[0], reverse=True)
    results: List[str] = []
    for score, source_path, content in scored[: max(1, top_k)]:
      results.append(
        f"[TEMP DOC {Path(source_path).name} | score={score:.3f}]\n{content}"
      )
    return results
