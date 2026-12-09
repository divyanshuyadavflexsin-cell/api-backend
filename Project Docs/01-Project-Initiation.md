# 01. Project Initiation

| | |
|---|---|
| **Document** | Project Charter: Pantheia Platform Migration |
| **Version / date** | 1.0 / 2026-12-09 |
| **Status** | Draft for management review |

## 1. Background

Pantheia is a two-market online marketplace (Panama and India) where vendors run stores, customers shop, and
administrators manage the platform. The platform is delivered by three legacy applications that share one API:

| Legacy application | Technology | Role |
|---|---|---|
| `Theia-Backend-Laravel` | Laravel 5.8, PHP 7.1, MySQL | Single REST API for storefront, admin and mobile apps |
| `Theia-Frontend-Angular` | Angular 9 (server-side rendered) | Customer storefront |
| `Theia-Admin-Angular` | Angular 9 | Admin and vendor panel |

The legacy stack is end-of-life. Laravel 5.8 and PHP 7.1 no longer receive security fixes. Angular 9 needs Node 14
to build. A technical review also found authorisation gaps in the legacy API (many endpoints only checked that a user
was signed in, not what the user was allowed to do) and secrets embedded in the browser applications. These facts
make a rewrite on a supported stack more sensible than repairing the old one.

## 2. Project purpose and objectives

**Purpose:** move Pantheia to a maintained, secure and testable technology stack without changing what customers,
vendors and administrators can do.

| # | Objective | Measure of success |
|---|---|---|
| O1 | Replace the Laravel API with a Django API | All admin and storefront endpoints available at the same URLs |
| O2 | Replace the Angular admin with a Next.js admin | All admin screens available in the new panel |
| O3 | Keep behaviour compatible | Same URL paths and the same response envelope, so existing clients keep working |
| O4 | Close the known security gaps | Server-side permission check on every endpoint; no secrets in browser code |
| O5 | Move the database from MySQL to PostgreSQL | Legacy data imported and verified in PostgreSQL |
| O6 | Make the system maintainable | Layered code, automated tests, documented conventions |

## 3. Scope

### 3.1 In scope

- Django REST API covering the admin panel and the customer storefront (98 storefront endpoints identified in the
  legacy Angular storefront, plus the admin and vendor endpoints).
- Next.js admin and vendor panel.
- Next.js customer storefront (nearly complete; it is built in a separate effort from this repository's code and is not described in detail here).
- One-off migration of legacy MySQL data to PostgreSQL.
- Migration of the legacy scheduled jobs (notifications, pick-up reminders, low-stock alerts, recurring-order
  reminders).
- Live chat between vendors, staff and administrators.
- Server-side permission model, rate limiting and input validation.
- Project documentation (this set).

### 3.2 Out of scope (current phase)

| Item | Note |
|---|---|
| Mobile applications | Not in these repositories. They share the API, so URL compatibility is preserved. |
| Push notifications to phones (Firebase) | The old key API has been shut down by Google. Needs a new integration. |
| New business features | The goal is parity first, improvement later. |

### 3.3 Deliberate behaviour changes

Where the legacy code was wrong or unsafe, the new code behaves differently on purpose. Examples: customers can only
see and cancel their own orders; a payment must be confirmed with the payment provider before an order is accepted;
errors no longer reveal internal details. Each phase report in `docs/` lists these changes.

## 4. Deliverables

| # | Deliverable | Location | Status |
|---|---|---|---|
| D1 | Django API | `API-Backend-Django` | Admin and storefront APIs built (see document 02) |
| D2 | Next.js admin and vendor panel | `Admin-Vendor-Login-NextJS` | Built, 20 feature areas |
| D3 | Legacy data importer | `manage.py import_legacy` | Built |
| D4 | Scheduled jobs | `scripts/crontab.example` | 7 jobs migrated |
| D5 | Automated tests | `apps/*/tests` | More than 1,100 tests in the last reported run |
| D6 | Project documentation | `Project Docs/` | This set |
| D7 | Next.js customer storefront | Separate codebase | Nearly complete; final testing and release pending |
| D8 | Production cutover | not started | Pending |

## 5. Stakeholders

| Stakeholder group | Interest | Involvement |
|---|---|---|
| Executive sponsor and management | Cost, schedule, risk, business continuity | Approves scope and release; receives this documentation |
| Client business owner | Marketplace behaviour, business rules | Answers business decisions (see document 08, open issues) |
| Backend team | Builds and tests the Django API | Day-to-day delivery |
| Frontend team | Builds the Next.js admin and storefront | Day-to-day delivery |
| QA | Verifies parity with the legacy system | Test execution, parity checks |
| DevOps and hosting | Servers, web server, cache, certificates | Deployment (see document 09) |
| Vendors | Run stores and manage products and orders | End users of the admin panel |
| Customers | Browse and buy | End users of the storefront |
| Administrators and staff | Operate the marketplace | End users of the admin panel |

## 6. Assumptions

1. The legacy MySQL data is available as a dump for import and verification.
2. The legacy URL paths and response shapes remain the contract with all clients.
3. PostgreSQL is the target database (decision taken on 23 November 2026).
4. Production runs behind a reverse proxy (nginx or similar) over HTTPS.
5. A third-party card gateway (Stripe) remains the payment provider.

## 7. Constraints

- All existing users must be able to sign in again at cutover. Login tokens from the legacy system cannot be moved, but
  password hashes can (they use a standard format that the new system verifies).
- URLs have no trailing slash, as in the legacy API.
- Money values and statuses must keep their legacy meaning so reports stay comparable.
- Several production facts are not yet confirmed by the client (web server rules, worker count, shared cache). See
  document 08.

## 8. High-level milestones

| Milestone | Target / actual | Status |
|---|---|---|
| Legacy code review and architecture findings | Mid to late November 2026 | Done |
| Target database decision (PostgreSQL) | 23 Nov 2026 | Done |
| Django admin API and Next.js admin panel | By 26 Nov 2026 | Done |
| Storefront phases 0 to 3 (catalogue, accounts, cart) | 27 to 30 Nov 2026 | Done |
| Storefront phases 4 to 6 (checkout, orders, vendor sign-up) | 1 to 3 Dec 2026 | Done |
| Scheduled jobs, invoice PDF and live chat | 2 to 3 Dec 2026 | Done |
| Security and quality audit of the Django API | 4 Dec 2026 | Done (findings open) |
| Resolve audit findings and open decisions | To be scheduled | Pending |
| Next.js customer storefront | Nearly complete | In progress |
| Production data migration and cutover | To be scheduled | Pending |

## 9. Governance

- **Source control:** one repository per application, with `Development`, `UAT`, `Production` and `main` branches.
  Changes are made on `Development`.
- **Quality gates:** Ruff lint (including security rules) and the automated test suite.
- **Change control:** changes to scope or to a business rule go through the change request log in document 08.
- **Reporting:** a phase report is written when each storefront phase completes (kept in `docs/`).

## 10. Approval

| Role | Name | Signature | Date |
|---|---|---|---|
| Executive sponsor | | | |
| Project manager | | | |
| Technical lead | | | |
| Client representative | | | |
