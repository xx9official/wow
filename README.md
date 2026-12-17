# Football predictions

A public website that predicts every upcoming match in the Premier League, La Liga, Serie A, Bundesliga and Danish Superliga, and keeps an honest log of every prediction marked right or wrong.

Everything runs on GitHub, so no computer needs to be switched on:

- **Twice a day** (06:17 and 18:17 UTC) GitHub Actions runs `update.py`. It downloads free results, fixtures and odds from [football-data.co.uk](https://www.football-data.co.uk), predicts every match in the next 14 days, settles finished matches in the log, and republishes the site.
- Predictions are **locked from match day**, so the log only contains predictions made before kick-off.
- For each league, the model **re-tests itself** on the last 90 days with 3, 6 or 12 months of history, with and without head-to-head, and uses the best combination.

## Files

| File | What it does |
|---|---|
| `update.py` | Downloads data, fits the model, writes `docs/data/site.json` |
| `docs/index.html` | The website (Upcoming, Results log, How good is it?) |
| `.github/workflows/update.yml` | Runs the update on a schedule and publishes to GitHub Pages |
| `cache/` | Finished seasons, so they aren't downloaded again |

## Setup (once)

1. Nothing to switch on: the workflow publishes the site to the `gh-pages` branch, which GitHub serves automatically (if not, Settings → Pages → Source: Deploy from a branch → gh-pages).
2. **Actions** tab → *Update predictions* → **Run workflow**. The first run takes about a minute.
3. The site address appears under **Settings → Pages** (`https://<user>.github.io/<repo>/`).

## The model

Each team gets an attack and a defence rating from recent league results, with recent matches weighted more (half-life = half the history window) and home advantage measured per league. A Poisson model with a Dixon–Coles draw correction turns expected goals into the chance of every score. Head-to-head, when it helped in testing, is blended in at 25% weight, smoothed towards the model so a couple of old meetings can't dominate.

It can't see injuries, line-ups, rotation or motivation, so bookmaker odds are usually a little more accurate. These are probabilities, not betting advice. 18+. Help: [StopSpillet.dk](https://www.stopspillet.dk).
