"""FastAPI service for local document Q&A and lightweight engineering tasks."""

from __future__ import annotations

import os
from pathlib import Path
from typing import List, Optional

from fastapi import FastAPI
from pydantic import BaseModel, Field

from agent_router import AgentRouter
from llm_client import OllamaChatClient
from tool_functions import ToolRegistry
from vault_indexer import ensure_vault_layout, index_vault

PROJECT_ROOT = Path(
    os.environ.get("MO_BOT_PROJECT_ROOT", str(Path(__file__).resolve().parent))
).expanduser().resolve()
OLLAMA_URL = os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
OLLAMA_MODEL = os.environ.get("OLLAMA_CHAT_MODEL", "gpt-oss:20b")
DEFAULT_VAULT = os.environ.get("MO_BOT_KNOWLEDGE_VAULT", "knowledge_vault")

TASK_INSTRUCTIONS = {
    "answer": "Answer the question directly using only the supplied local source passages.",
    "summarize": "Summarize the supplied local source passages for an operator.",
    "extract_processes": "Identify processes, owners, inputs, outputs, and dependencies from the sources.",
    "extract_procedures": "Identify step-by-step procedures, prerequisites, and controls from the sources.",
}

app = FastAPI(title="MCP-AG Local Agent Service", version="0.3.0")
client = OllamaChatClient(base_url=OLLAMA_URL, model=OLLAMA_MODEL)
registry = ToolRegistry()
router = AgentRouter()
vault_path = PROJECT_ROOT / DEFAULT_VAULT
ensure_vault_layout(vault_path)


class AgentRequest(BaseModel):
    objective: str
    required_actions: List[str] = Field(default_factory=list)


class DocumentQueryRequest(BaseModel):
    question: str = Field(min_length=1)
    collection_directory: str = Field(default=DEFAULT_VAULT)
    task_type: str = Field(default="answer")
    top_k: int = Field(default=6, ge=1, le=20)


@app.get("/health")
def health() -> dict:
    return {
        "status": "healthy",
        "project_root": str(PROJECT_ROOT),
        "model": OLLAMA_MODEL,
        "vault": str(vault_path),
        "document_task_types": sorted(TASK_INSTRUCTIONS),
    }


@app.post("/vault/reindex")
def reindex_vault() -> dict:
    return index_vault(vault_path)


@app.post("/run")
def run_agent(request: AgentRequest) -> dict:
    agent = router.route(request.objective)
    messages = [
        {"role": "system", "content": agent.system_prompt},
        {"role": "user", "content": request.objective},
    ]
    result = client.chat_result(messages=messages, tools=None)
    return {
        "status": result.get("status"),
        "agent": agent.name,
        "response": result,
        "required_actions": request.required_actions,
    }


@app.post("/documents/query")
def query_documents(request: DocumentQueryRequest) -> dict:
    if request.task_type not in TASK_INSTRUCTIONS:
        return {
            "status": "error",
            "error": f"Unsupported task type: {request.task_type}",
            "supported_task_types": sorted(TASK_INSTRUCTIONS),
        }

    vault_directory = str((PROJECT_ROOT / request.collection_directory).resolve())
    search_result = registry.execute(
        "search_knowledge",
        query=request.question,
        vault_directory=vault_directory,
        top_k=request.top_k,
    )
    if search_result.get("status") != "success":
        return search_result

    import json

    payload = json.loads(search_result["result"])
    sections: List[str] = []
    for index, item in enumerate(payload.get("results", []), start=1):
        if item.get("result_type") == "source_note":
            sections.append(
                f"[SOURCE {index}] {item.get('path')}\n"
                + "\n".join(
                    match.get("text", "")
                    for match in item.get("matches", [])
                    if isinstance(match, dict)
                )
            )
        elif item.get("result_type") == "graph_node":
            node = item.get("node", {})
            sections.append(
                f"[NODE {index}] {node.get('label')} ({node.get('type')})\n"
                f"Path: {node.get('path')}"
            )

    source_context = "\n\n".join(sections).strip()
    if not source_context:
        return {
            "status": "error",
            "error": "No local sources matched the question.",
            "search_result": payload,
        }

    grounded = client.generate_grounded_answer(
        question=request.question,
        source_context=source_context,
        task_instruction=TASK_INSTRUCTIONS[request.task_type],
    )
    return {
        "status": grounded.get("status"),
        "task_type": request.task_type,
        "question": request.question,
        "sources_found": len(payload.get("results", [])),
        "answer": grounded.get("content"),
        "diagnostics": grounded,
        "search_result": payload,
    }
