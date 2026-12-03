"""Panama's provinces and their main districts, for the address forms (Laravel `get_panama_province`, a list written
inside the controller).

Fixed from Laravel: "Bocas del Toro" listed the districts of Veraguas (Santiago, Soná). Please confirm the list with the
business before a release: only the districts the forms need are here."""

PANAMA_PROVINCES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Panamá", ("Panamá",)),
    ("Colón", ("Colón",)),
    ("Chiriquí", ("David", "Bugaba", "Puerto Armuelles")),
    ("Panamá Oeste", ("La Chorrera", "Capira", "Chame")),
    ("Veraguas", ("Santiago", "Soná")),
    ("Bocas del Toro", ("Bocas del Toro", "Changuinola", "Chiriquí Grande")),
    ("Coclé", ("Penonomé", "Antón", "Aguadulce", "La Pintada")),
    ("Los Santos", ("Las Tablas", "La Villa de Los Santos")),
)


def provinces() -> list[dict]:
    return [
        {"province": name, "district": [{"district_name": district} for district in districts]}
        for name, districts in PANAMA_PROVINCES
    ]
