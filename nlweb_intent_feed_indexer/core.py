"""Core RSS, Atom, and Schema.org JSON-LD parser plus BM25 NLWeb /ask query engine."""
import hashlib
import json
import math
import re
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple


TOKEN_RE = re.compile(r"[a-z0-9]+")
STOPWORDS = {"a", "an", "and", "are", "for", "in", "is", "of", "on", "or", "the", "to", "with", "under", "below", "over", "above"}
PRICE_CAP_RE = re.compile(r"\b(?:under|below|less\s+than|max)\s*\$?\s*(\d+(?:\.\d+)?)\b", re.IGNORECASE)
PRICE_MIN_RE = re.compile(r"\b(?:over|above|at\s+least|min)\s*\$?\s*(\d+(?:\.\d+)?)\b", re.IGNORECASE)
RATING_MIN_RE = re.compile(r"\b(?:rating|rated|stars?)\s*(?:>=|>|at\s+least)?\s*(\d+(?:\.\d+)?)\b", re.IGNORECASE)
TYPE_FILTER_RE = re.compile(r"\btype\s*:\s*([A-Za-z0-9_-]+)\b", re.IGNORECASE)
CAT_FILTER_RE = re.compile(r"\bcategory\s*:\s*([A-Za-z0-9_-]+)\b", re.IGNORECASE)


