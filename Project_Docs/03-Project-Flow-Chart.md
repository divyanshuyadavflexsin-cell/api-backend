# 03. Project Flow Chart

| | |
|---|---|
| **Document** | Project Flow, Work Breakdown, Schedule and Resources |
| **Version / date** | 1.0 / 2026-12-09 |
| **Status** | Draft for management review |

## 1. Overall project flow

The migration follows a "contract first, risk last" order: read-only public features first, money and ownership flows
last. Every phase ends with passing tests and a written report.

```mermaid
flowchart TD
    A[Start: legacy system review] --> B[Decide target stack and database]
    B --> C[Build Django API: admin side]
    B --> D[Build Next.js admin panel]
    C --> E[Storefront migration plan: 98 endpoints in 6 phases]
    E --> P0[Phase 0 and 1: foundation, public catalogue]
    P0 --> P2[Phase 2: customer accounts, profile, addresses]
    P2 --> P3[Phase 3: cart and shopping lists]
    P3 --> P4[Phase 4: checkout, payment, orders]
    P4 --> P5[Phase 5: reviews, follow, notifications, membership]
    P5 --> P6[Phase 6: vendor onboarding]
    P6 --> PB[Phase B: scheduled jobs]
    PB --> AU[Security and quality audit]
    AU --> FX[Fix audit findings and close open decisions]
    FX --> FE[Next.js customer storefront]
    FE --> DM[Data migration rehearsal on production copy]
    DM --> UAT[User acceptance test on UAT branch]
    UAT --> GL{Go-live approved?}
    GL -- yes --> CUT[Production cutover]
    GL -- no --> FX
    CUT --> HC[Hypercare and closure]
    D --> E
```

**Current position (9 Dec 2026):** the project is between *Security and quality audit* and *Fix audit findings*.

## 2. How a single endpoint is delivered

Every endpoint passes through the same seven steps. This is the quality routine that the phase reports refer to.

```mermaid
flowchart LR
    S1[1. Contract: legacy request and response] --> S2[2. Model and selector]
    S2 --> S3[3. Service for writes]
    S3 --> S4[4. Thin view and serializer]
    S4 --> S5[5. Security gate: owner and role check, throttle, no error text]
    S5 --> S6[6. Tests: behaviour and access]
    S6 --> S7[7. Parity check against legacy, then frontend switch]
```

## 3. Work breakdown structure (WBS)

| WBS | Work package | Output | Status |
|---|---|---|---|
| 1 | **Initiation and analysis** | | |
| 1.1 | Legacy code review (API and two Angular apps) | Architecture and security findings | Done |
| 1.2 | Target stack and database decision | Django, Next.js, PostgreSQL | Done |
| 1.3 | Storefront endpoint inventory | 98-endpoint plan | Done |
| 2 | **Foundation** | | |
| 2.1 | Project skeleton, settings split, lint and test setup | Runnable Django project | Done |
| 2.2 | Schema extraction and model generation | 92 models in 15 apps | Done |
| 2.3 | Legacy data importer | `import_legacy` command | Done |
| 2.4 | Authentication, token store, permission policy | `authn` app | Done |
| 3 | **Admin API and admin panel** | | |
| 3.1 | Accounts, roles, staff, sub-admins, customers | `accounts` app | Done |
| 3.2 | Vendors and stores | `vendors` app | Done |
| 3.3 | Catalogue (categories, attributes, products, bulk upload) | `catalog` app | Done |
| 3.4 | Orders, payments, dashboard, reports | `orders`, `payments`, `dashboard` | Done |
| 3.5 | CMS, mail templates, locations | `cms`, `mailing`, `locations` | Done |
| 3.6 | Next.js admin panel | 20 feature areas | Done |
| 4 | **Storefront API** | | |
| 4.1 | Phase 0 and 1: foundation and public catalogue | 18 endpoints | Done |
| 4.2 | Phase 2: accounts, profile, addresses | 22 endpoints | Done |
| 4.3 | Phase 3: cart and shopping lists | 19 endpoints | Done |
| 4.4 | Phase 4: checkout, payment, orders, invoice | 16 endpoints | Done |
| 4.5 | Phase 5: reviews, follow, notifications, membership | 11 endpoints | Done |
| 4.6 | Phase 6: vendor onboarding | 14 endpoints | Done |
| 5 | **Operations features** | | |
| 5.1 | Scheduled jobs | 7 commands | Done |
| 5.2 | Live chat (REST and WebSocket) | `chat` app | Done |
| 5.3 | Membership plans and recurring orders | `subscriptions`, `orders` | Done |
| 6 | **Assurance** | | |
| 6.1 | Automated tests | More than 1,100 tests | Done, growing |
| 6.2 | Legacy-to-new parity review | Parity report | Done by code reading; live run pending |
| 6.3 | Security and quality audit | Findings F1 to F10 | Done; fixes pending |
| 7 | **Remaining work** | | |
| 7.1 | Resolve audit findings and open business decisions | Fix list | Pending |
| 7.2 | Stripe webhook, push notifications, seller feedback | New endpoints | Pending |
| 7.3 | Next.js customer storefront | New application | In progress (nearly complete) |
| 7.4 | Data migration rehearsal and verification | Signed-off data check | Pending |
| 7.5 | UAT, deployment, cutover and rollback rehearsal | Live system | Pending |
| 8 | **Documentation and closure** | | |
| 8.1 | Project documentation (this set) | 10 documents | Done (v1.0) |
| 8.2 | Closure report and archive | Document 10 | Pending |

