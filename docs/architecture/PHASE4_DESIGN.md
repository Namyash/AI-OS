# Phase 4 Design Note: Persistent AI Memory

- **Reuses existing SQLite schema & FTS5 indexes** (`conversations`, `messages_fts`, `memories`, `memories_fts`, `documents`, `document_chunks`, `chunks_fts`, `app_settings`).
- **M4.1 (`backend/memory/history.py`):** FTS5 search with safe query quoting, archive/unarchive, cascading delete (verified absent from `messages_fts`), and JSON export.
- **M4.2 (`backend/memory/budget.py`):** Fixed prompt budget allocation (40% recent messages, 10% summary, 20% memories, 25% documents, 5% reserve) with fresh rolling summary so errors never compound across long conversations.
- **M4.4 (`backend/memory/documents.py`):** SHA-256 fingerprint sync (new/changed/deleted), stdlib-only extraction for text/markdown/JSON/CSV plus `.docx`/`.xlsx` XML (with pluggable PDF extractor hook), 300–500 token chunking with page/section tracking, and atomic all-or-nothing transactions.
- **M4.5 (`backend/memory/retrieval.py`):** Pluggable `VectorStore` combined with FTS5 lexical search, ranked by relevance, age, importance, and project with near-duplicate removal. Every returned document excerpt carries citation metadata and `source="untrusted"` for automatic taint tracking.
- **M4.6 (`backend/memory/facts.py`):** Hard secret/password/key gate before storage, pause/category toggles in `app_settings`, duplicate rejection, superseding without deleting history, expiry filtering, and strict `pending_review` enforcement for uncertain `model_inferred` assumptions.
- **M4.7 (`backend/api/memory.py`, `frontend/src/features/memory/`):** Search, confirm, edit, delete, export, pause remembering, and disable categories.
