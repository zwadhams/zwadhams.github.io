"""Build the static site, optionally refreshing its OpenAlex citation snapshot."""

import argparse
import html
import json
from pathlib import Path
import re
import shutil
import sys
import tempfile
import time
from datetime import date, datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
AUTHOR_ID = "A5106548814"
SCHOLAR_ID = "fcOP0tgAAAAJ"
SNAPSHOT = ROOT / "data/publications.json"
# The thesis also has an arXiv record. Display its university record once.
ALTERNATE_VERSIONS = {"W7236301914": "W7155660948"}
START = "<!-- publications:start -->"
END = "<!-- publications:end -->"
SITE_ASSETS = (
    "styles.css",
    "site.js",
    "headshot.jpg",
    "assets/fonts/DepartureMono-Regular.woff2",
    "assets/fonts/DepartureMono-LICENSE.txt",
)


def nonnegative_int(value, name):
    if type(value) is not int or value < 0:
        raise ValueError(f"Missing or invalid {name}; refusing to replace citation data.")
    return value


def validate_snapshot(data):
    if data.get("schema_version") != 2 or data.get("openalex_author_id") != AUTHOR_ID:
        raise ValueError("Unexpected snapshot schema or OpenAlex author ID.")
    checked = date.fromisoformat(data["checked_at"])
    if checked > datetime.now(timezone.utc).date():
        raise ValueError("Snapshot check date is in the future.")
    total = nonnegative_int(data.get("total_citations"), "total citations")
    nonnegative_int(data.get("h_index"), "h-index")
    papers = data.get("publications")
    if not isinstance(papers, list) or not papers:
        raise ValueError("The publication list is empty or invalid.")
    ids, work_ids = set(), set()
    for paper in papers:
        pub_id = paper["id"]
        work_id = paper["openalex_id"]
        if not isinstance(pub_id, str) or not (
            re.fullmatch(re.escape(SCHOLAR_ID) + r":[A-Za-z0-9_-]+", pub_id)
            or (pub_id == work_id and re.fullmatch(r"W[0-9]+", pub_id))
        ):
            raise ValueError("Invalid publication ID.")
        if pub_id in ids or (work_id and work_id in work_ids):
            raise ValueError(f"Duplicate publication: {pub_id}")
        ids.add(pub_id)
        if work_id is None:
            if paper["citations"] is not None:
                raise ValueError("An unindexed paper cannot have an OpenAlex citation count.")
        else:
            if not re.fullmatch(r"W[0-9]+", work_id):
                raise ValueError(f"Invalid OpenAlex work ID for {pub_id}.")
            work_ids.add(work_id)
            if nonnegative_int(paper["citations"], f"citations for {pub_id}") > total:
                raise ValueError("A paper has more citations than the profile total.")
        for field in ("title", "authors"):
            if not isinstance(paper.get(field), str) or not paper[field].strip():
                raise ValueError(f"Missing {field} for {pub_id}.")
        if not isinstance(paper.get("venue"), str):
            raise ValueError(f"Invalid venue for {pub_id}.")
        year = paper.get("year")
        if year is not None and (type(year) is not int or not 1800 <= year <= 2200):
            raise ValueError(f"Invalid publication year for {pub_id}.")
    return data


def load_snapshot(path):
    return validate_snapshot(json.loads(Path(path).read_text(encoding="utf-8")))


def read_openalex(path, **params):
    request = Request(f"https://api.openalex.org/{path}?{urlencode(params)}", headers={
        "User-Agent": "zwadhams.github.io publication updater", "Accept": "application/json",
    })
    for attempt in range(3):
        try:
            with urlopen(request, timeout=20) as response:
                return json.load(response)
        except HTTPError as error:
            if error.code not in (429, 500, 502, 503, 504) or attempt == 2:
                raise
            delay = error.headers.get("Retry-After")
            if delay is not None and (not delay.isdecimal() or int(delay) > 30):
                raise
            time.sleep(int(delay) if delay else 2 ** attempt)
        except (URLError, TimeoutError):
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)


