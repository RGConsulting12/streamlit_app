"""

Local MCP-style tool registry for the air-gapped mo_bot assistant.



The registry provides:



- Filesystem discovery, reading, and controlled writing

- System, date/time, math, and text utilities

- User-preference memory

- Read-only knowledge-vault and graph retrieval

- Controlled submission of knowledge candidates for operator review



No internet-search tool is registered or implemented.

"""



from __future__ import annotations



import datetime

import fnmatch

import json

import logging

import math

import os

import platform

import re

import sqlite3

import tempfile

import uuid

from pathlib import Path

from typing import Any, Callable, Dict, List, Optional





log = logging.getLogger(__name__)





# ---------------------------------------------------------------------------

# Filesystem safety

# ---------------------------------------------------------------------------



_DEFAULT_ALLOWED_ROOTS = os.environ.get(

    "MO_BOT_ALLOWED_ROOTS",

    str(Path.cwd()),

)





def _get_allowed_roots() -> List[Path]:

    """Return normalized filesystem roots available to local tools."""



    roots: List[Path] = []



    for raw_root in _DEFAULT_ALLOWED_ROOTS.split(","):

        raw_root = raw_root.strip()



        if not raw_root:

            continue



        roots.append(

            Path(raw_root)

            .expanduser()

            .resolve()

        )



    if not roots:

        roots.append(

            Path.cwd().resolve()

        )



    return roots





def _resolve_allowed_path(

    path: str,

    *,

    must_exist: bool = False,

) -> Path:

    """

    Resolve a path and ensure it is within an approved root.



    This blocks path traversal and prevents tool access outside the

    configured local project directories.

    """



    candidate = Path(

        path

    ).expanduser()



    if not candidate.is_absolute():

        candidate = (

            Path.cwd() / candidate

        )



    candidate = candidate.resolve(

        strict=False

    )



    allowed_roots = _get_allowed_roots()



    permitted = any(

        candidate == root

        or root in candidate.parents

        for root in allowed_roots

    )



    if not permitted:

        allowed_text = ", ".join(

            str(root)

            for root in allowed_roots

        )



        raise PermissionError(

            "Path is outside approved filesystem roots: "

            f"{candidate}. Approved roots: {allowed_text}"

        )



    if must_exist and not candidate.exists():

        raise FileNotFoundError(

            f"Path not found: {candidate}"

        )



    return candidate





def _is_probably_text_file(

    path: Path,

    sample_size: int = 8192,

) -> bool:

    """Avoid attempting to read binary files as UTF-8 text."""



    try:

        with path.open("rb") as file_handle:

            sample = file_handle.read(

                sample_size

            )

    except OSError:

        return False



    return b"\x00" not in sample





def _format_file_size(

    size: int,

) -> str:

    if size < 1024:

        return f"{size} B"



    if size < 1024 * 1024:

        return f"{size / 1024:.1f} KB"



    if size < 1024 * 1024 * 1024:

        return (

            f"{size / (1024 * 1024):.1f} MB"

        )



    return (

        f"{size / (1024 * 1024 * 1024):.1f} GB"

    )





def _atomic_write_text(

    path: Path,

    content: str,

    *,

    encoding: str = "utf-8",

) -> None:

    """Write through a temporary file and atomically replace."""



    path.parent.mkdir(

        parents=True,

        exist_ok=True,

    )



    file_descriptor, temporary_name = (

        tempfile.mkstemp(

            prefix=f".{path.name}.",

            suffix=".tmp",

            dir=str(path.parent),

            text=True,

        )

    )



    try:

        with os.fdopen(

            file_descriptor,

            "w",

            encoding=encoding,

            newline="",

        ) as temporary_file:

            temporary_file.write(content)

            temporary_file.flush()

            os.fsync(

                temporary_file.fileno()

            )



        os.replace(

            temporary_name,

            path,

        )



    except Exception:

        try:

            os.unlink(

                temporary_name

            )

        except OSError:

            pass



        raise





def _json_result(

    value: Any,

) -> str:

    return json.dumps(

        value,

        indent=2,

        ensure_ascii=False,

        default=str,

    )





# ---------------------------------------------------------------------------

# Tool models

# ---------------------------------------------------------------------------



class Tool:

    __slots__ = (

        "name",

        "description",

        "parameters",

        "fn",

        "category",

    )



    def __init__(

        self,

        name: str,

        description: str,

        parameters: Dict[str, Any],

        fn: Callable[..., Any],

        category: str = "general",

    ) -> None:

        self.name = name

        self.description = description

        self.parameters = parameters

        self.fn = fn

        self.category = category



    def execute(

        self,

        **kwargs: Any,

    ) -> Dict[str, Any]:

        """Validate arguments and execute the tool."""



        try:

            allowed_names = set(

                self.parameters.keys()

            )



            removed_arguments = {

                name: value

                for name, value in kwargs.items()

                if name not in allowed_names

            }



            validated_arguments = {

                name: value

                for name, value in kwargs.items()

                if name in allowed_names

            }



            if removed_arguments:

                log.warning(

                    "Removed unsupported arguments for %s: %s",

                    self.name,

                    removed_arguments,

                )



            missing_required: List[str] = []



            for (

                parameter_name,

                parameter_schema,

            ) in self.parameters.items():

                if (

                    parameter_name

                    in validated_arguments

                ):

                    continue



                if "default" in parameter_schema:

                    validated_arguments[

                        parameter_name

                    ] = parameter_schema[

                        "default"

                    ]

                else:

                    missing_required.append(

                        parameter_name

                    )



            if missing_required:

                return {

                    "status": "error",

                    "tool": self.name,

                    "error": (

                        "Missing required argument(s): "

                        + ", ".join(

                            missing_required

                        )

                    ),

                    "allowed_arguments": sorted(

                        allowed_names

                    ),

                }



            result = self.fn(

                **validated_arguments

            )



            return {

                "status": "success",

                "tool": self.name,

                "arguments": (

                    validated_arguments

                ),

                "removed_arguments": (

                    removed_arguments

                ),

                "result": result,

            }



        except Exception as exc:

            log.exception(

                "Tool %s failed",

                self.name,

            )



            return {

                "status": "error",

                "tool": self.name,

                "error": (

                    f"{type(exc).__name__}: {exc}"

                ),

                "allowed_arguments": sorted(

                    self.parameters.keys()

                ),

            }



    def to_schema(

        self,

    ) -> Dict[str, Any]:

        return {

            "name": self.name,

            "description": self.description,

            "parameters": self.parameters,

            "category": self.category,

        }





