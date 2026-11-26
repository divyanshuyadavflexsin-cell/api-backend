import re

from django.db import migrations
from django.db.models import Q

# the id the old snapshot (`store_documents.doc_files`) holds for the store's uploads
_SNAPSHOT_ID = re.compile(r's:12:"increment_id";s:\d+:"(\d+)"')


def backfill(apps, schema_editor):
    """A few old stores lost the `increment_id` that ties them to their uploaded papers; the old snapshot still has
    it. Set it again, but only where the store has none and the uploads exist, so running twice changes nothing."""
    Store = apps.get_model("vendors", "Store")
    StoreDocument = apps.get_model("vendors", "StoreDocument")
    for store in Store.objects.filter(Q(increment_id__isnull=True) | Q(increment_id=""), is_deleted=False):
        snapshot = (
            StoreDocument.objects.filter(store_id=store.pk).exclude(doc_files__isnull=True).order_by("-id").first()
        )
        found = _SNAPSHOT_ID.search(snapshot.doc_files or "") if snapshot else None
        if found and StoreDocument.objects.filter(increment_id=found.group(1)).exists():
            store.increment_id = found.group(1)
            store.save(update_fields=["increment_id"])


class Migration(migrations.Migration):
    dependencies = [("vendors", "0001_initial"), ("catalog", "0003_product_inventory_values")]
    operations = [migrations.RunPython(backfill, migrations.RunPython.noop)]
