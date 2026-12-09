# 08. Risks and Issues

| | |
|---|---|
| **Document** | Risk Register, Issue Log and Change Requests |
| **Version / date** | 1.0 / 2026-12-09 |
| **Status** | Draft for management review |

## 1. How to read this register

- **Risk:** something that might happen and hurt the project. **Issue:** something that is already true and needs a
  decision or action.
- **Rating:** High, Medium or Low, based on impact and likelihood.
- **Source:** the code review and the security and quality audit of 4 December 2026 (static review of the source,
  lint and the production-settings check). Items marked *Confirmed in code* were seen in the source. Items marked
  *Pending client* depend on how production is set up and cannot be judged from the code alone.
- Technical detail of the audit is held with the development team. This register shows the management view and does
  not describe how an unfixed weakness could be exploited.

## 2. Summary

| Rating | Risks (open or accepted) | Open issues |
|---|---|---|
| High | 3 | 1 |
| Medium | 8 | 7 |
| Low | 4 | 4 |
| **Total** | **15** | **12** |

## 3. Risk register

| ID | Risk | Rating | Likelihood | Impact | Mitigation | Owner | Status |
|---|---|---|---|---|---|---|---|
| R-01 | **Production set-up is not confirmed.** The web-server rules, number of application workers and how the WebSocket is served are unknown, so some safeguards cannot be verified | High | High | Rate limits, chat sign-in and file protection may not work as designed | Obtain the production configuration from the client (I-01) and test on UAT with the same topology | Technical lead, DevOps | Open |
| R-02 | **No shared cache in production.** Rate limits, one-time-code counters and chat sign-in tickets are held per process. With several workers limits are looser than intended and chat sign-in can fail at random | High | High | Abuse of sign-up, SMS and mail; chat unreliable | Provide a shared cache (`CACHE_URL`, for example Redis); set the correct proxy count (`NUM_PROXIES`) | DevOps | Open |
| R-03 | **Next.js customer storefront not yet released.** It is nearly complete, but its final testing against the new API and its release plan are still open | Medium | Medium | Schedule: UAT and cutover wait for it | Agree a release plan; test it against the new API on the test server; keep the Angular storefront as a fallback | Project manager | Open |
| R-04 | **Parity checked by reading, not by running.** The legacy API could not be run beside the new one, so differences may remain in rare cases | Medium | Medium | Defects found by customers after go-live | Run both systems with the same data on a test server before cutover; use the UAT phase to compare | QA | Open |
| R-05 | **Private documents rely on the web server.** Identity papers, store documents and invoices are stored under the uploads tree. The application has no access-controlled download. Whether they are publicly reachable depends on web-server rules | Medium | Medium | Exposure of personal data | Confirm rules (I-01); then serve private folders only through an authenticated route or expiring links; use long random file names everywhere | DevOps, Backend | Open, pending client |
| R-06 | **No payment webhook.** An order is accepted only after the application asks the gateway to confirm the payment, and a failed save is refunded at once. But events that happen later at the gateway (disputes, delayed confirmations) are not received | Medium | Low | Payment and order state out of step in rare cases | Add a webhook endpoint with signature check and idempotency; needs production keys and a public address | Backend | Open |
| R-07 | **Cutover disruption.** All users must sign in again; data load needs a maintenance window | Medium | High | Support load, short downtime | Announce early; rehearse the load; agree the maintenance window | Project manager | Open |
| R-08 | **Clients still use old URL names.** `supplier/...` became `vendor/...` and old names return 404. The old Angular storefront and the mobile apps (outside these repositories) must be updated | Medium | High | Vendor sign-up breaks in old clients | Publish the URL mapping (phase 6 report); schedule client updates before cutover | Frontend and mobile teams | Open |
| R-09 | **Secrets exposed in the legacy browser apps.** The old Angular environment files hold cloud-storage keys and other keys. They must be treated as exposed | High | Confirmed | Unauthorised use of cloud account and gateway | Rotate all keys before and after cutover; confirm no key is reused in the new system | DevOps, client | Open |
| R-10 | **Payment call inside a database lock.** While the card gateway answers, the shopper's and products' rows stay locked, so a slow gateway can delay other buyers of the same product | Medium | Low | Slow checkout under load | Reserve stock first, charge outside the lock; load-test | Backend | Open |
| R-11 | **Coupons can be over-used under heavy parallel orders.** The use is counted after payment | Medium | Low | Discount given beyond the limit | Lock the coupon row or reserve the use before charging (needs business rule, I-03) | Backend | Open |
| R-12 | **Legacy two-factor secrets** are encrypted with the legacy application key | Low | Medium | Users with two-factor lose it if the key is not supplied | Obtain the legacy key, or ask affected users to enrol again | DevOps | Open |
| R-13 | **Push notifications not built.** The legacy push method has been shut down by Google | Low | Certain | No phone push after cutover for mobile users | Build Firebase HTTP v1 push; agree timeline with the mobile team | Backend | Open |
| R-14 | **Weak upload content checks.** Documents are checked by file signature only; there is no malware scan | Low | Low | Harmful file stored | Add a scan step or restrict who can open uploaded documents | Backend | Open |
| R-15 | **Long-lived login tokens.** Tokens last 7 days with no refresh token; they can be revoked on the server | Low | Low | A stolen token is usable for days | Shorten lifetime or add refresh tokens after go-live | Backend | Accepted for now |

