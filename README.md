# Fine-Print & Dark-Pattern Shield

An AI consumer-protection MVP that analyzes checkout pages, Terms & Conditions, and contract/loan/rental PDFs to uncover hidden fees, auto-renewal traps, pre-checked dark patterns, and unfavorable legal clauses.

## Project Structure

```text
├── backend/
│   ├── .env.example          # LLM & Database environment variables
│   ├── auditor.py            # PyMuPDF PDF extraction + OpenAI/Gemini JSON auditor
│   ├── main.py               # FastAPI server, CORS, REST endpoints & static UI
│   ├── models.py             # SQLAlchemy models (User, AuditLog)
│   ├── requirements.txt      # Python dependencies
│   ├── schemas.py            # Strict Pydantic schemas for AI output & API payloads
│   └── static/
│       └── index.html        # Single-page PDF Dropzone & Fine-Print UI (Tailwind CDN)
├── extension/
│   ├── manifest.json         # Chrome Manifest V3 configuration
│   ├── popup.html            # Extension popup UI
│   ├── popup.js              # DOM + pre-checked input extractor & API client
│   └── styles.css            # Extension popup styling
└── README.md
```

---

## 1. Backend Setup & Run Instructions

### Prerequisites
- Python 3.11+
- An OpenAI API key or a Google Gemini API key (via Gemini's OpenAI-compatible endpoint)

### Steps
```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# Edit .env and set LLM_API_KEY, LLM_BASE_URL, LLM_MODEL (and optionally DATABASE_URL)
```

Start the FastAPI server:
```bash
uvicorn main:app --reload --host 127.0.0.1 --port 8000
```

Open the Web PDF Dropzone in your browser:
- **Web UI:** [http://127.0.0.1:8000](http://127.0.0.1:8000)
- **Interactive API Docs (Swagger):** [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)

### Environment Variables (`backend/.env`)
| Variable | Description | Default |
|---|---|---|
| `LLM_API_KEY` | API key for OpenAI or Gemini | *(required)* |
| `LLM_BASE_URL` | OpenAI-compatible base URL (leave blank for OpenAI default) | Gemini OpenAI-compat URL in `.env.example` |
| `LLM_MODEL` | Model name (e.g. `gemini-2.5-flash` or `gpt-4o-mini`) | `gemini-2.5-flash` |
| `DATABASE_URL` | SQLAlchemy DB URL (SQLite locally or `postgresql://...`) | `sqlite:///./shield_audits.db` |

---

## 2. Chrome Extension Setup (Unpacked)

1. Ensure the FastAPI backend is running on `http://127.0.0.1:8000`.
2. Open Google Chrome and navigate to `chrome://extensions/`.
3. Enable **Developer mode** (toggle in the top-right corner).
4. Click **Load unpacked** and select the `extension/` folder in this repository.
5. Navigate to any checkout page, SaaS pricing page, or Terms & Conditions page.
6. Click the **Fine-Print & Dark-Pattern Shield** extension icon, choose `English` or `Hindi`, and click **Scan Current Page**.

---

## 3. API Endpoints

- `GET /` — Serves the Web PDF Dropzone UI.
- `GET /health` — Health check (`{"status": "healthy"}`).
- `POST /api/v1/audit/text` — Audits webpage DOM text + pre-checked inputs or pasted fine print.
- `POST /api/v1/audit/pdf` — Extracts text from an uploaded PDF via `pymupdf` (`fitz`) and runs the audit.
- `GET /api/v1/history` — Returns recent audit logs from SQLite/PostgreSQL.
