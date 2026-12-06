"""Subdivision aliases in web/locations/ must reach the geo resolver.

Nominatim answers state names in the local language ("Ciudad de México",
"Estado de México") while web/locations/MX.json names subdivisions in English
("Mexico City", "State of Mexico"). Without the optional per-subdivision
"aliases" list, those answers matched nothing and the event was left without
an estado.
"""
import pytest

geo = pytest.importorskip("scraper.geo")


@pytest.mark.parametrize("name, code", [
    ("Ciudad de México", "CMX"),
    ("Ciudad de Mexico", "CMX"),
    ("CDMX", "CMX"),
    ("Estado de México", "MEX"),
    # The English names keep matching.
    ("Mexico City", "CMX"),
    ("State of Mexico", "MEX"),
    ("Querétaro", "QUE"),
])
def test_mx_native_state_names(name, code):
    assert geo._match_subdiv("MX", name) == code


def test_aliases_are_well_formed_and_unambiguous():
    """Every alias is a non-empty string that names no other subdivision."""
    problems = []
    for iso2, data in geo._LOCATIONS.items():
        subs = data.get("subdivisions", [])
        if not any("aliases" in s for s in subs):
            continue
        names: dict[str, set[str]] = {}
        for sub in subs:
            names.setdefault(sub["name"].strip().lower(), set()).add(sub["code"])
        for sub in subs:
            aliases = sub.get("aliases", [])
            if not isinstance(aliases, list):
                problems.append(f"{iso2}/{sub['code']}: 'aliases' must be a list")
                continue
            for alias in aliases:
                if not isinstance(alias, str) or not alias.strip():
                    problems.append(f"{iso2}/{sub['code']}: empty or non-string alias {alias!r}")
                    continue
                key = alias.strip().lower()
                other = names.setdefault(key, set()) - {sub["code"]}
                if other:
                    problems.append(f"{iso2}: alias {alias!r} of {sub['code']} also names {sorted(other)}")
                names[key].add(sub["code"])
    assert not problems, "\n".join(problems)
