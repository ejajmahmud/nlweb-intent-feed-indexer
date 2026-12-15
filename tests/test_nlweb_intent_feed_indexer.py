"""Unit tests for nlweb_intent_feed_indexer."""
import io
import json
import unittest
from contextlib import redirect_stdout

from nlweb_intent_feed_indexer import FeedIndexError, NLWebFeedIndex
from nlweb_intent_feed_indexer.cli import main


class TestNlwebIntentFeedIndexer(unittest.TestCase):
    def test_ingest_rss_atom_jsonld_and_bm25_intent_query(self) -> None:
        idx = NLWebFeedIndex()
        n_json = idx.ingest_jsonld(
            json.dumps(
                [
                    {
                        "@type": "Product",
                        "name": "Trail Runner Lite",
                        "url": "https://ex.com/lite",
                        "description": "Breathable trail shoes",
                        "category": "footwear",
                        "offers": {"price": "75.00"},
                        "aggregateRating": {"ratingValue": 4.7},
                    },
                    {
                        "@type": "Product",
                        "name": "Trail Runner Ultra",
                        "url": "https://ex.com/ultra",
                        "description": "Pro trail shoes",
                        "category": "footwear",
                        "offers": {"price": "195.00"},
                        "aggregateRating": {"ratingValue": 4.9},
                    },
                ]
            )
        )
        n_rss = idx.ingest_xml_feed(
            """<rss version="2.0"><channel><item>
            <title>Trail Maintenance Notes</title>
            <link>https://ex.com/rss1</link>
            <description>Muddy switchbacks repaired</description>
            </item></channel></rss>"""
        )
        n_atom = idx.ingest_xml_feed(
            """<feed xmlns="http://www.w3.org/2005/Atom"><entry>
            <title>Atom Trail Dispatch</title>
            <link href="https://ex.com/atom1"/>
            <summary>Weekly trail report</summary>
            </entry></feed>"""
        )
        self.assertEqual(n_json, 2)
        self.assertEqual(n_rss, 1)
        self.assertEqual(n_atom, 1)
        self.assertEqual(idx.item_count(), 4)

        resp = idx.ask("trail shoes under $100 rating >= 4.5 type:Product category:footwear")
        self.assertEqual(len(resp["results"]), 1)
        self.assertEqual(resp["results"][0]["name"], "Trail Runner Lite")
        self.assertEqual(resp["parsed_intent"]["max_price"], 100.0)

    def test_invalid_feeds_raise_errors(self) -> None:
        idx = NLWebFeedIndex()
        with self.assertRaises(FeedIndexError):
            idx.ingest_jsonld("{not-json}")
        with self.assertRaises(FeedIndexError):
            idx.ingest_xml_feed("<unknown/>")

    def test_cli_demo(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = main(["--demo"])
        self.assertEqual(rc, 0)
        data = json.loads(buf.getvalue())
        self.assertEqual(len(data["results"]), 1)
        self.assertEqual(data["results"][0]["name"], "Trail Runner Pro Shoes")


if __name__ == "__main__":
    unittest.main()