class ToolRegistry:

    def __init__(self) -> None:

        self._tools: Dict[str, Tool] = {}



        self._register_builtins()



    def register(

        self,

        tool: Tool,

    ) -> None:

        self._tools[tool.name] = tool



    def get(

        self,

        name: str,

    ) -> Optional[Tool]:

        return self._tools.get(name)



    def list_tools(

        self,

    ) -> List[Dict[str, Any]]:

        return [

            tool.to_schema()

            for tool in self._tools.values()

        ]



    def list_names(

        self,

    ) -> List[str]:

        return list(

            self._tools.keys()

        )



    def categories(

        self,

    ) -> Dict[str, List[str]]:

        result: Dict[str, List[str]] = {}



        for tool in self._tools.values():

            result.setdefault(

                tool.category,

                [],

            ).append(

                tool.name

            )



        return result



    def execute(

        self,

        name: str,

        **kwargs: Any,

    ) -> Dict[str, Any]:

        tool = self._tools.get(name)



        if tool is None:

            return {

                "status": "error",

                "tool": name,

                "error": (

                    f"Unknown tool: {name}"

                ),

            }



        return tool.execute(

            **kwargs

        )



    def get_tools_prompt_block(

        self,

        enabled_tools: Optional[

            List[str]

        ] = None,

    ) -> str:

        tools = list(

            self._tools.values()

        )



        if enabled_tools is not None:

            tools = [

                tool

                for tool in tools

                if tool.name in enabled_tools

            ]



        if not tools:

            return ""



        lines = [

            (

                "This assistant operates in a fully "

                "air-gapped environment."

            ),

            (

                "Internet access and web search are "

                "not available."

            ),

            (

                "Use only the local tools and local "

                "knowledge sources listed below."

            ),

            "",

            (

                "To request a tool, respond with "

                "exactly one JSON tool-call block:"

            ),

            "",

            "```tool_call",

            (

                '{"tool": "<tool_name>", '

                '"arguments": {<args>}}'

            ),

            "```",

            "",

        ]



        for tool in tools:

            lines.append(

                f"**{tool.name}**: "

                f"{tool.description}"

            )



            if not tool.parameters:

                lines.append(

                    "  (no parameters)"

                )

                lines.append("")

                continue



            for (

                parameter_name,

                details,

            ) in tool.parameters.items():

                parameter_type = details.get(

                    "type",

                    "string",

                )



                description = details.get(

                    "description",

                    "",

                )



                if "default" in details:

                    requirement = (

                        "optional; default="

                        f"{details['default']!r}"

                    )

                else:

                    requirement = "required"



                enum_values = details.get(

                    "enum"

                )



                enum_text = (

                    f"; allowed={enum_values}"

                    if enum_values

                    else ""

                )



                lines.append(

                    f"  - {parameter_name} "

                    f"({parameter_type}; "

                    f"{requirement}{enum_text}): "

                    f"{description}"

                )



            lines.append("")



        lines.extend([

            "TOOL EXECUTION RULES:",

            (

                "- The surrounding application "

                "executes tool calls."

            ),

            (

                "- Use only exact tool names and "

                "documented arguments."

            ),

            (

                "- Do not invent internet or web "

                "search capabilities."

            ),

            (

                "- Knowledge-vault content is local "

                "and source controlled."

            ),

            (

                "- submit_knowledge_candidate adds "

                "only a pending review item."

            ),

            (

                "- It does not modify the approved "

                "graph or authoritative notes."

            ),

            (

                "- Return a normal response only "

                "after the task is complete."

            ),

        ])



        return "\n".join(lines)



    def _register_builtins(

        self,

    ) -> None:

        # Filesystem tools

        self.register(

            Tool(

                name="find_files",

                description=(

                    "Recursively find files or "

                    "directories by glob pattern "

                    "within an approved local root."

                ),

                parameters={

                    "path": {

                        "type": "string",

                        "description": (

                            "Root directory to search"

                        ),

                        "default": ".",

                    },

                    "pattern": {

                        "type": "string",

                        "description": (

                            "Filename glob such as "

                            "'*.md' or 'README*'"

                        ),

                        "default": "*",

                    },

                    "entry_type": {

                        "type": "string",

                        "description": (

                            "Return file, directory, "

                            "or any"

                        ),

                        "default": "file",

                        "enum": [

                            "file",

                            "directory",

                            "any",

                        ],

                    },

                    "max_depth": {

                        "type": "integer",

                        "description": (

                            "Maximum recursive depth"

                        ),

                        "default": 10,

                    },

                    "max_results": {

                        "type": "integer",

                        "description": (

                            "Maximum number of results"

                        ),

                        "default": 100,

                    },

                    "include_hidden": {

                        "type": "boolean",

                        "description": (

                            "Include hidden entries"

                        ),

                        "default": False,

                    },

                },

                fn=_tool_find_files,

                category="filesystem",

            )

        )



        self.register(

            Tool(

                name="search_file_contents",

                description=(

                    "Search text inside local files "

                    "and return matching lines."

                ),

                parameters={

                    "path": {

                        "type": "string",

                        "description": (

                            "Directory or file to search"

                        ),

                    },

                    "query": {

                        "type": "string",

                        "description": (

                            "Text or regular expression"

                        ),

                    },

                    "file_pattern": {

                        "type": "string",

                        "description": (

                            "Filename glob filter"

                        ),

                        "default": "*",

                    },

                    "use_regex": {

                        "type": "boolean",

                        "description": (

                            "Interpret query as regex"

                        ),

                        "default": False,

                    },

                    "case_sensitive": {

                        "type": "boolean",

                        "description": (

                            "Use case-sensitive search"

                        ),

                        "default": False,

                    },

                    "max_results": {

                        "type": "integer",

                        "description": (

                            "Maximum matching lines"

                        ),

                        "default": 100,

                    },

                    "max_file_size": {

                        "type": "integer",

                        "description": (

                            "Skip files larger than "

                            "this number of bytes"

                        ),

                        "default": 2_000_000,

                    },

                },

                fn=_tool_search_file_contents,

                category="filesystem",

            )

        )



        self.register(

            Tool(

                name="read_file_range",

                description=(

                    "Read a selected line range "

                    "from a local UTF-8 file."

                ),

                parameters={

                    "path": {

                        "type": "string",

                        "description": "File path",

                    },

                    "start_line": {

                        "type": "integer",

                        "description": (

                            "First line, 1-based"

                        ),

                        "default": 1,

                    },

                    "end_line": {

                        "type": "integer",

                        "description": (

                            "Last line, inclusive"

                        ),

                        "default": 200,

                    },

                    "include_line_numbers": {

                        "type": "boolean",

                        "description": (

                            "Prefix lines with numbers"

                        ),

                        "default": True,

                    },

                },

                fn=_tool_read_file_range,

                category="filesystem",

            )

        )



        self.register(

            Tool(

                name="read_file",

                description=(

                    "Read the beginning of a local "

                    "UTF-8 text file."

                ),

                parameters={

                    "path": {

                        "type": "string",

                        "description": "File path",

                    },

                    "max_lines": {

                        "type": "integer",

                        "description": (

                            "Maximum lines to return"

                        ),

                        "default": 100,

                    },

                },

                fn=_tool_read_file,

                category="filesystem",

            )

        )



        self.register(

            Tool(

                name="list_directory",

                description=(

                    "List immediate entries in a "

                    "local directory."

                ),

                parameters={

                    "path": {

                        "type": "string",

                        "description": (

                            "Directory to list"

                        ),

                        "default": ".",

                    },

                },

                fn=_tool_list_directory,

                category="filesystem",

            )

        )



        self.register(

            Tool(

                name="write_file",

                description=(

                    "Create or replace a local UTF-8 "

                    "text file."

                ),

                parameters={

                    "path": {

                        "type": "string",

                        "description": (

                            "Destination file"

                        ),

                    },

                    "content": {

                        "type": "string",

                        "description": (

                            "Complete file contents"

                        ),

                    },

                    "overwrite": {

                        "type": "boolean",

                        "description": (

                            "Replace existing file"

                        ),

                        "default": False,

                    },

                    "create_parents": {

                        "type": "boolean",

                        "description": (

                            "Create missing directories"

                        ),

                        "default": True,

                    },

                },

                fn=_tool_write_file,

                category="filesystem",

            )

        )



        self.register(

            Tool(

                name="append_file",

                description=(

                    "Append UTF-8 text to a local file."

                ),

                parameters={

                    "path": {

                        "type": "string",

                        "description": (

                            "Destination file"

                        ),

                    },

                    "content": {

                        "type": "string",

                        "description": (

                            "Text to append"

                        ),

                    },

                    "ensure_newline": {

                        "type": "boolean",

                        "description": (

                            "Insert separating newline"

                        ),

                        "default": True,

                    },

                    "create_parents": {

                        "type": "boolean",

                        "description": (

                            "Create missing directories"

                        ),

                        "default": True,

                    },

                },

                fn=_tool_append_file,

                category="filesystem",

            )

        )



        self.register(

            Tool(

                name="write_markdown",

                description=(

                    "Create or replace a Markdown "

                    "file with optional front matter."

                ),

                parameters={

                    "path": {

                        "type": "string",

                        "description": (

                            "Markdown destination"

                        ),

                    },

                    "content": {

                        "type": "string",

                        "description": (

                            "Markdown body"

                        ),

                    },

                    "title": {

                        "type": "string",

                        "description": (

                            "Optional level-one title"

                        ),

                        "default": "",

                    },

                    "front_matter": {

                        "type": "object",

                        "description": (

                            "Optional metadata object"

                        ),

                        "default": {},

                    },

                    "overwrite": {

                        "type": "boolean",

                        "description": (

                            "Replace existing file"

                        ),

                        "default": False,

                    },

                },

                fn=_tool_write_markdown,

                category="filesystem",

            )

        )



        self.register(

            Tool(

                name="get_file_info",

                description=(

                    "Return local file or directory "

                    "metadata."

                ),

                parameters={

                    "path": {

                        "type": "string",

                        "description": (

                            "File or directory path"

                        ),

                    },

                },

                fn=_tool_get_file_info,

                category="filesystem",

            )

        )



        # Utility tools

        self.register(

            Tool(

                name="get_current_time",

                description=(

                    "Return the current local and "

                    "UTC date and time."

                ),

                parameters={},

                fn=_tool_get_current_time,

                category="datetime",

            )

        )



        self.register(

            Tool(

                name="calculate",

                description=(

                    "Evaluate a local mathematical "

                    "expression."

                ),

                parameters={

                    "expression": {

                        "type": "string",

                        "description": (

                            "Expression such as "

                            "'sqrt(144)'"

                        ),

                    },

                },

                fn=_tool_calculate,

                category="math",

            )

        )



        self.register(

            Tool(

                name="get_system_info",

                description=(

                    "Return local operating-system "

                    "and Python information."

                ),

                parameters={},

                fn=_tool_get_system_info,

                category="system",

            )

        )



        self.register(

            Tool(

                name="word_count",

                description=(

                    "Count words, characters, and "

                    "lines in supplied text."

                ),

                parameters={

                    "text": {

                        "type": "string",

                        "description": (

                            "Text to analyze"

                        ),

                    },

                },

                fn=_tool_word_count,

                category="text",

            )

        )



        # Narrow preference memory

        self.register(

            Tool(

                name="remember_preference",

                description=(

                    "Save a user preference or stable "

                    "configuration value. Do not use "

                    "for document-derived knowledge."

                ),

                parameters={

                    "key": {

                        "type": "string",

                        "description": (

                            "Preference label"

                        ),

                    },

                    "value": {

                        "type": "string",

                        "description": (

                            "Preference value"

                        ),

                    },

                },

                fn=_tool_remember_preference,

                category="memory",

            )

        )



        self.register(

            Tool(

                name="recall_preferences",

                description=(

                    "Search saved user preferences "

                    "and configuration values."

                ),

                parameters={

                    "query": {

                        "type": "string",

                        "description": (

                            "Preference search text"

                        ),

                        "default": "",

                    },

                },

                fn=_tool_recall_preferences,

                category="memory",

            )

        )



        # Knowledge-vault tools

        self.register(

            Tool(

                name="search_knowledge",

                description=(

                    "Search local knowledge-vault "

                    "nodes and source-note contents."

                ),

                parameters={

                    "query": {

                        "type": "string",

                        "description": (

                            "Knowledge search question "

                            "or terms"

                        ),

                    },

                    "vault_directory": {

                        "type": "string",

                        "description": (

                            "Knowledge-vault directory"

                        ),

                        "default": (

                            "knowledge_vault"

                        ),

                    },

                    "top_k": {

                        "type": "integer",

                        "description": (

                            "Maximum results"

                        ),

                        "default": 8,

                    },

                },

                fn=_tool_search_knowledge,

                category="knowledge",

            )

        )



        self.register(

            Tool(

                name="get_knowledge_node",

                description=(

                    "Retrieve one graph node by exact "

                    "node identifier."

                ),

                parameters={

                    "node_id": {

                        "type": "string",

                        "description": (

                            "Exact graph node ID"

                        ),

                    },

                    "vault_directory": {

                        "type": "string",

                        "description": (

                            "Knowledge-vault directory"

                        ),

                        "default": (

                            "knowledge_vault"

                        ),

                    },

                },

                fn=_tool_get_knowledge_node,

                category="knowledge",

            )

        )



        self.register(

            Tool(

                name="get_node_relationships",

                description=(

                    "Return incoming and outgoing "

                    "relationships for a graph node."

                ),

                parameters={

                    "node_id": {

                        "type": "string",

                        "description": (

                            "Exact graph node ID"

                        ),

                    },

                    "vault_directory": {

                        "type": "string",

                        "description": (

                            "Knowledge-vault directory"

                        ),

                        "default": (

                            "knowledge_vault"

                        ),

                    },

                    "direction": {

                        "type": "string",

                        "description": (

                            "outgoing, incoming, or both"

                        ),

                        "default": "both",

                        "enum": [

                            "outgoing",

                            "incoming",

                            "both",

                        ],

                    },

                    "max_results": {

                        "type": "integer",

                        "description": (

                            "Maximum relationships"

                        ),

                        "default": 50,

                    },

                },

                fn=_tool_get_node_relationships,

                category="knowledge",

            )

        )



        self.register(

            Tool(

                name="find_related_sources",

                description=(

                    "Find source-document nodes "

                    "connected to a graph node."

                ),

                parameters={

                    "node_id": {

                        "type": "string",

                        "description": (

                            "Graph node ID"

                        ),

                    },

                    "vault_directory": {

                        "type": "string",

                        "description": (

                            "Knowledge-vault directory"

                        ),

                        "default": (

                            "knowledge_vault"

                        ),

                    },

                    "max_depth": {

                        "type": "integer",

                        "description": (

                            "Maximum graph traversal "

                            "depth"

                        ),

                        "default": 2,

                    },

                    "max_results": {

                        "type": "integer",

                        "description": (

                            "Maximum source nodes"

                        ),

                        "default": 20,

                    },

                },

                fn=_tool_find_related_sources,

                category="knowledge",

            )

        )



        self.register(

            Tool(

                name="read_source_passage",

                description=(

                    "Read an exact line range from a "

                    "source note in the knowledge vault."

                ),

                parameters={

                    "source_id": {

                        "type": "string",

                        "description": (

                            "Exact source node ID"

                        ),

                    },

                    "start_line": {

                        "type": "integer",

                        "description": (

                            "First source-note line"

                        ),

                        "default": 1,

                    },

                    "end_line": {

                        "type": "integer",

                        "description": (

                            "Last source-note line"

                        ),

                        "default": 200,

                    },

                    "vault_directory": {

                        "type": "string",

                        "description": (

                            "Knowledge-vault directory"

                        ),

                        "default": (

                            "knowledge_vault"

                        ),

                    },

                },

                fn=_tool_read_source_passage,

                category="knowledge",

            )

        )



        self.register(

            Tool(

                name="get_review_queue",

                description=(

                    "Read pending knowledge-review "

                    "items from the local vault."

                ),

                parameters={

                    "vault_directory": {

                        "type": "string",

                        "description": (

                            "Knowledge-vault directory"

                        ),

                        "default": (

                            "knowledge_vault"

                        ),

                    },

                    "status": {

                        "type": "string",

                        "description": (

                            "Optional status filter"

                        ),

                        "default": "pending",

                    },

                    "max_results": {

                        "type": "integer",

                        "description": (

                            "Maximum queue entries"

                        ),

                        "default": 50,

                    },

                },

                fn=_tool_get_review_queue,

                category="knowledge",

            )

        )



        self.register(

            Tool(

                name="submit_knowledge_candidate",

                description=(

                    "Submit agent-derived knowledge "

                    "to the operator review queue. "

                    "Does not modify the approved graph."

                ),

                parameters={

                    "candidate_type": {

                        "type": "string",

                        "description": (

                            "Candidate type such as "

                            "enhancement, capability, "

                            "risk, relationship, or skill"

                        ),

                    },

                    "label": {

                        "type": "string",

                        "description": (

                            "Short candidate label"

                        ),

                    },

                    "statement": {

                        "type": "string",

                        "description": (

                            "Complete candidate statement"

                        ),

                    },

                    "source_ids": {

                        "type": "array",

                        "description": (

                            "Supporting source-node IDs"

                        ),

                        "default": [],

                    },

                    "source_evidence": {

                        "type": "array",

                        "description": (

                            "Supporting source ranges "

                            "or evidence descriptions"

                        ),

                        "default": [],

                    },

                    "confidence": {

                        "type": "number",

                        "description": (

                            "Confidence from 0.0 to 1.0"

                        ),

                        "default": 0.5,

                    },

                    "origin": {

                        "type": "string",

                        "description": (

                            "Candidate origin"

                        ),

                        "default": (

                            "agent-generated"

                        ),

                    },

                    "vault_directory": {

                        "type": "string",

                        "description": (

                            "Knowledge-vault directory"

                        ),

                        "default": (

                            "knowledge_vault"

                        ),

                    },

                },

                fn=_tool_submit_knowledge_candidate,

                category="knowledge",

            )

        )



        self.register(

            Tool(

                name="map_ticket_connections",

                description=(

                    "Map how a Jira ticket connects to other tickets, "

                    "components, requirements, and verifications."

                ),

                parameters={

                    "ticket_id": {

                        "type": "string",

                        "description": "Ticket key, note id, or wikilink slug",

                    },

                    "vault_directory": {

                        "type": "string",

                        "default": "knowledge_vault",

                    },

                    "max_depth": {

                        "type": "integer",

                        "default": 2,

                    },

                },

                fn=_tool_map_ticket_connections,

                category="knowledge",

            )

        )



        self.register(

            Tool(

                name="list_requirements",

                description=(

                    "List extracted requirements from the vault with "

                    "source ticket and requirement type."

                ),

                parameters={

                    "vault_directory": {

                        "type": "string",

                        "default": "knowledge_vault",

                    },

                    "ticket_id": {

                        "type": "string",

                        "description": "Optional ticket filter",

                        "default": "",

                    },

                    "requirement_type": {

                        "type": "string",

                        "description": "Optional type filter",

                        "default": "",

                    },

                    "limit": {

                        "type": "integer",

                        "default": 200,

                    },

                },

                fn=_tool_list_requirements,

                category="knowledge",

            )

        )



        self.register(

            Tool(

                name="trace_requirement",

                description=(

                    "Trace one requirement across linked tickets, "

                    "verifications, and coverage status."

                ),

                parameters={

                    "requirement_id": {

                        "type": "string",

                        "description": "Requirement id such as FR-1 or R1",

                    },

                    "vault_directory": {

                        "type": "string",

                        "default": "knowledge_vault",

                    },

                },

                fn=_tool_trace_requirement,

                category="knowledge",

            )

        )



        self.register(

            Tool(

                name="analyze_requirement_coverage",

                description=(

                    "Analyze whether requirements appear met based on "

                    "linked tickets, verification artifacts, and evidence."

                ),

                parameters={

                    "vault_directory": {

                        "type": "string",

                        "default": "knowledge_vault",

                    },

                },

                fn=_tool_analyze_requirement_coverage,

                category="knowledge",

            )

        )



        self.register(

            Tool(

                name="rebuild_traceability_index",

                description=(

                    "Rebuild requirement, verification, and ticket-link "

                    "indexes for the vault."

                ),

                parameters={

                    "vault_directory": {

                        "type": "string",

                        "default": "knowledge_vault",

                    },

                },

                fn=_tool_rebuild_traceability_index,

                category="knowledge",

            )

        )





