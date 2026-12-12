from dashboard import insiders
from dashboard.sources import congress, sec

ATOM = """<?xml version="1.0" encoding="ISO-8859-1" ?>
<feed xmlns="http://www.w3.org/2005/Atom">
<title>Latest Filings</title>
<entry>
<title>4 - Acme Robotics Inc (0001111111) (Issuer)</title>
<link rel="alternate" type="text/html" href="https://www.sec.gov/Archives/edgar/data/1111111/000222222226000123/0002222222-26-000123-index.htm"/>
<updated>2026-12-11T16:05:12-05:00</updated>
<id>urn:tag:sec.gov,2008:accession-number=0002222222-26-000123</id>
</entry>
<entry>
<title>4 - Doe Jane (0002222222) (Reporting)</title>
<link rel="alternate" type="text/html" href="https://www.sec.gov/Archives/edgar/data/2222222/000222222226000123/0002222222-26-000123-index.htm"/>
<updated>2026-12-11T16:05:12-05:00</updated>
<id>urn:tag:sec.gov,2008:accession-number=0002222222-26-000123</id>
</entry>
<entry>
<title>4 - Other Co (0003333333) (Issuer)</title>
<link rel="alternate" type="text/html" href="https://www.sec.gov/Archives/edgar/data/3333333/000444444426000001/0004444444-26-000001-index.htm"/>
<updated>2026-12-11T16:01:00-05:00</updated>
<id>urn:tag:sec.gov,2008:accession-number=0004444444-26-000001</id>
</entry>
</feed>"""


def form4(code="P", plan="0", shares="20000", price="31.25", title="Chief Executive Officer", extra=""):
    return f"""<?xml version="1.0"?>
<ownershipDocument>
  <schemaVersion>X0508</schemaVersion>
  <documentType>4</documentType>
  <periodOfReport>2026-12-09</periodOfReport>
  <aff10b5One>{plan}</aff10b5One>
  <issuer><issuerCik>0001111111</issuerCik><issuerName>Acme Robotics Inc</issuerName><issuerTradingSymbol>ACME</issuerTradingSymbol></issuer>
  <reportingOwner>
    <reportingOwnerId><rptOwnerCik>0002222222</rptOwnerCik><rptOwnerName>Doe Jane</rptOwnerName></reportingOwnerId>
    <reportingOwnerRelationship><isDirector>1</isDirector><isOfficer>1</isOfficer><officerTitle>{title}</officerTitle><isTenPercentOwner>0</isTenPercentOwner></reportingOwnerRelationship>
  </reportingOwner>
  <nonDerivativeTable>
    <nonDerivativeTransaction>
      <securityTitle><value>Common Stock</value></securityTitle>
      <transactionDate><value>2026-12-09</value></transactionDate>
      <transactionCoding><transactionFormType>4</transactionFormType><transactionCode>{code}</transactionCode><equitySwapInvolved>0</equitySwapInvolved></transactionCoding>
      <transactionAmounts>
        <transactionShares><value>{shares}</value></transactionShares>
        <transactionPricePerShare><value>{price}</value><footnoteId id="F1"/></transactionPricePerShare>
        <transactionAcquiredDisposedCode><value>A</value></transactionAcquiredDisposedCode>
      </transactionAmounts>
      <postTransactionAmounts><sharesOwnedFollowingTransaction><value>120000</value></sharesOwnedFollowingTransaction></postTransactionAmounts>
      <ownershipNature><directOrIndirectOwnership><value>D</value></directOrIndirectOwnership></ownershipNature>
    </nonDerivativeTransaction>
    {extra}
  </nonDerivativeTable>
</ownershipDocument>"""


URL = "https://www.sec.gov/Archives/edgar/data/1111111/000222222226000123/0002222222-26-000123-index.htm"


def test_current_feed_dedupes_accessions():
    entries = sec.parse_current(ATOM)
    assert [e["accession"] for e in entries] == ["0002222222-26-000123", "0004444444-26-000001"]
    assert entries[0]["cik"] == 1111111 and entries[0]["folder"] == "000222222226000123"


def test_pick_xml():
    idx = {"directory": {"item": [{"name": "0002222222-26-000123-index.htm"}, {"name": "FilingSummary.xml"},
                                  {"name": "wk-form4_1765.xml"}, {"name": "xslF345X05"}]}}
    assert sec.pick_xml(idx) == "wk-form4_1765.xml"


def test_open_market_buy_kept():
    doc = sec.parse_form4(form4())
    buy = sec.open_market_buy(doc, "0002222222-26-000123", URL, "2026-12-11T16:05:12-05:00", 250_000)
    assert buy["symbol"] == "ACME" and buy["value"] == 625_000 and buy["top_role"]
    assert buy["role"] == "Director, Chief Executive Officer"
    assert round(buy["stake_change"], 2) == 0.2  # 20k bought on top of 100k
    assert buy["filed"] == "2026-12-11" and buy["trade_date"] == "2026-12-09"


