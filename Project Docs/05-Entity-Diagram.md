# 05. Entity Diagram

| | |
|---|---|
| **Document** | Entity Relationship Diagrams |
| **Version / date** | 1.0 / 2026-12-09 |
| **Status** | Draft for management review |

## 1. How to read this document

The database has 92 modelled tables. One diagram would be unreadable, so the entities are shown in six domain
diagrams. Each shows the main entities and the relationships that matter to the business. Supporting tables
(descriptions in other languages, galleries, history) are listed in document 06.

Notation: `||--o{` means "one to many" (one parent, many children); `||--o|` means "one to zero-or-one".
`PK` is the primary key and `FK` a foreign key.

Two points that apply to every diagram (column lists are abridged to the important fields):

- **One user table.** Admins, sub-admins, staff, vendors and customers are all rows of `users`, told apart by
  `user_type`. A vendor is a user of type `vendor`; a store belongs to a vendor through its creator.
- **Translated text is stored in `*_description` tables**, one row per language, so a product, category or attribute
  has one core row and one row per language.

## 2. Identity and access

```mermaid
erDiagram
    COUNTRIES ||--o{ USERS : "market of"
    COUNTRIES ||--o{ ROLES : "market of"
    ROLES ||--o{ USERS : "assigned to (by role id)"
    USERS ||--o{ ACCESS_TOKENS : "signs in with"
    USERS ||--o| STAFF_MEMBERS : "is"
    USERS ||--o| SUBADMINS : "is"
    USERS ||--o{ USER_DEVICE : "uses"
    USERS ||--o{ USER_SETTINGS : "has"
    STAFF_MEMBERS ||--o{ STAFF_ROLE_MANAGEMENT : "role link"
    ROLES ||--o{ STAFF_ROLE_MANAGEMENT : "granted through"

    USERS {
        bigint id PK
        string email
        string password
        string user_type "admin, sub_admin, staff, vendor, user"
        int role "role id"
        bool is_deleted
        bigint country_id FK
    }
    ROLES {
        bigint id PK
        string name
        text permission "JSON: module and action list"
        bigint country_id FK
    }
    ACCESS_TOKENS {
        string jti PK
        bigint user_id FK
        datetime expires_at
        datetime revoked_at
    }
    STAFF_MEMBERS {
        bigint id PK
        bigint user_id FK
        string role "role reference"
        string employee_position
    }
    SUBADMINS {
        bigint id PK
        bigint user_id FK
        string role "role reference"
    }
```

## 3. Vendors and stores

```mermaid
erDiagram
    USERS ||--o{ STORES : "creates (vendor)"
    USERS ||--o{ USER_DOCUMENTS : "uploads"
    USERS ||--o| USER_BUSINESS_DETAILS : "has"
    USERS ||--o{ USER_BANK_DETAILS : "has"
    USERS ||--o{ USER_TAX_DETAILS : "has"
    USERS ||--o{ VENDOR_APPLICATION_COMMENTS : "receives"
    STORES ||--o{ STORE_ADDRESS : "located at"
    STORES ||--o{ STORE_TIMING : "opens"
    STORES ||--o{ STORE_GALLERY : "shows"
    STORES ||--o{ STORE_DOCUMENTS : "holds"
    STORES ||--o{ STORE_BANK_DETAILS : "pays to"
    STORES ||--o{ STORE_STAFF : "employs"
    USERS ||--o{ STORE_STAFF : "works at"
    STORES ||--o{ STORE_FOLLOWERS : "followed by"
    USERS ||--o{ STORE_FOLLOWERS : "follows"
    COUNTRIES ||--o{ STORES : "market of"

    STORES {
        bigint id PK
        string store_reg_id
        string email
        string status
        bigint created_by FK
        bigint country_id FK
    }
    STORE_DOCUMENTS {
        bigint id PK
        bigint store_id FK
        string doc_type
        string image_name
    }
    STORE_STAFF {
        bigint id PK
        bigint store_id FK
        bigint user_id FK
    }
```

## 4. Catalogue

```mermaid
erDiagram
    STORES ||--o{ PRODUCTS : "sells"
    PRODUCTS ||--o{ PRODUCT_DESCRIPTION : "described in each language"
    PRODUCTS ||--o{ PRODUCT_GALLERY : "pictured by"
    PRODUCTS ||--o{ PRODUCT_VARIANTS : "has"
    PRODUCTS ||--o{ PRODUCT_CATEGORY_MAPPING : "listed in"
    CATEGORIES ||--o{ PRODUCT_CATEGORY_MAPPING : "contains"
    CATEGORIES ||--o{ CATEGORIES : "parent of"
    CATEGORIES ||--o{ CATEGORY_DESCRIPTION : "described in each language"
    CATEGORIES ||--o{ CATEGORY_ATTRIBUTES : "uses"
    ATTRIBUTES ||--o{ CATEGORY_ATTRIBUTES : "used by"
    ATTRIBUTES ||--o{ ATTRIBUTE_VALUE : "has values"
    PRODUCTS ||--o{ PRODUCT_ATTRIBUTE_INVENTORIES : "stock per combination"
    ATTRIBUTES ||--o{ PRODUCT_ATTRIBUTE_INVENTORIES : "defines"
    ATTRIBUTE_VALUE ||--o{ PRODUCT_ATTRIBUTE_INVENTORIES : "defines"
    PRODUCTS ||--o{ REVIEWS : "reviewed in"
    USERS ||--o{ REVIEWS : "writes"

    PRODUCTS {
        bigint id PK
        bigint store_id FK
        bigint country_id FK
        decimal price
        decimal special_price
        string status
    }
    CATEGORIES {
        bigint id PK
        bigint parent_id FK
        bigint country_id FK
    }
    ATTRIBUTES {
        bigint id PK
        bigint country_id FK
    }
    PRODUCT_ATTRIBUTE_INVENTORIES {
        bigint id PK
        bigint product_id FK
        bigint attribute_id FK
        bigint attribute_value_id FK
    }
    REVIEWS {
        bigint id PK
        bigint product_id FK
        bigint user_id FK
        int rating
    }
```

