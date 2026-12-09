# 06. Database Schema

| | |
|---|---|
| **Document** | Database Schema and Data Migration |
| **Version / date** | 1.0 / 2026-12-09 |
| **Status** | Draft for management review |

## 1. Overview

| Item | Value |
|---|---|
| Database engine | PostgreSQL 14 or newer |
| Source (legacy) database | MySQL, database `pantheia`, character set utf8mb4 |
| Modelled tables | 92 (in 15 Django apps), plus Django's own system tables |
| Table definitions | Generated from the legacy schema, then maintained through `tools/legacy_schema/registry.py` |
| Schema changes | Django migrations in each app's `migrations/` folder |
| Connection | One `DATABASE_URL` setting. There is no default, so a missing value stops the application |
| Test database | Tests create and drop a separate `test_<name>` database; real data is never touched |

**Naming:** table and column names are kept exactly as in the legacy database so data loads without renaming and
reports stay comparable. Primary keys are 64-bit integers (`BigAutoField`).

## 2. Tables by domain

| Domain (app) | Tables |
|---|---|
| **Access** (`accounts`, `authn`) | `users`, `roles`, `staff_members`, `staff_member_addresses`, `staff_role_management`, `subadmins`, `supplier_role_management` (unused legacy), `user_agent_info`, `user_device`, `user_location`, `user_settings`, `user_token`, `vendor_app_settings`, `access_tokens` |
| **Vendors and stores** (`vendors`) | `stores`, `store_address`, `store_timing`, `store_gallery`, `store_documents`, `store_bank_details`, `store_staff`, `store_followers`, `tagged_stores`, `account_holder_information`, `seller_feedback`, `user_bank_details`, `user_business_details`, `user_documents`, `user_tax_details`, `vendor_application_comments` |
| **Catalogue** (`catalog`) | `products`, `product_description`, `product_gallery`, `product_category_mapping`, `product_variants`, `product_variant_description`, `product_variant_images`, `product_variant_attributes`, `product_attribute`, `product_attribute_links`, `product_attribute_inventories`, `product_attribute_inventory_images`, `product_inventory_values`, `categories`, `category_description`, `category_attributes`, `category_manage_by_admin`, `attributes`, `attribute_description`, `attribute_value`, `attribute_value_description`, `reviews` |
| **Shopping** (`shopping`) | `carts`, `cart_items`, `temp_cart_items`, `shopping_list`, `shopping_list_products`, `shopping_list_items_priority`, `shared_shopping_lists` |
| **Orders** (`orders`) | `orders`, `order_items`, `order_item_details`, `order_status`, `self_pickups` |
| **Payments and plans** (`payments`, `subscriptions`) | `payments`, `discounts`, `subscriptions` |
| **Promotions** (`promotions`) | `promo_codes`, `promo_code_product`, `coupons`, `coupon_description`, `recurring_promos`, `recurrences` |
| **Locations** (`locations`) | `countries`, `states`, `districts`, `townships`, `regions`, `languages`, `addresses`, `address_availability`, `banks`, `bank_account_types` |
| **Content and mail** (`cms`, `mailing`) | `cms_pages`, `announcements`, `mail_templates`, `mail_placeholders` |
| **Communication** (`chat`, `notifications`) | `chat_conversations`, `chat_conversation_participants`, `chat_messages`, `notifications` |
| **Settings** (`configuration`) | `app_settings`, `general_settings` |

## 3. Core tables in detail

Only the important columns are listed. Full definitions are in each app's `models.py`.

### 3.1 `users`

| Column | Type | Notes |
|---|---|---|
| `id` | bigint, PK | |
| `email` | text | Sign-in name |
| `password` | text | Hash. Legacy hashes are verified as they are |
| `user_type` | text | `admin`, `sub_admin`, `staff`, `vendor`, `user` |
| `role` | integer | Id of the role in `roles` |
| `country_id` | FK to `countries` | Marketplace of the user |
| `status`, `is_account_activate`, `is_deleted` | flags | Account state; a switched-off or deleted account cannot sign in |
| `vendor_application_status` | integer | 0 inactive, 1 pending, 2 approved, 3 disapproved |
| `stripe_customer_id` | text | Reference to the customer in the card gateway (no card data is stored here) |
| `google2fa_secret` | text | Legacy two-factor secret (encrypted with the legacy application key; see 6) |

### 3.2 `orders` and `order_items`

| Table | Important columns |
|---|---|
| `orders` | `user_id`, `payment_id`, `address_id`, `custom_order_id`, `amount`, `discount_price`, `estimated_tax`, `delivery_fee`, `total_amount` (decimal 12,2), `currency`, `status`, `is_self_pickup`, `is_recurring`, `recurring_details`, `pickup_otp` and its time stamps |
| `order_items` | `order_id`, `product_id`, `price`, `quantity`, `status`, one date column per stage (packed, shipped, in transit, delivered, pick-up ready, picked up, pick-up expiry, cancelled), recurring fields (`next_billing_date`, `skipped_billing_date`, `subscription_status`, `reminder_sent_for`) |

