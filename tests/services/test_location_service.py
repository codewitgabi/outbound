from api.v1.services.location import location_service


async def test_search_exact_iata_code(db_session):
    results = await location_service.search(db_session, "LOS")
    assert any(r.iata_code == "LOS" and r.city == "Lagos" for r in results)


async def test_search_by_city(db_session):
    results = await location_service.search(db_session, "Lagos")
    assert len(results) == 1
    assert results[0].iata_code == "LOS"


async def test_search_ambiguous_country(db_session):
    results = await location_service.search(db_session, "Nigeria")
    assert len(results) > 1
    assert {r.city for r in results} >= {"Lagos", "Abuja"}


async def test_search_not_found(db_session):
    results = await location_service.search(db_session, "Nowhereland")
    assert results == []


async def test_search_blank_query(db_session):
    results = await location_service.search(db_session, "   ")
    assert results == []


async def test_search_iata_code_does_not_cross_match_substrings(db_session):
    """Regression: "FRA" (Frankfurt) previously substring-matched "France" and
    "San Francisco" via naive ILIKE on city/country, returning a bogus
    3-way ambiguity instead of the one real airport."""
    results = await location_service.search(db_session, "FRA")
    assert [r.iata_code for r in results] == ["FRA"]


async def test_search_combined_city_and_country_resolves_to_one_match(db_session):
    """Regression: "Frankfurt Germany" / "Frankfurt, Germany" previously matched
    nothing, because neither city nor country alone contains the full combined
    string as a substring."""
    for query in ["Frankfurt Germany", "Frankfurt, Germany", "FRA, Germany"]:
        results = await location_service.search(db_session, query)
        assert [r.iata_code for r in results] == ["FRA"], query


async def test_search_partial_official_name_still_resolves(db_session):
    results = await location_service.search(db_session, "Frankfurt am Main, Germany")
    assert [r.iata_code for r in results] == ["FRA"]


async def test_get_by_iata_code(db_session):
    location = await location_service.get_by_iata_code(db_session, "los")
    assert location is not None
    assert location.city == "Lagos"


async def test_get_by_iata_code_unknown(db_session):
    location = await location_service.get_by_iata_code(db_session, "ZZZ")
    assert location is None
