# Creative Corner — Full-scope implementation build

## Project structure

```text
creative_corner/
├── backend/       # Django project, MongoDB services, management commands, dependencies and environment template
├── frontend/      # Django-rendered storefront/admin templates and static CSS/assets
├── docs/          # Operations and implementation traceability
└── README.md
```

The frontend is currently server-rendered by Django (templates + static assets), not a separate React/Vue application. Keep it in `frontend/`; Django loads its templates and static files from that folder.

A Django + MongoDB festive gifting and packaging e-commerce application based on `Creative_Corner_SRS_Django_MongoDB-v2.docx`.

## Stakeholder implementation decisions applied

| Area | Implementation decision |
|---|---|
| Backend | Python 3.12+ (Python 3.13 is also supported by this dependency set), Django 5.2 LTS |
| Database | MongoDB 8 replica set; official Django MongoDB Backend configured |
| Operational data access | MongoDB collections accessed through PyMongo service/repository functions |
| Email | SMTP only (verification, password reset, COD verification, order and inquiry email) |
| Redis / Celery | Not used |
| SMS / WhatsApp | Not used |
| Delivery | Manual fulfillment; staff enter carrier, AWB/tracking reference, ETA and optional tracking URL |
| Courier APIs | Not used |
| Online payments | Razorpay hosted checkout, optional; COD only for PIN codes an admin allows (Admin → COD settings), subject to order eligibility rules |
| Invoice | GST PDF generated and stored in MongoDB |
| Background jobs | Django management commands; schedule with Windows Task Scheduler / cron, no worker service |

The official MongoDB backend package must match the Django release series. This project pins Django 5.2.20 with `django-mongodb-backend` 5.2.4. The backend is configured in Django settings; operational services use PyMongo directly against the same MongoDB database for explicit document-level queries and transactions.

## Implemented modules

### Customer storefront
- Responsive homepage, six core categories, category pages, festive event landing pages
- Product detail pages with image URLs, up to eight image slots, polymorphic attributes, variants, SKU, HSN, GST rate, country of origin and stock
- Search and category filters (search, price range, availability, event and rating)
- Related products
- Event pricing: percentage, flat and capped percentage discounts; event priority resolution; cost floor; max combined discount rule
- Coupon codes with minimum cart value, expiry, total/per-user limits and optional event stacking
- Packaging / hamper MOQ and quantity tier pricing
- Guest cart, customer cart merge, persistent customer cart, gift wrap and gift note
- Wishlist
- Customer registration, SMTP email verification, login lockout, password reset, session version invalidation
- Address book (up to 10), profile updates, promotional email opt-in, personal-data export and account anonymization
- Bulk / corporate gifting inquiry form

### Checkout, payments and orders
- Server-side Decimal calculations in INR
- GST inclusive price back-calculation with CGST/SGST or IGST split on invoice
- Free standard shipping at ₹999, ₹79 below threshold, configurable bulky/volumetric shipping calculation
- MongoDB replica-set transaction for inventory reservation
- Ten-minute stock reservation and expiry management command
- Razorpay hosted checkout and HMAC-SHA256 webhook verification (requires merchant credentials)
- COD restrictions: store-wide COD switch and admin-allowed PIN codes (Admin → COD settings), ₹199–₹5,000 order value, no customized items and RTO refusal limit
- Email OTP confirmation for COD (SMTP instead of SMS)
- Immutable order line/address/pricing snapshots
- Order status state machine, customer order history and tracking timeline
- Pre-dispatch cancellation and stock restoration
- Seven-day return / replacement request flow, Navratri unworn/tag rule, and transit-damage evidence upload for non-returnable goods
- GST PDF invoice generation and download
- Manual delivery status, carrier name, AWB/reference, ETA and optional tracking URL; no courier integration

### Admin and operations
- Product create/edit/archive, category create/toggle
- Festive campaign and coupon management
- CSV product import/export with row-level error reporting
- Fulfillment queue, packing slips, manual tracking detail entry
- Low-stock alerts in dashboard
- Bulk inquiry status management
- Review moderation and return review / quality-check flow
- Staff account invitation via SMTP and role assignment
- Analytics overview, event comparison, monthly GST CSV register
- Immutable audit event records

## Run locally

Run Django commands from `backend/`. A local MongoDB server configured as a single-node replica set is required for checkout transactions.

### Windows PowerShell setup
```powershell
cd creative_corner\backend
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
Copy-Item .env.example .env
```