def test_noise_dropped():
    keep = lambda xml: sec.open_market_buy(sec.parse_form4(xml), "a", URL, "2026-12-11", 250_000)  # noqa: E731
    assert keep(form4(code="A")) is None             # stock grant
    assert keep(form4(code="M")) is None             # option exercise
    assert keep(form4(code="S")) is None             # sale
    assert keep(form4(plan="1")) is None             # 10b5-1 plan
    assert keep(form4(shares="1000")) is None        # $31K, under the threshold
    grant = """<nonDerivativeTransaction><transactionDate><value>2026-12-09</value></transactionDate>
      <transactionCoding><transactionCode>A</transactionCode></transactionCoding>
      <transactionAmounts><transactionShares><value>50000</value></transactionShares>
      <transactionPricePerShare><value>0</value></transactionPricePerShare>
      <transactionAcquiredDisposedCode><value>A</value></transactionAcquiredDisposedCode></transactionAmounts>
      </nonDerivativeTransaction>"""
    assert keep(form4(extra=grant))["value"] == 625_000  # the grant row is ignored


def test_sic_sectors():
    assert sec.sic_sector("3674") == "Technology"
    assert sec.sic_sector(3812) == "Defense & aerospace"
    assert sec.sic_sector("2834") == "Health care"
    assert sec.sic_sector("6022") == "Financials"
    assert sec.sic_sector("6798") == "Real estate"
    assert sec.sic_sector(None) is None


FMP = [
    {"symbol": "LMT", "senateID": "A000001", "disclosureDate": "2026-12-10", "transactionDate": "2026-11-20",
     "firstName": "Pat", "lastName": "Member", "district": "TX12", "owner": "Spouse", "assetDescription": "Lockheed Martin Corp",
     "assetType": "Stock", "type": "Purchase", "amount": "$250,001 - $500,000", "link": "https://disclosures-clerk.house.gov/x.pdf"},
    {"symbol": "LMT", "senateID": "A000001", "disclosureDate": "2026-12-10", "transactionDate": "2026-11-20",
     "firstName": "Pat", "lastName": "Member", "district": "TX12", "owner": "Spouse", "assetDescription": "Lockheed Martin Corp",
     "assetType": "Stock", "type": "Purchase", "amount": "$250,001 - $500,000", "link": "https://disclosures-clerk.house.gov/x.pdf"},
    {"symbol": "", "senateID": "S000002", "disclosureDate": "2026-12-09", "transactionDate": "2026-11-13",
     "firstName": "Sam", "lastName": "Senator", "assetDescription": "Texas Water Bond", "assetType": "Municipal Security",
     "type": "Sale (Full)", "amount": "$100,001 - $250,000", "link": "https://efdsearch.senate.gov/x"},
    {"symbol": "T", "senateID": "S000002", "disclosureDate": "2026-12-09", "transactionDate": "2026-12-01",
     "firstName": "Sam", "lastName": "Senator", "assetDescription": "AT&T Inc", "assetType": "Stock",
     "type": "Sale (Partial)", "amount": "$1,001 - $15,000", "link": "https://efdsearch.senate.gov/y"},
]


def test_congress_rows():
    trades = congress.parse_fmp(FMP, "House")
    assert len(trades) == 2  # bond dropped, duplicate rows merged
    lmt = next(t for t in trades if t["symbol"] == "LMT")
    assert lmt["lots"] == 2 and lmt["side"] == "buy" and lmt["value"] == 375_000.5
    assert congress.parse_amount("Over $50,000,000") == (50_000_000, None)


COMMITTEES = """
- type: house
  name: House Committee on Armed Services
  thomas_id: HSAS
- type: senate
  name: Senate Committee on Commerce, Science, and Transportation
  thomas_id: SSCM
"""
MEMBERSHIP = """
HSAS:
- name: Pat Member
  bioguide: A000001
HSAS28:
- name: Pat Member
  bioguide: A000001
SSCM:
- name: Sam Senator
  bioguide: S000002
"""


def test_scoring():
    com = congress.parse_committees(COMMITTEES, MEMBERSHIP)
    assert com["members"]["A000001"] == ["HSAS"]
    trades = congress.parse_fmp(FMP, "House")
    scored = insiders.score_congress(trades, com, {"LMT": "Defense & aerospace", "T": "Communication"},
                                     {"HSAS": ["Defense & aerospace"], "SSCM": ["Communication"]}, set(), set())
    lmt = next(t for t in scored if t["symbol"] == "LMT")
    att = next(t for t in scored if t["symbol"] == "T")
    assert lmt["committee_match"] == ["House Committee on Armed Services"]
    assert lmt["score"] > att["score"] and lmt["lag_days"] == 20
    assert any("Armed Services" in r["text"] for r in lmt["reasons"])

    doc = sec.parse_form4(form4())
    a = sec.open_market_buy(doc, "x1", URL, "2026-12-11", 250_000)
    b = {**a, "id": "f4-x2", "who": "Roe Rick", "top_role": False, "role": "Director", "value": 300_000}
    buys = insiders.score_insiders([a, b], {"ACME"})
    top = next(x for x in buys if x["id"] == a["id"])
    assert top["cluster"] == ["Roe Rick"]
    assert top["score"] >= 70  # CEO, $625K, two insiders, +20% stake, in the news
    items = insiders.feed(buys, scored, 50)
    assert items[0]["score"] == max(x["score"] for x in items)
    assert insiders.ticker_flags(items)["ACME"]["label"] == "Insider buy"
