"""Reads of the store-follow feature (storefront Phase 5): who follows which store."""

from apps.common.api import laravel_datetime

from .models import Store, StoreAddress, StoreFollower


def open_store(store_id: int) -> Store | None:
    """A store a shopper may follow: it exists, is not deleted and is active."""
    return Store.objects.filter(pk=store_id, is_deleted=False, status=True).first()


def follower_count(store_id: int) -> int:
    return StoreFollower.objects.filter(store_id=store_id).count()


def is_following(user, store_id: int) -> bool:
    return StoreFollower.objects.filter(user=user, store_id=store_id).exists()


def following_count(user) -> int:
    return StoreFollower.objects.filter(user=user).count()


def followed_stores(user, *, language_id: int, per_page: int, offset: int) -> tuple[list[dict], int]:
    """The stores the shopper follows, newest first, with the name and logo in their language.

    A store that was deleted since is not listed (Laravel did the same through its join)."""
    rows = StoreFollower.objects.filter(user=user, store__is_deleted=False)
    total = rows.count()
    page = list(rows.order_by("-id")[offset : offset + per_page])
    addresses = {
        a.store_id: a
        for a in StoreAddress.objects.filter(store_id__in=[r.store_id for r in page], language_id=language_id)
    }
    return (
        [
            {
                "id": r.pk,
                "store_id": r.store_id,
                "followed_at": laravel_datetime(r.created_at),
                "store_name": addresses[r.store_id].store_name if r.store_id in addresses else None,
                "store_logo": addresses[r.store_id].store_logo if r.store_id in addresses else None,
            }
            for r in page
        ],
        total,
    )
