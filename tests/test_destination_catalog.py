from ares.destination_catalog import load_destination_catalog
from scripts.refresh_cached_fares import select_destinations


def test_catalogue_alternates_between_india_and_abroad_in_rank_order():
    items = load_destination_catalog()
    assert items == sorted(items, key=lambda x: (x["popularity_rank"], x["segment"] != "domestic"))
    names = {x["name"] for x in items}
    assert not names & {"Manali", "Shimla", "Ooty", "Rishikesh", "Munnar", "Varanasi", "Agra", "Kathmandu", "Chennai", "Hyderabad", "Ayodhya", "Tirupati",
                        "Riyadh", "Jeddah"}
    assert names >= {"Tokyo", "Baku", "Istanbul", "Tbilisi", "Almaty", "Male", "Seoul", "Shanghai", "Vadodara", "Surat", "Osaka", "Patna", "Indore",
                     "Stockholm", "Helsinki", "Auckland", "Frankfurt", "Sydney"}


def test_cached_fare_selection_uses_only_catalogue_and_keeps_rank_order():
    rows = [{"canonical_name": name} for name in ("Tokyo", "Goa", "Srinagar", "Dubai")]
    selected = select_destinations(rows)
    assert [x["canonical_name"] for x in selected] == ["Goa", "Dubai", "Srinagar", "Tokyo"]
