# ELEKTRIX — B2B & Multi-Vendor Commerce Platform

**Official Website:** [https://elektrix.in](https://elektrix.in)

ELEKTRIX is a modular monorepo commerce platform featuring a customer storefront, seller portal, admin dashboard, and a FastAPI backend backed by PostgreSQL, Redis, and object storage.

---

## Architecture

| Component | Path | Description |
| --- | --- | --- |
| **Storefront** | `storefront/` | Customer-facing Next.js web application |
| **Seller Portal** | `seller/` | Seller Central for catalog, inventory, and order fulfillment |
| **Admin Dashboard** | `admin/` | Platform administration, approvals, and operations |
| **Backend API** | `apps/api/` | FastAPI service handling core commerce domain logic |

---

## Key Capabilities

- **Authentication & Access Control** — Role-based access across customer, seller, and admin portals with tenant-scoped data isolation.
- **Shared Catalog & Variants** — Multi-variant product catalog with media management, catalog deduplication, and approval workflows.
- **Cart & Checkout** — Guest and authenticated cart synchronization, single-page checkout, and coupon/discount validation.
- **Order & Fulfillment Engine** — End-to-end order lifecycle management, store pickup, delivery verification, and tax invoicing.
- **Returns & Notifications** — Post-delivery return/refund workflows and customer notification channels.
- **Customer Management** — Scoped customer profiles, search, and order history.

---

## Getting Started

### Prerequisites

- Node.js (v20+)
- Python (3.11+)
- Docker & Docker Compose

### 1. Environment Configuration

Create a local `.env` file from the provided template and populate the required values for your environment:

```bash
cp .env.example .env
```

### 2. Run with Docker (Recommended)

```bash
docker compose -f compose.dev.yaml up --build
```

### 3. Run Services Locally

Install dependencies for each application, then start the services from the repository root:

```bash
# Backend API (port 8000)
npm run dev:api

# Storefront (port 3000)
npm run dev:storefront

# Admin Dashboard (port 3001)
npm run dev:admin

# Seller Portal
npm run dev:seller
```

### 4. Typechecking & Builds

```bash
npm run typecheck:storefront
npm run typecheck:admin
npm run typecheck:seller
```

---

## Contributors

- **Adarsh Singh** ([@Adarsh-Singh07](https://github.com/Adarsh-Singh07))
- **Dheeraj Kumar** ([@Dheerajkumar129](https://github.com/Dheerajkumar129))

---

## License

ELEKTRIX Platform © 2026. All rights reserved.