# ---------------------------------------------------------------------------

# Generic utility tool implementations

# ---------------------------------------------------------------------------



def _tool_get_current_time() -> str:

    local_now = datetime.datetime.now()

    utc_now = datetime.datetime.now(

        datetime.timezone.utc

    )



    return _json_result({

        "local": local_now.isoformat(),

        "utc": utc_now.isoformat(),

        "timezone": str(

            local_now.astimezone().tzinfo

        ),

    })





def _tool_calculate(

    expression: str,

) -> str:

    safe_namespace: Dict[str, Any] = {

        "sqrt": math.sqrt,

        "sin": math.sin,

        "cos": math.cos,

        "tan": math.tan,

        "log": math.log,

        "log10": math.log10,

        "log2": math.log2,

        "pi": math.pi,

        "e": math.e,

        "abs": abs,

        "round": round,

        "pow": pow,

        "min": min,

        "max": max,

        "floor": math.floor,

        "ceil": math.ceil,

    }



    result = eval(

        expression,

        {"__builtins__": {}},

        safe_namespace,

    )



    return str(result)





def _tool_get_system_info() -> str:

    return _json_result({

        "os": platform.system(),

        "os_version": platform.version(),

        "architecture": platform.machine(),

        "python_version": (

            platform.python_version()

        ),

        "hostname": platform.node(),

        "processor": (

            platform.processor()

            or "unknown"

        ),

    })





