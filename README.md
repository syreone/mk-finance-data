# mk-finance-data

Macedonian loan, deposit and leasing offers and central bank market rates, as a free static JSON API. Checked once a day, with a public history of every change.

[Македонски](#на-македонски) · [Site and live tables](https://syreone.github.io/mk-finance-data/) · [OpenAPI](openapi.yaml)

Banks in North Macedonia publish their terms on their own sites, each in its own way: a page, a PDF, a spreadsheet. НБРМ, the central bank, collects some of them in a comparison portal, which has no history and can lag behind the banks. This project reads the public sources, checks them against each other and publishes one format that a website, a spreadsheet or a script can use.

## Endpoints

Base address: `https://syreone.github.io/mk-finance-data`

| File | Contents |
| --- | --- |
| `/v1/meta.json` | `generated_at`, status of every source, counts, schema version |
| `/v1/institutions.json` | 13 banks, 2 savings houses, 7 leasing companies, and how each is collected |
| `/v1/loans.json` | All loan offers; also `/v1/loans/firm.json`, `consumer.json`, `housing.json` |
| `/v1/deposits.json` | Deposit offers |
| `/v1/leasing.json` | Leasing offers |
| `/v1/loans-stale.json`, `deposits-stale.json`, `leasing-stale.json` | Offers nobody could confirm for 30 days, or whose promotion is over |
| `/v1/market/latest.json`, `history.json` | НБРМ average rates since January 2015 and the EUR/MKD middle rate |
| `/v1/changes.json`, `/feed.xml` | Confirmed changes, newest first, as JSON and Atom |
| `/v1/schema/*.json` | JSON Schema of every record type |

```bash
curl -s https://syreone.github.io/mk-finance-data/v1/loans/housing.json
```

The five lowest published housing loan rates:

```bash
curl -s https://syreone.github.io/mk-finance-data/v1/loans/housing.json \
  | jq -r '.items | sort_by(.rate) | .[:5][] | "\(.rate)%  \(.institution_id)  \(.source_url)"'
```

The latest average rate on new housing loans in denars:

```bash
curl -s https://syreone.github.io/mk-finance-data/v1/market/latest.json \
  | jq '.items[] | select(.id == "loans-households-housing-mkd") | .points[0]'
```

There is no key and no rate limit of our own. GitHub Pages sends `Access-Control-Allow-Origin: *`, so browser code on any site can fetch these files directly. Please cache: the data rarely changes more than once a day. `generated_at` in `meta.json` moves when a data file under `v1/` changes and only then, so it tells you when to download again.

## Data model

Every list is `{schema_version, license, attribution, count, items}`. One offer:

```json
{
  "id": "prokredit-loan-housing-mkd-eur-combined-300m-secured-salary-a46cca",
  "institution_id": "prokredit",
  "kind": "loan",
  "segment": "housing",
  "product": "Станбен кредит",
  "currency": "MKD_EUR",
  "rate": 3.65,
  "rate_qualifier": "exact",
  "rate_type": "combined",
  "rate_fixed_months": 60,
  "rate_later": 4.95,
  "rate_later_status": "minimum",
  "fees": null,
  "amount_max": 500000.0,
  "amount_currency": "EUR",
  "term_max_months": 300,
  "salary_in_bank": true,
  "conditions": "после 5та година 3,7 pp + 6m. EURIBOR, мин. 4,95%",
  "apr_published": 3.88,
  "apr_published_too_low": true,
  "apr_estimate": {"value": 4.51, "basis": "minimum_later_rate", "includes_fees": false, "term_months": 300},
  "source_url": "https://www.pcb.mk/stanben-kredit.nspx",
  "checked_at": "2026-12-24T10:00:24+01:00",
  "status": "published"
}
```

- `currency`: `MKD`, `EUR`, or `MKD_EUR` for denars with a EUR clause.
- `rate` is the yearly nominal rate in percent. `rate_qualifier` says how to read it: `exact`, `range` (up to `rate_max`) or `up_to` (the page only gives a ceiling).
- `rate_type`: `fixed`, `variable`, or `combined` (fixed at first, then variable). For combined loans `rate` is the first period; `conditions` has the rest, in the institution's words.
- `rate_fixed_months` and `rate_later` are the fixed period and the rate after it, read from `conditions`. `rate_later_status` says what was found: `stated`, `minimum` (the conditions give only the lowest value it can have) or `not_parsed`. What the conditions do not say clearly stays `null`; it is never guessed.
- `purposes` says what a firm loan is for: `investment`, `working_capital` or both. `purpose_text` is the phrase on the bank's page that proves it. Liquidity („ликвидност“) counts as working capital.
  - **A purpose counts only if the whole loan can be used for it.** A capped share does not count: a loan of which at most 30% may go to working capital is `["investment"]`.
  - If the terms on a page differ by purpose, each purpose we publish is an offer of its own.
  - `null` means that the page does not say, or that it is not a firm loan. It is never guessed.
- `fees`: `null` means the source does not say, `[]` means it says there are none.
- `apr_published` is the ЕКС/СВТ (annual percentage rate) as published. For household loans it is what banks report to НБРМ, and it can differ from the СВТ on the bank's own page. `apr_estimate` is ours.
- `apr_published_too_low` is `true` when `apr_published` is more than 0.1 below our ЕКС for the loan's two rates. Then compare loans by `apr_estimate.value`. `null` means it was not checked, or cannot be told.
- `status`: `published`, `manual` (entered by a person) or `stale`.

The models are in [`mkfin/models.py`](mkfin/models.py) and exported to [`schema/`](schema).

## Sources

| Source | What it gives | How |
| --- | --- | --- |
| [nbstat.nbrm.mk](https://nbstat.nbrm.mk) | 44 monthly series of average rates on new loans and deposits | PxWeb API, `/api/v1/mk/MS i KS/KS/…`, tables `2_PKSOdobreni…` and `5_PKSPrekunokni…` |
| [nbrm.mk exchange rates](https://www.nbrm.mk/KLServiceNOV/) | EUR/MKD middle rate at each month's end | `GetExchangeRate?StartDate=…&EndDate=…&format=json` |
| [sporedi.nbrm.mk](https://sporedi.nbrm.mk) | Household loans and deposits | The JSON behind the public page, `POST /to/api/public/loan` and `/deposit` |
| Комерцијална банка, Халкбанк | Deposits | The spreadsheets they publish for НБРМ |
| РБСМ, ТТК, ЦКБ, М банка, Стопанска, Халкбанк, Комерцијална, НЛБ, АЛТА | Firm loans | Their product pages |
| Комерцијална, Стопанска, НЛБ, Халкбанк, Шпаркасе, ПроКредит, ЦКБ, АЛТА, ТТК, Силк Роуд | Household loans that the portal lacks, or lists with an old rate | Their product pages; ПроКредит's consumer packages from the PDF that its page links to |
| ПроКредит | Firm loans | The price list for legal entities that is in force (PDF), and the product pages of its credit lines |

**A portal rate is published only if the bank's own page shows the same rate that day.** The portal gives no hint when a bank's row is out of date. On the first run it listed 3.2% for a deposit for which the bank's own list said 3.6%. An offer that cannot be confirmed goes to the run report, not to the API. A few numbers match a page by coincidence; those found by hand are listed with a reason in [`data/review.yaml`](data/review.yaml). A value that the portal or a bank's spreadsheet is known to report wrongly is corrected in [`data/corrections.yaml`](data/corrections.yaml), with the proof from the bank's page. Other amounts that look implausible are only listed in the run report.

**No household loan is published twice.** Most loans on the banks' pages are not on the portal. If both have one, with the same rates for the same clients and the same longest term or highest amount, the one already published stays and the run report names the other ([`twins.py`](mkfin/twins.py)). The same holds for a loan that the portal adds later.

Institutions come from the official registers: [banks](https://www.nbrm.mk/banki.nspx) and [savings houses](https://www.nbrm.mk/stedilnici.nspx) from НБРМ, leasing companies from the [Ministry of Finance](https://finance.gov.mk/mk-MK/oblasti/registri) ([register, 17 April 2026, PDF](https://portal.mdt.gov.mk/post-body-files/registri-finansii-file-BQIm.pdf)).

АЛТА банка has no deposits here: the bank and the portal both show a deposit table from December 2025.

These are `manual`, which means that a person has to enter their offers in `data/manual/`:

| Institution | Why |
| --- | --- |
| Универзална инвестициона банка, Штедилница ФУЛМ, Штедилница Можности | The legal notice on the site does not allow its data to be copied, and the portal alone is not enough |
| Порше Лизинг, Евролиз Ауто, Шпаркасе Лизинг, Стопанска Лизинг, НЛБ Lease&Go | The site describes the leasing but shows no rate |
| ОНЕ Лизинг | The site gives a monthly charge, but not what it is calculated on |
| Мастер Лизинг | No website found |

The client reads `robots.txt` first, asks for each page once per run with a pause between requests, and names itself `mk-finance-data (+https://github.com/syreone/mk-finance-data)`.

### Where each source is collected

| Sources | Read from | When |
| --- | --- | --- |
| The banks' own pages and spreadsheets, except ТТК and Силк Роуд | GitHub Actions, [`daily.yml`](.github/workflows/daily.yml) | Every day at 05:00 UTC |
| НБРМ (nbstat.nbrm.mk, the exchange rate, sporedi.nbrm.mk) and the loans that are read from the own pages of ТТК банка and Силк Роуд Банка | The maintainer's computer, [`local-nbrm.sh`](scripts/local-nbrm.sh) | Once a day, when the computer is on |

НБРМ's servers answer requests from GitHub's servers with 401 or 403, ТТК's do not answer them reliably and Силк Роуд's cut off the connection, so the workflow does not ask them. They answer the same client from an ordinary connection. In `meta.json` every source has `runs_on` (`github` or `local`) and `last_success`, the last run that read it.

Anyone can read these sources on their own computer:

```bash
make install
.venv/bin/python -m mkfin run --only local
```

This updates the files in your copy and pushes nothing. The answers are saved in `snapshots/`, and a second run on the same day uses them instead of asking again. Snapshots older than 14 days are deleted.

## How an update works

The daily workflow and the local job take the same steps:

1. **Nothing changed:** the new dates and market series are committed to `main`.
2. **A rate, fee or condition changed, or an offer appeared or disappeared:** the workflow opens or updates one pull request, "Changes YYYY-MM-DD", with a table of old and new values and links to the sources. Merging it is the review. Until then the API keeps the old value. The request leaves `generated_at` alone, so that it does not conflict with the checks committed in the meantime; after the merge [`after-merge.yml`](.github/workflows/after-merge.yml) sets it. The same workflow rebuilds the published files after any other push to `main` that changed `data/` or the code without rebuilding them; if they are up to date, it does nothing.
   The local job opens no pull request. Its changes are listed in `out/report.md` on that computer, where a person checks them, writes them with `make accept` and commits them.
   If the phrase that proves a loan's purpose is gone from the bank's page, the request names the lost phrase. Merging it publishes the loan without a purpose; if the bank only changed the wording, the phrase in `firm_pages.py` is updated instead.
3. **A source fails:** its data stays as it was. For a source read on GitHub an issue "Source failing: …" opens; a local one is shown as `failing` in `meta.json`. The issue closes itself when the source answers again. If only some loans of a bank cannot be read, for example because one sentence on a page changed, the others are checked as usual. Those loans are neither removed nor confirmed, and the issue "Loans not read: …" or `meta.json` names them. An institution that vanishes from a source counts as a failure, not as a removal.

**Staleness.** An offer that no run has confirmed for 30 days moves to the `-stale` file.

**Promotions.** If an offer's text gives the last day of its promotion („во промотивен период до 31.01.2027“), the offer moves to the `-stale` file the day after, even if НБРМ's portal and the bank's page still show it. The run report names it with the reason. If the bank has extended the promotion, a person corrects the date in `data/corrections.yaml`, with the proof. A date that only ends a lower fee does not count ([`promotions.py`](mkfin/promotions.py)).

**Validation.** Loan and leasing rates must be within 0–25%, deposit rates within 0–10% and fees within 0–5%, with plausible amounts and terms and an ЕКС that is not below the rate. Anything else is reported and not published.

### If GitHub stops the schedule

GitHub turns off scheduled workflows in public repositories after 60 days without activity. The daily commit prevents that. If it happens anyway: *Actions → Daily check → Enable workflow*, then *Run workflow*.

## ЕКС estimate

For loans and leasing with a known term, `apr_estimate` is the yearly cost including the fees we know of. We take the cash flows (the amount received after upfront fees, then equal monthly payments) and find the monthly rate `i` that makes them balance. The estimate is `(1 + i)^12 − 1`.

Example: a loan of 10,000 for 60 months at 6% with a 1% approval fee.

- monthly payment: `10,000 × 0.005 / (1 − 1.005^−60)` = 193.33
- amount received: 10,000 − 100 = 9,900
- monthly rate at which 60 payments of 193.33 are worth 9,900 today: 0.535%
- ЕКС: `1.00535^12 − 1` ≈ **6.61%**

A loan whose rate changes on the way is worked out in two stages: after the fixed period, the monthly payment is calculated again for the remaining balance and term at the later rate. For example, 3.3% for 10 years and then 5.096%, over 360 months, is an ЕКС of 4.06%. If the conditions give only the lowest value the later rate can have, the result is the least the ЕКС can be (`basis: minimum_later_rate`). If the fixed period or the later rate is not known, there is no estimate, also when the source calls the loan fixed.

A percent fee is taken from the highest amount of the loan, and a fixed fee is weighed against it. A fixed fee in the other currency is converted at a fixed 61.5 denars for a euro. If the loan has no highest amount, we use a typical one: 5,000 euros for a consumer loan, 20,000 for a secured consumer loan, 75,000 for a housing loan and 50,000 for a firm loan, or the same in denars for a loan in denars.

Some banks report to НБРМ an ЕКС that is lower than their own two rates allow. We keep that value in `apr_published` and set `apr_published_too_low`. The run report lists these loans. A СВТ from the example on a bank's page is checked with the amount and term of that example. The report also lists every loan whose `apr_published` differs from the СВТ on the bank's page, if the page has an example with the same rate and term.

It is always an estimate. It leaves out insurance, valuation and notary costs unless they are published as fees. The institution's own figure is the binding one.

## Feed and widget

`/feed.xml` is an Atom feed with one entry per confirmed change. Each entry is a sentence in Macedonian that can be posted as it is, for example „Банка А ја намали каматата на станбени кредити во денари од 4,10% на 3,90%“.

The widget is one file without dependencies (2.8 kB gzipped):

```html
<script type="module" src="https://syreone.github.io/mk-finance-data/widget/mk-rates.js"></script>
<mk-rates kind="loan" segment="housing" limit="5"></mk-rates>
```

For sites that do not allow scripts:

```html
<iframe src="https://syreone.github.io/mk-finance-data/widget/embed.html?kind=deposit&amp;segment=term&amp;currency=MKD&amp;limit=5"
        title="Камати на депозити" width="100%" height="380" style="border:0" loading="lazy"></iframe>
```

| Attribute | Values |
| --- | --- |
| `kind` | `loan` (default), `deposit`, `leasing` |
| `segment` | `firm`, `consumer`, `housing` · `term`, `savings`, `demand` · `vehicle`, `equipment`, `real_estate` |
| `currency` | `MKD`, `EUR`, `MKD_EUR` |
| `term` | months |
| `limit` | number of rows, 5 by default |

The widget shows one offer per institution. Loans are ranked by `apr_published`, or by `apr_estimate` where the published one is missing or flagged as too low; ours is marked with ≈, or ≥ if it is the least possible. It skips deposits that need more than 300,000 denars or 5,000 euros.

## Limitations

- These are public, general terms. The rate a person or firm gets depends on their own case.
- The API does not have every offer. If a bank shows a rate only as an image, on request or not at all, it is missing here.
- The confirmation checks that a rate is on the bank's page, not that the page is up to date.
- A loan priced only by a formula, such as "6M EURIBOR + 2.9%", or only "from" a rate, is not published: there is no number that stays true. If a page gives both a rate and a formula, we publish the rate and keep the formula in `conditions`.
- Loans that few people can get are left out: for the staff of chosen employers, for flats from listed builders, for one shop, school or dealer, and loans secured by a deposit. So are loans at 0%, whose cost is in the fees or the price of the goods.
- If a bank's page names a loan's later rate only by a formula and gives no СВТ for it, the loan is not published. Most of НЛБ's loans with a later rate are missing for this reason.
- `apr_published` of a loan read from a bank's page is the СВТ of the example on that page. `conditions` names the amount and term of the example, or says that the page gives none. It is left out if the example is for another rate, or if it cannot be right with the later rate.
- A fee with a minimum, such as "1%, at least 6,000 denars", is stored as its percent, and the minimum is in the fee's name. For a small loan the real fee is higher than our estimate assumes.
- Silence on a page is not an answer. A fee that the page does not mention is `null`, not free. If a firm page does not say whether the rate is fixed, `rate_type` is `fixed` and `conditions` says that the page is silent. If it names no currency for the loan, `currency` is that of its limits.
- Credit lines of РБСМ and ЕИБ can run out before a bank takes down its page. Ask the bank if there is money left.
- No leasing company publishes a yearly rate, so `leasing.json` is empty for now.
- Offers in currencies other than MKD and EUR are left out.

**Disclaimer.** This is not financial advice. Check the terms with the institution before you decide. The project is not affiliated with НБРМ or with any institution listed here.

## Development

Python 3.12.

```bash
make install   # .venv and dependencies
make test      # no network: every source has a recorded answer in tests/fixtures
make lint
make run       # read every source; changed offers wait for review in out/
make serve     # the site at http://localhost:8000
```

| Command | What it does |
| --- | --- |
| `python -m mkfin fetch` | Read every source into `out/reading.json`; `--only github` or `--only local` reads one group |
| `python -m mkfin validate` | Set aside what fails a check |
| `python -m mkfin build` | Update dates in `data/` and write the API; `--accept-changes` also writes changed offers, `--data-only` only rebuilds. `generated_at` moves if a published file changes; `--stamp keep` or `--stamp new` overrides that |
| `python -m mkfin report` | Print the run report |
| `python -m mkfin run` | All of the above |

### Adding an institution

1. Add it to `data/institutions.yaml` with its name as in the register and the register's address.
2. Read its `robots.txt` and terms. If automated reading is not allowed, or there is no rate to read, set `collection: manual` with a `manual_reason` and copy a file in `data/manual/`.
3. Otherwise pick the closest source: a `PageSpec` (`mkfin/sources/loan_pages.py`) in `mkfin/sources/firm_pages.py` or `household_pages.py` for a product page (with a `Purpose` if the page says what the loan is for, and `facts` for what you repeat in `conditions`), a `DepositTable` in `mkfin/sources/deposit_tables.py` for a spreadsheet, or a new class with `collect()`.
4. Save a trimmed copy of the page in `tests/fixtures/` and test the values against it.

## Design decisions

- **Git as the database.** Files are sorted and pretty-printed, so `git log -p data/offers/nlb.json` is the history of a bank's terms. There is no server, no database and no secret to look after.
- **Static files as the API.** Data that changes once a day does not need a running service. GitHub Pages gives HTTPS, CORS and a CDN for free.
- **A pull request as the review.** Parsers break in ways that look like news. A changed value waits for a person; an unchanged one does not.
- **Dates are the only automatic write.** The daily commit can say "still true", never "now different".
- **Two sources beat one.** The central bank's portal is convenient and official, but not always current. We publish fewer offers so that the ones we publish are right.
- **Fail loudly.** Each page has to contain the wording the parser expects. A redesigned page becomes an issue, not a wrong number.
- **Ids come from the terms, not from the rate,** so an offer keeps its id when its rate moves. If only the wording changes, the old id is matched again.
- **Known gaps stay visible.** `null` fees, `manual` institutions and stale files say what we do not know.
- **Few dependencies.** `httpx`, `pydantic`, `selectolax`, `openpyxl` and `pyyaml`; `pdfplumber` only for the lists that Стопанска and ПроКредит publish as PDF.

## Licences

Code: [MIT](LICENSE). Data: [CC BY 4.0](DATA_LICENSE.md). Credit: *mk-finance-data (https://github.com/syreone/mk-finance-data)*, together with НБРМ or the institution the figure comes from.

Author: Luka Apostolov ([syreone](https://github.com/syreone)).

---

## На македонски

mk-finance-data е слободен збир податоци за каматите во Македонија: кредити и депозити од банките, просечни пазарни стапки од НБРМ и курсот на еврото. Податоците се проверуваат секој ден и се објавуваат како JSON-датотеки што секој може да ги користи, без регистрација и без клуч.

**Од каде се податоците.** Од јавните страници на банките, од споредбата на НБРМ (sporedi.nbrm.mk) и од статистиката на НБРМ (nbstat.nbrm.mk). Стапка од споредбата на НБРМ ја објавуваме само ако истата стапка стои и на страницата на банката. Секоја понуда има линк до изворот и датум на последна проверка.

**Како се менуваат.** Кога некоја камата ќе се смени, промената прво ја прегледува човек, па потоа се објавува. Понуда што не е потврдена 30 дена, или чија промоција завршила, излегува од главниот список.

**Како да ги користите.** Адресите се во табелата [Endpoints](#endpoints). За вашата страница има готова табела што се вметнува со два реда код, во делот [Feed and widget](#feed-and-widget). Промените може да ги следите преку [feed.xml](https://syreone.github.io/mk-finance-data/feed.xml).

**Важно.** Ова се јавни услови, а не лична понуда. Проценката на ЕКС е наша пресметка; важи износот што ќе ви го даде институцијата. Објавената ЕКС за кредитите на граѓаните е онаа што банките ја пријавуваат во НБРМ или СВТ од примерот на страницата на банката. Податоците не се финансиски совет, па проверете ги условите кај институцијата пред да одлучите.

**Лиценца.** Податоците се под CC BY 4.0: користете ги слободно и наведете го изворот. Кодот е под MIT.
