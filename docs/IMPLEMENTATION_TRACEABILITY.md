# SRS implementation traceability

This document maps the uploaded Creative Corner SRS baseline to the current source tree and records stakeholder-approved implementation changes.

## Stakeholder changes to the original SRS

1. **No Redis or Celery**: Redis cache/queue/rate-limit and Celery workers are removed. Email is sent synchronously through SMTP. Time-based reservation cleanup and daily stock digest are Django management commands intended for Windows Task Scheduler / cron.
2. **No SMS / WhatsApp**: All transactional communications use SMTP email. COD confirmation uses a 6-digit email OTP, not an SMS/mobile OTP. This is a deliberate channel substitution and should be signed off by the product owner.
3. **Manual delivery**: No Shiprocket, Delhivery or other courier API, serviceability API, webhook or live sync is used. COD is limited to PIN codes an admin allows in Admin → COD settings (with a store-wide COD switch); staff confirm coverage operationally and manually enter delivery partner, AWB/tracking reference, ETA and optional tracking URL.
4. **Razorpay remains optional**: Hosted checkout and signed webhook handling are implemented but require merchant keys and webhook configuration. COD is available when store PIN-code coverage and COD rules permit.

## Requirement coverage

| SRS area | Current implementation |
|---|---|
| AUTH-001–008 | Registration, SMTP email verification/resend, password policy/hash, login lockout, password reset, guest-cart merge, address book, RBAC, profile, marketing preference, export and anonymization |
| CAT-001–008 | Six categories, hierarchy fields, polymorphic attributes, variant SKU/stock, image URL gallery, faceted search, text index, MOQ/tier pricing, related products |
| EVT-001–008 | IST campaign scheduling, product/category targeting, priority pricing, discount cap/override, event pages/countdown, coupon codes, combo/bundle offers |
| CART-001–007 | Guest and account carts, server-side Decimal pricing, guest merge, live checkout revalidation, shipping, gift wrap/note, wishlist |
| PAY-001–008 | Address/PIN workflow, MongoDB transaction stock reservation, optional Razorpay hosted checkout, HMAC webhook, immutable order snapshot, retry within reservation window, COD email OTP, GST PDF invoice |
| ORD-001–006 | State machine, immutable tracking history, manual shipment fields, SMTP order updates, pre-dispatch cancellation, return/replacement request and manual quality/refund workflow |
| ADM-001–006 | Product/category management, event/coupon/bundle manager, CSV/XLSX import, fulfillment queue and packing slips, low-stock dashboard/digest, staff roles and audit trail |
| RPT-001–003 | KPI and daily revenue report, event comparison, monthly GST CSV/XLSX export |
| REV-001–002 | Delivered-order verified reviews with moderation and average rating; corporate/bulk inquiry with SMTP admin alerts |

## Important implementation boundaries

- The official `django-mongodb-backend` is configured in Django settings. Domain collection services currently use PyMongo directly against the same MongoDB database to make document queries and replica-set transactions explicit. The application does not yet model every collection as a Django ORM model.
- Product and campaign image fields accept image URLs. Uploading product/banner files to S3/R2 is not wired; return evidence uploads are stored under local `MEDIA_ROOT`.
- Category and product admin flows are implemented, including archive rather than destructive product deletion. CSV/XLSX import validates rows while importing; it is not a separate dry-run preview screen.
- The analytics page includes date filtering, KPI totals, daily revenue rows and event comparison; it is not a full charting/BI system.
- Return approval and quality-check are staff workflows. Refunds for Razorpay orders are attempted through the gateway; COD refunds remain a manual store operation.
- SMTP delivery, Razorpay payment capture/refunds, concurrency behavior, MongoDB transaction behavior, GST correctness and security controls require integration testing with real configuration.
- The SRS performance targets (P95 response time, 2,500 concurrent users, uptime, backup RPO/RTO and 80% coverage) are not claimed as achieved. They require load testing, production infrastructure and operational monitoring.

## Source map

- `store/views.py`: HTTP workflows and role checks
- `store/services.py`: order state machine, stock transactions, payment/invoice helpers, SMTP and audit
- `store/pricing.py`: Decimal pricing, event/coupon/bundle rules, shipping and GST-inclusive totals
- `store/db.py`: MongoDB connection and indexes
- `store/management/commands/`: seed, reservation expiry and low-stock digest
- `templates/store/`: customer and backoffice screens
- `config/settings.py`: Django MongoDB Backend, SMTP, Razorpay and store settings
