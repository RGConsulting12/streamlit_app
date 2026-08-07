"""Lightweight response verification against supplied local context."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional, Set


TOKEN_RE = re.compile(r"[a-z0-9]{3,}")


@dataclass(frozen=True)
class VerificationResult:
  score: float
  confidence_label: str
  notes: str

  def to_display(self) -> str:
    return f"{self.confidence_label} ({self.score:.0%}) — {self.notes}"


class ResponseVerifier:
  def verify(
    self,
    response: str,
    question: str,
    context: Optional[str] = None,
    *,
    rag_active: bool = False,
  ) -> VerificationResult:
    response_tokens = self._tokens(response)
    question_tokens = self._tokens(question)
    overlap = len(response_tokens & question_tokens)
    question_coverage = overlap / max(len(question_tokens), 1)

    grounding_score = 0.35
    notes: list[str] = []

    if context and context.strip():
      context_tokens = self._tokens(context)
      grounded_overlap = len(response_tokens & context_tokens)
      grounding_score = grounded_overlap / max(len(response_tokens), 1)
      notes.append("Compared answer terms against supplied local context.")
    elif rag_active:
      notes.append("Temporary document context was active during generation.")
      grounding_score = 0.55
    else:
      notes.append("No local grounding context was supplied.")

    length_bonus = min(len(response.split()) / 120.0, 0.15)
    score = min(1.0, grounding_score * 0.7 + question_coverage * 0.15 + length_bonus)

    if "i don't know" in response.lower() or "insufficient" in response.lower():
      score = max(score, 0.7)
      notes.append("Answer explicitly acknowledges uncertainty or limited sources.")

    if score >= 0.75:
      label = "High"
    elif score >= 0.5:
      label = "Moderate"
    else:
      label = "Low"
      notes.append("Consider retrieving more local sources before trusting this answer.")

    return VerificationResult(
      score=score,
      confidence_label=label,
      notes=" ".join(notes),
    )

  def _tokens(self, text: str) -> Set[str]:
    return set(TOKEN_RE.findall(text.lower()))
