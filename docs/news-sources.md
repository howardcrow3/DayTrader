# Free news and data sources

Generated from `docs/sources_catalog.toml` by `python -m scripts.catalog_markdown`; edit the TOML, not this file. Test sources from the EC2 server with `python -m scripts.probe_sources --update`.

AWS: works = confirmed from EC2; in use = live on the dashboard, not flagged; untested = not yet fetched from EC2. Rec = recommendation for sources not yet on the dashboard.

## Economic data and official releases

| Source | Covers | Key | Limits | Format | AWS | On dashboard | Rec | Notes |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| [BEA release RSS](https://apps.bea.gov/rss/rss.xml) | BEA news releases (GDP, PCE, trade) as they publish | none | None published | RSS 2.0 | works | yes | add | Fills part of the gap the blocked BLS feed left. EC2 probe 2026-12-13: 200. |
| [BIS central bank speeches](https://www.bis.org/doclist/cbspeeches.rss) | Speeches by central bankers worldwide, collected by the BIS | none | None published | RSS 1.0 | works | yes | add | One feed for ECB, BoE, BoJ, Fed and other speakers. |
| [BIS statistics API](https://stats.bis.org/api/v2/) | Policy rates for ~40 central banks, credit, property prices | none | None published | SDMX | works | yes |  |  |
| [BLS news releases RSS](https://www.bls.gov/feed/bls_latest.rss) | CPI, jobs report, PPI, JOLTS release notices | none | n/a | RSS 2.0 | works | yes | add | EC2 probe 2026-12-13: this URL (bls_latest.rss) answers 200, though bls.ics and the old feed path got 403 earlier. BLS blocks some paths, not all. Worth re-adding with a fallback. |
| [Census economic indicators feed](https://www.census.gov/economic-indicators/indicator.xml) | Retail sales, housing starts, durable goods, trade, construction release headlines | none | None published | RSS / XML | works | yes | maybe | EC2 probe 2026-12-13: 200. |
| [CFTC Commitments of Traders (Socrata)](https://publicreporting.cftc.gov/resource/6dca-aqww.json) | Weekly futures positioning by trader type | none | Socrata: throttled without an app token; free token raises it | JSON / CSV | works | yes |  |  |
| [ECB euro reference rates](https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml) | Daily euro FX reference rates for ~30 currencies | none | None published | XML | works | yes |  |  |
| [ECB press releases](https://www.ecb.europa.eu/rss/press.html) | ECB rate decisions, press releases, speeches | none | None published | RSS 2.0 | works | yes | add | Same host as the working FX feed. |
| [EIA Today in Energy](https://www.eia.gov/rss/todayinenergy.xml) | Daily short energy analysis articles | none | None published | RSS 2.0 | works | yes | maybe |  |
| [Federal Reserve press releases](https://www.federalreserve.gov/feeds/press_all.xml) | All Fed Board press releases: FOMC statements, enforcement, regulation | none | None published | RSS 2.0 | works | yes |  |  |
| [Federal Reserve speeches](https://www.federalreserve.gov/feeds/speeches.xml) | Speeches by Fed Board governors and the Chair | none | None published | RSS 2.0 | works | yes | add | Same host as the working press feed, so very likely fine. Fed-speak moves rates. |
| [FRED series CSV (fredgraph)](https://fred.stlouisfed.org/graph/fredgraph.csv?id=DGS10) | Any of ~800k FRED series (CPI, payrolls, yields, spreads, claims) as a CSV, end of day | none | No published limit; be polite (a few calls per minute) | CSV | works | yes |  | Feeds the Macro panel and the index strip. |
| [Treasury Fiscal Data API](https://api.fiscaldata.treasury.gov/services/api/fiscal_service/) | Debt to the penny, daily Treasury statement, auctions, average interest rates | none | None published | JSON / CSV | works | yes |  | Auctions endpoint (v1/accounting/od/auctions_query) would be a useful add for the calendar. |
| [Bank of Canada Valet API](https://www.bankofcanada.ca/valet/docs) | Canadian rates, FX, commodity price index | none | None published | JSON / CSV / XML | works |  | no | Listed for completeness. |
| [BLS Public Data API v2](https://api.bls.gov/publicAPI/v2/timeseries/data/) | All BLS series (CPI detail, employment by industry, wages) | free | v2 with key: 500 queries/day, 50 series per query; v1 without key: 25/day | JSON | works |  | maybe | EC2 probe 2026-12-13: 200 without a key. |
| [DBnomics](https://api.db.nomics.world/v22/) | One API over 80+ providers (IMF, OECD, Eurostat, national statistics offices) | none | None published | JSON | works |  | maybe | A fallback when a national source blocks AWS (it mirrors BLS too). |
| [ECB Data Portal API](https://data-api.ecb.europa.eu/service/data/) | Euro-area rates, inflation (HICP), money supply, bank lending | none | None published | SDMX JSON / CSV | works |  | maybe |  |
| [IMF DataMapper API](https://www.imf.org/external/datamapper/api/v1/) | World Economic Outlook forecasts: GDP growth, inflation, debt by country | none | None published | JSON | works |  | maybe | Good for the world map country cards; changes twice a year. |
| [New York Fed Markets API](https://markets.newyorkfed.org/static/docs/markets-api.html) | SOFR, EFFR, repo and reverse repo operations, Treasury purchases | none | None published | JSON / XML / CSV | works |  | add | Reverse repo usage and SOFR spikes are good liquidity-stress signals. |
| [Treasury daily par yield curve](https://home.treasury.gov/resource-center/data-chart-center/interest-rates/pages/xml?data=daily_treasury_yield_curve&field_tdr_date_value=2026) | Official 1-month to 30-year yields, published each afternoon | none | None published | XML (OData Atom) | works |  | maybe | FRED DGS* series carry the same numbers a day later; this is same-day. |
| [World Bank Indicators API](https://api.worldbank.org/v2/) | ~16,000 development indicators by country, annual | none | None published | JSON / XML | works |  | maybe | Slow-moving; useful for country cards, not for news. |
| [BEA API](https://apps.bea.gov/api/) | GDP, personal income and outlays (PCE), trade balance, regional data | free | 100 requests/minute, 100 MB/minute, 30 errors/minute | JSON / XML | untested |  | no | FRED already mirrors the headline BEA numbers. |
| [EIA API v2](https://api.eia.gov/v2/) | Oil and gas inventories (weekly petroleum status), prices, production | free | Free key; EIA throttles heavy use (about 5,000 calls/hour per key) | JSON | untested |  | maybe | Already planned for World Monitor phase 5. |
| [FRED API](https://api.stlouisfed.org/fred/) | FRED series plus release calendar (fred/releases/dates) and series metadata | free | 120 requests/minute per key | JSON / XML | untested |  | maybe | Only needed for the release calendar or vintage data; the CSV covers values. |
| [OECD Data API](https://sdmx.oecd.org/public/rest/) | Leading indicators (CLI), unemployment, inflation for OECD countries | none | Throttled per IP (OECD publishes a per-hour cap; check before use) | SDMX XML / JSON / CSV | untested |  | no |  |

## Financial news

| Source | Covers | Key | Limits | Format | AWS | On dashboard | Rec | Notes |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| [BBC News Business](https://feeds.bbci.co.uk/news/business/rss.xml) | BBC business headlines | none | None published | RSS 2.0 | works | yes | maybe |  |
| [Bloomberg Markets](https://feeds.bloomberg.com/markets/news.rss) | Bloomberg markets headlines (articles paywalled) | none | None published | RSS 2.0 | works | yes | add | Also /economics/news.rss, /politics/news.rss, /technology/news.rss. Not officially documented; may disappear. |
| [CNBC section 20910258 (labelled Markets in config)](https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=20910258) | CNBC Economy section, as far as I know (config.toml calls it Markets) | none | None published | RSS 2.0 | works | yes |  | Check the feed title on the server; if it says Economy, rename it in config.toml. |
| [CNBC Top News](https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=100003114) | CNBC top stories | none | None published | RSS 2.0 | works | yes |  | Other CNBC section ids work with the same URL: 10000664 Finance, 15839069 Investing, 100727362 World, 10001147 Business. |
| [Financial Times](https://www.ft.com/rss/home) | FT headlines (paywalled); section feeds like /markets?format=rss | none | None published | RSS 2.0 | works | yes | maybe |  |
| [Investing.com news](https://www.investing.com/rss/news.rss) | General market news; also economic indicator and commodity feeds | none | None published | RSS 2.0 | works | yes | maybe | EC2 probe 2026-12-13: 200, despite Cloudflare. |
| [MarketWatch real-time headlines](https://feeds.content.dowjones.io/public/rss/mw_realtimeheadlines) | Fast stream of market headlines through the day | none | None published | RSS 2.0 | works | yes | add | Same host as the working MarketWatch feed. Also mw_marketpulse and mw_bulletins. |
| [MarketWatch Top Stories](https://feeds.content.dowjones.io/public/rss/mw_topstories) | MarketWatch top stories | none | None published | RSS 2.0 | works | yes |  |  |
| [Seeking Alpha market currents](https://seekingalpha.com/market_currents.xml) | Short breaking market news items | none | None published | RSS 2.0 | works | yes | maybe | EC2 probe 2026-12-13: 200, despite Seeking Alpha's bot blocking. |
| [WSJ Markets](https://feeds.a.dj.com/rss/RSSMarketsMain.xml) | WSJ markets headlines (articles are paywalled) | none | None published | RSS 2.0 | works | yes |  | Sibling feeds: RSSWorldNews.xml, WSJcomUSBusiness.xml, RSSWSJD.xml (tech). Dow Jones has let some of these go stale; check item dates. |
| [SEC EDGAR current filings (Atom)](https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&type=8-K&output=atom) | Latest filings by form type (8-K, Form 4, 13D, S-1) | none | 10 requests/second; must send a User-Agent with name and email | Atom | in use | yes |  | Used for Form 4 insider buys and 8-K. Probe skipped: SEC requires the declared User-Agent. |
| [Bloomberg Economics](https://feeds.bloomberg.com/economics/news.rss) | Bloomberg economics headlines (articles paywalled) | none | None published | RSS 2.0 | untested | yes | add | Same host and shape as the working markets feed; not probed from AWS yet. |
| [SEC press releases](https://www.sec.gov/news/pressreleases.rss) | SEC enforcement actions and rule announcements | none | 10 requests/second; User-Agent required | RSS 2.0 | untested | yes | maybe | Fetch with the same SEC_USER_AGENT as the filings. |
| [Google News RSS search](https://news.google.com/rss/search?q=NVDA+stock&hl=en-US&gl=US&ceid=US:en) | Headlines for any search term, from all publishers Google indexes | none | None published; Google may throttle heavy polling from one IP | RSS 2.0 | works |  | add | Best free replacement for Yahoo's per-stock headlines (429). Links go through news.google.com redirects. |
| [Tiingo news](https://www.tiingo.com/documentation/news) | Curated financial news by ticker | paid | News is not in the free plan (free plan: 50 calls/hour for prices) | JSON | works |  | no | Tiingo itself answers from AWS (quotes use it); the news endpoint needs a paid plan. |
| [Alpha Vantage NEWS_SENTIMENT](https://www.alphavantage.co/documentation/#news-sentiment) | News with per-ticker sentiment scores, filter by ticker or topic | free | Free: 25 requests/day | JSON | untested |  | maybe | Too few calls for a feed; fine for one sentiment snapshot every hour. |
| [Financial Modeling Prep news](https://site.financialmodelingprep.com/developer/docs) | Stock, general, press-release and crypto news | free | Free: 250 calls/day, shared with the Congress trades panel; some news endpoints are paid-only | JSON | untested |  | no | Budget already spoken for. |
| [Finnhub market and company news](https://finnhub.io/docs/api/market-news) | General, forex, crypto and merger news (/news?category=); per-ticker news (/company-news); earnings calendar | free | Free plan: 60 calls/minute (from Finnhub docs; the pricing page could not be read 2026-12-13) | JSON | untested |  | add | Key is already in the server .env and the earnings calendar uses it. Company news is the cleanest keyed fix for per-stock headlines. |
| [Marketaux](https://www.marketaux.com/documentation) | Global financial news tagged with tickers and sentiment | free | Free: 25 requests/day, 3 articles per request (pricing page, 2026-12-13) | JSON | untested |  | no | Free tier too small to be useful. |
| [Massive (Polygon) ticker news](https://massive.com/docs/rest/stocks/news) | News per ticker with publisher, tickers mentioned and sentiment insights | free | Free plan: 5 calls/minute | JSON | untested |  | maybe | Howard already has a Massive account. |
| [Yahoo Finance per-ticker headlines](https://feeds.finance.yahoo.com/rss/2.0/headline?s=AAPL) | Headlines for one ticker | none | n/a | RSS 2.0 | rate limited |  | no | Intermittent: 429 to the dashboard earlier, 200 to the probe on 2026-12-13. Off unless TRENDING_YAHOO=1 (PR #30). |
| [Yahoo Finance trending tickers](https://query1.finance.yahoo.com/v1/finance/trending/US) | Most-searched tickers | none | n/a | JSON | rate limited |  | no | Intermittent: 429 to the dashboard earlier, 200 to the probe on 2026-12-13. Off by default (PR #30). |
| [Reuters RSS](https://www.reuters.com/tools/rss) | Reuters headlines | none | n/a | n/a | dead |  | no | Reuters shut its public RSS in 2020. Reach Reuters stories through Google News search (source:reuters). |
| [Yahoo Finance rssindex](https://finance.yahoo.com/news/rssindex) | Yahoo Finance top news | none | n/a | RSS | dead |  | no | 404. Removed in PR #30. |

## World news

| Source | Covers | Key | Limits | Format | AWS | On dashboard | Rec | Notes |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| [Al Jazeera English](https://www.aljazeera.com/xml/rss/all.xml) | World news, strong on the Middle East and Global South | none | None published | RSS 2.0 | works | yes | add |  |
| [BBC News World](https://feeds.bbci.co.uk/news/world/rss.xml) | BBC world headlines; also /news/business/rss.xml | none | None published | RSS 2.0 | works | yes | add | Usually server-friendly. |
| [Deutsche Welle English](https://rss.dw.com/rdf/rss-en-all) | DW world news, strong on Europe | none | None published | RSS 1.0 | works | yes | maybe | Matches the DW live TV channel already on the dashboard. |
| [France 24 English](https://www.france24.com/en/rss) | France 24 world news | none | None published | RSS 2.0 | works | yes | maybe |  |
| [GDACS disaster alerts](https://www.gdacs.org/xml/rss.xml) | Earthquakes, cyclones, floods, volcanoes with alert levels | none | None published | GeoRSS | works | yes |  | World map layer. |
| [NASA EONET](https://eonet.gsfc.nasa.gov/api/v3/events) | Wildfires, storms, volcanoes, sea ice | none | None published | JSON | works | yes |  |  |
| [New York Times World](https://rss.nytimes.com/services/xml/rss/nyt/World.xml) | NYT world headlines; also Business.xml, Economy.xml | none | None published | RSS 2.0 | works | yes | maybe | Articles paywalled. |
| [NPR News](https://feeds.npr.org/1004/rss.xml) | NPR world (1004); business is 1006, economy 1017 | none | None published | RSS 2.0 | works | yes | maybe |  |
| [UN News](https://news.un.org/feed/subscribe/en/news/all/rss.xml) | UN news: conflicts, humanitarian crises, Security Council | none | None published | RSS 2.0 | works | yes | maybe |  |
| [USGS earthquakes](https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/4.5_week.geojson) | M4.5+ earthquakes | none | None published | GeoJSON | works | yes |  |  |
| [WSJ World News](https://feeds.a.dj.com/rss/RSSWorldNews.xml) | WSJ world headlines | none | None published | RSS 2.0 | works | yes | maybe | Same host as the working WSJ Markets feed. |
| [GDELT DOC 2.0 API](https://api.gdeltproject.org/api/v2/doc/doc) | Worldwide news articles in 65 languages, last 3 months; article lists, volume timelines, tone | none | About one request every 5 seconds per IP | JSON / RSS / CSV | rate limited | yes |  | EC2 probe 2026-12-13: 429, probably because the dashboard's own GDELT calls had used the per-IP allowance. Space calls at least 5 seconds apart and share one queue. mode=artlist gives headlines; format=rss turns any query into a feed. |
| [Currents API](https://currentsapi.services/) | Latest news from blogs and news sites, many languages | free | Free: about 250 requests/day, 30 days of history (secondhand figures) | JSON | untested |  | no |  |
| [GNews](https://gnews.io/) | Headlines and search across ~60k sources | free | Free: 100 requests/day, 10 articles each, 12-hour delay, non-commercial (secondhand figures) | JSON | untested |  | no | Delay makes it useless for a live desk. |
| [NewsAPI.org](https://newsapi.org/) | Headlines from ~80k sources | free | Free: 100 requests/day, 24-hour delay, one month of history, development only (no production use) | JSON | untested |  | no | Free plan forbids use on a live site. |
| [NYT Top Stories / Article Search API](https://developer.nytimes.com/apis) | Top stories by section, article search back to 1851 | free | 500 requests/day and 5/minute per key | JSON | untested |  | no | The RSS feeds give the same headlines without a key. |
| [The Guardian Open Platform](https://open-platform.theguardian.com/) | All Guardian articles with full text, searchable by section and keyword | free | Developer key: 1 call/second, 500 calls/day; non-commercial | JSON | untested |  | maybe | Only free API here with full article text, useful for story summaries. RSS also at theguardian.com/world/rss. |
| [TheNewsAPI](https://www.thenewsapi.com/) | Global headlines | free | Free: 25 requests/day, 3 articles per request (pricing page, 2026-12-13) | JSON | untested |  | no |  |
| [Associated Press](https://apnews.com/) | AP headlines | none | n/a | n/a | dead |  | no | No official public RSS. Use Google News search (source:apnews.com) instead. |
| [ReliefWeb API](https://apidoc.reliefweb.int/) | Humanitarian reports, disasters and crises by country | none | 1,000 calls/day; send an appname | JSON | dead |  | no | EC2 probe 2026-12-13: 410 Gone, the v1 API is retired. A newer version may exist; check apidoc.reliefweb.int. |

## Prediction markets and alternative data

| Source | Covers | Key | Limits | Format | AWS | On dashboard | Rec | Notes |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| [AAII investor sentiment survey](https://www.aaii.com/sentimentsurvey/sent_results) | Weekly bull/bear/neutral survey | none | Unofficial page scrape | HTML | works | yes |  | May block servers; check Data health. |
| [CNN Fear & Greed data](https://production.dataviz.cnn.io/index/fearandgreed/graphdata) | CNN's Fear & Greed index and its seven parts | none | Unofficial | JSON | works | yes |  | Unofficial endpoint; dashboard computes its own gauge as a fallback. |
| [CoinGecko](https://api.coingecko.com/api/v3) | Crypto prices, market caps, trending coins | none | Public: roughly 5-15 calls/minute; free Demo key: 30/minute, 10k/month | JSON | works | yes |  |  |
| [Crypto Fear & Greed (alternative.me)](https://api.alternative.me/fng/) | Crypto sentiment index, daily | none | 60 requests/minute | JSON | works | yes |  |  |
| [Kalshi public market data](https://external-api.kalshi.com/trade-api/v2) | Regulated US event contracts: Fed decisions, CPI prints, elections | none | Public reads need no key; Kalshi rate-limits per IP | JSON | works | yes |  | Fed-decision and CPI contracts are a live market-implied forecast. |
| [Polymarket Data API v2](https://data-api.polymarket.com/v2) | Trades, positions and leaderboards; used for the whale tracker | none | None published | JSON | works | yes |  | v1 retired Oct/Nov 2026. |
| [Polymarket Gamma API](https://gamma-api.polymarket.com/events) | Event and market metadata with current odds | none | None published | JSON | works | yes |  |  |
| [Reddit subreddit JSON / RSS](https://www.reddit.com/r/wallstreetbets/hot.json) | Hot posts on r/wallstreetbets, r/stocks, r/economics | none | Unauthenticated access is heavily limited; OAuth app gives 100 queries/minute | JSON / RSS (.rss) | blocked | yes |  | EC2 probe 2026-12-13: 403 Blocked. Needs a Reddit OAuth app (planned for World Monitor phase 4). |
