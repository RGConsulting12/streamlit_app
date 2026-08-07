---
title: "Sample Procedure"
type: procedure
owner: "Operations"
status: draft
---

# Sample Procedure

## Prerequisites

1. Local Ollama running with `gpt-oss:20b`
2. Vault graph indexed from the Streamlit sidebar

## Steps

1. Import `.doc` or `.md` files into the knowledge vault.
2. Click **Import and index vault documents** or **Rebuild vault graph index**.
3. Ask the assistant to explain processes, procedures, or source content.
4. Use `search_knowledge`, `read_source_passage`, and graph tools for deeper review.

## Verification

Confirm the assistant cites `[LOCAL SOURCE]` or `[KNOWLEDGE NODE]` blocks from retrieved context.

#procedure #sample
