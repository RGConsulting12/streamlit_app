"""Persistent user preference memory for the air-gapped assistant."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List


class MemoryStore:
  def __init__(self, store_path: str | Path | None = None) -> None:
    default_path = Path(__file__).resolve().parent / "data" / "preferences.json"
    self.store_path = Path(
      store_path or os.environ.get("MO_BOT_MEMORY_PATH", str(default_path))
    )
    self.store_path.parent.mkdir(parents=True, exist_ok=True)
    self._data = self._load()

  @property
  def preferences(self) -> Dict[str, str]:
    prefs = self._data.get("preferences", {})
    return {str(key): str(value) for key, value in prefs.items()}

  def _load(self) -> Dict[str, Any]:
    if not self.store_path.exists():
      return {"preferences": {}, "conversation_summaries": []}
    try:
      data = json.loads(self.store_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
      return {"preferences": {}, "conversation_summaries": []}
    if not isinstance(data, dict):
      return {"preferences": {}, "conversation_summaries": []}
    data.setdefault("preferences", {})
    data.setdefault("conversation_summaries", [])
    return data

  def _save(self) -> None:
    self.store_path.write_text(
      json.dumps(self._data, indent=2, ensure_ascii=False),
      encoding="utf-8",
    )

  def set_preference(self, key: str, value: str) -> None:
    self._data.setdefault("preferences", {})[key.strip()] = value
    self._save()

  def get_preference(self, key: str, default: str = "") -> str:
    return self.preferences.get(key, default)

  def get_memory_context(self, query: str = "") -> str:
    prefs = self.preferences
    if not prefs:
      return ""
    lines = [f"- {key}: {value}" for key, value in sorted(prefs.items())]
    if query.strip():
      query_lower = query.lower()
      filtered = [
        line
        for line in lines
        if query_lower in line.lower()
      ]
      if filtered:
        lines = filtered
    return "Saved user preferences:\n" + "\n".join(lines)

  def save_conversation_summary(self, summary: str, message_count: int) -> None:
    summaries: List[Dict[str, Any]] = self._data.setdefault("conversation_summaries", [])
    summaries.append(
      {
        "summary": summary,
        "message_count": message_count,
        "saved_at": datetime.now(timezone.utc).isoformat(),
      }
    )
    self._data["conversation_summaries"] = summaries[-20:]
    self._save()

  def stats(self) -> Dict[str, int]:
    return {
      "preferences": len(self.preferences),
      "conversation_summaries": len(self._data.get("conversation_summaries", [])),
    }
