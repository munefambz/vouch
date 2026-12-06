# Vouch

AI-powered tender intelligence and procurement-readiness platform for Zimbabwean SMEs.

Vouch maintains a business profile, discovers public procurement opportunities, analyses tender
requirements with **CAIMEX**, compares them against the SME's capabilities and documents, and
provides a bid workspace. It is a working Flask application, not a static prototype.

## Quick start

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# Edit .env: set a long random SECRET_KEY and your CAIMEX_API_KEY

flask --app app create-admin admin@vouch.local <choose-a-password> "Vouch Administrator"
flask --app app seed-demo
flask --app app run
```

Open <http://127.0.0.1:5000>.

**Demonstration credentials** (clearly labelled fictional data):

| Account | Password | Role |
| --- | --- | --- |
| `demo@vouch.local` | `DemoPass1234` | Demo SME owner |
| `admin@vouch.local` | the password you chose | Administrator |

`app.py` can also be run directly (`python app.py`) for local development.

## Demonstration journey

1. Sign in as `demo@vouch.local`.
2. **My Business** — review the fictional SME, its capabilities, supplier category and preferences.
3. **Documents / Compliance** — see uploaded demo documents, verification states and one expiring soon.
   "AI metadata" runs a real CAIMEX call when a key is configured; it never verifies a document.
4. **Opportunities** — real public PRAZ listings plus one clearly labelled demo tender.
   Use **CAIMEX rerank** to reorder by semantic relevance, then **Assess new opportunities**.
5. Open a tender → **Run CAIMEX analysis** — mandatory requirements, documents and evidence are
   extracted by CAIMEX and stored with the serving model recorded.
6. **Assess against my business** — four separate dimensions (relevance, eligibility, document
   readiness, submission readiness), with reasons, gaps and next actions.
7. **Bid workspace** — checklist, document mapping, notes and an exportable readiness report.
8. **AI Assistant** — asks grounded in the saved profile, documents and assessment.
9. **Admin** — monitoring counts, synchronisation status, live CAIMEX status and AI usage logs.

Public listing browsing works without an API key. When `CAIMEX_API_KEY` is absent, Vouch displays an
explicit configuration warning and does **not** fabricate analyses, metrics or assistant answers.

## CAIMEX integration

Read the official docs at <https://api.caimex.ai/>. Implementation lives in `vouch/ai/`:

| Feature | Endpoint | Use |
| --- | --- | --- |
| Model discovery | `GET /v1/models` | Validate configured models and supported capabilities |
| Requirement extraction | `POST /v1/chat/completions` (JSON mode) | Structured tender fields with evidence |
| Embeddings | `POST /v1/embeddings` | Semantic profile ↔ tender similarity |
| Rerank | `POST /v1/rerank` | Personalised opportunity prioritisation |
| Eligibility signals | `POST /v1/decisions` | Typed confidence per mandatory condition |
| Assistant | `POST /v1/chat/completions` | Context-grounded answers |

Configuration (server-side only): `CAIMEX_API_KEY`, `CAIMEX_CHAT_MODEL`,
`CAIMEX_EMBEDDING_MODEL`, `CAIMEX_RERANK_MODEL`, `CAIMEX_TIMEOUT`, `CAIMEX_MAX_RETRIES`.
Defaults are `caimex/auto`, `bge-m3`, `bge-reranker-v2-m3` — all observed in the live catalogue.

Reliability: timeouts, retries, one corrective retry for malformed JSON, strict validators,
explicit "not stated" values instead of invention, error states, and per-call usage logging in
`ai_usage_logs` taken from real gateway responses. The API key is never rendered in templates or JS.

If a key does not permit the configured embedding or rerank models, those calls fail visibly in
`ai_usage_logs`; Vouch then falls back to a real CAIMEX chat-based relevance score (clearly labelled
as chat scoring, not embedding similarity) and leaves similarity/rerank fields unset rather than
inventing them. Eligibility decisions use the key's available chat model.

## PRAZ discovery

PRAZ does not publish a documented public tender API. `vouch/sources/praz.py` reads only the
public bulletin board at <https://egp.praz.org.zw/Indexes/index> and its public detail pages.
It uses an identifying User-Agent, one-second inter-request delay, a configurable poll interval
(default 15 minutes), bounded pages, retries, de-duplication by source + external id, and records
source URLs, publication/closing dates, last-checked time and import method.
It does not authenticate, bypass access controls, or describe itself as an official API.

The PRAZ server sends only its leaf certificate and omits the intermediate CA, so `requests` and
`curl` can fail verification with `unable to get local issuer certificate` (curl error 60) on
systems that do not fetch the issuer from the certificate's AIA URL. The adapter therefore uses a
self-contained CA bundle (`vouch/sources/certs/praz-ca-bundle.pem`) holding the public Sectigo root
and the intermediate the server omits. It works on any host without depending on the platform trust
store, certifi, or a writable temp directory. Verification stays fully enabled — there is no
`-k`/`--insecure` fallback. If PRAZ later changes certificate authority, update that bundle or set
`PRAZ_CA_BUNDLE` to a CA file containing the new chain.

Manual import remains fully functional: **Admin → Import tender** uploads a document and records
source/reference/dates, then CAIMEX analyses it from the tender page.

Run one synchronisation manually:

```bash
flask --app app monitor-once
```

## Keeping the free service awake

Render sleeps free web services after a period of inactivity. `keep_alive.py` sends a
lightweight request to `/api/health` every 10 minutes (or the interval set in
`VOUCH_KEEP_ALIVE_MINUTES`) so the app stays warm:

```bash
python keep_alive.py          # runs in the foreground until stopped
python keep_alive.py --once   # single check, useful from cron or a scheduled job
```

It tries `https://vouch.2030.co.zw/api/health` first and falls back to the
`onrender.com` health URL if the custom domain does not respond.

