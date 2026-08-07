"""Obsidian-style markdown and document parsing for the knowledge vault."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)
WIKILINK_RE = re.compile(r"\[\[([^\]|#]+)(?:#[^\]|]+)?(?:\|([^\]]+))?\]\]")
TAG_RE = re.compile(r"(?<!\w)#([a-zA-Z][\w-]*)")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.+)$", re.MULTILINE)


@dataclass
class VaultSection:
    level: int
    title: str
    start_line: int
    end_line: int
    body: str


@dataclass
class ParsedNote:
    path: Path
    note_id: str
    title: str
    frontmatter: Dict[str, Any] = field(default_factory=dict)
    tags: List[str] = field(default_factory=list)
    wikilinks: List[str] = field(default_factory=list)
    aliases: List[str] = field(default_factory=list)
    sections: List[VaultSection] = field(default_factory=list)
    body: str = ""
    note_type: str = "note"

    @property
    def searchable_text(self) -> str:
        parts = [
            self.title,
            self.note_id,
            self.body,
            " ".join(self.tags),
            " ".join(self.aliases),
            " ".join(self.wikilinks),
        ]
        for key, value in self.frontmatter.items():
            parts.append(f"{key} {value}")
        return "\n".join(parts)


def slugify_note_id(value: str) -> str:
    cleaned = value.strip().lower()
    cleaned = re.sub(r"[^\w\s-]", "", cleaned)
    cleaned = re.sub(r"[\s_]+", "-", cleaned)
    return cleaned.strip("-") or "untitled"


def parse_simple_yaml(text: str) -> Dict[str, Any]:
    data: Dict[str, Any] = {}
    for line in text.splitlines():
        if ":" not in line:
            continue
        key, raw_value = line.split(":", 1)
        key = key.strip()
        value = raw_value.strip()
        if not key:
            continue
        if value.startswith("[") and value.endswith("]"):
            inner = value[1:-1].strip()
            data[key] = [
                item.strip().strip("\"'")
                for item in inner.split(",")
                if item.strip()
            ] if inner else []
        elif value.startswith('"') and value.endswith('"'):
            data[key] = value[1:-1]
        elif value.startswith("'") and value.endswith("'"):
            data[key] = value[1:-1]
        elif value.lower() in {"true", "false"}:
            data[key] = value.lower() == "true"
        else:
            try:
                if "." in value:
                    data[key] = float(value)
                else:
                    data[key] = int(value)
            except ValueError:
                data[key] = value
    return data


def split_frontmatter(content: str) -> Tuple[Dict[str, Any], str]:
    match = FRONTMATTER_RE.match(content)
    if not match:
        return {}, content
    frontmatter = parse_simple_yaml(match.group(1))
    body = content[match.end():]
    return frontmatter, body


def extract_wikilinks(text: str) -> List[str]:
    links: List[str] = []
    for target, _alias in WIKILINK_RE.findall(text):
        note_id = slugify_note_id(target)
        if note_id and note_id not in links:
            links.append(note_id)
    return links


def extract_tags(text: str, frontmatter: Dict[str, Any]) -> List[str]:
    tags = set(extract_wikilink_tags(text))
    fm_tags = frontmatter.get("tags", [])
    if isinstance(fm_tags, str):
        fm_tags = [fm_tags]
    if isinstance(fm_tags, list):
        for tag in fm_tags:
            if isinstance(tag, str) and tag.strip():
                tags.add(tag.strip().lstrip("#"))
    for match in TAG_RE.findall(text):
        tags.add(match)
    return sorted(tags)


def extract_wikilink_tags(text: str) -> List[str]:
    tag_links = re.findall(r"\[\[[^\]|#]+#([^\]|]+)", text)
    return [slugify_note_id(tag) for tag in tag_links if tag.strip()]


def extract_sections(body: str) -> List[VaultSection]:
    lines = body.splitlines()
    headings: List[Tuple[int, int, str]] = []
    for index, line in enumerate(lines, start=1):
        match = HEADING_RE.match(line)
        if match:
            headings.append((len(match.group(1)), index, match.group(2).strip()))

    sections: List[VaultSection] = []
    for idx, (level, start_line, title) in enumerate(headings):
        end_line = len(lines)
        for next_level, next_start, _ in headings[idx + 1:]:
            if next_start > start_line:
                end_line = next_start - 1
                break
        section_body = "\n".join(lines[start_line:end_line]).strip()
        sections.append(
            VaultSection(
                level=level,
                title=title,
                start_line=start_line,
                end_line=end_line,
                body=section_body,
            )
        )
    return sections


def infer_note_type(frontmatter: Dict[str, Any], path: Path) -> str:
    for key in ("type", "note_type", "kind"):
        value = frontmatter.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip().lower()
    parent = path.parent.name.lower()
    if parent == "jira":
        return "jira"
    if parent == "confluence":
        return "source"
    if parent == "architecture":
        return "architecture"
    if parent == "applications":
        return "application"
    if parent in {"processes", "procedures", "policies"}:
        return parent.rstrip("s") if parent.endswith("es") else parent.rstrip("s")
    if parent in {"00-sources", "sources", "docs"}:
        return "source"
    return "note"


def parse_markdown_note(path: Path, content: Optional[str] = None) -> ParsedNote:
    raw = content if content is not None else path.read_text(encoding="utf-8", errors="replace")
    frontmatter, body = split_frontmatter(raw)
    note_id = slugify_note_id(str(frontmatter.get("id") or path.stem))
    title = str(frontmatter.get("title") or "").strip()
    if not title:
        heading = HEADING_RE.search(body)
        title = heading.group(2).strip() if heading else path.stem.replace("-", " ").title()
    aliases = frontmatter.get("aliases", [])
    if isinstance(aliases, str):
        aliases = [aliases]
    return ParsedNote(
        path=path,
        note_id=note_id,
        title=title,
        frontmatter=frontmatter,
        tags=extract_tags(body, frontmatter),
        wikilinks=extract_wikilinks(body),
        aliases=[str(item) for item in aliases if str(item).strip()],
        sections=extract_sections(body),
        body=body.strip(),
        note_type=infer_note_type(frontmatter, path),
    )


def extract_document_text(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in {".md", ".markdown", ".txt"}:
        return path.read_text(encoding="utf-8", errors="replace")
    if suffix == ".docx":
        try:
            import docx
        except ImportError as exc:
            raise RuntimeError("python-docx is required for .docx files") from exc
        document = docx.Document(str(path))
        return "\n".join(paragraph.text for paragraph in document.paragraphs if paragraph.text.strip())
    if suffix == ".doc":
        return _extract_legacy_doc_text(path)
    raise ValueError(f"Unsupported document type: {suffix}")


def _extract_legacy_doc_text(path: Path) -> str:
    import shutil
    import subprocess

    for command in (["antiword", str(path)], ["catdoc", str(path)]):
        if shutil.which(command[0]):
            result = subprocess.run(command, capture_output=True, text=True, check=False)
            if result.returncode == 0 and result.stdout.strip():
                return result.stdout
    raise RuntimeError(
        "Legacy .doc files require `antiword` or `catdoc` on PATH, "
        "or convert the file to .docx/.md first."
    )


def document_to_markdown(path: Path, title: Optional[str] = None) -> str:
    text = extract_document_text(path).strip()
    note_title = title or path.stem.replace("-", " ").replace("_", " ").title()
    frontmatter = {
        "title": note_title,
        "source_file": path.name,
        "type": "source",
        "imported": True,
    }
    lines = ["---"]
    for key, value in frontmatter.items():
        lines.append(f'{key}: "{value}"' if isinstance(value, str) else f"{key}: {value}")
    lines.extend(["---", "", f"# {note_title}", "", text, ""])
    return "\n".join(lines)