### Configure SMTP
For Gmail, enable 2-Step Verification and create a Google App Password. Put the Gmail address and App Password in `.env`:
```env
EMAIL_HOST=smtp.gmail.com
EMAIL_PORT=587
EMAIL_USE_TLS=True
EMAIL_HOST_USER=your-email@gmail.com
EMAIL_HOST_PASSWORD=your-16-character-app-password
DEFAULT_FROM_EMAIL=Creative Corner <your-email@gmail.com>
SITE_URL=http://127.0.0.1:8000
```
Use the provider's SMTP hostname and credentials if using another email service. Do not commit `.env`.

### Start local MongoDB replica set
Install MongoDB Community Server and `mongosh`. In the MongoDB configuration file, enable a replica set:

```yaml
replication:
  replSetName: rs0
```

Restart the MongoDB service from an elevated PowerShell, then initialize the replica set:

```powershell
Restart-Service MongoDB
mongosh --eval "try { rs.status().ok } catch (e) { rs.initiate({_id:'rs0',members:[{_id:0,host:'localhost:27017'}]}) }"
```

### First-time setup commands
```powershell
python manage.py setup_admin
python manage.py seed_store
python manage.py runserver
```
Open `http://127.0.0.1:8000`.

### Admin login and product management
Set `ADMIN_NAME`, `ADMIN_EMAIL`, `ADMIN_PHONE` and `ADMIN_PASSWORD` in `.env` before the first setup. The password must be at least 12 characters and contain uppercase/lowercase letters, a number and a symbol. Then run:

```powershell
python manage.py setup_admin
```

The admin panel is a separate back office with its own login: open `http://127.0.0.1:8000/admin-panel/login/` and sign in with the email/password from `.env`. (Staff who sign in on the shop's `/login/` page are sent to the admin panel too.) The storefront does not show any admin links.

Admin panel sections (each staff role only sees what it is allowed to use):

| Section | Super admin | Store admin | Merchandiser | Fulfillment |
|---|---|---|---|---|
| Dashboard | ✓ | ✓ | ✓ | ✓ |
| Orders, packing slips, status/tracking | ✓ | ✓ | | ✓ |
| Products, categories, festive events, bundles | ✓ | ✓ | ✓ | |
| Coupons, returns & reviews, bulk inquiries, COD settings, analytics & GST register, audit trail, product import/export | ✓ | ✓ | | |
| Staff access | ✓ | | | |

Product images are added as image URLs (one per line, up to eight, `https://` only).

`setup_admin` creates the account only if it does not already exist. It will **not** overwrite the password of an existing account. To change an existing admin password, use the account's password-reset flow or a deliberate administrative password-change procedure; changing `.env` alone does not reset it. Keep `.env` private and never commit it.

### Reservation expiry scheduling (no Redis/Celery)
Run these commands from the `backend` directory using Windows Task Scheduler or cron:
```powershell
python manage.py expire_reservations
python manage.py send_low_stock_digest
```
Run `expire_reservations` every minute to release expired ten-minute online-payment and COD email-verification inventory reservations. Run `send_low_stock_digest` once daily for SMTP stock alerts.

## SMTP and payment configuration
SMTP is required for email verification, password reset, COD email OTP, order notifications and bulk inquiry alerts. If SMTP is not configured, those messages cannot be delivered.

Razorpay is optional. Add `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET` and `RAZORPAY_WEBHOOK_SECRET` to `.env` to enable online checkout. Configure the webhook URL as `/payments/razorpay/webhook/` in the Razorpay dashboard. Do not store card numbers, CVV or UPI PINs.

## Store configuration
Set the actual business values before production:
- `STORE_GSTIN`, `STORE_STATE`, `STORE_STATE_CODE`, `STORE_ADDRESS`
- `GRIEVANCE_OFFICER_NAME`, `GRIEVANCE_OFFICER_EMAIL`
- `FREE_SHIPPING_THRESHOLD`, `STANDARD_SHIPPING_FEE`, `GIFT_WRAP_FEE`, `BULKY_RATE_PER_KG`

COD is controlled from **Admin → COD settings**: switch COD on/off for the whole store and list the PIN codes where COD is allowed. Customers outside those PIN codes can still pay online. No PIN code allows COD until an admin adds it. COD value, customization and RTO-refusal restrictions still apply.

## Important production checklist
Before accepting real orders, configure real seller/GST details, privacy and return policies, SMTP sender authentication, Razorpay live credentials and webhook secret, MongoDB replica-set backups, HTTPS and secure environment secrets. Confirm delivery coverage operationally. Review the GST slabs/HSN mappings with the business tax professional. The project is a substantial implementation baseline; it has not yet undergone end-to-end, concurrency, penetration or UAT verification.