## 4. Issue log

| ID | Issue | Rating | Needed from | Status |
|---|---|---|---|---|
| I-01 | Client has not provided the production set-up: web-server rules for uploads, worker count, WebSocket serving, proxy count, allowed browser origins | High | Client, DevOps | Open |
| I-02 | **Marketplace restriction.** The country selected in a request is trusted, and the "Select Marketplace" setting in a role is not enforced by the server. A sub-admin limited to one marketplace could act in the other. Business must say whether sub-admins are meant to be restricted | Medium | Client business owner | Open, decision needed |
| I-03 | **Coupon limits.** Decide whether a coupon is limited per customer and strictly limited overall | Medium | Client business owner | Open, decision needed |
| I-04 | **Forgot-password message.** The reply tells a visitor whether an e-mail address has an account. A neutral reply is safer but changes a legacy response; check the storefront first | Medium | Client, Frontend | Open |
| I-05 | **Refund and restock on cancel.** The API does not refund a paid order or return stock when it is cancelled. Confirm whether a manual process exists or automate it | Medium | Client business owner | Open, decision needed |
| I-06 | **Shared category links.** A user with product-edit rights can remove a category-attribute link that affects every vendor. Restrict to category-edit rights | Medium | Backend | Open, fix planned |
| I-07 | **Store-document ownership.** Documents can be uploaded against a store reference that does not exist yet; confirm how the reference is created and tighten | Low | Client, Backend | Open |
| I-08 | **Old reset-password screen** does not send the reset token the new API returns. Either change the screen (preferred) or enable the compatibility switch `RESET_TOKEN_OPTIONAL` | Medium | Frontend | Open |
| I-09 | **Old cart page** calls two guest-cart actions without the guest id. Fix the page or enable `GUEST_CART_BY_NUMBER` | Low | Frontend | Open |
| I-10 | **Header menu behaviour.** The new `dropdown_category` follows the shopper's country and language; the old one always returned country 1 in English. Confirm the new behaviour | Low | Client | Open |
| I-11 | **Missing endpoints** still on the legacy API: seller feedback, user notification settings, vendor-side follower list and notify | Medium | Backend | Open |
| I-12 | **Plain-text messages.** Some customer e-mails and texts are plain text where the old ones were branded; decide which to rebuild | Low | Client | Open |

## 5. Issues already closed (examples)

Closed items show the value of the migration. The full lists are in the phase reports.

| Area | Legacy weakness | Now |
|---|---|---|
| Password reset | Needed only a user id and a new password | One-time code, expiry, limited attempts, single-use token |
| Orders | Any signed-in user could read or cancel any order | Own orders only; cancel limited to eligible items within 24 hours |
| Payment | The browser's payment id was trusted | The gateway is asked; amount, customer and basket must match |
| Carts, addresses, shopping lists | Items could be read or deleted by id without an owner check | Every read and write is limited to the owner |
| Vendor documents | Public upload, list and delete by id | Needs a sign-up token tied to the applicant |
| Scheduled jobs | Run through public web addresses | Cron commands only; database lock prevents overlap |
| Errors | Internal error text returned to users | Generic message; detail goes to the log |
| Permissions | Only the admin screens hid menus | Every endpoint has a server-side policy; an endpoint with none is refused |
| Uploads | Browser pushed files to cloud storage with keys in the page | The API checks and stores the file |
| Cross-origin access | Any origin allowed with credentials | Explicit allow list; no cookies used |

## 6. Change request log

| ID | Change | Reason | Impact | Status |
|---|---|---|---|---|
| CR-01 | Rename `supplier` to `vendor` in URLs and in the stored user type | One name for one concept | Old clients must switch URLs; data converted by migration | Implemented, clients to update |
| CR-02 | Password reset requires the reset token | Close an account-takeover gap | The old reset screen must send the token | Implemented |
| CR-03 | Customer cancel allowed only for ordered or packed items within 24 hours | Business safety | Behaviour stricter than legacy | Implemented, client to acknowledge |
| CR-04 | Orders show the price paid, not today's catalogue price | Correct history | Amounts on old orders differ from the legacy display | Implemented |
| CR-05 | Search runs on the application database; the external search service is not used | Remove a browser-held key and a dependency | No spelling correction | Implemented, client to acknowledge |
| CR-06 | Uploads stored on the server disk instead of cloud storage | Remove storage keys from browsers | Files must be served and backed up by the server | Implemented |
| CR-07 | Scheduled jobs are cron commands, not public web addresses | Close public triggers | Cron must be installed on the server | Implemented |
| CR-08 | Several legacy date and status queries corrected (pick-up expiry, announcements, low stock) | The old queries were wrong | Notifications now arrive at the right time and once | Implemented |

New change requests must state reason, impact, effort and approver, and be added here before work starts.

## 7. Review cycle

- The register is reviewed at least weekly during build and daily in the week of cutover.
- A risk is closed only when its mitigation is verified, not when it is planned.
- A High risk with no owner or no date is escalated to the sponsor.
