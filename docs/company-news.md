# Company news lookup

`POST /api/v1/company-news` gives another app up to five grouped news stories about one company. CeeVee uses it first.
The code is `dashboard/company_news.py` (the lookup, limits and endpoint), `dashboard/company_site.py` (reading a company's
site) and `dashboard/safefetch.py` (fetching addresses that came from outside).

```json
{"request_id": "a random UUID, new for each lookup", "name": "Orbit Labs", "website": "https://orbitlabs.com/", "months": 12, "max_stories": 5}
```

Send the app's token in `X-API-Key`. `website`, `months` and `max_stories` may be left out. Any other field is refused.
The first call answers `202` with `{"status": "working", "retry_after": 5}`; send the same request again until it answers `200`.

| Code | Meaning |
| --- | --- |
| 200 | `status`, `as_of`, `company`, `stories` and `note` (`""`, `none_found`, `not_sure_which_company`, `press_page_only` or `search_only`) |
| 202 | Still working |
| 400 | A field is missing, too long or unknown; or the `request_id` was used for a different lookup, or its result is already deleted |
| 401 | Wrong or missing token |
| 429 | The app's monthly limit is used up; `retry_after` says when it resets. Shortly before that, 120 seconds while running lookups finish |
| 503 | The lookup is off, or it failed. To try a failed lookup again, send a **new** `request_id`: a used one never starts a second lookup |

## Turning it on

1. In `/opt/daytrader/.env`: `BRAVE_API_KEY`, and one
   `COMPANY_NEWS_TOKEN_<APP>` for each app, at least 24 characters. The app must hold the very same token. If the app
   already has one in its own secret store, as CeeVee does, copy that one straight to the server and do not make a new
   one. Never print it: pipe it from one place to the other, then check only its length and that a real call gets past 401.
2. Give the app a `[company_news.apps.<app>]` table with `monthly_usd` in `config.toml`, and restart the service.
3. Install `requirements.txt` again (the Bedrock part of the Anthropic package is new) and give the server's AWS role the
   permission below.
4. Let this one path past the Google sign-in: `--skip-auth-route=POST=^/api/v1/company-news$` in oauth2-proxy.

The model is Claude Haiku 5.5 on Amazon Bedrock, called with the server's AWS role, so no model key is stored. This is all the
role needs. The second part works only through that one profile. `aws bedrock get-inference-profile
--inference-profile-identifier us.anthropic.claude-haiku-5-5 --region us-east-2` lists the exact models the profile
sends calls to; use those in place of the `us-*` line.

```json
{"Version": "2012-10-17", "Statement": [
  {"Effect": "Allow", "Action": "bedrock:InvokeModel",
   "Resource": "arn:aws:bedrock:us-east-2:<account>:inference-profile/us.anthropic.claude-haiku-5-5"},
  {"Effect": "Allow", "Action": "bedrock:InvokeModel",
   "Resource": "arn:aws:bedrock:us-*::foundation-model/anthropic.claude-haiku-5-5",
   "Condition": {"StringEquals": {"bedrock:InferenceProfileArn":
     "arn:aws:bedrock:us-east-2:<account>:inference-profile/us.anthropic.claude-haiku-5-5"}}}]}
```

Until step 1 is done the endpoint answers 503 and spends nothing. To turn it off, take the token out and restart.

## Rules it keeps

- **Nothing is reused.** Every lookup runs its own searches. The result is kept in memory only, for the request that asked, and deleted an
  hour after it is ready. A restart loses it sooner. What is stored: hashed request ids for 90 days, and each app's monthly
  number of lookups, searches and dollars (`company_news_usage`).
- **Limits.** The most a lookup could cost is set aside before it starts, so an app stops slightly under its limit and never passes it.
- **Brave.** At most two searches a lookup. Any result with a `robots_decision` is left out.
- **Summaries.** Every number and name must be in the story's articles. When one is not, the story shows the article's own headline and words. Articles in other languages are left out, because this check cannot read them.
- **Logs** hold the app, the outcome and the counts, never a company's name.

## Trying it on real employers

`python -m scripts.try_company_news --env /opt/daytrader/.env --out trial.md` looks up 30 employers and writes every story down to be read.

Two runs on 31 December 2026, with every story read by hand:

| Run | Employers with a story | Employers with useful news | Stories | About the wrong company | Cost |
|---|---|---|---|---|---|
| First (6815792) | 29 of 30 | 27 | 139 | 0 | $0.43 |
| Second (e5889a1) | 29 of 30 | 28 | 122 | 0 | $0.41 |

Between the runs the lookup learned to tell each event once and to leave out price lists, recipes and sales. The second run still
showed stories in German and Japanese, and a TV station's description of itself as a summary. Both were fixed in 8c32579, and a third
run there on Notion, Nike, John Deere, Duolingo and Mayo Clinic gave 25 stories, all in English and none about the wrong company, for
$0.07. A second try when the model's answer cannot be used was added too; no run has needed it yet.
