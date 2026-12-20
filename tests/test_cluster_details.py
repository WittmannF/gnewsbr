import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import cluster_details as details
import public_articles as pages

A = "Os moradores receberão 25 ônibus elétricos durante a primeira etapa de expansão."
B = "A prefeitura instalou carregadores em vários terminais na região central da cidade."
ARTICLES = [
    {"title": "Transporte", "source": s, "url": f"https://{s}.com/news"} for s in ("jornal", "diario")
]
OUTPUT = {"F1": {"text": A, "ref": 1}, "F2": {"text": B, "ref": 1}}
BRIEF = "Município anuncia novos investimentos em transporte."


class DetailsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.index = self.root / "public/data/latest.json"
        self.entry = {"id": "story_123", "aiSummary": BRIEF}
        details.write_json(self.index, {"clusters": [self.entry]})
        self.path = self.root / "public/data/clusters/latest/story_123.json"
        self.cluster = {**self.entry, "articles": ARTICLES}
        details.write_json(self.path, self.cluster)
        self.selected = list(zip(ARTICLES, [[A], [B]]))

    def test_wrong_numbers_refs_or_repetition_abstain(self):
        self.assertEqual(2, len(details.validate(OUTPUT, self.selected, BRIEF)))
        for item in [
            {"text": A, "ref": 0},
            {"text": A, "ref": True},
            {"text": B, "ref": 1},
            {"text": A.replace("25", "52"), "ref": 1},
            {"text": A + " <span>.", "ref": 1},
        ]:
            self.assertEqual([], details.validate({**OUTPUT, "F1": item}, self.selected, BRIEF))
        self.assertEqual([], details.validate(OUTPUT, self.selected, A))

    def test_reject_inverted_timeline_boilerplate_and_long_copies(self):
        for text in [
            "Ela disputou as eleições em 2024 antes de assumir o mandato em 2022.",
            "A matéria foi traduzida por inteligência artificial e revisada por um jornalista da equipe.",
            "A prefeitura instalou novos carregadores em vários terminais de transporte público na região central da cidade nesta semana.",
        ]:
            self.assertTrue(details.unsuitable(text, text))

    def test_no_duplicate_publishers_or_invalid_urls(self):
        cluster = {
            "articles": ARTICLES
            + [
                dict(ARTICLES[0], url="https://www.jornal.com/2"),
                dict(ARTICLES[1], url="javascript:alert(1)"),
            ]
        }
        self.assertEqual(2, len(list(details.candidates(details.articles_for_details(cluster)))))

    def test_skip_opinion_sections(self):
        for url in [
            "https://jornal.com/opiniao/story",
            "https://jornal.com/blogs/autor/post",
            "https://jornal.com/editoriais/foo",
        ]:
            articles = [dict(ARTICLES[0], url=url), ARTICLES[1]]
            self.assertEqual(1, len(list(details.articles_for_details({"articles": articles}))))

    def test_restore_and_generate_only_first_fifteen(self):
        index = self.index.read_bytes()
        pending = details.restore(self.root)
        fetched = {
            a["url"]: {"text": line + "\nPRIVATE_BODY", "status": "usable"}
            for a, line in zip(ARTICLES, [A, B])
        }
        res = Mock(status_code=200)
        res.json.return_value = {
            "choices": [{"message": {"content": json.dumps(OUTPUT)}, "finish_reason": "stop"}]
        }
        with (
            patch.object(details, "budget", return_value=1),
            patch.object(details, "crawl", return_value=fetched),
            patch.object(details.requests, "post", return_value=res) as post,
        ):
            details.generate(pending, "test")
        request = post.call_args.kwargs["json"]
        self.assertEqual("openrouter/free", request["model"])
        self.assertIn("PRIVATE_BODY", str(request["messages"]))
        self.assertEqual(self.index.read_bytes(), index)
        self.assertEqual(details.read_json(self.path)["aiSummary"], BRIEF)
        self.assertFalse(any("PRIVATE_BODY" in p.read_text() for p in self.root.rglob("*.json")))
        reordered = [dict(ARTICLES[0], url="https://jornal.com/another"), *ARTICLES]
        details.write_json(self.path, {**self.cluster, "articles": reordered})
        details.write_json(
            self.index, {"clusters": [{"id": f"story_{i}"} for i in range(15)] + [self.entry]}
        )
        self.assertFalse(details.restore(self.root))
        self.assertEqual(2, len(details.read_json(self.path)["aiDetails"]))
        details.write_json(self.path, {**details.read_json(self.path), "articles": ARTICLES[:1]})
        self.assertFalse(details.restore(self.root))
        self.assertNotIn("aiDetails", details.read_json(self.path))
        details.write_json(
            self.path, {**self.cluster, "articles": [dict(a, url=a["url"] + "2") for a in ARTICLES]}
        )
        self.assertFalse(details.restore(self.root))

    def test_zero_budget_or_no_key_does_not_crawl(self):
        with (
            patch.object(details, "crawl") as crawl,
            patch.object(details, "budget", return_value=0) as budget,
        ):
            pending = details.restore(self.root)
            details.generate(pending, "")
            budget.assert_not_called()
            details.generate(pending, "test")
            crawl.assert_not_called()

    def test_quota_after_briefs(self):
        with patch.object(details.requests, "get") as get, patch.object(details, "datetime") as clock:
            clock.now.return_value.hour = 12
            for remaining, expected in [(220, 0), (232, 1), (999, 15)]:
                get.return_value.json.return_value = {
                    "data": {"free_model_daily_requests": {"remaining": remaining}}
                }
                self.assertEqual(expected, details.budget({}))

    def test_private_hosts_robots_and_redirects(self):
        with self.assertRaises(ValueError):
            pages.get("http://127.0.0.1/")
        with patch.object(pages, "get", return_value=(200, b"User-agent: *\nDisallow: /", {})) as get:
            result = pages.host_group([ARTICLES[0].copy()])
            self.assertEqual(result[0]["status"], "robots_disallow")
            self.assertEqual(get.call_count, 1)
        with patch.object(
            pages, "get", side_effect=[(404, b"", {}), (301, b"", {"Location": "https://other.com"})]
        ) as get:
            self.assertFalse(pages.host_group([ARTICLES[0].copy()])[0]["text"])
            self.assertEqual(get.call_count, 2)

    def test_restricted_and_short_bodies(self):
        self.assertEqual(
            "restricted",
            pages.extract(b'<html><script>{"isAccessibleForFree":false}</script></html>', "")[0],
        )
        self.assertEqual("short", pages.extract(b"<html><p>Only a short preview.</p></html>", "")[0])