class FeedIndexError(Exception):
    """Raised when feed XML or JSON-LD cannot be parsed."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class IndexedItem:
    """Normalized Schema.org-backed item stored in the NLWeb index."""

    item_id: str
    url: str
    name: str
    schema_type: str
    description: str
    category: str
    price: Optional[float]
    currency: str
    rating: Optional[float]
    published_at: str
    schema_object: Dict[str, Any]


@dataclass(frozen=True)
class ParsedIntent:
    """Extracted natural-language search terms and structured attribute filters."""

    terms: Tuple[str, ...]
    max_price: Optional[float] = None
    min_price: Optional[float] = None
    min_rating: Optional[float] = None
    schema_type: Optional[str] = None
    category: Optional[str] = None


def _tokenize(text: str) -> List[str]:
    return [t for t in TOKEN_RE.findall((text or "").lower()) if len(t) > 1 and t not in STOPWORDS]


def parse_nl_intent(query: str) -> ParsedIntent:
    """Extract inline price/rating/type/category constraints and search terms from a natural-language query."""
    cleaned = query or ""
    max_price: Optional[float] = None
    min_price: Optional[float] = None
    min_rating: Optional[float] = None
    schema_type: Optional[str] = None
    category: Optional[str] = None

    m = PRICE_CAP_RE.search(cleaned)
    if m:
        max_price = float(m.group(1))
        cleaned = PRICE_CAP_RE.sub(" ", cleaned)

    m = PRICE_MIN_RE.search(cleaned)
    if m:
        min_price = float(m.group(1))
        cleaned = PRICE_MIN_RE.sub(" ", cleaned)

    m = RATING_MIN_RE.search(cleaned)
    if m:
        min_rating = float(m.group(1))
        cleaned = RATING_MIN_RE.sub(" ", cleaned)

    m = TYPE_FILTER_RE.search(cleaned)
    if m:
        schema_type = m.group(1)
        cleaned = TYPE_FILTER_RE.sub(" ", cleaned)

    m = CAT_FILTER_RE.search(cleaned)
    if m:
        category = m.group(1).lower()
        cleaned = CAT_FILTER_RE.sub(" ", cleaned)

    terms = tuple(_tokenize(cleaned))
    return ParsedIntent(
        terms=terms,
        max_price=max_price,
        min_price=min_price,
        min_rating=min_rating,
        schema_type=schema_type,
        category=category,
    )


def _strip_ns(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


class NLWebFeedIndex:
    """BM25 + structured attribute index compatible with NLWeb /ask responses."""

    def __init__(self, k1: float = 1.5, b: float = 0.75) -> None:
        self.k1 = k1
        self.b = b
        self._items: Dict[str, IndexedItem] = {}
        self._doc_tokens: Dict[str, Counter] = {}
        self._doc_len: Dict[str, int] = {}
        self._postings: Dict[str, set] = defaultdict(set)

    def add_item(self, item: IndexedItem) -> None:
        self._items[item.item_id] = item
        # Field weighting: name (3x), category (2x), description (1x)
        weighted = (
            _tokenize(item.name) * 3
            + _tokenize(item.category) * 2
            + _tokenize(item.description)
        )
        counts = Counter(weighted)
        self._doc_tokens[item.item_id] = counts
        self._doc_len[item.item_id] = sum(counts.values())
        for tok in counts.keys():
            self._postings[tok].add(item.item_id)

    def item_count(self) -> int:
        return len(self._items)

    def ingest_jsonld(self, raw_json: str) -> int:
        """Ingest Schema.org JSON-LD object, array, @graph, or ItemList into the index."""
        try:
            data = json.loads(raw_json)
        except json.JSONDecodeError as exc:
            raise FeedIndexError("INVALID_JSONLD", f"Malformed JSON-LD: {exc.msg}") from exc

        nodes: List[Dict[str, Any]] = []
        if isinstance(data, list):
            nodes = [x for x in data if isinstance(x, dict)]
        elif isinstance(data, dict):
            if "@graph" in data and isinstance(data["@graph"], list):
                nodes = [x for x in data["@graph"] if isinstance(x, dict)]
            elif data.get("@type") == "ItemList" and isinstance(data.get("itemListElement"), list):
                for el in data["itemListElement"]:
                    if isinstance(el, dict):
                        nodes.append(el["item"] if isinstance(el.get("item"), dict) else el)
            else:
                nodes = [data]
        else:
            raise FeedIndexError("INVALID_JSONLD_ROOT", "JSON-LD root must be an object or array.")

        added = 0
        for idx, node in enumerate(nodes):
            name = str(node.get("name") or node.get("headline") or "").strip()
            url = str(node.get("url") or node.get("@id") or f"urn:nlweb:item:{idx}").strip()
            if not name:
                continue
            schema_type = str(node.get("@type") or "Thing")
            desc = str(node.get("description") or "").strip()
            category = str(node.get("category") or node.get("articleSection") or "").strip()

            price: Optional[float] = None
            currency = "USD"
            offers = node.get("offers")
            if isinstance(offers, list) and offers:
                offers = offers[0]
            if isinstance(offers, dict) and "price" in offers:
                try:
                    price = float(offers["price"])
                    currency = str(offers.get("priceCurrency", "USD"))
                except (TypeError, ValueError):
                    price = None

            rating: Optional[float] = None
            agg = node.get("aggregateRating")
            if isinstance(agg, dict) and "ratingValue" in agg:
                try:
                    rating = float(agg["ratingValue"])
                except (TypeError, ValueError):
                    rating = None

            item_id = hashlib.sha256(f"{url}|{name}".encode("utf-8")).hexdigest()[:16]
            self.add_item(
                IndexedItem(
                    item_id=item_id,
                    url=url,
                    name=name,
                    schema_type=schema_type,
                    description=desc,
                    category=category,
                    price=price,
                    currency=currency,
                    rating=rating,
                    published_at=str(node.get("datePublished", "")),
                    schema_object=node,
                )
            )
            added += 1
        return added

    def ingest_xml_feed(self, xml_text: str) -> int:
        """Ingest RSS 2.0 (<channel>/<item>) or Atom (<feed>/<entry>) XML feeds."""
        try:
            root = ET.fromstring(xml_text)
        except ET.ParseError as exc:
            raise FeedIndexError("INVALID_XML", f"Malformed XML feed: {exc}") from exc

        root_name = _strip_ns(root.tag).lower()
        added = 0

        if root_name == "rss" or root.find(".//item") is not None:
            for item_el in root.findall(".//item"):
                title = (item_el.findtext("title") or "").strip()
                link = (item_el.findtext("link") or "").strip()
                desc = (item_el.findtext("description") or "").strip()
                pub = (item_el.findtext("pubDate") or "").strip()
                cats = [c.text.strip() for c in item_el.findall("category") if c.text]
                if not title:
                    continue
                schema_obj = {
                    "@context": "https://schema.org",
                    "@type": "Article",
                    "name": title,
                    "url": link,
                    "description": desc,
                    "datePublished": pub,
                }
                item_id = hashlib.sha256(f"{link}|{title}".encode("utf-8")).hexdigest()[:16]
                self.add_item(
                    IndexedItem(
                        item_id=item_id,
                        url=link,
                        name=title,
                        schema_type="Article",
                        description=desc,
                        category=", ".join(cats),
                        price=None,
                        currency="USD",
                        rating=None,
                        published_at=pub,
                        schema_object=schema_obj,
                    )
                )
                added += 1
        elif root_name == "feed":
            for el in root:
                if _strip_ns(el.tag).lower() != "entry":
                    continue
                title = ""
                link = ""
                summary = ""
                updated = ""
                cats: List[str] = []
                for child in el:
                    cname = _strip_ns(child.tag).lower()
                    if cname == "title" and child.text:
                        title = child.text.strip()
                    elif cname == "link":
                        href = child.attrib.get("href")
                        if href:
                            link = href.strip()
                        elif child.text:
                            link = child.text.strip()
                    elif cname in ("summary", "content") and child.text and not summary:
                        summary = child.text.strip()
                    elif cname in ("updated", "published") and child.text and not updated:
                        updated = child.text.strip()
                    elif cname == "category":
                        term = child.attrib.get("term") or child.text
                        if term:
                            cats.append(term.strip())
                if not title:
                    continue
                schema_obj = {
                    "@context": "https://schema.org",
                    "@type": "Article",
                    "name": title,
                    "url": link,
                    "description": summary,
                    "datePublished": updated,
                }
                item_id = hashlib.sha256(f"{link}|{title}".encode("utf-8")).hexdigest()[:16]
                self.add_item(
                    IndexedItem(
                        item_id=item_id,
                        url=link,
                        name=title,
                        schema_type="Article",
                        description=summary,
                        category=", ".join(cats),
                        price=None,
                        currency="USD",
                        rating=None,
                        published_at=updated,
                        schema_object=schema_obj,
                    )
                )
                added += 1
        else:
            raise FeedIndexError("UNSUPPORTED_FEED_ROOT", f"Unsupported XML feed root '<{root_name}>'.")
        return added

    def ask(
        self,
        query: str,
        top_k: int = 5,
        max_price: Optional[float] = None,
        min_rating: Optional[float] = None,
        schema_type: Optional[str] = None,
        category: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Execute a natural-language NLWeb /ask query with BM25 ranking and attribute filters."""
        intent = parse_nl_intent(query)
        eff_max_price = max_price if max_price is not None else intent.max_price
        eff_min_price = intent.min_price
        eff_min_rating = min_rating if min_rating is not None else intent.min_rating
        eff_type = (schema_type or intent.schema_type or "").lower() or None
        eff_cat = (category or intent.category or "").lower() or None

        n_docs = len(self._items)
        avg_dl = (sum(self._doc_len.values()) / n_docs) if n_docs > 0 else 1.0

        candidate_ids: set = set()
        if intent.terms:
            for term in intent.terms:
                candidate_ids.update(self._postings.get(term, set()))
        else:
            candidate_ids = set(self._items.keys())

        scored: List[Tuple[float, IndexedItem]] = []
        for item_id in candidate_ids:
            item = self._items[item_id]
            if eff_max_price is not None and (item.price is None or item.price > eff_max_price):
                continue
            if eff_min_price is not None and (item.price is None or item.price < eff_min_price):
                continue
            if eff_min_rating is not None and (item.rating is None or item.rating < eff_min_rating):
                continue
            if eff_type is not None and item.schema_type.lower() != eff_type:
                continue
            if eff_cat is not None and eff_cat not in item.category.lower():
                continue

            if not intent.terms:
                score = 1.0
            else:
                score = 0.0
                dl = self._doc_len[item_id]
                tf_map = self._doc_tokens[item_id]
                for term in intent.terms:
                    tf = tf_map.get(term, 0)
                    if tf == 0:
                        continue
                    df = len(self._postings.get(term, ()))
                    idf = math.log((n_docs - df + 0.5) / (df + 0.5) + 1.0)
                    denom = tf + self.k1 * (1.0 - self.b + self.b * (dl / max(1e-9, avg_dl)))
                    score += idf * ((tf * (self.k1 + 1.0)) / denom)
            if score > 0:
                scored.append((score, item))

        scored.sort(key=lambda pair: (-pair[0], pair[1].name))
        results = [
            {
                "@type": item.schema_type,
                "url": item.url,
                "name": item.name,
                "score": round(score, 4),
                "description": item.description,
                "schema_object": item.schema_object,
            }
            for score, item in scored[:top_k]
        ]
        qid = hashlib.sha256(query.encode("utf-8")).hexdigest()[:12]
        return {
            "query_id": f"nlweb-{qid}",
            "query": query,
            "parsed_intent": {
                "terms": list(intent.terms),
                "max_price": eff_max_price,
                "min_rating": eff_min_rating,
                "schema_type": eff_type,
                "category": eff_cat,
            },
            "results": results,
        }
