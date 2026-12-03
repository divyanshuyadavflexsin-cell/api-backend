"""Writes of the store-follow feature (storefront Phase 5).

Laravel let a shopper follow without limit and had no check on the store being active; here a shopper follows at most
MAX_FOLLOWED stores, and only an active store can be followed. Following twice is harmless (one row per pair)."""

from django.db import IntegrityError, transaction
from django.utils import timezone

from . import follow_selectors as reads
from .models import StoreFollower

MAX_FOLLOWED = 500


class FollowError(Exception):
    """A refusal with a customer-facing English message (translated by the view)."""


def follow(user, store_id: int) -> int:
    """Makes the shopper a follower of the store; returns the new follower count."""
    store = reads.open_store(store_id)
    if store is None:
        raise FollowError("Store not found")
    if not reads.is_following(user, store.pk):
        if reads.following_count(user) >= MAX_FOLLOWED:
            raise FollowError("You follow the maximum number of stores.")
        now = timezone.now()
        try:
            with transaction.atomic():
                StoreFollower.objects.create(user=user, store=store, created_at=now, updated_at=now)
        except IntegrityError:  # two taps at once: the other one won, which is the same result
            pass
    return reads.follower_count(store.pk)


def unfollow(user, store_id: int) -> int:
    """Removes the follow (a no-op when there is none); returns the new follower count."""
    StoreFollower.objects.filter(user=user, store_id=store_id).delete()
    return reads.follower_count(store_id)
