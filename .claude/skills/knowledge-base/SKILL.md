---
name: knowledge-base
description: Build or change the knowledge base (RAG) — ingest store policies/FAQ, chunk, embed, hybrid search, rerank, confidence gate, citations, evaluation. Ported from DocuMind (github.com/ahmad-7c/Multi_tenant_RAG). Use for any retrieval or KB work.
context: fork
agent: general-purpose
model: opus
---

Retrieval quality and calibration need the deepest reasoning → Opus.

Source to port from: `ahmad-7c/Multi_tenant_RAG` (`app/services/{chunking,cleaning,embedding,retrieval,reranker,citations}.py`,
`eval/`, and their tests). Clone it to a temp folder outside this repo with `gh repo clone`.

1. Port into `src/support_agent/kb/`, keeping DocuMind's design and comments where they still apply:
   parent-child chunking, vector leg (HNSW, `<=>`) + keyword leg (`websearch_to_tsquery`), RRF by rank,
   rerank, confidence gate, citations.
2. **Remove** multi-tenancy (`org_id`), Celery, S3, uploads, Gemini generation, cache, usage. Single brand.
3. Keep provider interfaces with **fake** implementations for tests. Embeddings: Gemini
   `gemini-embedding-001` (`GEMINI_API_KEY`); reranker: passthrough by default, Cohere optional.
4. Ingestion is a CLI command over `knowledge/*.md` (store policies). Only policy text is embedded —
   never customer data (free-tier API).
5. Rewrite the golden set with store questions (returns, shipping, warranty, payment) including
   near-miss questions; recalibrate the gate threshold from the eval run, not by feel.
6. Port tests with the code, tests first for anything new. Do not commit.
