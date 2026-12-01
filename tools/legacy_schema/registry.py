"""Every decision about turning the legacy MySQL schema into Django models, in one reviewable place.

The generator (generate_models.py) reads this file and legacy_schema.json. Evidence for each decision is in
docs/backend/schema/DATA-QUALITY.md.
"""

# Tables that are not ported, with the reason.
DROPPED: dict[str, str] = {
    "categories_bckup": "backup copy",
    "category_description_bckup": "backup copy",
    "migrations": "Laravel framework",
    "jobs": "Laravel framework",
    "failed_jobs": "Laravel framework",
    "password_resets": "Laravel framework (empty)",
    "oauth_access_tokens": "Passport tokens (Django uses JWT)",
    "oauth_auth_codes": "Passport",
    "oauth_clients": "Passport",
    "oauth_personal_access_clients": "Passport",
    "oauth_refresh_tokens": "Passport",
    "permissions": "abandoned permission package (roles.permission JSON is used). DROPPED (owner approved)",
    "model_has_permissions": "abandoned permission package. DROPPED (owner approved)",
    "model_has_roles": "abandoned permission package. DROPPED (owner approved)",
    "role_has_permissions": "abandoned permission package (all rows orphaned). DROPPED (owner approved)",
}

# table -> Django app
APP_OF: dict[str, str] = {}
for _app, _tables in {
    "accounts": "users roles subadmins staff_members staff_member_addresses staff_role_management "
    "supplier_role_management user_token user_device user_agent_info user_settings user_location vendor_app_settings",
    "vendors": "stores store_address store_bank_details store_documents store_gallery store_timing store_followers "
    "tagged_stores account_holder_information user_business_details user_tax_details user_bank_details "
    "user_documents vendor_application_comments seller_feedback",
    "locations": "countries states regions districts townships languages banks bank_account_types addresses "
    "address_availability",
    "catalog": "categories category_description category_manage_by_admin attributes attribute_description "
    "attribute_value attribute_value_description products product_description product_gallery "
    "product_category_mapping product_attribute product_attribute_inventories "
    "product_attribute_inventory_images product_variants product_variant_attributes "
    "product_variant_description product_variant_images reviews",
    "orders": "orders order_items order_item_details order_status self_pickups",
    "payments": "payments discounts",
    "subscriptions": "subscriptions",
    "shopping": "carts cart_items temp_cart_items shopping_list shopping_list_products "
    "shopping_list_items_priority shared_shopping_lists",
    "promotions": "coupons coupon_description promo_codes promo_code_product recurrences recurring_promos",
    "cms": "cms_pages announcements",
    "mailing": "mail_templates mail_placeholders",
    "chat": "chat_conversations chat_conversation_participants chat_messages",
    "notifications": "notifications",
    "configuration": "app_settings general_settings",
}.items():
    for _t in _tables.split():
        APP_OF[_t] = _app

# Irregular model names (the rest are singularised and CamelCased automatically).
CLASS_NAME: dict[str, str] = {
    "users": "User",
    "order_status": "OrderStatus",
    "shopping_list": "ShoppingList",
    "address_availability": "AddressAvailability",
    "store_timing": "StoreTiming",
    "product_category_mapping": "ProductCategoryMapping",
    "shopping_list_items_priority": "ShoppingListItemPriority",
    "user_token": "UserToken",
    "attribute_value": "AttributeValue",
    "attribute_description": "AttributeDescription",
    "product_attribute": "ProductAttribute",
    "category_description": "CategoryDescription",
    "product_description": "ProductDescription",
    "coupon_description": "CouponDescription",
    "product_variant_description": "ProductVariantDescription",
    "attribute_value_description": "AttributeValueDescription",
    "account_holder_information": "AccountHolderInformation",
    "user_agent_info": "UserAgentInfo",
    "store_address": "StoreAddress",
    "staff_role_management": "StaffRoleManagement",
    "supplier_role_management": "SupplierRoleManagement",
    "category_manage_by_admin": "CategoryManageByAdmin",
    "user_documents": "UserDocument",
    "tagged_stores": "TaggedStore",
    "recurrences": "Recurrence",
    "seller_feedback": "SellerFeedback",
}

# Child/detail tables: if the parent is deleted, these rows go with it.
CASCADE_TABLES: set[str] = set(
    "category_description attribute_description attribute_value_description product_description product_gallery "
    "product_attribute product_attribute_inventories product_attribute_inventory_images product_variant_attributes "
    "product_variant_description product_variant_images coupon_description store_address store_bank_details "
    "store_documents store_gallery store_timing store_followers order_items order_item_details cart_items "
    "shopping_list_products chat_messages chat_conversation_participants user_token user_device user_agent_info "
    "user_settings user_location user_business_details user_tax_details user_bank_details user_documents "
    "account_holder_information staff_member_addresses promo_code_product address_availability".split()
)

# Columns replaced by a relationship table (not generated as plain columns).
OMIT_COLUMNS: set[tuple[str, str]] = {
    ("staff_members", "store_id"),  # comma separated store ids -> StoreStaff
    ("stores", "staff_id"),  # the same relationship stored a second time -> StoreStaff
    ("categories", "attribute_id"),  # comma separated attribute ids -> CategoryAttribute
}

