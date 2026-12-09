# 10. Project Closure

| | |
|---|---|
| **Document** | Closure Report: Sign-off, Lessons Learned and Archive |
| **Version / date** | 1.0 / 2026-12-09 |
| **Status** | **Interim.** The project is in progress. Sections 2 and 3 are filled from the current state; sections 1, 4 and 5 are completed at the end of the project |

## 1. Closure criteria

The project is closed when every line below is met and signed.

| # | Criterion | Current state (9 Dec 2026) | Met |
|---|---|---|---|
| C1 | Django API provides all admin and storefront endpoints | 98 storefront endpoints and the admin API are built and tested | Yes |
| C2 | Next.js admin panel replaces the Angular admin | Built, 20 areas | Yes |
| C3 | Next.js customer storefront delivered | Nearly complete; final testing and release pending | No |
| C4 | Legacy data loaded into PostgreSQL and verified on a production copy | Importer built; rehearsal pending | No |
| C5 | Open audit findings fixed or formally accepted by the client | Findings open (document 08) | No |
| C6 | Production set-up confirmed and in place (cache, proxy rules, workers, Redis, cron) | Not confirmed | No |
| C7 | User acceptance test passed and signed by the client | Not started | No |
| C8 | Production cutover completed and the legacy system retired after the agreed period | Not started | No |
| C9 | Legacy keys rotated | Not started | No |
| C10 | Documentation current and archived | Version 1.0 issued | Yes |
| C11 | Hand-over to support completed | Not started | No |

## 2. Deliverables acceptance

| Deliverable | Acceptance basis | Accepted by | Date |
|---|---|---|---|
| Django API | Automated tests pass; parity report; audit findings closed or accepted | | |
| Next.js admin panel | Automated tests pass; UAT sign-off | | |
| Data migration | Verified counts and spot checks on a production copy | | |
| Scheduled jobs | Installed on the server; first runs logged without error | | |
| Documentation set | Reviewed by management | | |

## 3. Results to date

| Measure | Result |
|---|---|
| Storefront endpoints migrated | 98 of 98 |
| Modelled database tables | 92 |
| Declared API routes | About 220 |
| Scheduled jobs migrated | 7. Two are pending (yearly promo-code refresh and a chat data repair); the search re-index job is no longer needed |
| Automated tests | More than 1,100 in the last reported run |
| Lint | Clean under the project rules, including security rules, at the audit date |
| Legacy weaknesses closed | See document 08, section 5 |
| Audit findings open | 10 groups (F1 to F10), tracked as risks and issues in document 08 |

## 4. Lessons learned

The lessons below come from the work so far and will be extended at the end of the project.

### 4.1 What worked well

| Practice | Why it helped |
|---|---|
| Keeping the legacy URLs and response envelope | Existing clients can move over gradually, and the migration is not a big-bang change |
| Doing public read-only features first and money flows last | Early progress at low risk; the hardest, riskiest work came when the foundation was proven |
| Declaring a policy on every endpoint and refusing an endpoint that has none | Authorisation cannot be forgotten by accident |
| Separate layers (selectors read, services write, thin views) | Easy to test and to review; access checks sit in one place |
| Generating models from the legacy schema, with the decisions kept in a registry file | Table definitions stayed true to the old data and changes were reviewable |
| One phase report per phase, with "differences on purpose" | Management and the client could see what changed and why |
| Tests that check access, not only behaviour | Caught ownership gaps that the legacy system had |
| Independent review of parity, endpoint by endpoint | Found real gaps (for example the profile save and dial-code rules) before users did |

### 4.2 What to improve

| Observation | Action for next time |
|---|---|
| Parity was checked by reading because the legacy API could not be run | Keep a runnable copy of the old system and data from day one |
| Production details (proxy, workers, cache) were not known during the build | Get a written production architecture from the client at project start |
| Business rules (marketplace restriction, coupon limits, refunds) surfaced late | Hold a business-rule workshop per module before building it |
| Some working notes (plan, checklist, policy documents) referenced from the README are not in the repository | Keep every referenced document in the repository |
| Documentation was written after most of the build | Write the architecture and risk pages in the first week and update them each phase |
| Legacy clients (Angular storefront, mobile) change at different times from the API | Agree a client-update schedule with each client team before renaming anything |

## 5. Handover and archive

### 5.1 Hand-over to support

| Item | Provided |
|---|---|
| Runbook: start, stop, deploy, rollback | Documents 07 and 09 |
| Cron installation and job descriptions | `scripts/crontab.example`, document 04 |
| Monitoring and alert list | Document 09, section 10 |
| Open risks and issues with owners | Document 08 |
| Contact list and escalation path | To be added at hand-over |
| Training for support staff | To be scheduled |

### 5.2 Archive

| Item | Where | Retention |
|---|---|---|
| Source code and history | The two Git repositories (`API-Backend-Django`, `Admin-Vendor-Login-NextJS`) | Permanent |
| Legacy repositories | Existing Git repositories, tagged at the cutover commit | Per client policy |
| Final legacy database dump and legacy uploaded files | Secure storage chosen by the client | Per client policy; at least until the agreed retirement date |
| First and last production backups of the new system | Secure storage | Per client policy |
| Documentation set and phase reports | `Project Docs/` and `docs/` | Permanent, with the code |
| Test and audit evidence | Test reports and audit summary | Per client policy |
| Credentials | Never archived in the repository; handed to the client's secret store | |

### 5.3 Retirement of the legacy system

1. Agreed read-only period after cutover ends.
2. Final backup of the legacy database and files taken and verified.
3. Legacy servers shut down; legacy keys revoked.
4. Date and approver recorded here.

## 6. Final sign-off

| Role | Name | Decision (Accept / Accept with conditions / Reject) | Signature | Date |
|---|---|---|---|---|
| Executive sponsor | | | | |
| Project manager | | | | |
| Technical lead | | | | |
| QA lead | | | | |
| Client representative | | | | |

**Conditions or remarks:**

&nbsp;

## 7. Document control

| Version | Date | Change |
|---|---|---|
| 1.0 | 2026-12-09 | Interim issue: criteria, current results and lessons so far |
