# Zachify — Full-Stack E-Commerce & Reselling Platform

Zachify is a full-stack e-commerce web application built with **Flask**, **SQLAlchemy**, **PostgreSQL / SQLite**, **Cloudinary**, and **Jinja2**. It supports storefront browsing, advanced search and filtering, shopping cart and server-verified checkout, manual UPI QR & Cash on Delivery (COD) payments, verified-buyer reviews, wishlist, WhatsApp click-to-chat integration, and a complete manual **Meesho reselling fulfillment workflow**.

---

## Core Features

- **Customer Storefront:** Dynamic catalog, live search suggestions, category/price/availability/rating filtering, wishlist, verified-buyer reviews, cart, and checkout with server-side shipping/discount calculation.
- **Payments:** Cash on Delivery (COD) and manual UPI QR payment with UTR input, magic-byte-validated screenshot upload, and admin payment verification (`Verification Required` → `Paid` / `Failed`).
- **Meesho Reselling Fulfillment:** Internal product sourcing URLs & cost/margin tracking (hidden from customers), per-item `OrderFulfillment` historical snapshots, one-click *Ordered on Meesho*, supplier order IDs, courier/AWB/tracking URLs, multi-item `Partially Shipped` / `Partially Delivered` tracking, and customer-safe shipment cards.
- **Security:** `Flask-WTF` CSRF protection across all forms, Werkzeug password hashing, `@admin_required` RBAC, `POST`-only state-changing endpoints, private admin-only payment screenshot delivery (`/admin/order/<id>/payment-screenshot`), `ProxyFix`, and secure production session cookies.

---

## Local Development Setup

### 1. Clone and create virtual environment
```bash
git clone <your-repo-url>
cd ecommerce-web
python -m venv venv
```

Activate the virtual environment:
- **Windows PowerShell:** `.\venv\Scripts\Activate.ps1`
- **macOS / Linux:** `source venv/bin/activate`

### 2. Install dependencies
```bash
pip install -r requirements.txt
```

### 3. Configure environment variables
Copy `.env.example` to `.env` and adjust as needed:
```bash
cp .env.example .env
```
In local development (`FLASK_ENV=development`), if `DATABASE_URL` is omitted it uses local SQLite (`instance/zachify.db`), and if Cloudinary variables are omitted uploaded files are stored locally (QR codes in `static/uploads/qr/`, product uploads in `static/images/products/`, and private payment screenshots in `instance/private_uploads/payments/`).

### 4. Database setup & migrations
For a **brand new database** (SQLite or PostgreSQL):
```bash
flask --app app db upgrade
flask --app app bootstrap
```

If you already have an **existing legacy local `instance/zachify.db`** created before Flask-Migrate was added, do **not** drop it — stamp it to match the initial migration:
```bash
flask --app app db stamp head
```

### 5. Create or promote an admin user
```bash
flask --app app make-admin your-email@example.com
# or via helper scripts:
python make_admin.py your-email@example.com
```

### 6. Run locally
```bash
python app.py
```

### 7. Run automated tests
```bash
python -m unittest discover -s tests
```

---

## Environment Variables Reference

| Variable | Required in Prod | Description |
|---|---|---|
| `SECRET_KEY` | Yes | Long random string used to sign Flask sessions and CSRF tokens |
| `FLASK_ENV` | Yes | Set to `production` on Render |
| `FLASK_DEBUG` | No | Set to `0` in production (`1` only for local debugging) |
| `DATABASE_URL` | Yes | Neon PostgreSQL connection string (`postgres://` and `postgresql://` are normalized automatically for `psycopg` v3) |
| `CLOUDINARY_URL` | Yes* | Cloudinary connection URL (`cloudinary://<api_key>:<api_secret>@<cloud_name>`) |
| `CLOUDINARY_CLOUD_NAME`, `CLOUDINARY_API_KEY`, `CLOUDINARY_API_SECRET` | Yes* | Alternative to `CLOUDINARY_URL` |
| `ADMIN_USERNAME`, `ADMIN_EMAIL`, `ADMIN_PASSWORD` | Recommended | Bootstraps initial admin user on `flask bootstrap` / first startup without hardcoding passwords |
| `DEFAULT_ADMIN_EMAILS` | No | Comma-separated system admin email(s) protected from accidental demotion |
| `SEED_DEFAULT_PRODUCTS` | No | Controls sample product seeding (`0`/`false` by default in production; `1`/`true` by default in local dev unless set to `0`) |
| `SESSION_COOKIE_SECURE` | Auto (`1` in prod) | Enforces HTTPS-only session cookies |
| `PROXY_FIX_ENABLED` | Auto (`1` in prod) | Enables Werkzeug `ProxyFix` behind Render's reverse proxy |

\*Either `CLOUDINARY_URL` or the three individual `CLOUDINARY_*` variables are required for persistent image storage on Render Free.

---

## Deployment Guide: Render Free + Neon PostgreSQL + Cloudinary

### Step 1: Provision Neon PostgreSQL
1. Create a free project at [Neon](https://neon.tech).
2. Copy the **Connection String** (e.g. `postgresql://user:password@ep-xxx.region.aws.neon.tech/neondb?sslmode=require`).

### Step 2: Provision Cloudinary
1. Create a free account at [Cloudinary](https://cloudinary.com).
2. Copy your `CLOUDINARY_URL` (or Cloud Name, API Key, and API Secret) from the Dashboard.
   - Product images (`zachify/products`) and UPI QR images (`zachify/qr`) are uploaded with public delivery.
   - Customer payment screenshots (`zachify/payments`) are uploaded with `type="private"` and served exclusively through the admin-authenticated `/admin/order/<id>/payment-screenshot` endpoint using short-lived signed URLs.

### Step 3: Create Web Service on Render
1. Push your repository to GitHub (verify `.env`, `*.db`, `instance/`, and local `static/uploads/` are **not** committed).
2. In [Render](https://render.com), click **New + → Web Service** and connect your GitHub repository.
3. Configure:
   - **Runtime:** Python 3 (recommended `PYTHON_VERSION=3.12.8` or `3.13.x`)
   - **Build Command:**
     ```bash
     pip install -r requirements.txt && flask --app app db upgrade && flask --app app bootstrap
     ```
   - **Start Command:**
     ```bash
     gunicorn app:app --bind 0.0.0.0:$PORT --workers 2 --threads 4 --timeout 120
     ```
4. Add Environment Variables in Render **Environment** tab:
   - `FLASK_ENV` = `production`
   - `FLASK_DEBUG` = `0`
   - `SECRET_KEY` = *(generate a strong 64-char random hex string)*
   - `DATABASE_URL` = *(your Neon PostgreSQL connection string)*
   - `CLOUDINARY_URL` = *(your Cloudinary URL)*
   - `ADMIN_USERNAME`, `ADMIN_EMAIL`, `ADMIN_PASSWORD` = *(your initial admin account)*
5. Deploy the service and verify:
   - Storefront loads over HTTPS
   - Admin login works and `/admin/payment-settings` uploads QR code to Cloudinary
   - Checkout with UPI screenshot uploads privately and is viewable only by logged-in Admin via `/admin/order/<id>/payment-screenshot`
