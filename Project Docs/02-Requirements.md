# 02. Requirements

| | |
|---|---|
| **Document** | Requirements Specification and Traceability |
| **Version / date** | 1.0 / 2026-12-09 |
| **Status** | Draft for management review |

## 1. Introduction

The requirements below were derived from the behaviour of the legacy system (the Laravel API and its two Angular
clients) and from the decisions taken during migration. Each requirement carries an identifier and a delivery status
so it can be traced to a module in document 04 and to a test in the repository.

**User types** (stored in one `users` table, as in the legacy database): `admin`, `sub_admin`, `staff`, `vendor`,
`user` (customer).

**Priority:** M = must have, S = should have.
**Status:** Done, In progress, Pending.

## 2. Functional requirements

### 2.1 Authentication and access control

| ID | Requirement | Priority | Status |
|---|---|---|---|
| FR-AUTH-01 | Users sign in with e-mail and password; the API returns a signed access token | M | Done |
| FR-AUTH-02 | A token can be revoked (logout, password reset); it expires after a configured number of days (default 7) | M | Done |
| FR-AUTH-03 | Forgot-password flow with a one-time code, a 15-minute expiry, limited attempts and a single-use reset token | M | Done |
| FR-AUTH-04 | Existing legacy passwords keep working after migration | M | Done |
| FR-AUTH-05 | Customer sign-up with e-mail and mobile verification codes | M | Done |
| FR-AUTH-06 | Every endpoint declares who may call it; a request that is not allowed is refused on the server | M | Done |
| FR-AUTH-07 | Role-based permissions per module and action (View, Add, Edit, Delete) for sub-admins, staff and vendors | M | Done |
| FR-AUTH-08 | Restrict a sub-admin to the marketplace (country) selected in their role | S | Pending: decision needed (document 08, I-02) |

### 2.2 Accounts and people

| ID | Requirement | Priority | Status |
|---|---|---|---|
| FR-ACC-01 | Admin manages customers (list, view, activate, block, delete) | M | Done |
| FR-ACC-02 | Admin and vendors manage staff members; staff are invited by e-mail to set a password | M | Done |
| FR-ACC-03 | Admin manages sub-admins | M | Done |
| FR-ACC-04 | Admin and vendors create and edit roles; a role cannot grant permissions its creator does not hold | M | Done |
| FR-ACC-05 | Every user can read and edit their own profile (with age and phone validation) | M | Done |
| FR-ACC-06 | Customers manage delivery addresses and a self-pickup person | M | Done |

### 2.3 Vendors and stores

| ID | Requirement | Priority | Status |
|---|---|---|---|
| FR-VEN-01 | Vendor application for Panama and India, in several saved steps, without a prior login | M | Done |
| FR-VEN-02 | Upload, list and delete application documents; type and size are checked | M | Done |
| FR-VEN-03 | Admin approves, disapproves or asks for more information; the vendor is notified by e-mail | M | Done |
| FR-VEN-04 | Stores with address, timing, gallery, bank details and documents | M | Done |
| FR-VEN-05 | Customers can follow and unfollow stores | S | Done |
| FR-VEN-06 | Vendor-side follower list and "notify followers" | S | Pending |

### 2.4 Catalogue

| ID | Requirement | Priority | Status |
|---|---|---|---|
| FR-CAT-01 | Categories (tree) and header menus, in English and Spanish | M | Done |
| FR-CAT-02 | Attributes and attribute values, assignable to categories and products | M | Done |
| FR-CAT-03 | Products with descriptions, galleries, variants, per-combination inventory and pictures | M | Done |
| FR-CAT-04 | Bulk product upload and update from a spreadsheet | S | Done |
| FR-CAT-05 | Storefront: home page, category page, product page, variant lookup, "see more" lists | M | Done |
| FR-CAT-06 | Storefront search and suggestions (database word matching) | M | Done |
| FR-CAT-07 | Product reviews by buyers only; rating 1 to 5 | S | Done |
| FR-CAT-08 | Seller feedback and admin review moderation | S | Pending |

### 2.5 Cart, checkout and orders

| ID | Requirement | Priority | Status |
|---|---|---|---|
| FR-ORD-01 | Cart for signed-in and guest shoppers; save for later; merge on sign-in | M | Done |
| FR-ORD-02 | Shopping lists (create, share, reorder, set priority and comments) | S | Done |
| FR-ORD-03 | Checkout price calculated on the server only | M | Done |
| FR-ORD-04 | Place an order: stock check, promo check, payment confirmed with the gateway, order saved | M | Done |
| FR-ORD-05 | Delivery or self pick-up with a pick-up code and QR scan | M | Done |
| FR-ORD-06 | Order status moves forward only (ordered, packed, shipped, in transit, delivered, or pick-up statuses) or to cancelled | M | Done |
| FR-ORD-07 | Customer views own orders, cancels an eligible item (within 24 hours), re-orders, downloads an invoice PDF | M | Done |
| FR-ORD-08 | Refund and restock when a paid order is cancelled | M | Pending: business rule to confirm (document 08, I-05) |
| FR-ORD-09 | Order and sales reports for admin and vendors | M | Done |

### 2.5.1 Payments, memberships and promotions

