# PermitPilot

PermitPilot is a self-hosted prototype for preparing and reviewing residential permit packets. It checks uploaded PDFs for missing documents, inconsistent fields, and likely corrections. It returns a readiness score and a report with findings and page references.

## What it does

- **Light scan** classifies the packet, checks the jurisdiction's document requirements, and validates fields across documents.
- **Deep scan** adds permit-specific plan checks and cross-sheet consistency review. It can also retrieve policy citations when local policy corpora are installed.
- **Permit Builder** guides project intake, identifies required documents, and generates drafts or handoff briefs for supported workflows.

| Jurisdiction | Scanner workflows | Permit Builder |
| --- | ---: | --- |
| San José, California | 9 | Disabled in this release |
| San Francisco, California | 5 | Disabled in this release |
| Austin, Texas | 8 | Available |
| New York City | 8 | Available |

The applicant selects the jurisdiction. The workflow registry uses that selection and the permit type to choose the checklist and review path. See the [coverage matrix](docs/coverage_matrix.md) for individual workflows and drafting capabilities.

## Run locally

Use Python 3.11+, Node.js 22+, Poppler for PDF rendering, and Tesseract for OCR.

From the repository root, set up the API:

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
```

Set `ANTHROPIC_API_KEY` in `backend/.env` to your own key to run scans and use model-assisted intake. Then start the API from `backend/`:

```bash
python -m uvicorn main:app --reload --port 8000
```

In a second terminal from the repository root, start the web app:

```bash
cd frontend
cp .env.example .env
npm ci
npm run dev
```

Open [the web app](http://localhost:5173). The API exposes [interactive documentation](http://localhost:8000/docs) and a [health endpoint](http://localhost:8000/health).

The local configuration uses SQLite and local file storage. Reviews run through FastAPI background tasks. PostgreSQL, S3-compatible storage, Redis-backed rate limiting, Stripe, Google sign-in, and Resend are configurable. The example environment files are for local development. For a hosted instance, supply your own domains, support links, credentials, and deployment settings.

The release includes the product code and jurisdiction checklists. The original marketing site, guide articles, sample report, real permit packets, and collected policy corpora are excluded. The scanner still runs its document and plan checks. To enable policy retrieval, prepare the configured corpus files under `backend/data/embeddings/` from sources you have permission to use.

## Run tests

From `backend/`, with the virtual environment active:

```bash
python -m pip install -r requirements-dev.txt
export ANTHROPIC_API_KEY=test-key DEBUG=true
export DATABASE_URL=sqlite+aiosqlite:///./data/permitpilot-test.db
python -c "import asyncio; from main import startup; asyncio.run(startup())"
python -m pytest -q
```

Tests that require local policy corpora skip when those files are absent. From `frontend/`, run `npm run build` to type-check and build the web app.

## Source map

| Path | Contents |
| --- | --- |
| `backend/app/agents/` | LangGraph review pipeline, jurisdiction registry, and permit workflows |
| `backend/app/builder/` | Guided intake, document drafts, and handoff generation |
| `backend/data/checklists/` | Jurisdiction-specific checklist rules |
| `frontend/src/` | React and TypeScript web app |
| `scripts/` | Coverage reporting and checklist generation |

See the playbooks for [adding a jurisdiction](docs/playbooks/new_jurisdiction.md) or [adding a permit type](docs/playbooks/new_permit_type.md).

## Disclaimer

PermitPilot provides informational pre-submission checks. Verify current requirements with the relevant permitting authority and consult qualified professionals where required.

## License

[MIT](LICENSE)
