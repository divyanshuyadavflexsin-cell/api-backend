"""Which of the shopper's lists already hold a product (the heart icon on a product card)."""

from .models import ShoppingListProduct


def added_list_ids(user, product_ids: list[int]) -> dict[int, str]:
    """{product_id: "3,7"}: ids of the signed-in shopper's own lists that contain the product. Guests get {}.

    Laravel read the user from a `user_id` the CLIENT sent, so anyone could ask which lists any user keeps their
    products in. The user is the authenticated one only."""
    if user is None or not product_ids:
        return {}
    rows = ShoppingListProduct.objects.filter(
        product_id__in=product_ids,
        is_deleted=False,
        shopping_list__is_deleted=False,
        shopping_list__user_id=user.pk,
    ).values_list("product_id", "shopping_list_id")
    grouped: dict[int, set[int]] = {}
    for product_id, list_id in rows:
        grouped.setdefault(product_id, set()).add(list_id)
    return {pid: ",".join(str(i) for i in sorted(ids)) for pid, ids in grouped.items()}
