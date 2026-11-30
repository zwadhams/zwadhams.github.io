"""Regression coverage for the OpenAlex refresh and the GitHub Pages build."""

from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from scripts import update_publications as updater


class PublicationTests(unittest.TestCase):
    def setUp(self):
        self.previous = {
            "schema_version": 2, "openalex_author_id": updater.AUTHOR_ID,
            "checked_at": "2026-09-09", "total_citations": 50, "h_index": 2,
            "publications": [
                {"id": updater.SCHOLAR_ID + ":paper", "openalex_id": "W100",
                 "title": "Conference paper", "authors": "Z. Wadhams", "venue": "Conference",
                 "year": 2024, "citations": 48},
                {"id": updater.SCHOLAR_ID + ":thesis", "openalex_id": "W7155660948",
                 "title": "Thesis", "authors": "Z. Wadhams", "venue": "University",
                 "year": 2024, "citations": 2},
                {"id": updater.SCHOLAR_ID + ":report", "openalex_id": None,
                 "title": "Technical report", "authors": "Z. Wadhams", "venue": "Laboratory",
                 "year": 2022, "citations": None},
            ],
        }
        self.author = {"id": f"https://openalex.org/{updater.AUTHOR_ID}",
                       "cited_by_count": self.previous["total_citations"],
                       "summary_stats": {"h_index": self.previous["h_index"]}}
        self.works = {
            p["openalex_id"]: self.work(p["openalex_id"], p["title"], p["citations"])
            for p in self.previous["publications"] if p["openalex_id"]
        }

    def work(self, wid, title="New paper", citations=0):
        return {"id": f"https://openalex.org/{wid}", "display_name": title,
                "cited_by_count": citations, "publication_year": 2026,
                "authorships": [{"author": {"id": self.author["id"], "display_name": "Z Wadhams"}}],
                "primary_location": {"source": {"display_name": "Example journal"}}}

    def refresh(self):
        with patch.object(updater, "fetch_openalex", return_value=(self.author, self.works)):
            return updater.refresh_snapshot(self.previous)

    def test_joins_by_id_preserves_curated_metadata_and_discovers_new_papers(self):
        p = self.previous["publications"][0]
        self.works = dict(reversed(self.works.items()))
        self.works[p["openalex_id"]].update(display_name="Different metadata", cited_by_count=42)
        self.works["W9001"] = self.work("W9001", citations=1)
        self.author["cited_by_count"] = 100
        result = self.refresh()
        by_id = {p["id"]: p for p in result["publications"]}
        self.assertEqual(by_id[p["id"]], {**p, "citations": 42})
        self.assertEqual(by_id["W9001"]["authors"], "Z Wadhams")
        self.assertEqual(result["total_citations"], 100)
        page = updater.render_publications(result)
        self.assertLess(page.index(p["title"]), page.index("New paper"))
        self.assertIn("1 citation</span>", page)
        self.assertNotIn("0 citations</span>", page)

    def test_thesis_versions_and_unindexed_report(self):
        alias, canonical = next(iter(updater.ALTERNATE_VERSIONS.items()))
        self.works[alias] = self.work(alias, self.works[canonical]["display_name"])
        result = self.refresh()
        self.assertEqual(len(result["publications"]), len(self.previous["publications"]))
        self.assertNotIn(alias, [p["openalex_id"] for p in result["publications"]])
        report = next(p for p in result["publications"] if p["openalex_id"] is None)
        self.assertIsNone(report["citations"])
        html = updater.render_publications(result)
        self.assertIn("citation_for_view=" + report["id"], html)
        self.assertIn("OpenAlex", html)

    def test_newly_indexed_curated_report_keeps_its_local_id(self):
        report = next(p for p in self.previous["publications"] if p["openalex_id"] is None)
        self.works["W9002"] = self.work("W9002", report["title"].upper(), 1)
        papers = self.refresh()["publications"]
        self.assertEqual(len(papers), len(self.previous["publications"]))
        self.assertIn({**report, "openalex_id": "W9002", "citations": 1}, papers)

    def test_incomplete_response_cannot_replace_snapshot(self):
        saved = deepcopy(self.works)
        wid = next(iter(saved))
        for change in ("missing", "null count", "reset"):
            with self.subTest(change=change):
                self.works = deepcopy(saved)
                if change == "missing":
                    del self.works[wid]
                elif change == "null count":
                    self.works[wid]["cited_by_count"] = None
                else:
                    self.author["cited_by_count"] = 0
                with self.assertRaises(ValueError):
                    self.refresh()

    def test_legitimate_citation_decrease_allowed(self):
        wid = next(iter(self.works))
        self.works[wid]["cited_by_count"] = 3
        self.author["cited_by_count"] -= 1
        self.assertEqual(self.refresh()["total_citations"], self.author["cited_by_count"])

    def test_pagination_reads_all_pages(self):
        works = [self.work("W" + str(n)) for n in range(101)]
        with patch.object(updater, "read_openalex", side_effect=[
            self.author, {"meta": {"count": 101}, "results": works[:100]},
            {"meta": {"count": 101}, "results": works[100:]},
        ]) as get:
            _, result = updater.fetch_openalex()
        self.assertEqual(len(result), 101)
        self.assertEqual(get.call_args.kwargs["page"], 2)

    def test_wrong_author_partial_page_and_duplicate_ids_are_rejected(self):
        w = self.work("W9001")
        for author, count, works in [
            ({**self.author, "id": "another author"}, 1, [w]),
            (self.author, 1, [{**w, "authorships": []}]),
            (self.author, 2, [w]), (self.author, 1, []), (self.author, 2, [w, w]),
        ]:
            with self.subTest(rows=len(works), count=count), patch.object(
                updater, "read_openalex", side_effect=[author, {"meta": {"count": count}, "results": works}]
            ), self.assertRaises(ValueError):
                updater.fetch_openalex()

    def test_rate_limits_have_bounded_retries(self):
        error = HTTPError("https://api.openalex.org/works", 429, "Rate limited", {"Retry-After": "3"}, None)
        with patch.object(updater, "urlopen", side_effect=error) as fetch, \
                patch.object(updater.time, "sleep") as sleep, self.assertRaises(HTTPError):
            updater.read_openalex("works")
        self.assertEqual(fetch.call_count, 3)
        self.assertEqual(sleep.call_count, 2)
        sleep.assert_called_with(3)

    def test_refresh_updates_snapshot_only_after_complete_validation(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "publications.json"
            path.write_text(json.dumps(self.previous), encoding="ascii")
            old = path.read_bytes()
            with patch.object(updater, "SNAPSHOT", path), patch("sys.argv", ["update", "--update-snapshot"]):
                with patch.object(updater, "fetch_openalex", side_effect=TimeoutError), self.assertRaises(TimeoutError):
                    updater.main()
                self.assertEqual(path.read_bytes(), old)
                with patch.object(updater, "fetch_openalex", return_value=(self.author, self.works)):
                    updater.main()
                self.assertEqual(updater.load_snapshot(path)["total_citations"], self.author["cited_by_count"])

    def test_external_text_is_escaped_and_ascii(self):
        data = deepcopy(self.previous)
        data["publications"][0]["title"] = '<script>alert("x")</script> Jos\u00e9'
        rendered = updater.render_publications(data)
        self.assertNotIn("<script>", rendered)
        self.assertIn("&lt;script&gt;", rendered)
        self.assertIn("Jos&#233;", rendered)
        self.assertTrue(rendered.isascii())

    def test_build_preserves_other_sections_and_only_packages_site_files(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "site"
            updater.build_site(self.previous, output)
            original = (updater.ROOT / "index.html").read_text(encoding="utf-8")
            generated = (output / "index.html").read_text(encoding="utf-8")
            self.assertEqual(original.split(updater.START)[0], generated.split(updater.START)[0])
            self.assertEqual(original.split(updater.END)[1], generated.split(updater.END)[1])
            self.assertEqual({p.relative_to(output).as_posix() for p in output.rglob("*") if p.is_file()},
                             {"index.html", "styles.css", "site.js", "headshot.jpg", "publications.json", ".nojekyll",
                              "assets/fonts/DepartureMono-Regular.woff2", "assets/fonts/DepartureMono-LICENSE.txt"})
            for asset in updater.SITE_ASSETS:
                self.assertEqual((output / asset).read_bytes(), (updater.ROOT / asset).read_bytes())
            self.assertEqual(updater.load_snapshot(output / "publications.json"), self.previous)
            with self.assertRaisesRegex(ValueError, "not empty"):
                updater.build_site(self.previous, output)

    def test_missing_required_asset_does_not_create_output(self):
        for missing in updater.SITE_ASSETS:
            with self.subTest(asset=missing), tempfile.TemporaryDirectory() as directory:
                root = Path(directory) / "source"
                root.mkdir()
                (root / "index.html").write_bytes((updater.ROOT / "index.html").read_bytes())
                for asset in updater.SITE_ASSETS:
                    if asset != missing:
                        destination = root / asset
                        destination.parent.mkdir(parents=True, exist_ok=True)
                        destination.write_bytes((updater.ROOT / asset).read_bytes())
                output = Path(directory) / "site"
                with self.assertRaisesRegex(ValueError, "Missing site asset"):
                    updater.build_site(self.previous, output, root=root)
                self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