def fetch_openalex():
    author = read_openalex(f"authors/{AUTHOR_ID}", select="id,cited_by_count,summary_stats")
    if author.get("id") != f"https://openalex.org/{AUTHOR_ID}":
        raise ValueError("OpenAlex returned a different author.")
    works = {}
    page = 1
    while True:
        data = read_openalex("works", filter=f"authorships.author.id:{AUTHOR_ID}",
                             select="id,display_name,cited_by_count,publication_year,authorships,primary_location",
                             per_page=100, page=page)
        count = nonnegative_int(data["meta"]["count"], "number of OpenAlex works")
        rows = data["results"]
        if not isinstance(rows, list) or not rows:
            raise ValueError("OpenAlex returned an empty or incomplete page.")
        for work in rows:
            match = re.fullmatch(r"https://openalex\.org/(W[0-9]+)", work["id"])
            if not match or match[1] in works:
                raise ValueError("Invalid or duplicate OpenAlex work ID.")
            if not any(a["author"]["id"] == author["id"] for a in work["authorships"]):
                raise ValueError("OpenAlex work belongs to a different author.")
            works[match[1]] = work
        if len(works) == count:
            return author, works
        if len(works) > count or len(rows) < 100:
            raise ValueError("Incomplete OpenAlex works list.")
        page += 1


def title_key(title):
    return " ".join(title.casefold().split())


def refresh_snapshot(previous):
    author, works = fetch_openalex()
    total = nonnegative_int(author["cited_by_count"], "profile citations")
    if previous["total_citations"] and not total:
        raise ValueError("Refusing an unexpected reset of all citations to zero.")

    papers = []
    remaining = dict(works)
    for paper in previous["publications"]:
        work_id = paper["openalex_id"]
        if work_id is None:
            # A curated report may be indexed later. Only accept an unambiguous title.
            matches = [wid for wid, work in remaining.items()
                       if title_key(work["display_name"]) == title_key(paper["title"])]
            work_id = matches[0] if len(matches) == 1 else None
        if work_id is None:
            papers.append(paper)
            continue
        if work_id not in remaining:
            raise ValueError(f"Previously listed OpenAlex work {work_id} is missing.")
        work = remaining.pop(work_id)
        papers.append({**paper, "openalex_id": work_id, "citations": work["cited_by_count"]})

    for work_id, work in remaining.items():
        if work_id in ALTERNATE_VERSIONS and ALTERNATE_VERSIONS[work_id] in works:
            continue
        location = work.get("primary_location") or {}
        source = location.get("source") or {}
        papers.append({
            "id": work_id, "openalex_id": work_id, "title": work["display_name"],
            "authors": ", ".join(a["author"]["display_name"] for a in work["authorships"]),
            "venue": source.get("display_name") or "", "year": work["publication_year"],
            "citations": work["cited_by_count"],
        })
    return validate_snapshot({
        **previous, "checked_at": datetime.now(timezone.utc).date().isoformat(),
        "total_citations": total, "h_index": author["summary_stats"]["h_index"],
        "publications": papers,
    })