def _tool_word_count(

    text: str,

) -> str:

    return _json_result({

        "characters": len(text),

        "words": len(text.split()),

        "lines": len(

            text.splitlines()

        ),

    })





# ---------------------------------------------------------------------------

# Filesystem tool implementations

# ---------------------------------------------------------------------------



def _tool_find_files(

    path: str = ".",

    pattern: str = "*",

    entry_type: str = "file",

    max_depth: int = 10,

    max_results: int = 100,

    include_hidden: bool = False,

) -> str:

    root = _resolve_allowed_path(

        path,

        must_exist=True,

    )



    if not root.is_dir():

        raise NotADirectoryError(

            f"Not a directory: {root}"

        )



    if entry_type not in {

        "file",

        "directory",

        "any",

    }:

        raise ValueError(

            "entry_type must be file, "

            "directory, or any"

        )



    max_depth = max(

        0,

        min(max_depth, 100),

    )



    max_results = max(

        1,

        min(max_results, 1000),

    )



    matches: List[

        Dict[str, Any]

    ] = []



    for (

        current_root,

        directory_names,

        file_names,

    ) in os.walk(root):

        current_path = Path(

            current_root

        )



        relative_root = (

            current_path.relative_to(root)

        )



        depth = len(

            relative_root.parts

        )



        if not include_hidden:

            directory_names[:] = [

                name

                for name in directory_names

                if not name.startswith(".")

            ]



        if depth >= max_depth:

            directory_names[:] = []



        candidates: List[str] = []



        if entry_type in {

            "directory",

            "any",

        }:

            candidates.extend(

                directory_names

            )



        if entry_type in {

            "file",

            "any",

        }:

            candidates.extend(

                file_names

            )



        for name in candidates:

            if (

                not include_hidden

                and name.startswith(".")

            ):

                continue



            if not fnmatch.fnmatch(

                name.lower(),

                pattern.lower(),

            ):

                continue



            candidate = (

                current_path / name

            )



            try:

                stat = candidate.stat()

            except OSError:

                continue



            matches.append({

                "path": str(candidate),

                "relative_path": str(

                    candidate.relative_to(

                        root

                    )

                ),

                "name": name,

                "type": (

                    "directory"

                    if candidate.is_dir()

                    else "file"

                ),

                "size_bytes": (

                    stat.st_size

                    if candidate.is_file()

                    else None

                ),

                "size": (

                    _format_file_size(

                        stat.st_size

                    )

                    if candidate.is_file()

                    else None

                ),

            })



            if len(matches) >= max_results:

                break



        if len(matches) >= max_results:

            break



    return _json_result({

        "root": str(root),

        "pattern": pattern,

        "entry_type": entry_type,

        "count": len(matches),

        "limit_reached": (

            len(matches) >= max_results

        ),

        "matches": matches,

    })





