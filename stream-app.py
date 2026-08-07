#!/usr/bin/env python3

"""

Air-gapped AI Assistant — Streamlit interface.



Primary capabilities:



- Local Ollama chat

- MCP-style local tool invocation

- Local knowledge-vault retrieval

- Graph-aware knowledge exploration

- Controlled knowledge review queue

- Optional temporary uploaded-document RAG

- Multi-agent routing

- Preference memory

- Response verification

- Safety controls

- Bounded multi-step tool execution



The application does not provide internet search.

"""



from __future__ import annotations



import json

import logging

import os

import re

import shutil

import uuid

from pathlib import Path

from typing import Any, Dict, List, Optional, Tuple



import streamlit as st



from agent_router import AgentRouter

from llm_client import OllamaChatClient

from memory_store import MemoryStore

from rag_pipeline import RagPipeline

from safety import SafetyGuard

from tool_functions import ToolRegistry

from skill_bridge import get_skill_guidance
from vault_parser import document_to_markdown, extract_document_text





logging.basicConfig(

    level=logging.INFO,

    format=(

        "%(name)s %(levelname)s "

        "%(message)s"

    ),

)



log = logging.getLogger(__name__)





# ---------------------------------------------------------------------------

# Configuration

# ---------------------------------------------------------------------------



PROJECT_ROOT = Path(
    os.environ.get(
        "MO_BOT_PROJECT_ROOT",
        str(Path(__file__).resolve().parent),
    )
).expanduser().resolve()



OLLAMA_URL = os.environ.get(

    "OLLAMA_BASE_URL",

    "http://127.0.0.1:11434",

)



CHAT_MODEL = os.environ.get(

    "OLLAMA_CHAT_MODEL",

    "gpt-oss:20b",

)



EMBED_MODEL = os.environ.get(

    "OLLAMA_EMBED_MODEL",

    "nomic-embed-text",

)



DEFAULT_KNOWLEDGE_VAULT = os.environ.get(

    "MO_BOT_KNOWLEDGE_VAULT",

    "knowledge_vault",

)



TEMP_VECTOR_DIRECTORY = Path(

    os.environ.get(

        "MO_BOT_TEMP_VECTOR_DIR",

        "/tmp/mo_bot_rag_vectors",

    )

)



TEMP_DOCUMENT_DIRECTORY = Path(

    os.environ.get(

        "MO_BOT_TEMP_DOCS_DIR",

        "/tmp/mo_bot_rag_docs",

    )

)



MAX_AGENT_STEPS = int(

    os.environ.get(

        "MO_BOT_MAX_AGENT_STEPS",

        "12",

    )

)



MAX_TOOL_RESULT_CHARACTERS = int(
    os.environ.get(
        "MO_BOT_MAX_TOOL_RESULT_CHARS",
        "50000",
    )
)

MAX_KNOWLEDGE_CONTEXT_CHARS = int(
    os.environ.get(
        "MO_BOT_MAX_KNOWLEDGE_CONTEXT_CHARS",
        "24000",
    )
)

MAX_PROMPT_CHARS = int(
    os.environ.get(
        "MO_BOT_MAX_PROMPT_CHARS",
        "120000",
    )
)



CATEGORY_ICONS = {

    "datetime": "🕐",

    "math": "🔢",

    "system": "💻",

    "filesystem": "📂",

    "text": "📝",

    "memory": "🧠",

    "knowledge": "🕸️",

    "general": "🔧",

}



KNOWLEDGE_TOOL_NAMES = {
    "search_knowledge",
    "get_knowledge_node",
    "get_node_relationships",
    "find_related_sources",
    "read_source_passage",
    "get_review_queue",
    "submit_knowledge_candidate",
    "map_ticket_connections",
    "list_requirements",
    "trace_requirement",
    "analyze_requirement_coverage",
    "rebuild_traceability_index",
}



READ_ONLY_KNOWLEDGE_TOOLS = {

    "search_knowledge",

    "get_knowledge_node",

    "get_node_relationships",

    "find_related_sources",

    "read_source_passage",

    "get_review_queue",

}





# ---------------------------------------------------------------------------

# Directory and path helpers

# ---------------------------------------------------------------------------



def ensure_directories() -> None:
    TEMP_VECTOR_DIRECTORY.mkdir(
        parents=True,
        exist_ok=True,
    )

    TEMP_DOCUMENT_DIRECTORY.mkdir(
        parents=True,
        exist_ok=True,
    )

    vault_path = PROJECT_ROOT / DEFAULT_KNOWLEDGE_VAULT
    ensure_vault_layout(vault_path)


def import_vault_documents(uploaded_files: Any, *, overwrite: bool = False) -> Dict[str, Any]:
    vault_path = selected_vault_path()
    ensure_vault_layout(vault_path)
    import_dir = TEMP_DOCUMENT_DIRECTORY / "vault_import"
    if import_dir.exists():
        shutil.rmtree(import_dir)
    import_dir.mkdir(parents=True, exist_ok=True)

    saved_names: List[str] = []
    for uploaded_file in uploaded_files:
        destination = import_dir / uploaded_file.name
        destination.write_bytes(uploaded_file.getbuffer())
        saved_names.append(uploaded_file.name)

    imported_paths = import_documents(import_dir, vault_path, overwrite=overwrite)
    index_result = index_vault(vault_path)
    return {
        "imported_files": saved_names,
        "vault_notes": [str(path) for path in imported_paths],
        "index_result": index_result,
    }


def reindex_selected_vault() -> Dict[str, Any]:
    vault_path = selected_vault_path()
    ensure_vault_layout(vault_path)
    return index_vault(vault_path)





def truncate_text(text: str, limit: int, *, label: str = "content") -> str:
    if len(text) <= limit:
        return text
    return (
        text[:limit]
        + f"\n\n... [{label} truncated at {limit:,} characters]"
    )


