# Third-Party Components, APIs, Privacy & AI Disclosures

In compliance with hackathon guidelines requiring full disclosure of existing components, libraries, APIs, and data privacy controls:

## 1. Python Libraries & Frameworks
- **FastAPI** (`fastapi`): REST API framework and OpenAPI schema generation.
- **Uvicorn** (`uvicorn`): ASGI web server.
- **Pydantic** (`pydantic`): Typed schema validation for organizational records, queries, and responses.
- **HTTPX** (`httpx`): HTTP client used exclusively when optional cloud LLM APIs (Gemini / OpenAI) are enabled by the user.
- **Pytest** (`pytest`): Automated unit and integration testing.
- **Python Standard Library**: `sqlite3` (local embedded database), `re`, `math`, `hashlib`, `json`, `threading`, `collections`, `datetime`.

## 2. Frontend Assets
- **Zero external CDNs**: `static/index.html`, `static/styles.css`, and `static/app.js` are authored natively using standard HTML5, CSS3, and Canvas 2D without external UI frameworks or CDN scripts.

## 3. External AI APIs (Optional Hybrid Mode)
- **Adaption Labs API** (`api.prod.adaptionlabs.ai/api/v1` — `https://adaptionlabs.ai/app`) — optional, activated only when `ADAPTION_API_KEY` is provided (supports hosted models and custom `stack:<slug>` inference stacks).
- **Google Gemini REST API** (`generativelanguage.googleapis.com`) — optional, activated only when `GEMINI_API_KEY` is provided.
- **OpenAI Chat Completions API** (`api.openai.com`) — optional, activated only when `OPENAI_API_KEY` is provided.
- **Offline Fallback**: By default (without API keys), all extraction, GraphRAG retrieval, conflict detection, memory evolution, action extraction, and synthesis run locally using deterministic algorithms.

## 4. Data Privacy & Security Architecture
- Every document carries a `team` owner and `sensitivity` tier (`public`, `internal`, `team_restricted`, `confidential`).
- Role-Based Access Control (RBAC) filters documents, claims, decisions, conflicts, and Knowledge Graph nodes/edges **prior** to retrieval scoring and **prior** to assembling any external LLM prompt, preventing unauthorized cross-team or confidential data leakage.
- All queries and redaction counts are recorded in a local `audit_logs` table.
