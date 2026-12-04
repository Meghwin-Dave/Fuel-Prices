"""Text normalisation shared by the gazetteer builder, the station loader and the
start/finish location parser, so "St. Louis", "SAINT LOUIS" and "st louis" all match."""
import re

_ABBREV = {
    "ST": "SAINT",
    "STE": "SAINTE",
    "FT": "FORT",
    "MT": "MOUNT",
    "PT": "PORT",
}

US_STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California",
    "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware", "DC": "District of Columbia",
    "FL": "Florida", "GA": "Georgia", "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois",
    "IN": "Indiana", "IA": "Iowa", "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana",
    "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota",
    "MS": "Mississippi", "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada",
    "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York",
    "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon",
    "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota",
    "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia",
    "WA": "Washington", "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming",
}
STATE_BY_NAME = {v.upper(): k for k, v in US_STATES.items()}


def normalize_place(name: str) -> str:
    """Upper-case, strip punctuation and expand common abbreviations."""
    name = name.upper().replace("&", " AND ")
    name = re.sub(r"[.'`’]", "", name)
    name = re.sub(r"[^A-Z0-9 ]+", " ", name)
    words = [_ABBREV.get(w, w) for w in name.split()]
    return " ".join(words)


def place_key(name: str) -> str:
    """Matching key: normalised and without spaces, so 'Mc Calla' == 'McCalla', 'La Salle' == 'LaSalle'."""
    return normalize_place(name).replace(" ", "")


def normalize_state(state: str) -> str | None:
    s = state.strip().upper().replace(".", "")
    if s in US_STATES:
        return s
    return STATE_BY_NAME.get(s)
