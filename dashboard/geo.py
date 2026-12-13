"""Which countries the stored headlines are about, for the map's news layer.

A plain word match, no language model: each country has a few names a headline would use (the
country, its people, its capital or leader's seat). The United States is left out on purpose: almost
every market headline is about it, so it would drown the rest. Names that are also common words or
US places (Georgia, Jordan, Chad, Turkey the bird is accepted) are avoided or kept narrow.
Ids are ISO 3166-1 numeric codes as strings, the same ids the page's country outlines carry.
"""
from __future__ import annotations

import re
import time

# id, name, (lat, lon) of a label point, names to match
COUNTRIES: list[tuple[str, str, tuple[float, float], list[str]]] = [
    ("156", "China", (35.0, 103.0), ["China", "Chinese", "Beijing", "Shanghai", "PBOC"]),
    ("392", "Japan", (36.5, 138.0), ["Japan", "Japanese", "Tokyo", "BOJ", "Bank of Japan", "Nikkei"]),
    ("356", "India", (22.0, 79.0), ["India", "Indian", "New Delhi", "Mumbai", "Sensex", "Nifty"]),
    ("643", "Russia", (60.0, 95.0), ["Russia", "Russian", "Moscow", "Kremlin", "Putin"]),
    ("804", "Ukraine", (49.0, 32.0), ["Ukraine", "Ukrainian", "Kyiv", "Zelensky", "Zelenskyy"]),
    ("276", "Germany", (51.0, 10.0), ["Germany", "German", "Berlin", "Bundesbank", "DAX"]),
    ("250", "France", (46.5, 2.5), ["France", "French", "Paris", "Macron"]),
    ("826", "United Kingdom", (54.0, -2.0), ["Britain", "British", "UK", "U.K.", "United Kingdom", "London", "Bank of England", "FTSE"]),
    ("380", "Italy", (42.8, 12.5), ["Italy", "Italian", "Rome", "Milan"]),
    ("724", "Spain", (40.0, -3.5), ["Spain", "Spanish", "Madrid"]),
    ("528", "Netherlands", (52.2, 5.5), ["Netherlands", "Dutch", "Amsterdam", "The Hague"]),
    ("756", "Switzerland", (46.8, 8.2), ["Switzerland", "Swiss", "Zurich", "SNB"]),
    ("752", "Sweden", (62.0, 15.0), ["Sweden", "Swedish", "Stockholm", "Riksbank"]),
    ("578", "Norway", (61.0, 9.0), ["Norway", "Norwegian", "Oslo", "Norges Bank"]),
    ("616", "Poland", (52.0, 19.0), ["Poland", "Polish", "Warsaw"]),
    ("300", "Greece", (39.0, 22.0), ["Greece", "Greek", "Athens"]),
    ("792", "Turkey", (39.0, 35.0), ["Turkey", "Turkish", "Türkiye", "Ankara", "Istanbul", "Erdogan"]),
    ("376", "Israel", (31.3, 35.0), ["Israel", "Israeli", "Tel Aviv", "Jerusalem", "Netanyahu"]),
    ("275", "Palestine", (31.9, 35.2), ["Gaza", "Palestinian", "Palestinians", "West Bank", "Hamas"]),
    ("364", "Iran", (32.0, 53.0), ["Iran", "Iranian", "Tehran"]),
    ("368", "Iraq", (33.0, 44.0), ["Iraq", "Iraqi", "Baghdad"]),
    ("760", "Syria", (35.0, 38.5), ["Syria", "Syrian", "Damascus"]),
    ("422", "Lebanon", (33.9, 35.9), ["Lebanon", "Lebanese", "Beirut", "Hezbollah"]),
    ("887", "Yemen", (15.5, 47.5), ["Yemen", "Yemeni", "Houthi", "Houthis"]),
    ("682", "Saudi Arabia", (24.0, 45.0), ["Saudi", "Saudi Arabia", "Riyadh", "Aramco"]),
    ("784", "United Arab Emirates", (24.0, 54.0), ["UAE", "Emirates", "Dubai", "Abu Dhabi"]),
    ("634", "Qatar", (25.3, 51.2), ["Qatar", "Qatari", "Doha"]),
    ("818", "Egypt", (26.5, 30.0), ["Egypt", "Egyptian", "Cairo", "Suez"]),
    ("434", "Libya", (27.0, 17.0), ["Libya", "Libyan", "Tripoli"]),
    ("566", "Nigeria", (9.5, 8.0), ["Nigeria", "Nigerian", "Lagos", "Abuja"]),
    ("710", "South Africa", (-29.0, 24.0), ["South Africa", "South African", "Johannesburg", "Pretoria"]),
    ("231", "Ethiopia", (9.0, 39.5), ["Ethiopia", "Ethiopian", "Addis Ababa"]),
    ("729", "Sudan", (15.0, 30.0), ["Sudan", "Sudanese", "Khartoum"]),
    ("180", "Dem. Rep. Congo", (-2.5, 23.5), ["DRC", "Congo", "Congolese", "Kinshasa"]),
    ("404", "Kenya", (0.5, 38.0), ["Kenya", "Kenyan", "Nairobi"]),
    ("124", "Canada", (57.0, -101.0), ["Canada", "Canadian", "Ottawa", "Toronto", "Bank of Canada"]),
    ("484", "Mexico", (23.5, -102.0), ["Mexico", "Mexican", "Mexico City", "Banxico"]),
    ("076", "Brazil", (-10.0, -53.0), ["Brazil", "Brazilian", "Brasilia", "Sao Paulo", "São Paulo", "Petrobras"]),
    ("032", "Argentina", (-35.0, -65.0), ["Argentina", "Argentine", "Argentinian", "Buenos Aires", "Milei"]),
    ("152", "Chile", (-33.0, -71.0), ["Chile", "Chilean", "Santiago"]),
    ("170", "Colombia", (4.0, -73.0), ["Colombia", "Colombian", "Bogota", "Bogotá"]),
    ("862", "Venezuela", (7.0, -66.0), ["Venezuela", "Venezuelan", "Caracas", "Maduro"]),
    ("604", "Peru", (-9.5, -75.0), ["Peru", "Peruvian", "Lima"]),
    ("192", "Cuba", (21.7, -79.0), ["Cuba", "Cuban", "Havana"]),
    ("591", "Panama", (8.5, -80.0), ["Panama", "Panamanian", "Panama Canal"]),
    ("410", "South Korea", (36.3, 127.8), ["South Korea", "South Korean", "Korean", "Seoul", "Kospi", "Samsung"]),
    ("408", "North Korea", (40.0, 127.0), ["North Korea", "North Korean", "Pyongyang", "Kim Jong Un"]),
    ("158", "Taiwan", (23.7, 121.0), ["Taiwan", "Taiwanese", "Taipei", "TSMC"]),
    ("704", "Vietnam", (16.0, 107.5), ["Vietnam", "Vietnamese", "Hanoi"]),
    ("764", "Thailand", (15.5, 101.0), ["Thailand", "Thai", "Bangkok"]),
    ("360", "Indonesia", (-2.0, 118.0), ["Indonesia", "Indonesian", "Jakarta"]),
    ("458", "Malaysia", (4.0, 102.0), ["Malaysia", "Malaysian", "Kuala Lumpur"]),
    ("608", "Philippines", (12.5, 122.5), ["Philippines", "Philippine", "Filipino", "Manila"]),
    ("586", "Pakistan", (30.0, 69.5), ["Pakistan", "Pakistani", "Islamabad", "Karachi"]),
    ("004", "Afghanistan", (33.8, 66.0), ["Afghanistan", "Afghan", "Kabul", "Taliban"]),
    ("050", "Bangladesh", (24.0, 90.3), ["Bangladesh", "Bangladeshi", "Dhaka"]),
    ("036", "Australia", (-25.0, 134.0), ["Australia", "Australian", "Sydney", "Canberra", "RBA"]),
    ("554", "New Zealand", (-42.0, 172.5), ["New Zealand", "Wellington", "RBNZ"]),
    ("398", "Kazakhstan", (48.0, 67.0), ["Kazakhstan", "Kazakh"]),
    ("112", "Belarus", (53.5, 28.0), ["Belarus", "Belarusian", "Minsk"]),
    ("348", "Hungary", (47.0, 19.5), ["Hungary", "Hungarian", "Budapest", "Orban"]),
    ("372", "Ireland", (53.2, -8.0), ["Ireland", "Irish", "Dublin"]),
    ("208", "Denmark", (56.0, 9.5), ["Denmark", "Danish", "Copenhagen", "Novo Nordisk"]),
    ("304", "Greenland", (72.0, -40.0), ["Greenland"]),
    ("246", "Finland", (64.0, 26.0), ["Finland", "Finnish", "Helsinki"]),
    ("620", "Portugal", (39.5, -8.0), ["Portugal", "Portuguese", "Lisbon"]),
    ("056", "Belgium", (50.6, 4.6), ["Belgium", "Belgian", "Brussels"]),
    ("040", "Austria", (47.5, 14.0), ["Austria", "Austrian", "Vienna"]),
    ("104", "Myanmar", (21.0, 96.0), ["Myanmar", "Burma", "Burmese"]),
    ("144", "Sri Lanka", (7.8, 80.7), ["Sri Lanka", "Sri Lankan", "Colombo"]),
    ("504", "Morocco", (32.0, -6.0), ["Morocco", "Moroccan", "Rabat"]),
    ("012", "Algeria", (28.0, 2.5), ["Algeria", "Algerian", "Algiers"]),
]