| ID | Requirement | Priority | Status |
|---|---|---|---|
| FR-PAY-01 | Customers save, update, remove and choose a default card (card data is held by the gateway) | M | Done |
| FR-PAY-02 | Payment history for admin and vendors | M | Done |
| FR-PAY-03 | Membership plans for vendors (subscribe, change, cancel) | M | Done |
| FR-PAY-04 | Recurring customer orders: skip next, cancel, change card; reminder e-mail five days before | M | Done |
| FR-PAY-05 | Promo codes, coupons and recurring promotions, each limited to its own products | M | Done |
| FR-PAY-06 | Payment confirmation by webhook from the gateway | S | Pending (document 08, R-06) |

### 2.6 Content, communication and operations

| ID | Requirement | Priority | Status |
|---|---|---|---|
| FR-OPS-01 | CMS pages and announcements | M | Done |
| FR-OPS-02 | Mail templates and placeholders; custom mail to users | S | Done |
| FR-OPS-03 | Admin dashboard with sales trend, comparison and breakdowns | M | Done |
| FR-OPS-04 | Live chat between vendor and admin, vendor and staff, staff and admin (REST plus WebSocket) | M | Done |
| FR-OPS-05 | In-app notifications (list, mark read, delete) | M | Done |
| FR-OPS-06 | Scheduled jobs: notification clean-up, pick-up ready, waiting and expiry, low stock, announcements, recurring-order reminder | M | Done (7 jobs) |
| FR-OPS-07 | Phone push notifications | S | Pending |
| FR-OPS-08 | Country list, states, districts, banks and bank account types | M | Done |
| FR-OPS-09 | Admin and vendor panel in Next.js (20 feature areas) | M | Done |
| FR-OPS-10 | Customer storefront in Next.js | M | In progress (nearly complete) |

## 3. Non-functional requirements

| ID | Category | Requirement | Status |
|---|---|---|---|
| NFR-01 | Compatibility | Same `/api/v1/...` URLs and response envelope (`status`, `message`, `code`) as the legacy API | Done |
| NFR-02 | Security | Private by default: an endpoint with no declared policy is refused | Done |
| NFR-03 | Security | Production refuses to start without a secret key, allowed hosts and a database; permissions always enforced | Done |
| NFR-04 | Security | No exception text is returned to clients; errors are logged | Done |
| NFR-05 | Security | Rate limits on login, codes, sign-up, mail, upload, search and ordering | Done (needs a shared cache in production) |
| NFR-06 | Security | No storage credentials in browser code; uploads go through the API | Done |
| NFR-07 | Security | HTTPS only in production, HSTS, secure cookies | Done (settings) |
| NFR-08 | Data integrity | Order and product amounts stored as exact decimals (a few legacy variant fields remain floating point); order totals calculated once, in one place | Done |
| NFR-09 | Data integrity | Stock and promo use are locked during checkout; one charge per order | Done |
| NFR-10 | Maintainability | Layered code (models, selectors, services, thin views); lint and tests before merge | Done |
| NFR-11 | Maintainability | Settings split into development, test and production | Done |
| NFR-12 | Internationalisation | English and Spanish messages and content | Done |
| NFR-13 | Reliability | Scheduled jobs cannot overlap (database lock) and are safe to re-run | Done |
| NFR-14 | Performance | Public reads are cached or throttled; search is bounded | Partly: no shared cache yet |
| NFR-15 | Operability | Health endpoint; configuration only from environment variables | Done |
| NFR-16 | Portability | Runs on PostgreSQL 14 or newer; Python 3.10 or newer | Done |

## 4. Data migration requirements

| ID | Requirement | Status |
|---|---|---|
| DM-01 | Load the legacy MySQL database into PostgreSQL with one command, with a dry-run mode | Done |
| DM-02 | Rows pointing to deleted parents are dropped or set to null by a written rule | Done |
| DM-03 | PHP-serialised columns (product features, order item choices) are read in both the legacy and the JSON format; new rows are written as JSON | Done |
| DM-04 | Legacy value changes (for example user type `supplier` becomes `vendor`) are applied during import and by migration | Done |
| DM-05 | Database sequences are reset after loading | Done |
| DM-06 | Final rehearsal and verification on a copy of production data | Pending |

## 5. Constraints and compatibility requirements

- The mobile applications and the old Angular storefront still call the legacy URL names. Where a name changed
  (`supplier/...` became `vendor/...`) the clients must be updated. The old `supplier/...` URLs return 404.
- Some legacy behaviour is kept behind switches until the clients are updated: `RESET_TOKEN_OPTIONAL` and
  `GUEST_CART_BY_NUMBER`. Both default to the safe setting (off).

## 6. Traceability summary

| Area | Requirements | Done | Pending |
|---|---|---|---|
| Authentication and access | 8 | 7 | 1 |
| Accounts | 6 | 6 | 0 |
| Vendors and stores | 6 | 5 | 1 |
| Catalogue | 8 | 7 | 1 |
| Orders | 9 | 8 | 1 |
| Payments, memberships, promotions | 6 | 5 | 1 |
| Content and operations | 10 | 8 | 1 pending, 1 in progress |
| **Total functional** | **53** | **46** | **6 pending, 1 in progress** |

Pending items are tracked in document 08.