# Columns converted to a better type. spec: date | datetime | time | decimal:<digits>,<places> | text
TYPE_FIXES: dict[tuple[str, str], str] = {
    ("account_holder_information", "dob"): "date",
    ("account_holder_information", "id_expiry_date"): "date",
    ("announcements", "announce_at"): "datetime",
    ("announcements", "expire_at"): "datetime",
    ("address_availability", "opening_time"): "time",
    ("address_availability", "closing_time"): "time",
    ("store_timing", "opening_time"): "time",
    ("store_timing", "closing_time"): "time",
    ("orders", "delivery_fee"): "decimal:12,2",
}

# Columns where the legacy int/varchar must become a boolean/small code even though the type says otherwise.
# The legacy database called a vendor "supplier". The new one says "vendor" everywhere. This renames an enum VALUE:
# the generator writes the new value into `choices` (and the default), the importer converts every legacy row.
ENUM_VALUE_RENAMES: dict[tuple[str, str], dict[str, str]] = {("users", "user_type"): {"supplier": "vendor"}}

FORCE_SMALL_INT: set[tuple[str, str]] = {("users", "status")}

# Columns that are NOT booleans/ids even though the name suggests it, or need an owner decision.
NEEDS_REVIEW: dict[tuple[str, str], str] = {
    ("user_tax_details", "country_id"): "156 of 160 values are not country ids",
    (
        "staff_role_management",
        "permission_id",
    ): "comma separated list; relation to roles.permission JSON unclear",
}

# Many-to-many relationship tables that replace the comma separated columns.
EXTRA_MODELS: dict[str, str] = {
    "stores": '''

class StoreStaff(models.Model):
    """Which staff users work at which store.

    Replaces `stores.staff_id` (a comma separated list of USER ids) and `staff_members.store_id` (a comma
    separated list of store ids on a staff row that points to a user). It was the same relationship stored
    twice, in two different id spaces. Both are merged here, keyed by store and user.
    """

    store = models.ForeignKey("vendors.Store", on_delete=models.CASCADE, related_name="store_staff")
    user = models.ForeignKey("accounts.User", on_delete=models.CASCADE, related_name="store_staff")

    class Meta:
        db_table = "store_staff"
        constraints = [models.UniqueConstraint(fields=["store", "user"], name="uniq_store_staff")]
''',
    "product_attribute_inventories": '''

class ProductInventoryValue(models.Model):
    """One attribute value of an inventory combination (Size 42 + Color Red is two rows of one inventory).

    Replaces the legacy encoding: the inventory row keeps only the FIRST attribute value, and the other values are
    written into the end of its SKU ("SKU-10-13-16"), which the admin screen parsed back with guesses.
    """

    inventory = models.ForeignKey(
        "catalog.ProductAttributeInventory", on_delete=models.CASCADE, related_name="combination"
    )
    attribute = models.ForeignKey("catalog.Attribute", on_delete=models.CASCADE, related_name="+")
    attribute_value = models.ForeignKey("catalog.AttributeValue", on_delete=models.CASCADE, related_name="+")

    class Meta:
        db_table = "product_inventory_values"
        constraints = [
            models.UniqueConstraint(fields=["inventory", "attribute_value"], name="uniq_inventory_value")
        ]
''',
    "categories": '''

class CategoryAttribute(models.Model):
    """Attributes available for a category. Replaces the comma separated `categories.attribute_id`."""

    category = models.ForeignKey("catalog.Category", on_delete=models.CASCADE, related_name="category_attributes")
    attribute = models.ForeignKey("catalog.Attribute", on_delete=models.CASCADE, related_name="category_attributes")

    class Meta:
        db_table = "category_attributes"
        constraints = [models.UniqueConstraint(fields=["category", "attribute"], name="uniq_category_attribute")]
''',
}

# The one user table for every kind of user (admin, vendor, staff, sub-admin, customer).
USER_MODEL_TABLE = "users"

# Foreign keys that must accept NULL even though the legacy column was NOT NULL (e.g. 0 meant "none").
FORCE_NULLABLE_FK: set[str] = set()

# Extra code inside a generated class body (managers, USERNAME_FIELD ...).
EXTRA_CLASS_BODY: dict[str, str] = {
    "store_documents": """    # Who uploaded the file. The legacy table did not say, so any user could delete anyone's upload by its id.
    uploaded_by = models.IntegerField(null=True, blank=True)
""",
    "users": """
    objects = UserManager()
    USERNAME_FIELD = "email"
    REQUIRED_FIELDS: list[str] = []

    def check_password(self, raw_password):
        # Existing users have Laravel bcrypt hashes ($2y$). New and changed passwords use Django's hashers.
        from .passwords import check_password

        return check_password(self.password, raw_password)
""",
}

# Reverse-accessor names, where Django's default would clash. "+" means: no reverse accessor.
RELATED_NAME: dict[tuple[str, str], str] = {
    (
        "users",
        "active_subscription",
    ): "+",  # the plan a user currently has; Subscription.user is the real owner link
    ("reviews", "parent_id"): "replies",
}

# NOT NULL in the legacy database, but the data holds zero dates (0000-00-00, not a real date), which become NULL.
NULLABLE_COLUMNS: set[tuple[str, str]] = {
    ("regions", "created_at"),
    ("townships", "created_at"),
}