def _tool_search_file_contents(

    path: str,

    query: str,

    file_pattern: str = "*",

    use_regex: bool = False,

    case_sensitive: bool = False,

    max_results: int = 100,

    max_file_size: int = 2_000_000,

) -> str:

    root = _resolve_allowed_path(

        path,

        must_exist=True,

    )



    if not query:

        raise ValueError(

            "query cannot be empty"

        )



    max_results = max(

        1,

        min(max_results, 1000),

    )



    flags = (

        0

        if case_sensitive

        else re.IGNORECASE

    )



    matcher = re.compile(

        query

        if use_regex

        else re.escape(query),

        flags,

    )



    if root.is_file():

        candidate_files = [root]

    else:

        candidate_files = [

            candidate

            for candidate in root.rglob("*")

            if candidate.is_file()

            and fnmatch.fnmatch(

                candidate.name.lower(),

                file_pattern.lower(),

            )

            and not any(

                part.startswith(".")

                for part in candidate

                .relative_to(root)

                .parts

            )

        ]



    matches: List[

        Dict[str, Any]

    ] = []



    files_examined = 0

    files_skipped = 0



    for candidate in candidate_files:

        if len(matches) >= max_results:

            break



        try:

            size = candidate.stat().st_size

        except OSError:

            files_skipped += 1

            continue



        if (

            size > max_file_size

            or not _is_probably_text_file(

                candidate

            )

        ):

            files_skipped += 1

            continue



        files_examined += 1



        try:

            with candidate.open(

                "r",

                encoding="utf-8",

                errors="replace",

            ) as file_handle:

                for (

                    line_number,

                    line,

                ) in enumerate(

                    file_handle,

                    start=1,

                ):

                    if not matcher.search(line):

                        continue



                    matches.append({

                        "path": str(candidate),

                        "line_number": (

                            line_number

                        ),

                        "text": line.rstrip(

                            "\n\r"

                        )[:500],

                    })



                    if (

                        len(matches)

                        >= max_results

                    ):

                        break



        except OSError:

            files_skipped += 1



    return _json_result({

        "search_root": str(root),

        "query": query,

        "files_examined": files_examined,

        "files_skipped": files_skipped,

        "match_count": len(matches),

        "limit_reached": (

            len(matches) >= max_results

        ),

        "matches": matches,

    })





def _tool_read_file_range(

    path: str,

    start_line: int = 1,

    end_line: int = 200,

    include_line_numbers: bool = True,

) -> str:

    file_path = _resolve_allowed_path(

        path,

        must_exist=True,

    )



    if not file_path.is_file():

        raise ValueError(

            f"Not a file: {file_path}"

        )



    if start_line < 1:

        raise ValueError(

            "start_line must be at least 1"

        )



    if end_line < start_line:

        raise ValueError(

            "end_line must be greater than "

            "or equal to start_line"

        )



    if (

        end_line

        - start_line

        + 1

        > 5000

    ):

        raise ValueError(

            "A maximum of 5,000 lines "

            "may be read"

        )



    selected_lines: List[str] = []

    total_lines = 0



    with file_path.open(

        "r",

        encoding="utf-8",

        errors="replace",

    ) as file_handle:

        for (

            line_number,

            line,

        ) in enumerate(

            file_handle,

            start=1,

        ):

            total_lines = line_number



            if line_number < start_line:

                continue



            if line_number > end_line:

                break



            line = line.rstrip(

                "\n\r"

            )



            if include_line_numbers:

                selected_lines.append(

                    f"{line_number:>6} | {line}"

                )

            else:

                selected_lines.append(line)



    return _json_result({

        "path": str(file_path),

        "start_line": start_line,

        "requested_end_line": end_line,

        "returned_line_count": len(

            selected_lines

        ),

        "file_lines_observed": (

            total_lines

        ),

        "content": "\n".join(

            selected_lines

        ),

    })





def _tool_read_file(

    path: str,

    max_lines: int = 100,

) -> str:

    file_path = _resolve_allowed_path(

        path,

        must_exist=True,

    )



    if not file_path.is_file():

        raise ValueError(

            f"Not a file: {file_path}"

        )



    lines = file_path.read_text(

        encoding="utf-8",

        errors="replace",

    ).splitlines()



    result = "\n".join(

        lines[:max_lines]

    )



    if len(lines) > max_lines:

        result += (

            "\n\n... "

            f"[{len(lines) - max_lines} "

            "more lines truncated]"

        )



    return result





def _tool_list_directory(

    path: str = ".",

) -> str:

    directory = _resolve_allowed_path(

        path,

        must_exist=True,

    )



    if not directory.is_dir():

        raise NotADirectoryError(

            f"Not a directory: {directory}"

        )



    entries = sorted(

        directory.iterdir(),

        key=lambda entry: (

            entry.is_file(),

            entry.name.lower(),

        ),

    )



    formatted: List[

        Dict[str, Any]

    ] = []



    for entry in entries[:100]:

        try:

            stat = entry.stat()



            formatted.append({

                "name": entry.name,

                "path": str(entry),

                "type": (

                    "directory"

                    if entry.is_dir()

                    else "file"

                ),

                "size_bytes": (

                    stat.st_size

                    if entry.is_file()

                    else None

                ),

                "size": (

                    _format_file_size(

                        stat.st_size

                    )

                    if entry.is_file()

                    else None

                ),

            })



        except OSError as exc:

            formatted.append({

                "name": entry.name,

                "path": str(entry),

                "type": "unknown",

                "error": str(exc),

            })



    return _json_result({

        "path": str(directory),

        "recursive": False,

        "entry_count": len(entries),

        "returned_count": len(

            formatted

        ),

        "limit_reached": (

            len(entries) > 100

        ),

        "entries": formatted,

    })





