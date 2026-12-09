# 04. Module Workflows

| | |
|---|---|
| **Document** | Module Workflows and Delivery Status |
| **Version / date** | 1.0 / 2026-12-09 |
| **Status** | Draft for management review |

## 1. Module status overview

Each Django app is one module. Counts are the routes declared in each app's `urls.py` (including admin and
storefront routes) at the date above.

| Module (app) | Purpose | Routes | Status |
|---|---|---|---|
| `authn` | Login, logout, tokens, password reset, permission policy | 7 | Done |
| `accounts` | Users, customers, staff, sub-admins, roles, profile, addresses | 33 | Done |
| `vendors` | Vendor onboarding, approval, stores, documents, follows | 34 | Done (vendor-side follower tools pending) |
| `catalog` | Categories, menus, attributes, products, inventory, reviews, storefront browse and search | 50 | Done (seller feedback pending) |
| `shopping` | Cart, save for later, shopping lists, promo check | 22 | Done |
| `orders` | Checkout, order placement, status, pick-up, invoices, recurring orders, reports | 19 | Done (refund on cancel pending) |
| `payments` | Cards, payment history, gateway wrapper | 6 | Done (webhook pending) |
| `subscriptions` | Vendor membership plans and subscriptions | 12 | Done |
| `promotions` | Promo codes, coupons, recurring promotions | 7 | Done |
| `cms` | CMS pages, announcements | 6 | Done |
| `mailing` | Mail templates and placeholders, custom mail | 6 | Done |
| `dashboard` | Sales dashboard | 10 | Done |
| `locations` | Countries, states, districts, banks, Panama provinces | 11 | Done |
| `chat` | Live chat (REST and WebSocket) | 7 | Done |
| `notifications` | Notification inbox, scheduled alert jobs | 3 | Done (push pending) |
| `uploads` | Image and document upload | 1 | Done |
| `common` | Health check, legacy importer, shared helpers | 1 | Done |
| `configuration` | Application and general settings tables | none | Tables only |

## 2. Request handling (applies to every module)

```mermaid
sequenceDiagram
    participant C as Client (Next.js proxy or storefront)
    participant G as Policy gate (middleware)
    participant V as View and permission class
    participant S as Service or selector
    participant D as PostgreSQL
    C->>G: HTTP request with Bearer token
    G->>G: No token and endpoint not public? Reply 401
    G->>V: Pass on
    V->>V: Verify token, account active, role permission
    V-->>C: 401 or 403 if not allowed
    V->>S: Validated input
    S->>D: Read (selector) or write (service, in a transaction)
    D-->>S: Rows
    S-->>V: Result
    V-->>C: Envelope: status, message, code, data
```

## 3. Authentication and password reset

```mermaid
flowchart TD
    L[POST login: e-mail and password] --> A{Account exists, active, not deleted?}
    A -- no --> R1[Refuse]
    A -- yes --> B{Password matches legacy or new hash?}
    B -- no --> R1
    B -- yes --> T[Issue signed token, store its id for revocation]
    T --> OK[Return token and profile]
    FP[POST forget_password] --> M[Send 6-digit code by e-mail; store only a keyed hash]
    M --> VO[POST verify_otp: 15-minute expiry, 5 wrong tries burn the code]
    VO --> RT[Return single-use reset token]
    RT --> RP[POST reset_password with token]
    RP --> W[Set new password, revoke all sessions]
```

Rate limits apply to login, password and code endpoints. Customer sign-up adds e-mail and mobile code verification.

## 4. Role-based permission check

```mermaid
flowchart TD
    Q[Request reaches an endpoint] --> P{Endpoint policy}
    P -- public --> OK[Allow]
    P -- authenticated --> U{Signed-in and active?}
    P -- admin only --> AD{User is admin?}
    P -- permission Module:Action --> PM{Admin, or role has module on and action ticked?}
    U -- yes --> OK
    U -- no --> N[401 or 403]
    AD -- yes --> OK
    AD -- no --> N
    PM -- yes --> SC[Apply data scope: own vendor, own store, own staff]
    PM -- no --> N
    SC --> OK
```

Permissions come from the user's role (a JSON list of modules and actions: View, Add, Edit, Delete). Data scope helpers
(`*_scopes.py`) then limit what rows the user may see, for example a vendor sees only their own stores and staff.

## 5. Vendor onboarding and approval

```mermaid
flowchart TD
    S[Applicant opens sign-up: Panama or India] --> E[Verify e-mail and mobile code]
    E --> D[Receive sign-up token, valid 72 hours]
    D --> F[Save form steps: business, tax, bank, documents]
    F --> U[Upload documents: type and size checked]
    U --> SUB[Submit application: status Pending]
    SUB --> AR{Admin review}
    AR -- Approve --> AP[Status Approved: default vendor role given if none; approval e-mail]
    AR -- Disapprove --> DI[Status Disapproved: e-mail; session ends]
    AR -- Ask for more information --> MI[E-mail with link to correct the application]
    MI --> F
    AP --> ST[Vendor creates stores, products, staff]
```