## 4. Schedule

Dates for completed work come from the repository history (which begins on 26 Nov 2026) and the phase reports.
**No dates are set for the remaining work**; they will be added once the project manager fixes them.

```mermaid
gantt
    title Pantheia migration: completed work
    dateFormat YYYY-MM-DD
    axisFormat %d %b
    section Analysis
    Legacy review and decisions        :done, a1, 2026-11-19, 2026-11-23
    section Build
    Django admin API and Next.js admin :done, b1, 2026-11-23, 2026-11-27
    Storefront phases 0 to 3           :done, b2, 2026-11-27, 2026-11-30
    Storefront phases 4 to 6           :done, b3, 2026-11-30, 2026-12-03
    Scheduled jobs, invoice and chat   :done, b4, 2026-12-02, 2026-12-04
    section Assurance
    Security and quality audit         :done, c1, 2026-12-04, 2026-12-05
    Stripe fixes and membership plans  :done, c2, 2026-12-07, 2026-12-09
```

**Remaining work (no dates fixed)**

| Order | Work | State |
|---|---|---|
| 1 | Fix audit findings and close open business decisions | Pending |
| 2 | Stripe webhook, push notifications, missing endpoints | Pending |
| 3 | Next.js customer storefront: final testing and release | In progress (nearly complete) |
| 4 | Data rehearsal and user acceptance test | Pending |
| 5 | Cutover and hypercare | Pending |

## 5. Resources

| Role | Responsibility | Used for |
|---|---|---|
| Technical lead | Architecture, review, release decisions | All phases |
| Backend developers | Django API, tests, data migration | Work packages 2 to 5, 7.1, 7.2 |
| Frontend developers | Next.js admin and storefront | 3.6, 7.3 |
| QA engineer | Parity checks, UAT, regression | 6.2, 7.4, 7.5 |
| DevOps engineer | Servers, web server, shared cache, certificates, backups | 7.5 |
| Project manager | Plan, risks, client communication, change control | All phases |
| Client business owner | Business decisions (see document 08) | 7.1 |

**Environments**

| Environment | Branch | Purpose |
|---|---|---|
| Local development | `Development` | Daily work, own PostgreSQL |
| Test server | `Development` | Shared testing (`api.pantheia.flexsin.org`) |
| UAT | `UAT` | Client acceptance |
| Production | `Production` | Live system |

## 6. Dependencies between work packages

- The Next.js storefront (7.3) uses the storefront API (4.x), which is complete. UAT (7.5) needs the storefront finished.
- Cutover (7.5) needs the data rehearsal (7.4), a confirmed web-server and cache set-up (document 09) and sign-off
  on the open decisions (document 08).
- The Stripe webhook (7.2) needs production gateway keys and a public webhook address from the client.

## 7. Top risks to the schedule

Full register in document 08. The ones that can move the schedule most:

1. Client answers on production set-up (web server rules, worker count, shared cache) are still missing.
2. Business decisions on marketplace restriction, coupons and refunds on cancel are open.
3. The Next.js customer storefront is nearly complete; its final testing against the new API and its release are still needed before UAT.
4. The parity of the new API with the legacy API has been checked by reading, not by running both side by side.