def _tool_write_file(

    path: str,

    content: str,

    overwrite: bool = False,

    create_parents: bool = True,

) -> str:

    file_path = _resolve_allowed_path(

        path

    )



    existed_before = (

        file_path.exists()

    )



    if (

        existed_before

        and file_path.is_dir()

    ):

        raise IsADirectoryError(

            f"Destination is a directory: "

            f"{file_path}"

        )



    if existed_before and not overwrite:

        raise FileExistsError(

            f"File already exists: {file_path}. "

            "Set overwrite=true to replace it."

        )



    if not file_path.parent.exists():

        if not create_parents:

            raise FileNotFoundError(

                "Parent directory does not exist: "

                f"{file_path.parent}"

            )



        file_path.parent.mkdir(

            parents=True,

            exist_ok=True,

        )



    _atomic_write_text(

        file_path,

        content,

    )



    return _json_result({

        "path": str(file_path),

        "operation": (

            "replaced"

            if existed_before

            else "created"

        ),

        "characters_written": len(

            content

        ),

        "bytes_written": len(

            content.encode("utf-8")

        ),

    })





def _tool_append_file(

    path: str,

    content: str,

    ensure_newline: bool = True,

    create_parents: bool = True,

) -> str:

    file_path = _resolve_allowed_path(

        path

    )



    if (

        file_path.exists()

        and file_path.is_dir()

    ):

        raise IsADirectoryError(

            f"Destination is a directory: "

            f"{file_path}"

        )



    if not file_path.parent.exists():

        if not create_parents:

            raise FileNotFoundError(

                "Parent directory does not exist: "

                f"{file_path.parent}"

            )



        file_path.parent.mkdir(

            parents=True,

            exist_ok=True,

        )



    prefix = ""



    if (

        ensure_newline

        and file_path.exists()

        and file_path.stat().st_size > 0

    ):

        with file_path.open(

            "rb"

        ) as existing_file:

            existing_file.seek(

                -1,

                os.SEEK_END,

            )



            final_byte = (

                existing_file.read(1)

            )



        if final_byte not in {

            b"\n",

            b"\r",

        }:

            prefix = "\n"



    appended_content = (

        prefix + content

    )



    with file_path.open(

        "a",

        encoding="utf-8",

        newline="",

    ) as file_handle:

        file_handle.write(

            appended_content

        )



        file_handle.flush()



        os.fsync(

            file_handle.fileno()

        )



    return _json_result({

        "path": str(file_path),

        "characters_appended": len(

            appended_content

        ),

        "bytes_appended": len(

            appended_content.encode(

                "utf-8"

            )

        ),

        "newline_inserted": bool(

            prefix

        ),

    })





def _serialize_simple_yaml(

    data: Dict[str, Any],

) -> List[str]:

    lines: List[str] = []



    for key, value in data.items():

        safe_key = str(key).strip()



        if not safe_key:

            continue



        if isinstance(value, str):

            encoded = json.dumps(

                value,

                ensure_ascii=False,

            )

        elif value is None:

            encoded = "null"

        elif isinstance(value, bool):

            encoded = (

                "true"

                if value

                else "false"

            )

        elif isinstance(

            value,

            (int, float),

        ):

            encoded = str(value)

        else:

            encoded = json.dumps(

                value,

                ensure_ascii=False,

            )



        lines.append(

            f"{safe_key}: {encoded}"

        )



    return lines





def _tool_write_markdown(

    path: str,

    content: str,

    title: str = "",

    front_matter: Optional[

        Dict[str, Any]

    ] = None,

    overwrite: bool = False,

) -> str:

    file_path = Path(

        path

    ).expanduser()



    if file_path.suffix.lower() not in {

        ".md",

        ".markdown",

    }:

        file_path = file_path.with_suffix(

            ".md"

        )



    resolved_path = _resolve_allowed_path(

        str(file_path)

    )



    if (

        resolved_path.exists()

        and resolved_path.is_dir()

    ):

        raise IsADirectoryError(

            f"Destination is a directory: "

            f"{resolved_path}"

        )



    if (

        resolved_path.exists()

        and not overwrite

    ):

        raise FileExistsError(

            "Markdown file already exists: "

            f"{resolved_path}"

        )



    sections: List[str] = []



    if front_matter:

        sections.append("---")

        sections.extend(

            _serialize_simple_yaml(

                front_matter

            )

        )

        sections.append("---")



    if title.strip():

        sections.append(

            f"# {title.strip()}"

        )



    if content.strip():

        sections.append(

            content.strip()

        )



    markdown = (

        "\n\n".join(sections)

        .rstrip()

        + "\n"

    )



    _atomic_write_text(

        resolved_path,

        markdown,

    )



    return _json_result({

        "path": str(resolved_path),

        "format": "markdown",

        "title_added": bool(

            title.strip()

        ),

        "front_matter_added": bool(

            front_matter

        ),

        "characters_written": len(

            markdown

        ),

    })





def _tool_get_file_info(

    path: str,

) -> str:

    resolved_path = _resolve_allowed_path(

        path,

        must_exist=True,

    )



    stat = resolved_path.stat()



    return _json_result({

        "path": str(resolved_path),

        "name": resolved_path.name,

        "type": (

            "directory"

            if resolved_path.is_dir()

            else "file"

            if resolved_path.is_file()

            else "other"

        ),

        "extension": (

            resolved_path.suffix

        ),

        "size_bytes": stat.st_size,

        "size": _format_file_size(

            stat.st_size

        ),

        "created": (

            datetime.datetime

            .fromtimestamp(

                stat.st_ctime

            )

            .astimezone()

            .isoformat()

        ),

        "modified": (

            datetime.datetime

            .fromtimestamp(

                stat.st_mtime

            )

            .astimezone()

            .isoformat()

        ),

        "is_symlink": (

            resolved_path.is_symlink()

        ),

    })





# ---------------------------------------------------------------------------

# Preference-memory tools

# ---------------------------------------------------------------------------



def _tool_remember_preference(

    key: str,

    value: str,

) -> str:

    if not key.strip():

        raise ValueError(

            "Preference key cannot be empty"

        )



    from memory_store import (

        MemoryStore,

    )



    store = MemoryStore()



    store.set_preference(

        key.strip(),

        value,

    )



    return _json_result({

        "status": "saved",

        "memory_type": (

            "user_preference"

        ),

        "key": key.strip(),

        "value": value,

    })





def _tool_recall_preferences(

    query: str = "",

) -> str:

    from memory_store import (

        MemoryStore,

    )



    store = MemoryStore()



    preferences = dict(

        store.preferences

    )



    normalized_query = (

        query.strip().lower()

    )



    if normalized_query:

        preferences = {

            key: value

            for (

                key,

                value,

            ) in preferences.items()

            if (

                normalized_query

                in key.lower()

                or normalized_query

                in str(value).lower()

            )

        }



    return _json_result({

        "query": query,

        "count": len(preferences),

        "preferences": preferences,

    })





# ---------------------------------------------------------------------------

# Knowledge graph helpers

# ---------------------------------------------------------------------------



def _resolve_vault_directory(

    vault_directory: str,

) -> Path:

    vault_root = _resolve_allowed_path(

        vault_directory,

        must_exist=True,

    )



    if not vault_root.is_dir():

        raise NotADirectoryError(

            "Knowledge vault is not a directory: "

            f"{vault_root}"

        )



    return vault_root





