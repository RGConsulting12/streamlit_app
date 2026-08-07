# MCP-AG Air-Gapped Assistant

Local Streamlit chatbot for air-gapped environments. It uses **Ollama** (`gpt-oss:20b` by default), an **Obsidian-style knowledge vault**, and optional temporary document RAG.

## Features

- Local chat with `OllamaChatClient`
- Multi-agent routing (`agent_router.py`)
- MCP-style local tools (`tool_functions.py`)
- Knowledge vault with wikilinks, tags, frontmatter, and graph indexing
- Import `.md`, `.txt`, `.docx`, and `.doc` into the vault
- Temporary uploaded-document RAG with Ollama embeddings
- Preference memory, safety checks, and response verification

## Quick start

```bash
cd /path/to/mcp-ag
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Start Ollama and pull models
ollama pull gpt-oss:20b
ollama pull nomic-embed-text

# Build the initial vault graph
python3 -c "from vault_indexer import index_vault; print(index_vault('knowledge_vault'))"

# Run the Streamlit app
streamlit run stream-app.py
```

## Environment variables

| Variable | Default | Purpose |
|----------|---------|---------|
| `MO_BOT_PROJECT_ROOT` | this directory | Project root for path checks |
| `OLLAMA_BASE_URL` | `http://127.0.0.1:11434` | Ollama API URL |
| `OLLAMA_CHAT_MODEL` | `gpt-oss:20b` | Chat model |
| `OLLAMA_EMBED_MODEL` | `nomic-embed-text` | Embedding model for temp RAG |
| `MO_BOT_KNOWLEDGE_VAULT` | `knowledge_vault` | Vault path relative to project root |
| `MO_BOT_ALLOWED_ROOTS` | project root + vault | Allowed filesystem roots for tools |

## Knowledge vault workflow

1. Put markdown notes in `knowledge_vault/notes`, `processes`, or `procedures`.
2. Import Word or markdown files through the sidebar **Import into knowledge vault**.
3. Rebuild the graph index so `search_knowledge` can find nodes, tags, wikilinks, and source excerpts.
4. Ask questions like:
   - "What processes are documented?"
   - "Summarize the sample procedure."
   - "Which notes link to sample-process?"

## Obsidian-style conventions

- YAML frontmatter for `title`, `type`, `tags`, `aliases`
- `[[wikilinks]]` between notes
- `#tags` in note bodies
- Headings become graph `section` nodes linked to their parent note

## API service

```bash
uvicorn agent_service:app --host 127.0.0.1 --port 8080
```

Endpoints:

- `GET /health`
- `POST /vault/reindex`
- `POST /documents/query`
- `POST /run`

## Bulk import for Jira / Confluence corpora

For large imports (thousands of tickets or Confluence exports), use the CLI instead of the Streamlit uploader:

```bash
python3 bulk_import.py --source /path/to/jira-md-export --target-subdir jira
python3 bulk_import.py --source /path/to/confluence-docs --target-subdir confluence
```

This preserves subdirectory structure, rebuilds the graph, and creates an FTS5 index for fast search.

## Troubleshooting empty model output

If the UI appears to process but shows no answer:

1. Confirm Ollama is running: `curl http://127.0.0.1:11434/api/tags`
2. Ensure `gpt-oss:20b` is pulled: `ollama pull gpt-oss:20b`
3. Rebuild the vault index after large imports (sidebar or `python3 bulk_import.py ...`)
4. The app now disables hidden reasoning mode and retries with a direct Ollama call when streaming returns empty text

Large vaults can exceed context limits; retrieval is capped at 24,000 characters by default (`MO_BOT_MAX_KNOWLEDGE_CONTEXT_CHARS`).

## Agents and bundled skills

The assistant combines **specialized agents** with **bundled skills** in `skills/`. Everything runs from this directory — no parent-repo paths required.

| Agent | Best for | Skills applied |
|-------|----------|----------------|
| **Requirements Analyst** | FR/NFR, traceability, coverage | `spec-driven-development`, `planning-and-task-breakdown` |
| **Systems Architect** | Apps, zones, dependencies | `documentation-and-adrs`, `context-engineering` |
| **Interface Analyst** | OpenAPI, endpoints, protocols | `api-and-interface-design` |
| **Compliance Auditor** | Verification gaps, evidence | `test-driven-development`, `spec-driven-development` |
| **Planner** | Runbooks, procedures | `planning-and-task-breakdown` |

Project skill: `skills/airgap-vault-analysis/SKILL.md` documents the full vault workflow.

Additional bundled skills: `spec-driven-development`, `documentation-and-adrs`, `api-and-interface-design`, `planning-and-task-breakdown`, `test-driven-development`, `context-engineering`, `using-agent-skills`.

## Requirements traceability

Search alone does not answer “are requirements met?” The traceability layer connects:

- tickets (`PROJ-####`, wikilinks, Depends on / Blocks)
- requirements (`FR-1`, `NFR-1`, `R1`, acceptance criteria)
- verifications (`RET-01`, test cases)
- components and architecture notes

```bash
python3 traceability_report.py knowledge_vault
python3 traceability_report.py knowledge_vault --ticket PROJ-1108
python3 traceability_report.py knowledge_vault --requirement FR-1
```

Coverage statuses: `met`, `partial`, `unmet`, `unknown`. Use **Analyze requirement coverage** in the Streamlit sidebar or ask the agent to run `analyze_requirement_coverage`.

`.docx` is supported via `python-docx`. Legacy `.doc` files require `antiword` or `catdoc` on `PATH`, or convert them to `.docx`/`.md` first.

## Project layout

```text
mcp-ag/
  stream-app.py          # Streamlit UI
  llm_client.py          # Ollama client
  agent_router.py        # Agent personas
  tool_functions.py      # Local tools + vault search
  vault_parser.py        # Obsidian-style parsing
  vault_indexer.py       # Graph builder
  memory_store.py        # Preference memory
  rag_pipeline.py        # Temporary document embeddings
  safety.py              # Tool safety checks
  verification.py        # Response confidence heuristics
  traceability.py        # Requirement coverage + ticket connection graph
  traceability_report.py # CLI coverage reports
  corpus_audit.py        # Document quality audit
  knowledge_vault/       # Local knowledge base
```