## 5. Cart, orders and payments

```mermaid
erDiagram
    USERS ||--o{ CARTS : "owns"
    CARTS ||--o{ CART_ITEMS : "contains"
    PRODUCTS ||--o{ CART_ITEMS : "added as"
    USERS ||--o{ SHOPPING_LIST : "keeps"
    SHOPPING_LIST ||--o{ SHOPPING_LIST_PRODUCTS : "contains"
    PRODUCTS ||--o{ SHOPPING_LIST_PRODUCTS : "listed as"
    USERS ||--o{ ADDRESSES : "has"
    USERS ||--o{ ORDERS : "places"
    ADDRESSES ||--o{ ORDERS : "delivered to"
    PAYMENTS ||--o{ ORDERS : "pays for"
    USERS ||--o{ PAYMENTS : "makes"
    ORDERS ||--o{ ORDER_ITEMS : "contains"
    PRODUCTS ||--o{ ORDER_ITEMS : "sold as"
    ORDER_ITEMS ||--o{ ORDER_ITEM_DETAILS : "detailed by"
    USERS ||--o{ SELF_PICKUPS : "names a pick-up person"
    USERS ||--o{ SUBSCRIPTIONS : "subscribes"
    PROMO_CODES ||--o{ PROMO_CODE_PRODUCT : "applies to"
    PRODUCTS ||--o{ PROMO_CODE_PRODUCT : "discounted by"
    STORES ||--o{ COUPONS : "offers"

    ORDERS {
        bigint id PK
        bigint user_id FK
        bigint payment_id FK
        bigint address_id FK
        string custom_order_id
        decimal amount
        decimal discount_price
        decimal estimated_tax
        decimal total_amount
        decimal delivery_fee
        string status
        bool is_self_pickup
        bool is_recurring
        string pickup_otp
    }
    ORDER_ITEMS {
        bigint id PK
        bigint order_id FK
        bigint product_id FK
        string status
    }
    PAYMENTS {
        bigint id PK
        bigint user_id FK
        string transaction_id
        decimal amount
        string status
    }
    SUBSCRIPTIONS {
        bigint id PK
        bigint user_id FK
        string stripe_subscription_id
        string status
    }
```

## 6. Locations and reference data

```mermaid
erDiagram
    COUNTRIES ||--o{ STATES : "has"
    STATES ||--o{ DISTRICTS : "has"
    COUNTRIES ||--o{ BANKS : "lists"
    COUNTRIES ||--o{ BANK_ACCOUNT_TYPES : "lists"
    COUNTRIES ||--o{ ORDER_STATUS : "labels"
    LANGUAGES ||--o{ ORDER_STATUS : "translates"
    USERS ||--o{ ADDRESSES : "has"
    COUNTRIES ||--o{ ADDRESSES : "in"
    STATES ||--o{ ADDRESSES : "in"
    ADDRESSES ||--o{ ADDRESS_AVAILABILITY : "open on"
```

## 7. Communication and content

```mermaid
erDiagram
    USERS ||--o{ CHAT_CONVERSATIONS : "vendor, admin, staff or requester"
    CHAT_CONVERSATIONS ||--o{ CHAT_CONVERSATION_PARTICIPANTS : "has"
    CHAT_CONVERSATIONS ||--o{ CHAT_MESSAGES : "holds"
    USERS ||--o{ CHAT_MESSAGES : "sends"
    USERS ||--o{ NOTIFICATIONS : "receives"
    STORES ||--o{ ANNOUNCEMENTS : "publishes"
    USERS ||--o{ ANNOUNCEMENTS : "writes (vendor)"
    MAIL_TEMPLATES ||--o{ MAIL_PLACEHOLDERS : "uses"
```

## 8. Key business rules carried by the relationships

| Rule | Where it lives |
|---|---|
| A store belongs to one vendor; its products, staff and documents are visible only to that vendor and the admin | `stores.created_by`, scope helpers in `apps/*/ *_scopes.py` |
| A product belongs to one store; a draft product or a product of a disabled store is not shown to customers | `products.store_id`, status fields |
| A customer sees only their own cart, addresses, cards, orders and shopping lists | `user_id` on each table, checked in selectors |
| An order item moves through statuses; the order shows the combined state | `order_items.status`, `orders.status` |
| Stock is kept per attribute combination | `product_attribute_inventories` |
| One order is paid by one payment record that is tied to the customer's gateway account | `orders.payment_id` |