def _graph_database_path(

    vault_root: Path,

) -> Path:

    database_path = (

        vault_root

        / "_system"

        / "graph.sqlite"

    )



    if not database_path.exists():

        raise FileNotFoundError(

            "Knowledge graph database not found: "

            f"{database_path}"

        )



    return database_path





def _review_queue_path(

    vault_root: Path,

) -> Path:

    return (

        vault_root

        / "_system"

        / "review-queue.json"

    )





def _connect_graph(

    vault_root: Path,

) -> sqlite3.Connection:

    connection = sqlite3.connect(

        _graph_database_path(

            vault_root

        )

    )



    connection.row_factory = (

        sqlite3.Row

    )



    return connection





def _decode_metadata(

    raw_value: Any,

) -> Any:

    if raw_value is None:

        return {}



    try:

        return json.loads(

            str(raw_value)

        )

    except json.JSONDecodeError:

        return {

            "raw": str(raw_value)

        }





def _node_row_to_dict(

    row: sqlite3.Row,

) -> Dict[str, Any]:

    result = dict(row)



    result["metadata"] = (

        _decode_metadata(

            result.pop(

                "metadata_json",

                "{}",

            )

        )

    )



    return result





def _edge_row_to_dict(

    row: sqlite3.Row,

) -> Dict[str, Any]:

    result = dict(row)



    result["metadata"] = (

        _decode_metadata(

            result.pop(

                "metadata_json",

                "{}",

            )

        )

    )



    return result





def _query_terms(

    query: str,

) -> List[str]:

    return [

        token.lower()

        for token in re.findall(

            r"[A-Za-z0-9_.-]+",

            query,

        )

        if len(token) >= 2

    ]





def _text_match_score(

    query_terms: List[str],

    text: str,

) -> float:

    normalized = text.lower()



    if not normalized:

        return 0.0



    score = 0.0



    for term in query_terms:

        count = normalized.count(term)



        if count:

            score += (

                1.0

                + min(count, 5) * 0.25

            )



    return score





# ---------------------------------------------------------------------------

# Knowledge tool implementations

# ---------------------------------------------------------------------------



def _tool_search_knowledge(

    query: str,

    vault_directory: str = (

        "knowledge_vault"

    ),

    top_k: int = 8,

) -> str:

    if not query.strip():

        raise ValueError(

            "query cannot be empty"

        )



    vault_root = (

        _resolve_vault_directory(

            vault_directory

        )

    )



    from vault_search import search_vault



    payload = search_vault(

        vault_root,

        query,

        top_k=top_k,

    )



    return _json_result(payload)





def _tool_get_knowledge_node(

    node_id: str,

    vault_directory: str = (

        "knowledge_vault"

    ),

) -> str:

    vault_root = (

        _resolve_vault_directory(

            vault_directory

        )

    )



    connection = _connect_graph(

        vault_root

    )



    try:

        row = connection.execute(

            """

            SELECT

                id,

                type,

                label,

                path,

                url,

                version,

                source_id,

                origin,

                confidence,

                metadata_json

            FROM nodes

            WHERE id = ?

            """,

            (node_id,),

        ).fetchone()



    finally:

        connection.close()



    if row is None:

        return _json_result({

            "status": "not_found",

            "node_id": node_id,

        })



    return _json_result({

        "status": "found",

        "node": _node_row_to_dict(

            row

        ),

    })





def _tool_get_node_relationships(

    node_id: str,

    vault_directory: str = (

        "knowledge_vault"

    ),

    direction: str = "both",

    max_results: int = 50,

) -> str:

    if direction not in {

        "outgoing",

        "incoming",

        "both",

    }:

        raise ValueError(

            "direction must be outgoing, "

            "incoming, or both"

        )



    vault_root = (

        _resolve_vault_directory(

            vault_directory

        )

    )



    max_results = max(

        1,

        min(max_results, 500),

    )



    connection = _connect_graph(

        vault_root

    )



    try:

        outgoing: List[

            Dict[str, Any]

        ] = []



        incoming: List[

            Dict[str, Any]

        ] = []



        if direction in {

            "outgoing",

            "both",

        }:

            rows = connection.execute(

                """

                SELECT *

                FROM edges

                WHERE source = ?

                ORDER BY type, target

                LIMIT ?

                """,

                (

                    node_id,

                    max_results,

                ),

            ).fetchall()



            outgoing = [

                _edge_row_to_dict(row)

                for row in rows

            ]



        if direction in {

            "incoming",

            "both",

        }:

            rows = connection.execute(

                """

                SELECT *

                FROM edges

                WHERE target = ?

                ORDER BY type, source

                LIMIT ?

                """,

                (

                    node_id,

                    max_results,

                ),

            ).fetchall()



            incoming = [

                _edge_row_to_dict(row)

                for row in rows

            ]



    finally:

        connection.close()



    return _json_result({

        "node_id": node_id,

        "direction": direction,

        "outgoing_count": len(

            outgoing

        ),

        "incoming_count": len(

            incoming

        ),

        "outgoing": outgoing,

        "incoming": incoming,

    })





def _tool_find_related_sources(

    node_id: str,

    vault_directory: str = (

        "knowledge_vault"

    ),

    max_depth: int = 2,

    max_results: int = 20,

) -> str:

    vault_root = (

        _resolve_vault_directory(

            vault_directory

        )

    )



    max_depth = max(

        0,

        min(max_depth, 10),

    )



    max_results = max(

        1,

        min(max_results, 200),

    )



    connection = _connect_graph(

        vault_root

    )



    try:

        visited = {node_id}

        frontier = {node_id}

        related_sources: Dict[

            str,

            Dict[str, Any],

        ] = {}



        for depth in range(

            max_depth + 1

        ):

            if not frontier:

                break



            placeholders = ",".join(

                "?"

                for _ in frontier

            )



            source_rows = (

                connection.execute(

                    f"""

                    SELECT

                        id,

                        type,

                        label,

                        path,

                        url,

                        version,

                        source_id,

                        origin,

                        confidence,

                        metadata_json

                    FROM nodes

                    WHERE id IN ({placeholders})

                    AND type = 'source'

                    """,

                    tuple(frontier),

                ).fetchall()

            )



            for row in source_rows:

                node = _node_row_to_dict(

                    row

                )



                node["graph_depth"] = depth



                related_sources[

                    node["id"]

                ] = node



                if (

                    len(related_sources)

                    >= max_results

                ):

                    break



            if (

                len(related_sources)

                >= max_results

                or depth >= max_depth

            ):

                break



            edge_rows = (

                connection.execute(

                    f"""

                    SELECT source, target

                    FROM edges

                    WHERE source IN ({placeholders})

                       OR target IN ({placeholders})

                    """,

                    tuple(frontier)

                    + tuple(frontier),

                ).fetchall()

            )



            next_frontier: set[str] = set()



            for edge_row in edge_rows:

                for candidate in (

                    edge_row["source"],

                    edge_row["target"],

                ):

                    if candidate not in visited:

                        next_frontier.add(

                            candidate

                        )



            visited.update(

                next_frontier

            )



            frontier = (

                next_frontier

            )



    finally:

        connection.close()



    return _json_result({

        "node_id": node_id,

        "max_depth": max_depth,

        "source_count": len(

            related_sources

        ),

        "sources": list(

            related_sources.values()

        ),

    })





