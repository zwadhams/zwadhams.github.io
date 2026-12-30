# Website maintenance

GitHub Actions refreshes publication metrics from OpenAlex every Monday at 08:23 UTC.
It reads Zachary Wadhams' author profile (`A5106548814`) and pages through that
author's works using the free public API. A key and third-party Python packages
are unnecessary. OpenAlex citation counts reflect the references it has indexed.

## Publishing

Select **GitHub Actions** under **Settings > Pages**. The scheduled refresh job
validates the complete response and commits `data/publications.json` to the
default branch using the repository token. Only this job needs contents write
permission. The build job checks out that branch, tests the snapshot and renders
the site. The deploy job publishes the artifact in the same run.

A push publishes the saved snapshot. To fetch new counts immediately, use
**Actions > Publish site and refresh publications > Run workflow** on the default
branch with **Fetch current OpenAlex citation data** selected. A failed API call
leaves the published site and the saved counts intact.

## Edit the website

- Edit `index.html` for the layout and biography, and `styles.css` for appearance.
- The hero uses an original CSS placeholder for First Light. The
  [Gradient Archive terms](https://gradientarchive.com/terms) cover personal use,
  but permission to distribute an export in a public repository is unconfirmed.
  Keep the placeholder until both uses are clear. To swap in an authorized still,
  replace the `.hero-sky` artwork and its texture, retaining the overlay and
  48px of space above the hero for scrolling. Pause motion freezes the background.
  Stacked layouts and reduced motion use a static background.
- `site.js` controls active navigation and the decorative signal analyzer.
  Two scrolling traces combine generated carrier waves, correlated noise, and
  random spikes. An amber waterfall follows the carrier's frequency content,
  retaining 12.8 seconds of history with high-DPI rendering, distinct color
  contours, and connected highlights along resolved frequency peaks.
  The response trace uses warm coral. Sample and gain readouts update every
  1.5 seconds. No live research data or audio input is used.
  Motion pauses offscreen, in hidden tabs, and when reduced motion is requested.
  The Pause motion button also stops the simulated readouts; content works without JavaScript.
- Departure Mono 1.500 is self-hosted in `assets/fonts/`, alongside its SIL OFL
  license. The font is by Helena Zhang; source: https://github.com/rektdeckard/departure-mono.
  Headings and controls use Departure Mono; body text retains Inter with an Arial fallback.
- `SITE_ASSETS` in the build script explicitly lists deployable assets. Add new
  site assets there and update the packaging test when changing this list.
- Keep the `publications:start` and `publications:end` comments in `index.html`.
  The build replaces only the content between them.
- [data/publications.json](data/publications.json) holds the latest verified OpenAlex snapshot.
- [scripts/update_publications.py](scripts/update_publications.py) generates the
  publication section and copies only the website's assets into the output folder.
- [publish-site.yml](.github/workflows/publish-site.yml) defines the schedule and deployment.
- The older `outputs/` directory is excluded from the generated website. Its nested
  workflow is inactive and should not be moved into the active workflow directory.

## Build locally

Use Python 3.12. Run these commands from the repository root with your Python
executable; the examples assume it is available as `python`.

Build an offline preview without installing dependencies:

```powershell
python scripts/update_publications.py --output-dir _site/preview
python -m http.server 4174 --bind 127.0.0.1 --directory _site/preview
```

Open `http://127.0.0.1:4174/` to view the generated site. Stop the server with Ctrl+C.
The output directory must be empty; use a fresh subdirectory for each build.

For a live preview, run `python scripts/update_publications.py --refresh --output-dir _site/refreshed`.
To write verified results to the repository snapshot, use `--update-snapshot`.

## Publication matching

The summary uses OpenAlex's author-level citation total and h-index. Existing
cards keep their curated titles, authors and venues. Each indexed card shows the
count for its own OpenAlex work ID. The thesis uses the university record. Its
separate arXiv record is excluded from the list of cards. Author-level metrics
can include both versions.

The Los Alamos report keeps its Scholar link and has a null citation count until
OpenAlex indexes it under this author. A unique matching title attaches the work
ID when it appears. Other new works are added automatically from the same author
profile. An incomplete response or missing previously tracked work stops the
refresh. For a confirmed OpenAlex merge, update the work ID in the saved snapshot.

## Run checks

The test suite runs without network access or third-party dependencies:

```powershell
python -m unittest discover -s tests -v
node --test tests/test_signal.cjs
```

Tests cover OpenAlex ID matching, thesis versions, unindexed and new works,
API failures, pagination, rendering and asset packaging.
The Node checks cover signal variation, readable readout changes, bounded traces,
and freezing the display for pause, reduced motion, hidden tabs, and offscreen panels.
