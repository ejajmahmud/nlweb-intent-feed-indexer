"""CLI entrypoint for nlweb-intent-feed-indexer."""
import argparse
import json
from pathlib import Path
from typing import List, Optional

from .core import FeedIndexError, NLWebFeedIndex


DEMO_JSONLD = json.dumps(
    [
        {
            "@type": "Product",
            "name": "Trail Runner Pro Shoes",
            "url": "https://shop.example.com/trail-pro",
            "description": "Grip outsole and waterproof mesh for mountain running",
            "category": "footwear",
            "offers": {"price": "89.99", "priceCurrency": "USD"},
            "aggregateRating": {"ratingValue": 4.8},
        },
        {
            "@type": "Product",
            "name": "Carbon Marathon Racer",
            "url": "https://shop.example.com/carbon-racer",
            "description": "Ultralight carbon plate road running shoes",
            "category": "footwear",
            "offers": {"price": "240.00", "priceCurrency": "USD"},
            "aggregateRating": {"ratingValue": 4.9},
        },
    ]
)

DEMO_RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>Gear Blog</title>
  <item>
    <title>Best Trail Running Shoes Under $100</title>
    <link>https://blog.example.com/trail-guide</link>
    <description>Field test of durable trail footwear for wet terrain.</description>
    <category>reviews</category>
  </item>
</channel></rss>
"""


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="nlweb-intent-feed-indexer",
        description="Index RSS/Atom/Schema.org JSON-LD feeds and run NLWeb /ask queries.",
    )
    parser.add_argument("--jsonld-file", default=None, help="Path to Schema.org JSON-LD file")
    parser.add_argument("--xml-file", default=None, help="Path to RSS/Atom XML feed file")
    parser.add_argument("--query", default="trail running shoes under $120 rating >= 4.5", help="NLWeb natural-language query")
    parser.add_argument("--top-k", type=int, default=5, help="Max results to return")
    parser.add_argument("--demo", action="store_true", help="Run built-in NLWeb feed indexing and /ask demo")
    args = parser.parse_args(argv)

    idx = NLWebFeedIndex()
    try:
        if args.demo or (args.jsonld_file is None and args.xml_file is None):
            idx.ingest_jsonld(DEMO_JSONLD)
            idx.ingest_xml_feed(DEMO_RSS)
        else:
            if args.jsonld_file:
                idx.ingest_jsonld(Path(args.jsonld_file).read_text(encoding="utf-8"))
            if args.xml_file:
                idx.ingest_xml_feed(Path(args.xml_file).read_text(encoding="utf-8"))

        response = idx.ask(args.query, top_k=args.top_k)
        print(json.dumps(response, indent=2))
        return 0
    except FeedIndexError as exc:
        print(json.dumps({"error": exc.code, "message": exc.message}, indent=2))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
