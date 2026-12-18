# Focalize

On-device email triage. **Vite + React** is the primary UI (Gmail-style, light mode).
The Python engine (redaction, SQLite, local Ollama / llama.cpp AI summarization) sits behind a local API.

Download & Release Portal: **https://akshaya-1141.github.io/focalize/** ([Releases](https://github.com/Akshaya-1141/focalize/releases))

This app is meant to run **on your PC**, not in a cloud VM. `http://127.0.0.1:4321` only works on the machine where you start the server.

User journey: **Install → Open → Sign up / Sign in → Priority / Completed / Favourites → Search → Mark as completed**.

## Run on your PC

Need **Python 3.10+** and **Node 20+**.

### Windows (PowerShell)

```powershell
py -3.10 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

cd ui
npm install
npm run build
cd ..

.\scripts\serve.ps1
```

Open **http://127.0.0.1:4321** in the browser **on the same PC**.

### Linux / macOS

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cd ui && npm install && npm run build && cd ..
chmod +x scripts/serve.sh
./scripts/serve.sh
```

Open **http://127.0.0.1:4321**.

First screen is **Sign up** (new device) or **Sign in** (returning). That account is local SQLite + hashed password — not Google. Connect Gmail, Outlook, or Yahoo from the account menu after you sign in (app password).

## Architecture

```
ui/                         Vite React TypeScript (primary chrome)
server.py                   FastAPI (UI dist + /api)
modules/auth.py             Local Sign up / Sign in (PBKDF2)
modules/security.py         In-RAM redaction
modules/attachments.py      PDF (text + tables + scanned OCR/Vision), DOCX/DOC/ODT/RTF, XLSX/XLS/ODS/CSV/TSV, PPTX/ODP, ICS, EML, ZIP, Images
modules/contacts.py         Reply-to email/phone from headers and text
modules/classify.py         Promo vs important/critical (Priority vs All mail)
modules/database.py         SQLite, HITL pins, complete, favorites, exact search, dashboard
modules/ai_engine.py        Local Ollama (text + vision) & llama.cpp full-content summarization
modules/calendar_export.py  RFC 5545 .ics + VALARM (API only; UI hidden)
modules/pipeline.py         Ingest & AI enrichment
```

Priority shows urgency ≥ 4 or HITL pins. Completed is mail you mark done. Search is whole-word + dates only.

## Viva

1. Offline after local model weights are present (`llama3.1`, `qwen2.5vl:3b` via Ollama or GGUF).
2. Sign up / Sign in is device-only. Then the Gmail-style list.
3. Empty list is `No messages` — no sample rows by default.
4. Pin `@college.edu` still forces urgency 5 and runs full-content AI extraction.
5. Add to Calendar is built in the backend (`/api/calendar.ics`) but hidden in the UI.
