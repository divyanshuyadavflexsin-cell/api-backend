"""Countries, states and the places under a state (Laravel `CountryCOntroller`). The old state list ran two queries per
district and one per state; here the districts, townships and regions of the wanted states come in three queries."""

from collections import defaultdict

from .models import Bank, BankAccountType, Country, District, Region, State, Township


def countries(*, default_only: bool = False, keyword: str = "") -> list[dict]:
    qs = Country.objects.filter(is_deleted=False, name__icontains=keyword)
    if default_only:
        qs = qs.filter(default=True)
    return [{"id": c.pk, "name": c.name, "code": c.code, "default": c.default} for c in qs.order_by("name")]


def states_of(country_id: int, *, keyword: str = "") -> list[dict]:
    """The states of a country, each with its districts (and their townships) and regions."""
    states = list(State.objects.filter(country_id=country_id, name__icontains=keyword).order_by("name"))
    ids = [s.pk for s in states]
    townships = defaultdict(list)
    for t in Township.objects.filter(district__state_id__in=ids, is_deleted=0).order_by("name"):
        townships[t.district_id].append({"id": t.pk, "name": t.name})
    districts = defaultdict(list)
    for d in District.objects.filter(state_id__in=ids).order_by("name"):
        districts[d.state_id].append({"id": d.pk, "name": d.name, "townships": townships[d.pk]})
    regions = defaultdict(list)
    for r in Region.objects.filter(state_id__in=ids).order_by("name"):
        regions[r.state_id].append({"id": r.pk, "name": r.name, "postal_code": r.postal_code})
    return [
        {
            "id": s.pk,
            "name": s.name,
            "state_name": s.name,  # the old answer called it state_name; both are given
            "districts": districts[s.pk],
            "regions": regions[s.pk],
        }
        for s in states
    ]


ACCOUNT_TYPES_ES = {
    "CURRENT DEPOSITS": "DEPÓSITOS CORRIENTES",
    "SAVING BANK": "BANCO DE AHORROS",
    "RECURRING DEPOSITS": "DEPÓSITOS RECURRENTES",
    "FIXED DEPOSITS": "DEPÓSITOS A PLAZO FIJO",
    "SAVINGS ACCOUNT": "CUENTA DE AHORROS",
    "CHECKING ACCOUNT": "CUENTA CORRIENTE",
}  # Laravel `resources/lang/es/responses.php`


def account_types(country_id: int, language: str = "en") -> list[dict]:
    """The bank account types of a country (Laravel `get_account_type`); the Spanish label is translated, as there."""
    rows = BankAccountType.objects.filter(country_id=country_id, is_deleted=False).order_by("id")
    shown = (lambda name: ACCOUNT_TYPES_ES.get(name, name)) if language == "es" else (lambda name: name)
    return [{"id": r.pk, "type": r.type, "bank_account_type": shown(r.type)} for r in rows]


def account_type_name(value: str | None) -> str:
    """What to show for a stored account type. The old data holds the type's id ("5") in some rows and its name
    ("SAVINGS ACCOUNT") in others."""
    text = (value or "").strip()
    if text.isdigit():
        found = BankAccountType.objects.filter(pk=int(text)).values_list("type", flat=True).first()
        return found or text
    return text


def banks_of(country_id: int) -> list[dict]:
    """The banks of a country (Laravel `get_bank_list`). A store keeps the bank's id in its bank details."""
    rows = Bank.objects.filter(country_id=country_id, is_deleted=False).order_by("id")
    return [{"id": b.pk, "bank_name": (b.name or "").strip()} for b in rows]


def bank_name(value: str | None) -> str:
    """What to show for a stored bank: the old data holds the bank's id in most rows and its name in the rest."""
    text = (value or "").strip()
    if text.isdigit():
        found = Bank.objects.filter(pk=int(text)).values_list("name", flat=True).first()
        return (found or text).strip()
    return text
