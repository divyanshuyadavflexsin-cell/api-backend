# Pantheia Platform Migration: Project Documentation

| | |
|---|---|
| **Project** | Pantheia e-commerce platform migration (Laravel / Angular to Django / Next.js) |
| **Repository scope** | `API-Backend-Django` (this repository) and its companion `Admin-Vendor-Login-NextJS` |
| **Document set version** | 1.0 |
| **Status of the documents** | Draft for management review |
| **Information as of** | 9 December 2026 |
| **Prepared by** | Backend project team |

## Purpose

This folder holds the ten standard project documents for the migration of the Pantheia marketplace from its legacy
stack (Laravel 5.8 API with two Angular 9 applications) to the new stack (Django 5.2 API with a Next.js admin
panel). The documents describe the system **as it exists in this repository today**, so a reader can understand what
was built, how it is put together, what is still open and what could go wrong.

## Document index

| No. | Document | What it answers |
|---|---|---|
| 01 | [Project Initiation](01-Project-Initiation.md) | Why the project exists, its scope, stakeholders and success criteria |
| 02 | [Requirements](02-Requirements.md) | What the system must do and how well, with the delivery status of each requirement |
| 03 | [Project Flow Chart](03-Project-Flow-Chart.md) | Work breakdown, schedule, resources and the overall project flow |
| 04 | [Module Workflows](04-Module-Workflows.md) | Step-by-step flow of each business module and the delivery status per module |
| 05 | [Entity Diagram](05-Entity-Diagram.md) | How the main data entities relate to each other |
| 06 | [Database Schema](06-Database-Schema.md) | Tables by domain, data rules and the legacy-to-PostgreSQL migration approach |
| 07 | [Dependency Document](07-Dependency-Document.md) | Software, services and team dependencies; release and rollback plan |
| 08 | [Risks and Issues](08-Risks-and-Issues.md) | Risk register, open issues and change requests |
| 09 | [Architecture and Deployment](09-Architecture-and-Deployment.md) | System architecture, security design, API surface and deployment |
| 10 | [Closure](10-Closure.md) | Sign-off checklist, lessons learned and archive plan (to be completed at project end) |

## Reading guide

- **Management:** read 01, 03 and 08.
- **Business analysts and testers:** read 02 and 04.
- **Developers:** read 05, 06 and 09, then 07.
- **Operations and deployment:** read 07 and 09.

## Conventions used in these documents

- **Status values:** *Done* (built and covered by automated tests), *In progress*, *Pending* (not started or waiting for
  a decision), *Not planned* (decided out of scope).
- **Legacy** means the old system: `Theia-Backend-Laravel`, `Theia-Frontend-Angular` and `Theia-Admin-Angular`.
- **New system** means the Django API in this repository and the Next.js admin panel.
- Diagrams are written in [Mermaid](https://mermaid.js.org/) and render automatically on GitHub.
- No credentials, keys or personal data appear in these documents. Configuration is described by variable name only.
- Figures (counts of tables, endpoints, tests) were taken from the repository on the date above and will change as the
  code changes. Re-check them before a formal release.

## Source material

These documents were derived from the code and from the existing working notes: the storefront migration plan, the
phase reports (0 to 6), the parity report, the scheduled-jobs report and the vendor onboarding API note. Those notes
are kept in the `docs/` folder one level above this repository.

## Document control

| Version | Date | Change | Author |
|---|---|---|---|
| 1.0 | 2026-12-09 | First complete issue of all ten documents | Backend project team |
