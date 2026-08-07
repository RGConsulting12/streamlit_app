"""Safety checks for local tool execution."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional


@dataclass(frozen=True)
class SafetyViolation:
  severity: str
  reason: str
  suggestion: str = ""


class SafetyGuard:
  BLOCKED_TOOLS = {
    "web_search",
    "internet_search",
    "search_web",
    "browse_web",
    "browser",
    "duckduckgo",
    "google_search",
    "bing_search",
  }

  DESTRUCTIVE_PATTERNS = [
    re.compile(r"\brm\s+-rf\b", re.IGNORECASE),
    re.compile(r"\bmkfs\b", re.IGNORECASE),
    re.compile(r"\bdd\s+if=", re.IGNORECASE),
    re.compile(r"\bshutdown\b", re.IGNORECASE),
    re.compile(r"\breboot\b", re.IGNORECASE),
  ]

  SENSITIVE_PATH_FRAGMENTS = [
    "/etc/shadow",
    "/etc/passwd",
    ".ssh/id_",
    ".aws/credentials",
    ".env",
  ]

  def check_tool_call(
    self,
    tool_name: str,
    arguments: Dict[str, Any],
  ) -> Optional[SafetyViolation]:
    normalized = tool_name.strip().lower()
    if normalized in self.BLOCKED_TOOLS:
      return SafetyViolation(
        severity="blocked",
        reason=f"Tool `{tool_name}` is unavailable in the air-gapped assistant.",
        suggestion="Use local vault search, filesystem tools, or uploaded documents instead.",
      )

    serialized = " ".join(str(value) for value in arguments.values())
    for pattern in self.DESTRUCTIVE_PATTERNS:
      if pattern.search(serialized):
        return SafetyViolation(
          severity="blocked",
          reason="Potentially destructive shell command detected in tool arguments.",
          suggestion="Rephrase the request using read-only local tools.",
        )

    for key in ("path", "directory", "file_path", "target_path"):
      value = arguments.get(key)
      if not isinstance(value, str) or not value.strip():
        continue
      candidate = Path(value).expanduser()
      for fragment in self.SENSITIVE_PATH_FRAGMENTS:
        if fragment in str(candidate):
          return SafetyViolation(
            severity="blocked",
            reason=f"Access to sensitive path fragment `{fragment}` is blocked.",
          )

    if normalized == "write_file" and os.environ.get("MO_BOT_ALLOW_WRITES", "1") != "1":
      return SafetyViolation(
        severity="blocked",
        reason="File writes are disabled for this session.",
        suggestion="Set MO_BOT_ALLOW_WRITES=1 to enable controlled writes.",
      )

    if normalized in {"write_file", "append_file", "write_markdown"}:
      return SafetyViolation(
        severity="warning",
        reason="This tool will modify local files. Review the target path carefully.",
      )

    return None
