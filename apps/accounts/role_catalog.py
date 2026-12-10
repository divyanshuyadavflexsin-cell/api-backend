"""The modules and actions a role can switch on. Angular held these lists in the browser (`roles.ts`), so the server
could not tell a real permission from a made-up one. Now the server owns them and checks what a role saves."""

CRUD = ("ADD", "EDIT", "VIEW", "DELETE")

# Angular offered a different list to admins than to everyone else, and so does the server.
ADMIN_MODULES: dict[str, tuple[str, ...]] = {
    "Role management": CRUD,
    "Product": CRUD,
    "Store": CRUD,
    "Staff Member": CRUD,
    "Product Attribute": CRUD,
    "Promo Code": CRUD,
    "Subscriptions": CRUD,
    "Order Management": ("VIEW", "EDIT"),
    "Dashboard": ("VIEW",),
    "Select Marketplace": ("India", "Panama"),
    "Chat": ("VIEW",),
}
OTHER_MODULES: dict[str, tuple[str, ...]] = {
    "Role management": CRUD,
    "Product Attribute": CRUD,
    "Product": CRUD,
    "Store": CRUD,
    "Staff Member": CRUD,
    "Promo Code": CRUD,
    "Subscriptions": CRUD,
    "Order Management": ("VIEW", "EDIT"),
    "Dashboard": ("VIEW",),
    "Chat": ("VIEW",),
}
# Names that older roles in the data still carry (switched on or off). They are kept when a role is saved again.
LEGACY_MODULES = {"Category", "Sub Admin", "User Management", "Promocode"}


def catalog_for(user) -> dict[str, tuple[str, ...]]:
    return ADMIN_MODULES if user.user_type == "admin" else OTHER_MODULES


def template(modules: dict[str, tuple[str, ...]]) -> list[dict]:
    """Everything switched off: what the create form starts from."""
    return [
        {"name": name, "is_checked": False, "permission": [{"name": a, "is_checked": False} for a in actions]}
        for name, actions in modules.items()
    ]
