# ZenoStock IMS — Enterprise Inventory & GST Operations Suite

A full-stack **Inventory Management System (IMS)** built with **Python 3.12**, **FastAPI**, **SQLAlchemy 2.0**, **Alembic**, **PostgreSQL**, **Pydantic v2**, **Jinja2**, **Tailwind CSS**, **Lucide Icons**, and **Chart.js**.

## Project Layout

```text
├── app/
│   ├── api/v1/          # REST API endpoints (auth, products, suppliers, orders, dashboard, admin)
│   ├── core/            # Settings, Argon2id/CSRF security, exceptions, logging
│   ├── db/              # SQLAlchemy Base and engine/session factory
│   ├── models/          # ORM models (User, AuditLog, Product, StockMovement, Supplier, PO, SO)
│   ├── schemas/         # Pydantic v2 request/response schemas
│   ├── services/        # Business logic & atomic transactions
│   ├── static/js/       # Frontend utilities & non-blocking confirmation modals
│   ├── templates/       # Server-rendered Jinja2 pages (keep inside app/templates/)
│   └── web/             # SSR FastAPI HTML routes & Excel/PDF/CSV report views
├── alembic/             # Database schema migrations
├── netlify_public/      # Static index.html entrypoint for Netlify Drop / Netlify build
├── tests/               # Pytest integration suite
├── Dockerfile           # Production container image (auto-migrates, seeds, binds $PORT)
├── docker-compose.yml   # Local Postgres + FastAPI stack (http://localhost:8000)
├── render.yaml          # Render Docker deployment blueprint
├── netlify.toml         # Netlify publish & reverse-proxy configuration
└── seed.py              # Initial demo/admin/catalog seeding
```

## Quick Start (Local Docker Compose)

```powershell
docker compose up -d --build
```

Open **http://localhost:8000** and sign in with:
- **Admin**: `admin` / `AdminPass123!`
- **Manager**: `manager` / `ManagerPass123!`
- **Staff**: `staff` / `StaffPass123!`

## Cloud Deployment (Supabase + Render + Netlify)

> **Important:** The `.html` files inside `app/templates/` are Jinja2 server templates, not standalone static pages. Do **not** rename or move `app/templates/landing.html` out of `app/templates/`, or FastAPI will stop working.

1. **Supabase (Database):** Copy your Postgres **Session Pooler** URI into `DATABASE_URL`.
2. **Render (Python Backend):** Connect `tirthpatel369/zenostock-ims` on Render using `render.yaml` / `Dockerfile` and set `DATABASE_URL`.
3. **Netlify (`zeno-ims.netlify.app`):** Netlify builds from `netlify_public/index.html` cleanly with no 404 error. Once Render is live, uncomment `[[redirects]]` in `netlify.toml` with your Render URL so Netlify proxies all routes (`/` through `/api/v1/*`) seamlessly.

## CI/CD Pipeline (`beta` → `main`)

This repository includes a GitHub Actions pipeline at `.github/workflows/ci-pipeline.yml` supporting a two-branch release flow:

- **`beta` branch (Staging / Pre-production):**
  - Push or open PRs to `beta` to run the full pipeline automatically:
    1. Unsafe template `onclick` guard
    2. `alembic upgrade head` + `python seed.py` against live PostgreSQL 16
    3. `pytest -v` integration suite
    4. `docker build` image verification
  - Optional GitHub repository secret: `RENDER_BETA_DEPLOY_HOOK_URL` (triggers your beta Render service after tests pass).
- **`main` branch (Production):**
  - Merge tested changes via Pull Request from `beta` → `main`.
  - Optional GitHub repository secrets: `RENDER_DEPLOY_HOOK_URL` and `NETLIFY_BUILD_HOOK_URL`.
