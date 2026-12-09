# ApexStock IMS — Enterprise Inventory Management System

A full-stack monolithic **Inventory Management System (IMS)** built with **Python 3.11+**, **FastAPI**, **SQLAlchemy 2.0**, **Alembic**, **PostgreSQL**, **Pydantic v2**, **Jinja2**, **Tailwind CSS**, **Lucide Icons**, and **Chart.js**.

## Key Features

- **Enterprise Layout & UX**:
  - Sticky `100vh` collapsible sidebar with Lucide icons and anchored user profile/Sign Out footer across every page
  - Top utility bar with breadcrumbs, `Ctrl+K` Command Palette (quick navigation & live SKU search), Low-Stock Notification Bell popover, and Light/Dark theme toggle
  - `Inter` + `JetBrains Mono` (`tabular-nums`) typography and reusable Jinja2 UI macros (`components.html`)
- **Role-Based Access Control (RBAC)**:
  - **Admin**: User management, typed System Configuration (`default_currency` USD/INR/EUR/GBP, `low_stock_notifications` toggle), JSON database backups, and searchable/paginated Security Audit Logs
  - **Manager**: Inventory CRUD, supplier management, Purchase/Sales Order approvals & partial/full receipts, and analytics dashboards
  - **Staff**: View inventory/orders, log stock movements (`Inbound`, `Outbound`, `Adjustment`, `Damage`, `Return`), and create Draft orders
- **Inventory, Ledger & Orders**:
  - Monospace SKU pills, `⋮` row action menus, multi-select bulk CSV export & bulk PO creation, pagination footer
  - Clickable PO/SO references in Stock Movements + CSV accounting export (`/api/v1/stock-movements/export`)
  - Purchase Order partial/full Receive Items modal & atomic row-locked Sales Order stock allocation

## Quick Start (Docker Compose)

```powershell
docker compose up -d --build
```

Open **http://localhost:8000** and sign in with:
- **Admin**: `admin` / `AdminPass123!`
- **Manager**: `manager` / `ManagerPass123!`
- **Staff**: `staff` / `StaffPass123!`
