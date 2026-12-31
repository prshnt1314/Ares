from ares.destination_catalog import load_destination_catalog
from scripts.refresh_cached_fares import select_destinations


def test_catalogue_has_25_domestic_and_25_international_in_fixed_order():
    items = load_destination_catalog()
    assert len(items) == 50
    assert sum(x["segment"] == "domestic" for x in items) == 25
    assert sum(x["segment"] == "international" for x in items) == 25
    assert [x["segment"] for x in items] == ["domestic", "international"] * 25
    assert [x["popularity_rank"] for x in items] == [n for n in range(1, 26) for _ in range(2)]


def test_cached_fare_selection_uses_only_catalogue_and_keeps_rank_order():
    rows = [{"canonical_name": name} for name in ("Tokyo", "Goa", "Varanasi", "Dubai")]
    selected = select_destinations(rows)
    assert [x["canonical_name"] for x in selected] == ["Goa", "Dubai", "Varanasi", "Tokyo"]
