"""A vendor is called "vendor" everywhere: `users.user_type` 'supplier' becomes 'vendor'.

The legacy database called vendors "supplier". There is no database constraint on the column (Django `choices` are
checked by forms and serializers only), so this is two steps: change every existing row, then the allowed values.
Both directions work: `migrate accounts 0002` turns the rows back into 'supplier'.
"""

from django.db import migrations, models


def suppliers_become_vendors(apps, schema_editor):
    User = apps.get_model("accounts", "User")
    User._default_manager.filter(user_type="supplier").update(user_type="vendor")


def vendors_become_suppliers(apps, schema_editor):
    User = apps.get_model("accounts", "User")
    User._default_manager.filter(user_type="vendor").update(user_type="supplier")


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0002_initial"),
    ]

    operations = [
        migrations.RunPython(suppliers_become_vendors, vendors_become_suppliers),
        migrations.AlterField(
            model_name="user",
            name="user_type",
            field=models.CharField(
                choices=[
                    ("user", "user"),
                    ("vendor", "vendor"),
                    ("admin", "admin"),
                    ("sub_admin", "sub_admin"),
                    ("staff", "staff"),
                ],
                default="admin",
                max_length=9,
            ),
        ),
    ]