def render_publications(snapshot):
    checked = date.fromisoformat(snapshot["checked_at"])
    label = f"{checked.strftime('%B')} {checked.day}, {checked.year}"
    papers = sorted(snapshot["publications"], key=lambda p:
                    (-(p["citations"] or 0), -(p["year"] or 0), p["title"].casefold()))
    rows = [
        '    <p class="publication-note">'
        f'<a href="https://openalex.org/{AUTHOR_ID}" '
        'target="_blank" rel="noopener noreferrer">OpenAlex</a> reports '
        f'{snapshot["total_citations"]} citations, '
        f'h-index {snapshot["h_index"]}. Last checked {label}.</p>',
        '    <div class="pub-list">',
    ]
    for paper in papers:
        if paper["openalex_id"]:
            link = f"https://openalex.org/{paper['openalex_id']}"
        else:
            link = ("https://scholar.google.com/citations?view_op=view_citation&amp;hl=en"
                    f"&amp;user={SCHOLAR_ID}&amp;citation_for_view={paper['id']}")
        year = (f'<span class="badge badge-year">{paper["year"]}</span>'
                if paper["year"] else "")
        count = paper["citations"]
        citations = (f'<span class="citation-count">{count} '
                     f'{"citation" if count == 1 else "citations"}</span>' if count else "")
        rows.append(f'''      <div class="pub-card">
        <div>
          <h3 class="pub-title"><a href="{link}" target="_blank" rel="noopener noreferrer">{html.escape(paper["title"])} <span class="paper-arrow" aria-hidden="true">&nearr;</span></a></h3>
          <div class="pub-authors">{html.escape(paper["authors"])}</div>
          <div class="pub-venue">{html.escape(paper["venue"])}</div>
        </div>
        <div class="pub-badges">
          {year}
          {citations}
        </div>
      </div>''')
    rows.append('    </div>')
    # Preserve names while emitting ASCII-only HTML, including future OpenAlex text.
    rendered = "\n".join(line.rstrip() for line in "\n".join(rows).splitlines())
    return rendered.encode("ascii", "xmlcharrefreplace").decode("ascii")


def build_site(snapshot, output, root=ROOT):
    validate_snapshot(snapshot)
    template = (root / "index.html").read_text(encoding="utf-8")
    if template.count(START) != 1 or template.count(END) != 1:
        raise ValueError("Expected exactly one marked publication section in index.html.")
    before, rest = template.split(START)
    _, after = rest.split(END)
    page = before + START + "\n" + render_publications(snapshot) + "\n    " + END + after
    output = Path(output).resolve()
    if output == root.resolve() or output in root.resolve().parents:
        raise ValueError("Build output must be a separate directory, not the source tree.")
    # A fresh build folder prevents accidental publication of unrelated files.
    if output.exists() and any(output.iterdir()):
        raise ValueError(f"Output directory is not empty: {output}")
    for asset in SITE_ASSETS:
        if not (root / asset).is_file():
            raise ValueError(f"Missing site asset: {asset}")
    output.mkdir(parents=True, exist_ok=True)
    (output / "index.html").write_text(page, encoding="utf-8")
    (output / "publications.json").write_text(
        json.dumps(snapshot, indent=2, ensure_ascii=True) + "\n", encoding="ascii")
    for asset in SITE_ASSETS:
        (output / asset).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / asset, output / asset)
    (output / ".nojekyll").touch()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--refresh", action="store_true", help="Build a preview with fresh OpenAlex data.")
    action.add_argument("--update-snapshot", action="store_true",
                        help="Refresh and save the repository snapshot for publication.")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "_site",
                        help="Empty directory to receive the generated website.")
    args = parser.parse_args()
    snapshot = load_snapshot(SNAPSHOT)
    if args.refresh or args.update_snapshot:
        snapshot = refresh_snapshot(snapshot)
    if args.update_snapshot:
        # Validate the complete response before atomically replacing the saved data.
        with tempfile.NamedTemporaryFile(dir=SNAPSHOT.parent, mode="w", encoding="ascii",
                                         newline="\n", delete=False) as temp:
            temp_path = Path(temp.name)
            json.dump(snapshot, temp, indent=2, ensure_ascii=True)
            temp.write("\n")
        try:
            temp_path.replace(SNAPSHOT)
        finally:
            temp_path.unlink(missing_ok=True)
    else:
        build_site(snapshot, args.output_dir)
    print(f"{len(snapshot['publications'])} publications; "
          f"{snapshot['total_citations']} OpenAlex citations; checked {snapshot['checked_at']}.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, TypeError, OSError) as error:
        sys.exit(f"Publication update stopped: {error}")