def cap_message_payload(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    total_chars = sum(len(str(message.get("content", ""))) for message in messages)
    if total_chars <= MAX_PROMPT_CHARS:
        return messages
    capped = list(messages)
    for index in range(len(capped) - 1, -1, -1):
        content = str(capped[index].get("content", ""))
        if len(content) <= MAX_KNOWLEDGE_CONTEXT_CHARS:
            continue
        capped[index] = {
            **capped[index],
            "content": truncate_text(
                content,
                MAX_KNOWLEDGE_CONTEXT_CHARS,
                label="message context",
            ),
        }
        break
    return capped


def resolve_project_path(
    value: str,
) -> Path:

    candidate = Path(

        value

    ).expanduser()



    if not candidate.is_absolute():

        candidate = (

            PROJECT_ROOT / candidate

        )



    candidate = candidate.resolve(

        strict=False

    )



    if (

        candidate != PROJECT_ROOT

        and PROJECT_ROOT

        not in candidate.parents

    ):

        raise PermissionError(

            "Path is outside the configured "

            f"project root: {candidate}"

        )



    return candidate





def selected_vault_path() -> Path:

    return resolve_project_path(

        st.session_state.get(

            "knowledge_vault",

            DEFAULT_KNOWLEDGE_VAULT,

        )

    )





def selected_vault_argument() -> str:

    """

    Return the selected vault path in the form tools should receive.



    A path inside PROJECT_ROOT is returned relative to the project root.

    """



    vault_path = selected_vault_path()



    try:

        return str(

            vault_path.relative_to(

                PROJECT_ROOT

            )

        )



    except ValueError:

        return str(vault_path)





# ---------------------------------------------------------------------------

# Session state

# ---------------------------------------------------------------------------



def initialize_state() -> None:

    defaults: Dict[str, Any] = {

        "messages": [],

        "session_id": str(

            uuid.uuid4()

        ),

        "rag_pipeline": None,

        "uploaded_files": [],

        "processing_status": "",

        "params": {

            "temperature": 0.2,

            "top_p": 0.9,

            "max_tokens": 4000,

        },

        "tools_enabled": True,

        "enabled_tools": None,

        "verify_responses": True,

        "agent_override": None,

        "active_agent": "assistant",

        "max_agent_steps": (

            MAX_AGENT_STEPS

        ),

        "knowledge_enabled": True,

        "knowledge_vault": (

            DEFAULT_KNOWLEDGE_VAULT

        ),

        "knowledge_mode": "hybrid",

        "knowledge_top_k": 8,

        "knowledge_graph_depth": 2,

        "knowledge_auto_retrieve": True,

        "knowledge_context": None,

        "knowledge_sources": [],

        "last_review_count": 0,

    }



    for key, value in defaults.items():

        if key not in st.session_state:

            st.session_state[key] = value





# ---------------------------------------------------------------------------

# Uploaded-document workspace

# ---------------------------------------------------------------------------



def convert_uploaded_file_to_text(
    file_path: Path,
) -> str:
    extension = file_path.suffix.lower()

    if extension in {".txt", ".md", ".markdown", ".doc", ".docx"}:
        try:
            return extract_document_text(file_path)
        except Exception:
            log.exception("Document extraction failed: %s", file_path)
            return ""

    if extension == ".pdf":

        try:

            from pypdf import PdfReader



            reader = PdfReader(

                str(file_path)

            )



            return "\n".join(

                page.extract_text() or ""

                for page in reader.pages

            )



        except Exception:

            log.exception(

                "PDF extraction failed: %s",

                file_path,

            )

            return ""



    if extension == ".docx":
        try:
            return extract_document_text(file_path)
        except Exception:
            log.exception("DOCX extraction failed: %s", file_path)
            return ""

    return ""





def process_uploaded_documents(

    uploaded_files: Any,

) -> bool:

    if not uploaded_files:

        return False



    if TEMP_DOCUMENT_DIRECTORY.exists():

        shutil.rmtree(

            TEMP_DOCUMENT_DIRECTORY

        )



    TEMP_DOCUMENT_DIRECTORY.mkdir(

        parents=True,

        exist_ok=True,

    )



    progress = st.progress(

        0,

        text=(

            "Processing temporary "

            "workspace documents…"

        ),

    )



    processed: List[str] = []



    for index, uploaded_file in enumerate(

        uploaded_files

    ):

        destination = (

            TEMP_DOCUMENT_DIRECTORY

            / uploaded_file.name

        )



        destination.write_bytes(

            uploaded_file.getbuffer()

        )



        extracted_text = (

            convert_uploaded_file_to_text(

                destination

            )

        )



        if extracted_text.strip():

            extracted_path = (

                TEMP_DOCUMENT_DIRECTORY

                / (

                    destination.stem

                    + ".txt"

                )

            )



            extracted_path.write_text(

                extracted_text,

                encoding="utf-8",

            )



            processed.append(

                uploaded_file.name

            )



        progress.progress(

            (index + 1)

            / len(uploaded_files)

        )



    progress.empty()



    if not processed:

        st.session_state.processing_status = (

            "No uploaded files could "

            "be processed."

        )

        return False



    pipeline = RagPipeline(

        vector_base_dir=str(

            TEMP_VECTOR_DIRECTORY

        ),

        embedding_model=EMBED_MODEL,

        ollama_base_url=OLLAMA_URL,

    )



    pipeline.ensure_index(

        st.session_state.session_id,

        str(

            TEMP_DOCUMENT_DIRECTORY

        ),

    )



    st.session_state.rag_pipeline = (

        pipeline

    )



    st.session_state.uploaded_files = (

        processed

    )



    st.session_state.processing_status = (

        f"Indexed {len(processed)} "

        "temporary document(s)."

    )



    return True





def clear_uploaded_documents() -> None:

    st.session_state.rag_pipeline = None

    st.session_state.uploaded_files = []

    st.session_state.processing_status = ""

    st.session_state.session_id = str(

        uuid.uuid4()

    )



    if TEMP_DOCUMENT_DIRECTORY.exists():

        shutil.rmtree(

            TEMP_DOCUMENT_DIRECTORY

        )



    TEMP_DOCUMENT_DIRECTORY.mkdir(

        parents=True,

        exist_ok=True,

    )





def get_uploaded_context(

    query: str,

    top_k: int = 6,

) -> Optional[str]:

    pipeline = st.session_state.get(

        "rag_pipeline"

    )



    if pipeline is None:

        return None



    chunks = pipeline.retrieve(

        st.session_state.session_id,

        query,

        top_k=top_k,

    )



    if not chunks:

        return None



    return "\n\n".join(chunks)





# ---------------------------------------------------------------------------

# Knowledge retrieval

# ---------------------------------------------------------------------------



def execute_tool_result(

    registry: ToolRegistry,

    tool_name: str,

    arguments: Dict[str, Any],

) -> Dict[str, Any]:

    result = registry.execute(

        tool_name,

        **arguments,

    )



    if not isinstance(result, dict):

        return {

            "status": "success",

            "tool": tool_name,

            "result": result,

        }



    return result





def decode_tool_inner_result(

    tool_result: Dict[str, Any],

) -> Any:

    raw_result = tool_result.get(

        "result"

    )



    if isinstance(raw_result, str):

        try:

            return json.loads(

                raw_result

            )



        except json.JSONDecodeError:

            return raw_result



    return raw_result





def build_knowledge_context(

    query: str,

    registry: ToolRegistry,

) -> Tuple[Optional[str], List[Dict[str, Any]]]:

    """

    Perform deterministic local knowledge retrieval before generation.



    The agent can still invoke graph tools afterward when deeper traversal

    is required.

    """



    if not st.session_state.get(

        "knowledge_enabled",

        True,

    ):

        return None, []



    if not st.session_state.get(

        "knowledge_auto_retrieve",

        True,

    ):

        return None, []



    mode = st.session_state.get(

        "knowledge_mode",

        "hybrid",

    )



    if mode == "graph":

        return None, []



    vault_argument = (

        selected_vault_argument()

    )



    result = execute_tool_result(

        registry,

        "search_knowledge",

        {

            "query": query,

            "vault_directory": (

                vault_argument

            ),

            "top_k": int(

                st.session_state.get(

                    "knowledge_top_k",

                    8,

                )

            ),

        },

    )



    if result.get("status") != "success":

        log.warning(

            "Knowledge retrieval failed: %s",

            result,

        )

        return None, []



    decoded = decode_tool_inner_result(

        result

    )



    if not isinstance(decoded, dict):

        return None, []



    result_items = decoded.get(

        "results",

        [],

    )



    if not isinstance(

        result_items,

        list,

    ):

        return None, []



    context_sections: List[str] = []

    source_records: List[

        Dict[str, Any]

    ] = []



    for index, item in enumerate(

        result_items,

        start=1,

    ):

        if not isinstance(item, dict):

            continue



        result_type = item.get(

            "result_type"

        )



        score = item.get(

            "score"

        )



        if result_type == "graph_node":

            node = item.get(

                "node",

                {},

            )



            if not isinstance(node, dict):

                continue



            context_sections.append(

                "\n".join([

                    f"[KNOWLEDGE NODE {index}]",

                    (

                        "ID: "

                        + str(

                            node.get(

                                "id",

                                "",

                            )

                        )

                    ),

                    (

                        "Type: "

                        + str(

                            node.get(

                                "type",

                                "",

                            )

                        )

                    ),

                    (

                        "Label: "

                        + str(

                            node.get(

                                "label",

                                "",

                            )

                        )

                    ),

                    (

                        "Path: "

                        + str(

                            node.get(

                                "path",

                                "",

                            )

                        )

                    ),

                    (

                        "URL: "

                        + str(

                            node.get(

                                "url",

                                "",

                            )

                        )

                    ),

                    (

                        "Score: "

                        + str(score)

                    ),

                ])

            )



            source_records.append({

                "kind": "graph_node",

                "id": node.get("id"),

                "label": node.get(

                    "label"

                ),

                "type": node.get(

                    "type"

                ),

                "score": score,

            })



        elif result_type == "source_note":

            path = str(

                item.get(

                    "path",

                    "",

                )

            )



            matches = item.get(

                "matches",

                [],

            )



            lines: List[str] = []



            if isinstance(matches, list):

                for match in matches:

                    if not isinstance(

                        match,

                        dict,

                    ):

                        continue



                    lines.append(

                        (

                            f"Line "

                            f"{match.get('line_number')}: "

                            f"{match.get('text', '')}"

                        )

                    )



            context_sections.append(

                "\n".join([

                    f"[LOCAL SOURCE {index}]",

                    f"Path: {path}",

                    f"Score: {score}",

                    "Matching excerpts:",

                    *lines,

                ])

            )



            source_records.append({

                "kind": "source_note",

                "path": path,

                "score": score,

                "matches": matches,

            })



    context = "\n\n".join(
        context_sections
    ).strip()

    if context:
        context = truncate_text(
            context,
            MAX_KNOWLEDGE_CONTEXT_CHARS,
            label="knowledge context",
        )

    return (
        context or None,
        source_records,
    )





def get_review_queue_count(

    registry: ToolRegistry,

) -> int:

    try:

        result = registry.execute(

            "get_review_queue",

            vault_directory=(

                selected_vault_argument()

            ),

            status="pending",

            max_results=500,

        )



        if result.get("status") != "success":

            return 0



        decoded = decode_tool_inner_result(

            result

        )



        if not isinstance(decoded, dict):

            return 0



        count = int(

            decoded.get(

                "returned_count",

                0,

            )

        )



        st.session_state[

            "last_review_count"

        ] = count



        return count



    except Exception:

        log.exception(

            "Unable to read review queue"

        )

        return 0





# ---------------------------------------------------------------------------

# Prompt and tool-call helpers

# ---------------------------------------------------------------------------



def build_system_prompt(
    *,
    agent_prompt: str,
    tool_block: str,
    uploaded_file_names: List[str],
    preference_context: str,
    knowledge_active: bool,
    temporary_rag_active: bool,
    skill_guidance: str = "",
) -> str:

    parts = [

        agent_prompt,

        (

            "This system is fully air-gapped. "

            "Internet access and web search "

            "are unavailable."

        ),

        (

            "Use only local tools, local files, "

            "the configured knowledge vault, "

            "uploaded temporary documents, and "

            "explicit user-provided information."

        ),

    ]



    if preference_context:

        parts.append(

            "<preference_memory>\n"

            + preference_context

            + "\n</preference_memory>"

        )



    if knowledge_active:

        parts.append(

            (

                "The project knowledge vault is the "

                "primary authoritative knowledge source."

            )

        )



        parts.append(

            (

                "Selected knowledge vault: "

                f"`{selected_vault_argument()}`."

            )

        )



        parts.append(

            (

                "Use search_knowledge for broad local "

                "retrieval. Use get_knowledge_node, "

                "get_node_relationships, "

                "find_related_sources, and "

                "read_source_passage for deeper "

                "source-grounded investigation."

            )

        )



        parts.append(
            (
                "Use map_ticket_connections, list_requirements, trace_requirement, "
                "and analyze_requirement_coverage to understand how tickets, requirements, "
                "verifications, and evidence connect. Do not claim a requirement is met "
                "unless coverage analysis or explicit verification supports it."
            )
        )



    if temporary_rag_active:

        parts.append(

            (

                "The user has also uploaded temporary "

                "workspace documents. Relevant excerpts "

                "may be supplied inside "

                "<temporary_context> blocks."

            )

        )



        if uploaded_file_names:

            parts.append(

                "Temporary uploaded documents: "

                + ", ".join(

                    uploaded_file_names

                )

            )



    if tool_block:
        parts.append(tool_block)

    if skill_guidance:
        parts.append(
            "<workspace_skills>\n"
            + skill_guidance
            + "\n</workspace_skills>"
        )

    return "\n\n".join(parts)





def extract_tool_call(

    text: str,

) -> Optional[Dict[str, Any]]:

    fenced_pattern = (

        r"```tool_call\s*(.*?)```"

    )



    match = re.search(

        fenced_pattern,

        text,

        flags=(

            re.DOTALL

            | re.IGNORECASE

        ),

    )



    if match:

        candidate = match.group(

            1

        ).strip()



        try:

            parsed = json.loads(

                candidate

            )



        except json.JSONDecodeError:

            return None



        if isinstance(parsed, dict):

            return parsed



    decoder = json.JSONDecoder()



    for index, character in enumerate(

        text

    ):

        if character != "{":

            continue



        try:

            parsed, _ = decoder.raw_decode(

                text[index:]

            )



        except json.JSONDecodeError:

            continue



        if (

            isinstance(parsed, dict)

            and isinstance(

                parsed.get("tool"),

                str,

            )

        ):

            return parsed



    return None





def parse_slash_command(

    text: str,

    registry: ToolRegistry,

) -> Optional[

    Tuple[str, Dict[str, Any]]

]:

    text = text.strip()



    if not text.startswith("/"):

        return None



    parts = text[1:].split(

        maxsplit=1

    )



    if not parts:

        return None



    tool_name = parts[0]



    tool = registry.get(

        tool_name

    )



    if tool is None:

        return None



    raw_arguments = (

        parts[1].strip()

        if len(parts) > 1

        else ""

    )



    parameter_names = list(

        tool.parameters.keys()

    ) if tool.parameters else []



    if (

        not raw_arguments

        and not parameter_names

    ):

        return (

            tool_name,

            {},

        )



    if raw_arguments:

        try:

            parsed_arguments = (

                json.loads(

                    raw_arguments

                )

            )



            if isinstance(

                parsed_arguments,

                dict,

            ):

                return (

                    tool_name,

                    parsed_arguments,

                )



        except (

            json.JSONDecodeError,

            ValueError,

        ):

            pass



        if parameter_names:

            return (

                tool_name,

                {

                    parameter_names[0]:

                    raw_arguments

                },

            )



    return (

        tool_name,

        {},

    )





def add_vault_default_arguments(

    tool_name: str,

    tool_arguments: Dict[str, Any],

) -> Dict[str, Any]:

    arguments = dict(

        tool_arguments

    )



    if (

        tool_name

        in KNOWLEDGE_TOOL_NAMES

        and "vault_directory"

        not in arguments

    ):

        arguments[

            "vault_directory"

        ] = selected_vault_argument()



    if (

        tool_name

        == "find_related_sources"

        and "max_depth"

        not in arguments

    ):

        arguments[

            "max_depth"

        ] = int(

            st.session_state.get(

                "knowledge_graph_depth",

                2,

            )

        )



    return arguments





# ---------------------------------------------------------------------------

# Model streaming

# ---------------------------------------------------------------------------



def stream_model_response(

    client: OllamaChatClient,

    messages: List[Dict[str, Any]],

    *,

    placeholder: Any = None,

) -> str:

    chunks: List[str] = []



    log.info(

        (

            "Starting model request: "

            "model=%s messages=%d total_chars=%d"

        ),

        CHAT_MODEL,

        len(messages),

        sum(

            len(

                str(

                    message.get(

                        "content",

                        "",

                    )

                )

            )

            for message in messages

        ),

    )



    stream = client.chat_stream(

        messages,

        model=CHAT_MODEL,

        temperature=float(

            st.session_state.params[

                "temperature"

            ]

        ),

        top_p=float(

            st.session_state.params[

                "top_p"

            ]

        ),

        max_tokens=int(

            st.session_state.params[

                "max_tokens"

            ]

        ),

        think=False,

        retry_empty=True,

    )



    if stream is None:

        raise RuntimeError(

            "OllamaChatClient.chat_stream "

            "returned None."

        )



    for token in stream:

        if token is None:

            continue



        token_text = str(token)



        if not token_text:

            continue



        chunks.append(

            token_text

        )



        if placeholder is not None:

            placeholder.markdown(

                "".join(chunks)

                + "▌"

            )



    response = "".join(
        chunks
    ).strip()

    if not response:
        if placeholder is not None:
            placeholder.caption("Streaming returned no text; retrying with direct Ollama call...")
        result = client.chat_result(
            messages=messages,
            model=CHAT_MODEL,
            temperature=float(st.session_state.params["temperature"]),
            top_p=float(st.session_state.params["top_p"]),
            max_tokens=int(st.session_state.params["max_tokens"]),
            think=False,
            retry_empty=True,
        )
        if result.get("status") == "success":
            response = str(result.get("content") or "").strip()
        elif result.get("status") == "tool_call":
            response = "\n".join(
                str(call)
                for call in result.get("normalized_tool_calls", [])
                if call
            ).strip()
        else:
            error_text = str(result.get("error") or "Unknown Ollama error.")
            done_reason = result.get("done_reason")
            thinking_chars = result.get("thinking_characters", 0)
            raise RuntimeError(
                "The model returned no usable answer. "
                f"{error_text} "
                f"(done_reason={done_reason or 'unknown'}, "
                f"thinking_chars={thinking_chars})"
            )

    if not response:
        raise RuntimeError(
            "The model returned an empty response after retry."
        )



    if placeholder is not None:

        placeholder.markdown(

            response

        )



    return response





# ---------------------------------------------------------------------------

# Tool-result formatting and execution

# ---------------------------------------------------------------------------



def format_tool_result_for_model(

    tool_name: str,

    result: Dict[str, Any],

) -> str:

    raw_result = result.get(

        "result"

    )



    if isinstance(raw_result, str):

        try:

            parsed_result = (

                json.loads(

                    raw_result

                )

            )



        except json.JSONDecodeError:

            parsed_result = raw_result



    else:

        parsed_result = raw_result



    payload: Dict[str, Any] = {

        "tool": tool_name,

        "status": result.get(

            "status"

        ),

    }



    if result.get("status") == "success":

        payload["result"] = (

            parsed_result

        )



        if result.get(

            "arguments"

        ) is not None:

            payload["arguments"] = (

                result.get(

                    "arguments"

                )

            )



        if result.get(

            "removed_arguments"

        ):

            payload[

                "removed_arguments"

            ] = result.get(

                "removed_arguments"

            )



    else:

        payload["error"] = result.get(

            "error",

            "Unknown tool error",

        )



        if result.get(

            "allowed_arguments"

        ):

            payload[

                "allowed_arguments"

            ] = result.get(

                "allowed_arguments"

            )



    serialized = json.dumps(

        payload,

        indent=2,

        ensure_ascii=False,

        default=str,

    )



    if (

        len(serialized)

        > MAX_TOOL_RESULT_CHARACTERS

    ):

        serialized = (

            serialized[

                :MAX_TOOL_RESULT_CHARACTERS

            ]

            + "\n... "

            "[tool result truncated]"

        )



    return serialized





def execute_and_display_slash_tool(

    *,

    tool_name: str,

    tool_arguments: Dict[str, Any],

    registry: ToolRegistry,

    safety: SafetyGuard,

    client: OllamaChatClient,

    llm_messages: List[

        Dict[str, Any]

    ],

) -> None:

    tool_arguments = (

        add_vault_default_arguments(

            tool_name,

            tool_arguments,

        )

    )



    violation = safety.check_tool_call(

        tool_name,

        tool_arguments,

    )



    if (

        violation

        and violation.severity

        == "blocked"

    ):

        with st.chat_message(

            "assistant",

            avatar="🛡️",

        ):

            st.warning(

                "Blocked: "

                + violation.reason

            )



            if violation.suggestion:

                st.caption(

                    violation.suggestion

                )



        return



    if (

        violation

        and violation.severity

        == "warning"

    ):

        with st.chat_message(

            "assistant",

            avatar="⚠️",

        ):

            st.caption(

                "Warning: "

                + violation.reason

            )



    with st.chat_message(

        "assistant",

        avatar="🛠️",

    ):

        st.markdown(

            f"**Running tool** "

            f"`{tool_name}`"

        )



        if tool_arguments:

            st.json(

                tool_arguments

            )



    result = registry.execute(

        tool_name,

        **tool_arguments,

    )



    result_for_model = (

        format_tool_result_for_model(

            tool_name,

            result,

        )

    )



    with st.chat_message(

        "assistant",

        avatar="📎",

    ):

        st.markdown(

            f"**Result — "

            f"`{tool_name}`**"

        )



        st.code(

            result_for_model[:5000],

            language="json",

        )



    st.session_state.messages.append({

        "role": "tool_call",

        "content": (

            f"**Running tool** `{tool_name}`"

        ),

    })



    st.session_state.messages.append({

        "role": "tool_result",

        "content": (

            f"**Result — `{tool_name}`**\n"

            f"```json\n"

            f"{result_for_model[:5000]}"

            f"\n```"

        ),

    })



    interpretation_messages = (

        llm_messages

        + [

            {

                "role": "user",

                "content": (

                    "AUTHORITATIVE LOCAL TOOL "

                    "RESULT:\n\n"

                    f"```json\n"

                    f"{result_for_model}\n"

                    f"```\n\n"

                    "Interpret this result for the "

                    "user. Use only the confirmed "

                    "local result."

                ),

            }

        ]

    )



    with st.chat_message(

        "assistant"

    ):

        placeholder = st.empty()



        response = (

            stream_model_response(

                client,

                interpretation_messages,

                placeholder=placeholder,

            )

        )



    st.session_state.messages.append({

        "role": "assistant",

        "content": response,

    })





# ---------------------------------------------------------------------------

# Bounded multi-step tool loop

# ---------------------------------------------------------------------------



def run_agent_tool_loop(

    *,

    client: OllamaChatClient,

    registry: ToolRegistry,

    safety: SafetyGuard,

    messages: List[

        Dict[str, Any]

    ],

    max_steps: int,

) -> str:

    working_messages = list(

        messages

    )



    original_user_request = ""



    for message in reversed(

        messages

    ):

        if message.get("role") == "user":

            original_user_request = str(

                message.get(

                    "content",

                    "",

                )

            )

            break



    for step_number in range(

        1,

        max_steps + 1,

    ):

        with st.chat_message(

            "assistant"

        ):

            status = st.empty()



            status.caption(

                f"Agent step {step_number} "

                f"of {max_steps}"

            )



            response_placeholder = (

                st.empty()

            )



            try:

                response = (

                    stream_model_response(

                        client,

                        working_messages,

                        placeholder=(

                            response_placeholder

                        ),

                    )

                )



            except RuntimeError as exc:

                final_response = str(exc)



                st.error(

                    final_response

                )



                st.session_state.messages.append({

                    "role": "assistant",

                    "content": final_response,

                })



                return final_response



        tool_call = extract_tool_call(

            response

        )



        if not tool_call:

            st.session_state.messages.append({

                "role": "assistant",

                "content": response,

            })



            return response



        tool_name = tool_call.get(

            "tool"

        )



        tool_arguments = tool_call.get(

            "arguments",

            {},

        )



        if (

            not isinstance(

                tool_name,

                str,

            )

            or not tool_name.strip()

        ):

            final_response = (

                "The model produced an invalid "

                "tool call. The `tool` field must "

                "be a non-empty string."

            )



            st.error(

                final_response

            )



            return final_response



        if not isinstance(

            tool_arguments,

            dict,

        ):

            final_response = (

                "The model produced invalid "

                f"arguments for `{tool_name}`. "

                "The arguments must be a JSON object."

            )



            st.error(

                final_response

            )



            return final_response



        tool_name = tool_name.strip()



        tool_arguments = (

            add_vault_default_arguments(

                tool_name,

                tool_arguments,

            )

        )



        tool = registry.get(

            tool_name

        )



        if tool is None:

            tool_result: Dict[

                str,

                Any,

            ] = {

                "status": "error",

                "tool": tool_name,

                "error": (

                    f"Unknown tool: "

                    f"{tool_name}"

                ),

            }



        else:

            violation = (

                safety.check_tool_call(

                    tool_name,

                    tool_arguments,

                )

            )



            if (

                violation

                and violation.severity

                == "blocked"

            ):

                with st.chat_message(

                    "assistant",

                    avatar="🛡️",

                ):

                    st.error(

                        "Blocked: "

                        + violation.reason

                    )



                    if violation.suggestion:

                        st.caption(

                            violation.suggestion

                        )



                final_response = (

                    f"Tool `{tool_name}` was "

                    f"blocked: {violation.reason}"

                )



                return final_response



            if (

                violation

                and violation.severity

                == "warning"

            ):

                with st.chat_message(

                    "assistant",

                    avatar="⚠️",

                ):

                    st.warning(

                        violation.reason

                    )



            with st.chat_message(

                "assistant",

                avatar="🛠️",

            ):

                st.markdown(

                    f"**Step {step_number}: "

                    f"running `{tool_name}`**"

                )



                st.json(

                    tool_arguments

                )



            try:

                tool_result = (

                    registry.execute(

                        tool_name,

                        **tool_arguments,

                    )

                )



            except Exception as exc:

                log.exception(

                    "Tool execution failed: %s",

                    tool_name,

                )



                tool_result = {

                    "status": "error",

                    "tool": tool_name,

                    "error": (

                        f"{type(exc).__name__}: "

                        f"{exc}"

                    ),

                }



        if not isinstance(

            tool_result,

            dict,

        ):

            tool_result = {

                "status": "success",

                "tool": tool_name,

                "result": tool_result,

            }



        result_for_model = (

            format_tool_result_for_model(

                tool_name,

                tool_result,

            )

        )



        with st.chat_message(

            "assistant",

            avatar="📎",

        ):

            if (

                tool_result.get("status")

                == "success"

            ):

                st.markdown(

                    f"**Result — "

                    f"`{tool_name}`**"

                )



                st.code(

                    result_for_model[:5000],

                    language="json",

                )



            else:

                st.error(

                    f"Tool `{tool_name}` "

                    "failed: "

                    + str(

                        tool_result.get(

                            "error",

                            "Unknown error",

                        )

                    )

                )



        st.session_state.messages.append({

            "role": "tool_call",

            "content": (

                f"**Running tool** "

                f"`{tool_name}`\n"

                f"```json\n"

                f"{json.dumps(tool_arguments, indent=2, default=str)}"

                f"\n```"

            ),

        })



        st.session_state.messages.append({

            "role": "tool_result",

            "content": (

                f"**Result — "

                f"`{tool_name}`**\n"

                f"```json\n"

                f"{result_for_model[:5000]}"

                f"\n```"

            ),

        })



        working_messages.append({

            "role": "assistant",

            "content": response,

        })



        working_messages.append({

            "role": "user",

            "content": (

                "ORIGINAL USER REQUEST:\n"

                f"{original_user_request}\n\n"

                "AUTHORITATIVE LOCAL TOOL RESULT:\n"

                f"```json\n"

                f"{result_for_model}\n"

                f"```\n\n"

                "GROUNDING RULES:\n"

                "- Continue the original request "

                "using only confirmed local tool "

                "results and supplied local context.\n"

                "- Do not invent files, paths, "

                "commands, graph nodes, relationships, "

                "results, or external information.\n"

                f"- Active project root: "

                f"`{PROJECT_ROOT}`.\n"

                f"- Selected knowledge vault: "

                f"`{selected_vault_argument()}`.\n"

                "- Internet access and web search "

                "are unavailable.\n"

                "- Approved knowledge is stored in "

                "the vault and graph.\n"

                "- Knowledge candidates remain "

                "pending until operator review.\n"

                "- Request exactly one registered "

                "tool when more information is needed.\n"

                "- Return a normal answer only when "

                "the requested task is complete."

            ),

        })



    final_response = (

        f"The agent reached the maximum "

        f"of {max_steps} tool steps. "

        "Review the latest local tool "

        "results before continuing."

    )



    with st.chat_message(

        "assistant"

    ):

        st.warning(

            final_response

        )



    st.session_state.messages.append({

        "role": "assistant",

        "content": final_response,

    })



    return final_response





# ---------------------------------------------------------------------------

# Sidebar

# ---------------------------------------------------------------------------



def render_sidebar(

    *,

    registry: ToolRegistry,

    router: AgentRouter,

    memory: MemoryStore,

) -> None:

    with st.sidebar:

        st.markdown(

            "## ⚡ Air-Gapped Assistant"

        )



        st.caption(

            f"Model: `{CHAT_MODEL}`"

        )



        st.caption(

            f"Project: `{PROJECT_ROOT}`"

        )



        st.info(

            "Internet and web search are disabled.",

            icon="🔒",

        )



        st.markdown("---")

        st.markdown(

            "### 🤖 Agent Mode"

        )



        agent_names = (

            router.get_agent_names()

        )



        options = [

            "auto",

            *agent_names,

        ]



        labels = [

            "🔀 Auto-detect",

        ]



        for name in agent_names:

            agent = router.get_agent(

                name

            )



            if agent:

                labels.append(

                    f"{agent.icon} "

                    f"{agent.name}"

                )

            else:

                labels.append(name)



        selected_index = 0



        current_override = (

            st.session_state

            .agent_override

        )



        if current_override:

            try:

                selected_index = (

                    options.index(

                        current_override

                    )

                )

            except ValueError:

                selected_index = 0



        selected_agent = st.selectbox(

            "Agent",

            options,

            index=selected_index,

            format_func=lambda value: (

                labels[

                    options.index(value)

                ]

            ),

        )



        st.session_state.agent_override = (

            None

            if selected_agent == "auto"

            else selected_agent

        )



        st.markdown("---")

        st.markdown(

            "### 🕸️ Knowledge Vault"

        )



        st.session_state.knowledge_enabled = (

            st.toggle(

                "Enable knowledge vault",

                value=st.session_state

                .knowledge_enabled,

            )

        )



        if st.session_state.knowledge_enabled:

            st.session_state.knowledge_vault = (

                st.text_input(

                    "Vault path",

                    value=(

                        st.session_state

                        .knowledge_vault

                    ),

                    help=(

                        "Path relative to the "

                        "mo_bot project root."

                    ),

                )

            )



            vault_path = None



            try:

                vault_path = (

                    selected_vault_path()

                )



                if vault_path.exists():

                    st.success(

                        "Vault available",

                        icon="✅",

                    )

                else:

                    st.error(

                        "Vault path does not exist."

                    )



            except Exception as exc:

                st.error(

                    str(exc)

                )



            st.session_state.knowledge_mode = (

                st.selectbox(

                    "Retrieval mode",

                    [

                        "hybrid",

                        "lexical",

                        "graph",

                    ],

                    index=[

                        "hybrid",

                        "lexical",

                        "graph",

                    ].index(

                        st.session_state

                        .knowledge_mode

                    ),

                )

            )



            st.session_state[

                "knowledge_auto_retrieve"

            ] = st.toggle(

                "Auto-retrieve before answering",

                value=st.session_state[

                    "knowledge_auto_retrieve"

                ],

            )



            st.session_state[

                "knowledge_top_k"

            ] = st.slider(

                "Maximum initial results",

                min_value=1,

                max_value=30,

                value=int(

                    st.session_state[

                        "knowledge_top_k"

                    ]

                ),

                step=1,

            )



            st.session_state[

                "knowledge_graph_depth"

            ] = st.slider(

                "Graph expansion depth",

                min_value=0,

                max_value=6,

                value=int(

                    st.session_state[

                        "knowledge_graph_depth"

                    ]

                ),

                step=1,

            )



            if (

                vault_path

                and vault_path.exists()

            ):

                review_count = (

                    get_review_queue_count(

                        registry

                    )

                )



                st.metric(

                    "Pending review items",

                    review_count,

                )



                if st.button(
                    "Show review queue",
                    use_container_width=True,
                ):

                    result = registry.execute(

                        "get_review_queue",

                        vault_directory=(

                            selected_vault_argument()

                        ),

                        status="pending",

                        max_results=100,

                    )



                    st.session_state.messages.append({

                        "role": "tool_result",

                        "content": (

                            "**Knowledge review queue**\n"

                            f"```json\n"

                            f"{format_tool_result_for_model('get_review_queue', result)}"

                            f"\n```"

                        ),

                    })



                    st.rerun()

            st.caption(
                "Import `.md`, `.doc`, or `.docx` files into the vault as Obsidian-style source notes."
            )
            vault_uploads = st.file_uploader(
                "Import into knowledge vault",
                type=["md", "markdown", "txt", "doc", "docx"],
                accept_multiple_files=True,
                key="vault_import_uploader",
            )
            overwrite_vault = st.checkbox(
                "Overwrite existing vault notes with same name",
                value=False,
            )
            if st.button(
                "Import and index vault documents",
                use_container_width=True,
                disabled=not vault_uploads,
            ):
                with st.spinner("Importing documents and rebuilding graph index..."):
                    result = import_vault_documents(
                        vault_uploads,
                        overwrite=overwrite_vault,
                    )
                st.success(
                    f"Indexed {result['index_result'].get('notes_indexed', 0)} notes "
                    f"({result['index_result'].get('edge_count', 0)} graph links)."
                )

            if st.button(
                "Rebuild vault graph index",
                use_container_width=True,
            ):
                with st.spinner("Rebuilding knowledge graph..."):
                    result = reindex_selected_vault()
                st.success(
                    f"Indexed {result.get('notes_indexed', 0)} notes "
                    f"with {result.get('edge_count', 0)} links."
                )

            if st.button(
                "Analyze requirement coverage",
                use_container_width=True,
            ):
                with st.spinner("Tracing requirements, links, and verification evidence..."):
                    result = registry.execute(
                        "analyze_requirement_coverage",
                        vault_directory=selected_vault_argument(),
                    )
                st.session_state.messages.append({
                    "role": "tool_result",
                    "content": (
                        "**Requirement coverage analysis**\n"
                        f"```json\n{format_tool_result_for_model('analyze_requirement_coverage', result)}\n```"
                    ),
                })
                st.rerun()

        st.markdown("---")

        st.markdown(

            "### 📄 Temporary Documents"

        )



        st.caption(

            "Optional workspace RAG. "

            "These files are separate from "

            "the authoritative knowledge vault."

        )



        uploaded_files = (

            st.file_uploader(

                "Upload temporary documents",

                type=[

                    "txt",

                    "md",

                    "pdf",

                    "docx",

                    "doc",

                ],

                accept_multiple_files=True,

                label_visibility="collapsed",

            )

        )



        if st.button(

            "Process temporary documents",

            type="primary",

            use_container_width=True,

            disabled=not uploaded_files,

        ):

            with st.spinner(

                "Indexing temporary documents…"

            ):

                if process_uploaded_documents(

                    uploaded_files

                ):

                    st.success(

                        "Temporary documents indexed.",

                        icon="✅",

                    )

                else:

                    st.error(

                        "Document processing failed."

                    )



        if st.session_state.uploaded_files:

            with st.expander(

                (

                    "Active temporary documents "

                    f"({len(st.session_state.uploaded_files)})"

                ),

                expanded=False,

            ):

                for file_name in (

                    st.session_state

                    .uploaded_files

                ):

                    st.markdown(

                        f"- `{file_name}`"

                    )



            if st.button(

                "Clear temporary documents",

                use_container_width=True,

            ):

                clear_uploaded_documents()

                st.rerun()



        st.markdown("---")

        st.markdown(

            "### 🛠️ Local Tools"

        )



        st.session_state.tools_enabled = (

            st.toggle(

                "Enable tools",

                value=st.session_state

                .tools_enabled,

            )

        )



        if st.session_state.tools_enabled:

            st.caption(

                "Use `/tool_name` or ask "

                "the agent to use a local tool."

            )



            categories = (

                registry.categories()

            )



            for (

                category,

                names,

            ) in categories.items():

                icon = CATEGORY_ICONS.get(

                    category,

                    "🔧",

                )



                with st.expander(

                    f"{icon} "

                    f"{category.title()}",

                    expanded=False,

                ):

                    for name in names:

                        tool = registry.get(

                            name

                        )



                        if tool:

                            st.markdown(

                                f"**`/{tool.name}`**"

                            )



                            st.caption(

                                tool.description

                            )



        st.markdown("---")

        st.markdown(

            "### 🧠 Preference Memory"

        )



        memory_statistics = (

            memory.stats()

        )



        st.caption(

            (

                f"{memory_statistics.get('preferences', 0)} "

                "preferences"

            )

        )



        st.caption(

            (

                "Document knowledge is stored "

                "separately in the vault."

            )

        )



        if st.button(

            "Clear preference memory",

            use_container_width=True,

        ):

            if os.path.exists(

                memory.store_path

            ):

                os.remove(

                    memory.store_path

                )



            st.rerun()



        st.markdown("---")

        st.markdown(

            "### ✅ Quality"

        )



        st.session_state.verify_responses = (

            st.toggle(

                "Verify responses",

                value=st.session_state

                .verify_responses,

            )

        )



        st.markdown("---")

        st.markdown(

            "### ⚙️ Generation"

        )



        with st.expander(

            "Generation settings",

            expanded=False,

        ):

            st.session_state.params[

                "temperature"

            ] = st.slider(

                "Temperature",

                0.0,

                2.0,

                float(

                    st.session_state

                    .params["temperature"]

                ),

                0.1,

            )



            st.session_state.params[

                "top_p"

            ] = st.slider(

                "Top-p",

                0.0,

                1.0,

                float(

                    st.session_state

                    .params["top_p"]

                ),

                0.05,

            )



            st.session_state.params[

                "max_tokens"

            ] = st.slider(

                "Maximum output tokens",

                100,

                20000,

                int(

                    st.session_state

                    .params["max_tokens"]

                ),

                100,

            )



            st.session_state[

                "max_agent_steps"

            ] = st.slider(

                "Maximum tool steps",

                min_value=1,

                max_value=50,

                value=int(

                    st.session_state[

                        "max_agent_steps"

                    ]

                ),

                step=1,

            )



        st.markdown("---")



        if st.button(

            "🗑️ New conversation",

            use_container_width=True,

        ):

            save_conversation_summary(

                memory

            )



            st.session_state.messages = []

            st.session_state[

                "knowledge_context"

            ] = None

            st.session_state[

                "knowledge_sources"

            ] = []



            st.rerun()





# ---------------------------------------------------------------------------

# Conversation memory

# ---------------------------------------------------------------------------



def save_conversation_summary(

    memory: MemoryStore,

) -> None:

    messages = [

        message

        for message

        in st.session_state.messages

        if message.get("role")

        in {

            "user",

            "assistant",

        }

    ]



    if len(messages) < 4:

        return



    user_messages = [

        str(

            message.get(

                "content",

                "",

            )

        )[:100]

        for message in messages

        if message.get("role")

        == "user"

    ]



    summary = (

        "Topics: "

        + "; ".join(

            user_messages[:5]

        )

    )



    memory.save_conversation_summary(

        summary,

        len(messages),

    )





# ---------------------------------------------------------------------------

# Main chat

# ---------------------------------------------------------------------------



def render_existing_messages() -> None:

    for message in (

        st.session_state.messages

    ):

        role = message.get(

            "role"

        )



        content = str(

            message.get(

                "content",

                "",

            )

        )



        if role == "tool_call":

            with st.chat_message(

                "assistant",

                avatar="🛠️",

            ):

                st.markdown(content)



        elif role == "tool_result":

            with st.chat_message(

                "assistant",

                avatar="📎",

            ):

                st.markdown(content)



        elif role == "verification":

            with st.expander(

                "✅ Verification",

                expanded=False,

            ):

                st.caption(content)



        elif role in {

            "context",

            "agent_badge",

        }:

            continue



        else:

            with st.chat_message(

                role

            ):

                st.markdown(content)





def render_help(

    registry: ToolRegistry,

    router: AgentRouter,

) -> str:

    lines = [

        "**Available local tool commands:**",

        "",

    ]



    for tool in registry.list_tools():

        parameters = ""



        if tool["parameters"]:

            parameters = (

                " "

                + " ".join(

                    f"<{name}>"

                    for name

                    in tool[

                        "parameters"

                    ]

                )

            )



        lines.append(

            f"- `/{tool['name']}"

            f"{parameters}` — "

            f"{tool['description']}"

        )



    lines.extend([

        "",

        "**Agent modes:**",

    ])



    for agent in router.list_agents():

        lines.append(

            f"- {agent.icon} "

            f"{agent.name}"

        )



    lines.extend([

        "",

        "**Knowledge system:**",

        (

            "- The selected knowledge vault "

            "is the primary local source."

        ),

        (

            "- Internet and web search "

            "are unavailable."

        ),

        (

            "- Agent-generated knowledge "

            "is submitted to a review queue."

        ),

    ])



    return "\n".join(lines)





def render_chat(

    *,

    client: OllamaChatClient,

    registry: ToolRegistry,

    router: AgentRouter,

    memory: MemoryStore,

    safety: SafetyGuard,

    verifier: ResponseVerifier,

) -> None:

    render_existing_messages()



    prompt = st.chat_input(

        "Send a message… "

        "(type /help for tools)"

    )



    if not prompt:

        return



    st.session_state.messages.append({

        "role": "user",

        "content": prompt,

    })



    with st.chat_message(

        "user"

    ):

        st.markdown(prompt)



    if prompt.strip().lower() == "/help":

        help_text = render_help(

            registry,

            router,

        )



        with st.chat_message(

            "assistant"

        ):

            st.markdown(help_text)



        st.session_state.messages.append({

            "role": "assistant",

            "content": help_text,

        })



        return



    if st.session_state.tools_enabled:

        slash_command = (

            parse_slash_command(

                prompt,

                registry,

            )

        )



        if slash_command:

            (

                tool_name,

                tool_arguments,

            ) = slash_command



            agent = (

                router.get_agent(

                    st.session_state

                    .agent_override

                )

                if st.session_state

                .agent_override

                else router.route(

                    prompt

                )

            )



            preference_context = (

                memory.get_memory_context(

                    prompt

                )

            )



            system_prompt = (

                build_system_prompt(

                    agent_prompt=(

                        agent.system_prompt

                    ),

                    tool_block="",

                    uploaded_file_names=(

                        st.session_state

                        .uploaded_files

                    ),

                    preference_context=(

                        preference_context

                    ),

                    knowledge_active=(

                        st.session_state

                        .knowledge_enabled

                    ),

                    temporary_rag_active=(

                        st.session_state

                        .rag_pipeline

                        is not None

                    ),

                )

            )



            base_messages = [{

                "role": "system",

                "content": system_prompt,

            }]



            for message in (

                st.session_state.messages

            ):

                if message.get("role") in {

                    "user",

                    "assistant",

                }:

                    base_messages.append({

                        "role": (

                            message["role"]

                        ),

                        "content": (

                            message["content"]

                        ),

                    })



            execute_and_display_slash_tool(

                tool_name=tool_name,

                tool_arguments=(

                    tool_arguments

                ),

                registry=registry,

                safety=safety,

                client=client,

                llm_messages=base_messages,

            )



            return



    if st.session_state.agent_override:

        agent = router.get_agent(

            st.session_state

            .agent_override

        )



    else:

        agent = router.route(

            prompt

        )



    st.session_state.active_agent = agent.key

    if agent.key != "assistant":

        with st.chat_message(

            "assistant",

            avatar=agent.icon,

        ):

            st.caption(

                f"Routed to "

                f"**{agent.name}**"

            )



    knowledge_context = None

    knowledge_sources: List[

        Dict[str, Any]

    ] = []



    try:
        with st.spinner("Searching knowledge vault..."):
            (
                knowledge_context,
                knowledge_sources,
            ) = build_knowledge_context(
                prompt,
                registry,
            )

    except Exception as exc:

        log.exception(

            "Automatic knowledge retrieval failed"

        )



        with st.chat_message(

            "assistant",

            avatar="⚠️",

        ):

            st.caption(

                "Knowledge retrieval warning: "

                + str(exc)

            )



    st.session_state[

        "knowledge_context"

    ] = knowledge_context



    st.session_state[

        "knowledge_sources"

    ] = knowledge_sources



    uploaded_context = (

        get_uploaded_context(

            prompt

        )

    )



    preference_context = (

        memory.get_memory_context(

            prompt

        )

    )



    tool_block = (

        registry.get_tools_prompt_block(

            st.session_state

            .enabled_tools

        )

        if st.session_state

        .tools_enabled

        else ""

    )



    system_prompt = (

        build_system_prompt(

            agent_prompt=(

                agent.system_prompt

            ),

            tool_block=tool_block,

            uploaded_file_names=(

                st.session_state

                .uploaded_files

            ),

            preference_context=(

                preference_context

            ),

            knowledge_active=(

                st.session_state

                .knowledge_enabled

            ),

            temporary_rag_active=(

                st.session_state

                .rag_pipeline

                is not None

            ),

            skill_guidance=get_skill_guidance(prompt, agent.key),

        )

    )



    user_content_sections = [

        prompt

    ]



    if knowledge_context:

        user_content_sections.append(

            "<knowledge_context>\n"

            + knowledge_context

            + "\n</knowledge_context>"

        )



    if uploaded_context:

        user_content_sections.append(

            "<temporary_context>\n"

            + uploaded_context

            + "\n</temporary_context>"

        )



    user_content = "\n\n".join(

        user_content_sections

    )



    llm_messages: List[

        Dict[str, Any]

    ] = [{

        "role": "system",

        "content": system_prompt,

    }]



    for message in (

        st.session_state.messages

    ):

        role = message.get(

            "role"

        )



        if role in {

            "user",

            "assistant",

        }:

            llm_messages.append({

                "role": role,

                "content": str(

                    message.get(

                        "content",

                        "",

                    )

                ),

            })



        elif role == "tool_result":

            llm_messages.append({

                "role": "user",

                "content": (

                    "Previous local tool "

                    "result:\n"

                    + str(

                        message.get(

                            "content",

                            "",

                        )

                    )

                ),

            })



    if llm_messages:
        llm_messages[-1] = {
            "role": "user",
            "content": user_content,
        }

    llm_messages = cap_message_payload(llm_messages)

    if st.session_state.tools_enabled:

        full_response = (

            run_agent_tool_loop(

                client=client,

                registry=registry,

                safety=safety,

                messages=llm_messages,

                max_steps=int(

                    st.session_state[

                        "max_agent_steps"

                    ]

                ),

            )

        )



    else:

        with st.chat_message(

            "assistant"

        ):

            placeholder = st.empty()



            try:

                full_response = (

                    stream_model_response(

                        client,

                        llm_messages,

                        placeholder=(

                            placeholder

                        ),

                    )

                )



            except RuntimeError as exc:

                full_response = str(exc)



        st.session_state.messages.append({

            "role": "assistant",

            "content": full_response,

        })



    if (

        st.session_state

        .verify_responses

        and len(

            full_response.split()

        ) > 10

    ):

        combined_context = "\n\n".join(

            value

            for value in [

                knowledge_context,

                uploaded_context,

            ]

            if value

        ) or None



        verification_result = (

            verifier.verify(

                full_response,

                prompt,

                combined_context,

                rag_active=bool(

                    combined_context

                ),

            )

        )



        with st.expander(

            (

                "✅ Confidence: "

                f"{verification_result.confidence_label} "

                f"({verification_result.score:.0%})"

            ),

            expanded=False,

        ):

            st.caption(

                verification_result

                .to_display()

            )



        st.session_state.messages.append({

            "role": "verification",

            "content": (

                verification_result

                .to_display()

            ),

        })



    badges: List[str] = []



    if knowledge_context:

        badges.append(

            "🕸️ local knowledge"

        )



    if uploaded_context:

        badges.append(

            "📄 temporary documents"

        )



    if badges:

        st.caption(

            "Response grounded with "

            + " and ".join(badges)

            + "."

        )





# ---------------------------------------------------------------------------

# Application

# ---------------------------------------------------------------------------



def main() -> None:

    st.set_page_config(

        page_title=(

            "Air-Gapped AI Assistant"

        ),

        page_icon="⚡",

        layout="wide",

        initial_sidebar_state=(

            "expanded"

        ),

    )



    ensure_directories()
    initialize_state()

    os.environ.setdefault(
        "MO_BOT_ALLOWED_ROOTS",
        ",".join(
            {
                str(PROJECT_ROOT),
                str((PROJECT_ROOT / DEFAULT_KNOWLEDGE_VAULT).resolve()),
            }
        ),
    )

    vault_path = PROJECT_ROOT / DEFAULT_KNOWLEDGE_VAULT
    graph_db = vault_path / "_system" / "graph.sqlite"
    if not graph_db.exists():
        try:
            index_vault(vault_path)
        except Exception:
            log.exception("Initial vault indexing failed")



    client = OllamaChatClient(

        base_url=OLLAMA_URL,

        model=CHAT_MODEL,

    )



    registry = ToolRegistry()

    router = AgentRouter()

    memory = MemoryStore()

    safety = SafetyGuard()

    verifier = ResponseVerifier()



    render_sidebar(

        registry=registry,

        router=router,

        memory=memory,

    )



    title_column, status_column = (

        st.columns(

            [3, 2]

        )

    )



    with title_column:

        st.title(

            "⚡ Air-Gapped AI Assistant"

        )



    with status_column:

        status_badges = [

            "🔒 Air-gapped"

        ]



        if (

            st.session_state

            .knowledge_enabled

        ):

            status_badges.append(

                "🕸️ Knowledge"

            )



        if (

            st.session_state

            .rag_pipeline

            is not None

        ):

            status_badges.append(

                "📄 Temp RAG"

            )



        if (

            st.session_state

            .tools_enabled

        ):

            status_badges.append(

                "🛠️ Tools"

            )



        preference_statistics = (

            memory.stats()

        )



        if (

            preference_statistics

            .get(

                "preferences",

                0,

            )

            > 0

        ):

            status_badges.append(

                "🧠 Preferences"

            )



        st.markdown(

            " · ".join(

                status_badges

            )

        )



    if not st.session_state.messages:

        st.markdown(

            """

            <div style="

                text-align:center;

                padding:2rem 1rem 1rem;

            ">

                <h3 style="color:#888;">

                    Local knowledge, tools, and Ollama

                </h3>

                <p style="

                    color:#aaa;

                    font-size:0.9rem;

                ">

                    Ask about the knowledge vault,

                    use <code>/help</code> for local tools,

                    or upload temporary documents.

                </p>

            </div>

            """,

            unsafe_allow_html=True,

        )



    render_chat(

        client=client,

        registry=registry,

        router=router,

        memory=memory,

        safety=safety,

        verifier=verifier,

    )





if __name__ == "__main__":

    main()