def _tool_read_source_passage(

    source_id: str,

    start_line: int = 1,

    end_line: int = 200,

    vault_directory: str = (

        "knowledge_vault"

    ),

) -> str:

    vault_root = (

        _resolve_vault_directory(

            vault_directory

        )

    )



    connection = _connect_graph(

        vault_root

    )



    try:

        row = connection.execute(

            """

            SELECT path, label, type

            FROM nodes

            WHERE id = ?

            """,

            (source_id,),

        ).fetchone()



    finally:

        connection.close()



    if row is None:

        return _json_result({

            "status": "not_found",

            "source_id": source_id,

        })



    if row["type"] != "source":

        raise ValueError(

            f"Node is not a source: {source_id}"

        )



    if not row["path"]:

        raise ValueError(

            "Source node does not contain "

            "a local path"

        )



    passage = json.loads(

        _tool_read_file_range(

            path=row["path"],

            start_line=start_line,

            end_line=end_line,

            include_line_numbers=True,

        )

    )



    return _json_result({

        "status": "success",

        "source_id": source_id,

        "title": row["label"],

        **passage,

    })





def _load_review_queue(

    queue_path: Path,

) -> Dict[str, Any]:

    if not queue_path.exists():

        return {

            "schema_version": "1.0",

            "generated_at": (

                datetime.datetime.now(

                    datetime.timezone.utc

                ).isoformat()

            ),

            "items": [],

        }



    try:

        queue = json.loads(

            queue_path.read_text(

                encoding="utf-8"

            )

        )

    except json.JSONDecodeError as exc:

        raise ValueError(

            "Review queue contains invalid JSON: "

            f"{queue_path}: {exc}"

        ) from exc



    if not isinstance(queue, dict):

        raise ValueError(

            "Review queue root must be "

            "a JSON object"

        )



    items = queue.get("items")



    if not isinstance(items, list):

        queue["items"] = []



    return queue





def _tool_get_review_queue(

    vault_directory: str = (

        "knowledge_vault"

    ),

    status: str = "pending",

    max_results: int = 50,

) -> str:

    vault_root = (

        _resolve_vault_directory(

            vault_directory

        )

    )



    queue = _load_review_queue(

        _review_queue_path(

            vault_root

        )

    )



    max_results = max(

        1,

        min(max_results, 500),

    )



    normalized_status = (

        status.strip().lower()

    )



    selected: List[

        Dict[str, Any]

    ] = []



    for item in queue.get(

        "items",

        [],

    ):

        item_status = str(

            item.get(

                "review_status",

                item.get(

                    "status",

                    "pending",

                ),

            )

        ).lower()



        if (

            normalized_status

            and normalized_status != "all"

            and item_status

            != normalized_status

        ):

            continue



        selected.append(item)



        if len(selected) >= max_results:

            break



    return _json_result({

        "vault_directory": str(

            vault_root

        ),

        "status_filter": status,

        "returned_count": len(

            selected

        ),

        "items": selected,

    })





def _tool_submit_knowledge_candidate(

    candidate_type: str,

    label: str,

    statement: str,

    source_ids: Optional[

        List[str]

    ] = None,

    source_evidence: Optional[

        List[Any]

    ] = None,

    confidence: float = 0.5,

    origin: str = (

        "agent-generated"

    ),

    vault_directory: str = (

        "knowledge_vault"

    ),

) -> str:

    if not candidate_type.strip():

        raise ValueError(

            "candidate_type cannot be empty"

        )



    if not label.strip():

        raise ValueError(

            "label cannot be empty"

        )



    if not statement.strip():

        raise ValueError(

            "statement cannot be empty"

        )



    confidence = float(

        confidence

    )



    if not 0.0 <= confidence <= 1.0:

        raise ValueError(

            "confidence must be between "

            "0.0 and 1.0"

        )



    vault_root = (

        _resolve_vault_directory(

            vault_directory

        )

    )



    queue_path = _review_queue_path(

        vault_root

    )



    queue = _load_review_queue(

        queue_path

    )



    created_at = (

        datetime.datetime.now(

            datetime.timezone.utc

        ).isoformat()

    )



    candidate_id = (

        "CAND-"

        + datetime.datetime.now(

            datetime.timezone.utc

        ).strftime(

            "%Y%m%dT%H%M%SZ"

        )

        + "-"

        + uuid.uuid4().hex[

            :8

        ].upper()

    )



    item = {

        "candidate_id": (

            candidate_id

        ),

        "candidate_type": (

            candidate_type.strip()

        ),

        "label": label.strip(),

        "statement": (

            statement.strip()

        ),

        "source_ids": list(

            source_ids or []

        ),

        "source_evidence": list(

            source_evidence or []

        ),

        "confidence": confidence,

        "origin": origin.strip()

        or "agent-generated",

        "review_status": "pending",

        "created_at": created_at,

        "approved_at": None,

        "approved_by": None,

        "rejection_reason": None,

    }



    queue.setdefault(

        "items",

        [],

    ).append(item)



    queue["schema_version"] = (

        queue.get(

            "schema_version",

            "1.0",

        )

    )



    queue["generated_at"] = (

        created_at

    )



    _atomic_write_text(

        queue_path,

        json.dumps(

            queue,

            indent=2,

            ensure_ascii=False,

        )

        + "\n",

    )



    return _json_result({

        "status": "submitted",

        "candidate": item,

        "review_queue_path": str(

            queue_path

        ),

        "authoritative_graph_modified": (

            False

        ),

    })





def _tool_map_ticket_connections(

    ticket_id: str,

    vault_directory: str = "knowledge_vault",

    max_depth: int = 2,

) -> str:

    from traceability import TraceabilityEngine



    vault_root = _resolve_vault_directory(vault_directory)

    engine = TraceabilityEngine(vault_root)

    engine.rebuild_index()

    return _json_result(engine.map_ticket_connections(ticket_id, max_depth=max_depth))





def _tool_list_requirements(

    vault_directory: str = "knowledge_vault",

    ticket_id: str = "",

    requirement_type: str = "",

    limit: int = 200,

) -> str:

    from traceability import TraceabilityEngine



    vault_root = _resolve_vault_directory(vault_directory)

    engine = TraceabilityEngine(vault_root)

    engine.rebuild_index()

    return _json_result(

        engine.list_requirements(

            ticket_id=ticket_id or None,

            requirement_type=requirement_type or None,

            limit=limit,

        )

    )





def _tool_trace_requirement(

    requirement_id: str,

    vault_directory: str = "knowledge_vault",

) -> str:

    from traceability import TraceabilityEngine



    vault_root = _resolve_vault_directory(vault_directory)

    engine = TraceabilityEngine(vault_root)

    engine.rebuild_index()

    return _json_result(engine.trace_requirement(requirement_id))





def _tool_analyze_requirement_coverage(

    vault_directory: str = "knowledge_vault",

) -> str:

    from traceability import TraceabilityEngine



    vault_root = _resolve_vault_directory(vault_directory)

    engine = TraceabilityEngine(vault_root)

    engine.rebuild_index()

    return _json_result(engine.analyze_coverage())





def _tool_rebuild_traceability_index(

    vault_directory: str = "knowledge_vault",

) -> str:

    from traceability import TraceabilityEngine



    vault_root = _resolve_vault_directory(vault_directory)

    engine = TraceabilityEngine(vault_root)

    return _json_result(engine.rebuild_index())
