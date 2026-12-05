# Project Echo — AI-Powered Organizational Memory System

**Project Echo** transforms scattered organizational knowledge (meetings, emails, RFCs/ADRs, chat discussions, reports, and onboarding guides) into a centralized, evolving, role-aware **Organizational Memory System**.

## Implemented Capabilities

1. **Knowledge Graph (`echo/intelligence.py`, `echo/store.py`)**
   - Automatically extracts and connects **People, Teams, Projects, Decisions, Technologies, and Documents** with typed relationships (`AUTHORED`, `MEMBER_OF`, `WORKS_ON`, `USES_TECH`, `MADE_DECISION`, `GOVERNS_PROJECT`, `SUPERSEDES`, `CONFLICTS_WITH`).
   - Interactive Canvas 2D force-directed explorer with node-type filters, dragging, zoom/pan, and 1-hop relationship inspection.
2. **Memory Evolution (`echo/intelligence.py`)**
   - Tracks atomic organizational claims with temporal validity (`valid_from`, `valid_to`, `status`: `active` / `superseded`).
   - Preserves historical decisions and specs while marking newer superseding updates active via `SUPERSEDES` edges.
3. **Conflict Detection (`echo/intelligence.py`)**
   - Detects contradictory or outdated claims across documents (e.g., stale onboarding handbook or marketing deck disagreeing with newer ADRs).
   - Provides side-by-side comparison and one-click resolution (`Supersede Older` or `Keep Both Contextual`).
4. **Decision Intelligence (`echo/intelligence.py`, `echo/search.py`)**
   - Extracts structured Decision Records capturing **rationale (why)**, **rejected alternatives**, **trade-offs**, **owner**, and **approvers**.
5. **Proactive Knowledge Discovery (`echo/intelligence.py`)**
   - Surfaces cross-team overlapping work, stale documentation alerts, single-owner decision risks (bus factor), and cross-team ripple effects without requiring an explicit search.
6. **Personalized Retrieval & Privacy/RBAC (`echo/store.py`, `echo/search.py`)**
   - Enforces strict Role-Based Access Control across `public`, `internal`, `team_restricted`, and `confidential` tiers **before** search ranking or LLM prompt assembly.
   - Logs all queries and withheld record counts in a live Privacy Audit Log.
7. **Hybrid AI Engine & Adaption Labs Integration (`echo/llm.py`)**
   - Supports **Adaption Labs** (`https://adaptionlabs.ai/app` via `https://api.prod.adaptionlabs.ai/api/v1` Responses & Chat Completions APIs) with hosted models (`deepseek-v4-flash`, `qwen3.5-397b`, `gemma-4-31b-it`, `glm-5.3-flash`, `glm-5.2`) and custom `stack:<slug>` inference stacks, plus **Google Gemini** (`GEMINI_API_KEY`) and **OpenAI** (`OPENAI_API_KEY`).
   - Works **100% offline** out of the box via a deterministic BM25 + GraphRAG + structured NLP fallback engine when no key is configured.
8. **Productivity Hub (`echo/intelligence.py`, `static/index.html`)**
   - Automatically mines **Action Items & Follow-Ups** from ingested meetings, emails, RFCs, and reports with RBAC-filtered task tracking.
   - Generates **1-Click Role-Personalized Catch-Up Briefings** (`/api/briefing`) summarizing missed updates, priorities, and blockers.

## Quick Start (Desktop App or Web Server)

### Option A: Launch Standalone Desktop App (Recommended)
Double-click **`Launch Project Echo.bat`** in the project folder, or run:

```powershell
.venv\Scripts\python.exe desktop_app.py
```

This starts the backend automatically on an available port and opens **Project Echo** in a dedicated standalone application window (closing the window shuts down the local server cleanly). You can also run `create_desktop_shortcut.ps1` to place a **Project Echo** shortcut on your Windows Desktop, or install it as a PWA from Edge/Chrome (`manifest.json`).

### Option B: Run as a Web Server

```powershell
.venv\Scripts\python.exe run.py
```

Open **http://127.0.0.1:8000** in your browser (Swagger API docs are at **http://127.0.0.1:8000/docs**).

## Running Tests

```powershell
.venv\Scripts\pytest.exe -v
```