Vendor status values: 0 inactive, 1 pending, 2 approved, 3 disapproved.

## 6. Catalogue to storefront

```mermaid
flowchart LR
    CAT[Admin creates categories and attributes] --> PR[Vendor creates product: descriptions, variants, inventory, pictures]
    PR --> BU[Optional: bulk spreadsheet upload]
    PR --> PUB{Status active and store active?}
    PUB -- no --> HID[Not shown or searchable]
    PUB -- yes --> SF[Storefront: home, category, product page, search]
    SF --> RV[Buyer review after delivery]
```

## 7. Cart, checkout and order placement

```mermaid
sequenceDiagram
    participant U as Shopper
    participant API as Django API
    participant DB as PostgreSQL
    participant ST as Stripe
    U->>API: Add to cart (signed-in user or guest unique id)
    U->>API: checkout (price calculated on server)
    U->>API: payment_preview (own address only)
    U->>API: apply_promo_code (check only)
    U->>API: payment/place_order
    API->>DB: Lock shopper and product rows, check stock and on-sale
    API->>ST: Confirm payment for this customer, amount and basket
    ST-->>API: Payment succeeded
    API->>DB: Save order, items, payment, use up promo, remove ordered cart lines
    API-->>U: Order confirmation, mail and notification
    Note over API,ST: If saving fails after the charge, the payment is refunded at once
```

Safeguards: one price calculation shared by cart, checkout and charge; the browser's payment id is checked with the
gateway; one charge per order even on a double tap; a total under 0.50 cannot be paid by card.

## 8. Order status lifecycle

```mermaid
stateDiagram-v2
    [*] --> ordered
    ordered --> packed
    packed --> shipped
    shipped --> in_transit
    in_transit --> delivered
    packed --> pickup_ready
    pickup_ready --> picked_up
    ordered --> cancelled
    packed --> cancelled
    delivered --> [*]
    picked_up --> [*]
    cancelled --> [*]
```

Status only moves forward, or to cancelled. A customer can cancel only an item still in *ordered* or *packed*, within 24
hours of ordering. Self pick-up orders carry a one-time code that the vendor scans or types at hand-over.

## 9. Membership and recurring orders

```mermaid
flowchart TD
    V[Vendor chooses membership plan] --> SUB[Subscription created with card on file]
    SUB --> CH[Plan change or cancel: planned for the next cycle]
    C[Customer places recurring order] --> RS[Subscription started at the gateway]
    RS --> RM[Daily job 09:00: sync next billing date, mail 5-day reminder with Skip or Cancel link]
    RM --> SK[Customer: skip next, cancel, change card or quantity]
```

## 10. Live chat

```mermaid
sequenceDiagram
    participant A as Admin or vendor client
    participant API as REST API
    participant WS as WebSocket consumer
    participant R as Redis channel layer
    A->>API: GET chat/socket-ticket
    API-->>A: Short-lived one-time ticket
    A->>WS: Connect with ticket
    WS->>WS: Redeem ticket, check allowed origin
    A->>API: POST message
    API->>R: Publish event
    R-->>WS: Deliver to the other participant
    WS-->>A: New message pushed
```

Rules: a chat is between exactly two people (vendor and admin, vendor and own staff, staff and admin). A vendor can also
read chats between own staff and admins. A super admin can read every conversation. If the WebSocket packages are not
installed, clients fall back to polling the REST endpoints.

## 11. Scheduled jobs

Each job is a `manage.py` command started by the server's cron. A database lock prevents two runs at once and each
notification is written once per item, so a repeated run is harmless.

| Job (command) | When | What it does |
|---|---|---|
| `package_pickup_ready` | Hourly | Tells customers their pick-up item is ready |
| `delete_older_notifications` | Daily 00:00 | Removes old notifications |
| `package_pickup_waiting` | Daily 00:05 | Reminds customers of items waiting for a day |
| `package_pickup_expiry` | Daily 00:10 | Warns two days before expiry; closes items whose time has passed |
| `min_threshold_reached` | Daily 00:15 | Low-stock alert to the vendor, once per product |
| `notify_announcements` | Daily 00:20 | Notifies users of running announcements |
| `recurring_order_reminder` | Daily 09:00 | Syncs billing dates and mails recurring-order reminders |

Not migrated: the yearly promo-code matrix refresh (waits for the coupon feature), the chat repair one-off, and the
queue worker (mails are sent inside the request; a queue is a later decision).

## 12. Legacy data import

```mermaid
flowchart LR
    M[(Legacy MySQL: pantheia)] --> X[extract_schema: read table and column definitions]
    X --> G[generate_models using registry rules]
    G --> PG[(PostgreSQL: empty schema from migrations)]
    M --> I[manage.py import_legacy: dry run, then load]
    I --> RULE[Apply rules: orphan rows dropped or nulled, value renames]
    RULE --> PG
    PG --> SEQ[Reset sequences and verify counts]
```

PHP-serialised text columns are loaded as they are; the code reads both that format and JSON, and writes JSON.

Models are generated, so changes are made in `tools/legacy_schema/registry.py`, never in `models.py` directly.
