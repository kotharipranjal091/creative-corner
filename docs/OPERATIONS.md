# Creative Corner operations

## Scheduled tasks (no Redis/Celery)
- Every minute: `python manage.py expire_reservations`
- Daily: `python manage.py send_low_stock_digest`

On Windows, create two Task Scheduler tasks with the project's `.venv\Scripts\python.exe` as Program and the project folder as Start in. On Linux, use cron with the virtualenv Python executable.

## Manual fulfillment
1. Checkout accepts any valid six-digit PIN for COD; confirm delivery coverage operationally before accepting or dispatching an order.
2. Staff open the fulfillment queue and print a packing slip.
3. Staff pack the order and set status to Packing.
4. When dispatched, staff select Shipped and enter the actual delivery partner, AWB/tracking reference and ETA.
5. Staff update Out for Delivery and Delivered manually as carrier updates are received.
6. Customer sees each status and the manual tracking details in Order History.

No carrier API calls are made.

## SMTP
Configure an authenticated SMTP mailbox in `.env`. Use a provider-specific app password or SMTP credential. Never commit `.env` or share the SMTP secret. Verify sender domain SPF/DKIM/DMARC before production.

## MongoDB
MongoDB must run as a replica set because checkout uses multi-document transactions. Enable TLS and authentication in production, use a least-privilege DB user, and configure automated encrypted backups/PITR. Do not expose port 27017 publicly.

## Razorpay
Keep Razorpay credentials empty to disable online payment. For live payment, configure the live key ID, secret and webhook secret, then register `/payments/razorpay/webhook/` with Razorpay. Test capture, failure, duplicate webhook, late capture, retry and refund flows in sandbox before enabling live keys.

## Before go-live
- Replace seeded admin password and create named staff accounts.
- Set real seller name/address/GSTIN/state code and grievance contact.
- Review HSN/GST mapping and consumer return policy with the business owner/tax advisor.
- Configure allowed hosts, HTTPS, secure cookies, secret manager and production `DEBUG=False`.
- Configure product images/media storage and backups.
- Run full automated and manual acceptance tests, concurrency tests, security scans and accessibility review.


## Initial admin account

Set `ADMIN_NAME`, `ADMIN_EMAIL`, `ADMIN_PHONE` and a strong `ADMIN_PASSWORD` in the project `.env` file. Run `python manage.py setup_admin` once to create the initial superadmin. The command refuses weak passwords and does not reset an existing account's password. Sign in at `/login/`, then use `/admin-panel/` to create and manage catalog items. Product image entries are currently external image URLs (up to eight per product).