_PATTERNS = [(cid, name, at, re.compile(r"(?<![\w-])(?:" + "|".join(re.escape(a) for a in sorted(names, key=len, reverse=True)) + r")(?![\w-])"))
             for cid, name, at, names in COUNTRIES]


def countries_in(text: str) -> list[str]:
    """Ids of every country the text names. Case matters: "Turkey" the country, not "turkey" the bird."""
    return [cid for cid, _, _, pattern in _PATTERNS if pattern.search(text)]


def news_heat(items: list[dict], now: float | None = None, recent_hours: int = 24, top: int = 40) -> list[dict]:
    """Headline counts per country over the last `recent_hours`, against the daily average of the days
    before that. `items` are stored news rows (title, summary, published, link, source), any order."""
    now = now or time.time()
    cut = now - recent_hours * 3600
    older = [i["published"] for i in items if i["published"] < cut]
    days_before = max(1.0, (cut - min(older)) / 86400) if older else 1.0
    stats: dict[str, dict] = {}
    for item in sorted(items, key=lambda i: -i["published"]):
        if item["published"] > now + 3600:
            continue  # a feed with a wrong clock
        for cid in countries_in(item.get("title") or ""):
            s = stats.setdefault(cid, {"count": 0, "before": 0, "headlines": []})
            if item["published"] >= cut:
                s["count"] += 1
                if len(s["headlines"]) < 5:
                    s["headlines"].append({"title": item["title"], "link": item.get("link"), "source": item.get("source"),
                                           "published": item["published"]})
            else:
                s["before"] += 1
    out = []
    for cid, name, (lat, lon), _ in COUNTRIES:
        s = stats.get(cid)
        if not s or not s["count"]:
            continue
        usual = s["before"] / days_before * (recent_hours / 24)
        out.append({"id": cid, "name": name, "lat": lat, "lon": lon, "count": s["count"], "usual": round(usual, 1),
                    # "new" when the country was absent before; otherwise how many times its usual volume
                    "ratio": round(s["count"] / usual, 1) if usual >= 0.5 else None, "headlines": s["headlines"]})
    out.sort(key=lambda r: (-r["count"], r["name"]))
    return out[:top]