Order amounts are stored at purchase time; later views show what was paid, not today's catalogue price.

### 3.3 `products`

| Column | Notes |
|---|---|
| `store_id` | The store that sells the product |
| `price`, `special_price` | Decimal 12,2 |
| `quantity`, `total_quantity` | Stock; stock per attribute combination is in `product_attribute_inventories` |
| `status`, `is_deleted` | Only active, non-deleted products of active stores are shown to customers |
| `created_by` | Vendor user |

### 3.4 `roles`

| Column | Notes |
|---|---|
| `name`, `country_id` | Roles are per marketplace |
| `permission` | JSON text: `[{"name": "Product", "is_checked": true, "permission": [{"name": "ADD", "is_checked": true}, ...]}]`. Modules follow the menu names; actions are View, Add, Edit, Delete |

### 3.5 `access_tokens`

Created by the new system. One row per issued login token: `jti` (PK), `user_id`, `created_at`, `expires_at`,
`revoked_at`. A token is valid only while its row exists, is not revoked and has not expired. This is what allows
logout and "sign out everywhere" to work.

## 4. Data rules

| Rule | Detail |
|---|---|
| Referential integrity | Foreign keys follow the table `tools/legacy_schema/relations.py`, which records, for every id column, the parent table and what to do with rows whose parent no longer exists (drop the row, or set the reference to null) |
| Soft delete | Most tables use `is_deleted`; queries exclude deleted rows |
| Translations | One core row plus one `*_description` row per language (English, Spanish) |
| Money | Decimal with two places for orders, products and payments. A few legacy variant columns are still floating point |
| Time | Stored in UTC |
| Serialised data | A few legacy text columns hold PHP-serialised data (product features, order item choices). The code reads both that format and JSON and writes JSON |
| Value renames | `users.user_type` value `supplier` became `vendor`; migration `accounts.0003_user_type_vendor` converts existing rows, and the importer applies the same rename |

## 5. Schema management

```mermaid
flowchart LR
    LS[(Legacy MySQL schema)] --> EX[tools/legacy_schema/extract_schema.py]
    EX --> JS[legacy_schema.json]
    JS --> GM[generate_models.py]
    RG[registry.py: hand-kept decisions] --> GM
    RL[relations.py: foreign keys and orphan policy] --> GM
    GM --> MD[apps/*/models.py: generated]
    MD --> MG[Django migrations]
    MG --> PG[(PostgreSQL)]
```

- Never edit a generated `models.py`. Change `registry.py` or `relations.py` and regenerate.
- `scripts/regenerate-dev.sh` regenerates models and migrations and recreates the empty database. **Development only.**
- After the first release, schema changes must be normal Django migrations that keep existing data.

## 6. Legacy to PostgreSQL migration

**Procedure**

1. Create an empty database and apply Django migrations.
2. Run `manage.py import_legacy --dry-run` against the legacy MySQL copy. It does everything, checks it, then rolls back.
3. Review the report (row counts, dropped orphan rows).
4. Run `manage.py import_legacy --wipe` for the real load. Sequences are reset at the end.
5. Verify counts, spot-check orders, users and stock, and run the API test suite against the loaded data.

**Known differences between MySQL and PostgreSQL that the code accounts for**

| Legacy habit | Handling in the new system |
|---|---|
| MySQL non-strict mode accepted bad values | The importer applies the written orphan and rename rules; PostgreSQL enforces types |
| `GROUP_CONCAT`, `FIND_IN_SET`, `FIELD()` | Not used in the new code; queries are written with the Django ORM |
| Case-insensitive `LIKE` by default | Explicit case-insensitive lookups (`icontains`) |
| Flags stored as 0 and 1 and compared as numbers or text | Kept as in the legacy data for API compatibility; the API returns the same "0" and "1" forms the clients expect |
| Prices stored as floating point in some places | Decimal in core tables |
| Auto-increment counters | Sequences reset after load |

**Things that do not carry over**

- Legacy login tokens. Every user must sign in again at cutover. Passwords continue to work.
- Two-factor secrets are encrypted with the legacy application key. They can be read only if that key is supplied; see
  document 08 (R-12).

## 7. Backup and recovery expectations

| Item | Expectation |
|---|---|
| Backups | Daily full backup of the production database plus WAL archiving; retention to be set by the client |
| Pre-cutover | A full dump of both databases is taken and kept until closure |
| Restore test | At least one restore rehearsal before go-live |

These are recommendations; the client's hosting policy takes precedence.