## Architecture

```
config.py                  environment configuration
app.py                     WSGI entry + CLI commands
vouch/
  models.py                relational schema (users, businesses, documents, tenders,
                           requirements, assessments, notifications, workspaces, logs)
  extensions.py            SQLAlchemy session + Flask-Login
  ai/                      CAIMEX client, extraction, matching, assistant, validators
  sources/                 source adapter interface + PRAZ public HTML adapter
  services/                monitoring scheduler, import/sync, notifications, files, audit
  routes/                  Flask blueprints (HTML + small JSON API)
  templates/, static/      server-rendered UI, design system CSS, vanilla JS
instance/                  SQLite database and uploaded files (git-ignored by convention)
tests/                     pytest smoke, PRAZ parser and AI pipeline tests
```

The frontend is HTML/CSS/vanilla JS only. All colours, typography, spacing, radii and shadows are
CSS variables in `vouch/static/css/style.css`. The interface follows a soft pastel design system:
rounded cards, mint / pink / butter / lilac surfaces, dark circular action buttons, a pill search
bar and generous spacing. No emojis are used; icons are inline outline SVGs from `_icons.html`.
The database uses SQLite with SQLAlchemy ORM; switching to PostgreSQL is a `DATABASE_URL` change
plus the appropriate driver.

## Security and isolation

- Password hashing (PBKDF2), Flask-Login sessions, per-request CSRF tokens on state changes.
- Business-level scoping on all user-facing queries; admin actions require the admin role.
- Upload extension/MIME/size validation, hashed filenames, safe download paths.
- Secrets only in environment variables; security headers and a restrictive CSP.
- Audit log for sensitive actions; AI usage/error log from real responses.
- Documents are never auto-verified by AI. AI assessments are labelled as interpretation, not
  official procurement decisions.

## Tests

```bash
PRAZ_ENABLED=false .venv/bin/pytest -q
```

12 tests cover public/authenticated/admin pages, access control, graceful degradation without a
CAIMEX key, the live-equivalent PRAZ parser, and the extraction → assessment pipeline with an
in-test CAIMEX double (test-only, never used in the running app).

## Known limitations

- Real AI analysis requires a valid `CAIMEX_API_KEY`; none is bundled with this repository.
- Email notifications require SMTP settings; SMS/WhatsApp are not implemented or claimed.
- PRAZ monitoring depends on the public bulletin board's HTML structure and may break if it changes.
- Document metadata extraction needs readable text (PDF/DOCX/TXT); scans without OCR yield nothing.
- SQLite is suitable for the demo; concurrent production deployment should use PostgreSQL.
- No tender is submitted by Vouch. Final review and submission remain the user's responsibility.
