"""
Searches PubMed (NIH's official, free API — no scraping, no ToS issue,
public-domain metadata) for recent studies on your topics, then has Claude
translate the science into plain-language, brand-voiced content ideas.
Results queue into data/research_queue.json for content_selector to draw
from as an "educational" content type.

PubMed docs: https://www.ncbi.nlm.nih.gov/books/NBK25501/

Set NCBI_API_KEY in your .env (free, from ncbi.nlm.nih.gov/account) to raise
the rate limit from 3 requests/second to 10/second.
"""
import json
import re
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import requests
from anthropic import Anthropic

ROOT = Path(__file__).resolve().parent.parent
QUEUE_PATH = ROOT / "data" / "research_queue.json"

EUTILS_BASE = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
MODEL = "claude-sonnet-5"

DEFAULT_TOPICS = [
    "ultra-processed food inflammation",
    "artificial sweeteners health effects",
    "whole foods gut microbiome",
    "added sugar chronic disease risk",
    "artificial food dye health effects",
    "anti-inflammatory diet clinical trial",
]


REFUSAL_MARKERS = (
    "skip", "no connection", "not related to", "unrelated to",
    "fabricat", "i don't want", "i do not want", "i can't", "i cannot",
    "i won't", "i'm not able", "doesn't exist in the research",
    "force a connection", "conflicts with the accuracy",
)


def looks_like_refusal(text: str) -> bool:
    """True if the text reads like the model declining or explaining itself
    rather than a post. Belt-and-braces so a refusal can never be published."""
    t = (text or "").strip().lower()
    if not t:
        return True
    if t.startswith("skip"):
        return True
    return any(m in t for m in REFUSAL_MARKERS if m != "skip")


def _client():
    import os
    return Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])


def _ncbi_api_key():
    import os
    return os.environ.get("NCBI_API_KEY")


def _search_pubmed(topic: str, max_results: int = 5) -> list[str]:
    params = {
        "db": "pubmed", "term": topic, "retmax": max_results,
        "sort": "pub+date", "retmode": "json",
    }
    api_key = _ncbi_api_key()
    if api_key:
        params["api_key"] = api_key

    resp = requests.get(f"{EUTILS_BASE}/esearch.fcgi", params=params, timeout=30)
    resp.raise_for_status()
    time.sleep(0.4)
    return resp.json().get("esearchresult", {}).get("idlist", [])


def _fetch_abstracts(pmids: list[str]) -> list[dict]:
    if not pmids:
        return []

    params = {"db": "pubmed", "id": ",".join(pmids), "retmode": "xml"}
    api_key = _ncbi_api_key()
    if api_key:
        params["api_key"] = api_key

    resp = requests.get(f"{EUTILS_BASE}/efetch.fcgi", params=params, timeout=30)
    resp.raise_for_status()
    time.sleep(0.4)
    root = ET.fromstring(resp.content)

    articles = []
    for article in root.findall(".//PubmedArticle"):
        title_el = article.find(".//ArticleTitle")
        abstract_el = article.find(".//AbstractText")
        year_el = article.find(".//PubDate/Year")
        journal_el = article.find(".//Journal/Title")
        pmid_el = article.find(".//PMID")

        if title_el is None or abstract_el is None:
            continue

        articles.append({
            "pmid": pmid_el.text if pmid_el is not None else "",
            "title": title_el.text or "",
            "abstract": abstract_el.text or "",
            "year": year_el.text if year_el is not None else "",
            "journal": journal_el.text if journal_el is not None else "",
        })
    return articles


def _is_relevant_to_nutrition(article: dict) -> bool:
    """Relevance filter — PubMed's search sometimes matches studies that
    share keywords but aren't actually useful for a nutrition-education
    brand: genuinely unrelated topics, detection/lab-technique studies, or
    veterinary/animal-agriculture-product research (pet food efficacy,
    livestock/aquaculture outcomes) that happens to mention a relevant
    ingredient but has nothing to do with human health."""
    client = _client()
    prompt = f"""Would this study make a good source for a nutrition/health
education social media post aimed at humans?

Answer YES only if a FOOD, DRINK, DIET, EATING PATTERN, NUTRIENT, or FOOD
INGREDIENT (including additives, sweeteners, dyes, oils, processing methods)
is the main thing being studied, AND the study reports an actual health,
nutritional, or physiological EFFECT relevant to HUMAN health. Legitimate
rodent (rat/mouse) studies used as models for human physiology count.

Answer NO if:
- Food/diet is not the main exposure or intervention. For example, studies
  of medications, drugs, inhalers, steroids, surgery, devices, or disease
  treatments are NO even if they measure blood sugar, weight, or
  inflammation.
- It is a lab technique, detection method, sensor, or analytical chemistry
  procedure (even if it involves food)
- It is about food safety/pathogen testing rather than nutritional impact
- It is a veterinary or animal-agriculture study where the animal IS the
  point (pet food, livestock feed, aquaculture)
- It is about an unrelated food category with no bearing on general human
  nutrition

Title: {article['title']}
Abstract: {article['abstract'][:600]}

Answer with exactly one word: YES or NO.
"""
    resp = client.messages.create(model=MODEL, max_tokens=10,
                                   messages=[{"role": "user", "content": prompt}])
    answer = "".join(b.text for b in resp.content if b.type == "text").strip().upper()
    return answer.startswith("Y")


def _simplify_for_social(article: dict, brand_voice: str, brand_context: str) -> dict:
    """Ask Claude to translate one study into an easy-to-digest, brand-voiced
    post idea. Explicitly instructed to paraphrase, never quote the abstract,
    and to be accurate/measured rather than sensational about findings."""
    client = _client()
    prompt = f"""You're writing educational social content for a nutrition-focused
brand. Brand voice: {brand_voice}
Brand context: {brand_context}

Here is a real published study (paraphrase only — never quote it directly):
Title: {article['title']}
Journal/Year: {article['journal']}, {article['year']}
Abstract: {article['abstract']}

Write:
1. A one-line hook (under 12 words) for an image card.
2. A short, accurate, easy-to-understand caption (under 70 words) explaining
   what the study found and why it matters for everyday eating — measured and
   honest about what the study does and doesn't show, no exaggerated claims,
   no medical advice. End with a source mention like "(Journal, Year)" not a
   direct link.

Separate the two parts with "---". No preamble.

If this study has no genuine connection to food, diet, or nutrition, do not
write anything else: reply with exactly the single word SKIP.
"""
    resp = client.messages.create(model=MODEL, max_tokens=600,
                                   messages=[{"role": "user", "content": prompt}])
    text = "".join(b.text for b in resp.content if b.type == "text")
    if text.strip().upper().startswith("SKIP") or looks_like_refusal(text):
        return None
    parts = [clean_part(x) for x in text.split("---") if clean_part(x)]
    if len(parts) < 2:
        return None
    return {
        "card_text": parts[0],
        "caption": parts[1],
        "source_title": article["title"],
        "source_journal": article["journal"],
        "source_year": article["year"],
        "pmid": article["pmid"],
    }


def refresh_research_queue(topics=None, brand_voice="", brand_context="", per_topic=2):
    topics = topics or DEFAULT_TOPICS
    queue = json.loads(QUEUE_PATH.read_text()) if QUEUE_PATH.exists() else []
    seen_pmids = {item["pmid"] for item in queue}

    added = 0
    for topic in topics:
        try:
            pmids = _search_pubmed(topic, max_results=per_topic + 3)
            articles = _fetch_abstracts(pmids)
            for article in articles:
                if article["pmid"] in seen_pmids or not article["abstract"]:
                    continue
                if not article["title"]:
                    continue
                if not _is_relevant_to_nutrition(article):
                    continue
                idea = _simplify_for_social(article, brand_voice, brand_context)
                if idea is None:
                    seen_pmids.add(article["pmid"])
                    continue
                idea["topic"] = topic
                idea["used"] = False
                queue.append(idea)
                seen_pmids.add(article["pmid"])
                added += 1
                if added % per_topic == 0:
                    break
            time.sleep(1.0)
        except Exception as e:
            print(f"[research] failed on topic '{topic}': {e}")

    QUEUE_PATH.parent.mkdir(parents=True, exist_ok=True)
    QUEUE_PATH.write_text(json.dumps(queue, indent=2))
    print(f"[research] added {added} new item(s), queue size={len(queue)}")


_LABEL_RE = re.compile(r"^\s*(\*\*)?\s*(hook|caption|card|card text|image card)\s*:?\s*(\*\*)?\s*:?\s*", re.I)


def clean_part(text: str) -> str:
    """Strips markdown and labels Claude sometimes adds despite instructions
    ("**Hook:**", "**Caption:**", stray ** bold markers)."""
    text = (text or "").strip()
    text = _LABEL_RE.sub("", text)
    text = text.replace("**", "").strip()
    return text


def is_usable(item: dict) -> bool:
    """A queue item is only postable if both parts came through intact —
    a malformed reply once produced a caption of just "**Ca"."""
    card, cap = clean_part(item.get("card_text", "")), clean_part(item.get("caption", ""))
    return len(card) >= 10 and len(cap) >= 80 and card != cap


def get_next_unused_item():
    import os
    forced = os.environ.get("EDU_PMID", "").strip()
    if forced:
        for item in (json.loads(QUEUE_PATH.read_text()) if QUEUE_PATH.exists() else []):
            if str(item.get("pmid")) == forced and is_usable(item):
                return dict(item, card_text=clean_part(item["card_text"]),
                            caption=clean_part(item["caption"]))
        print(f"[research] EDU_PMID {forced} not found/usable — using the next study")
    if not QUEUE_PATH.exists():
        return None
    queue = json.loads(QUEUE_PATH.read_text())
    # never repeat a study: also skip any item whose title or hook matches
    # one already used (the weekly refresh can add the same paper twice)
    norm = lambda t: re.sub(r"[^a-z0-9]+", " ", (t or "").lower()).strip()[:90]
    used_keys = set()
    for it in queue:
        if it.get("used"):
            used_keys.update({norm(it.get("source_title")), norm(clean_part(it.get("card_text", "")))} - {""})
    for item in queue:
        if item.get("used") or item.get("rejected"):
            continue
        if norm(item.get("source_title")) in used_keys or norm(clean_part(item.get("card_text", ""))) in used_keys:
            continue
        if looks_like_refusal(item.get("caption", "")) or looks_like_refusal(item.get("card_text", "")):
            continue
        if not is_usable(item):
            continue
        item = dict(item, card_text=clean_part(item["card_text"]), caption=clean_part(item["caption"]))
        return item
    return None


def mark_used(pmid: str):
    if not QUEUE_PATH.exists():
        return
    queue = json.loads(QUEUE_PATH.read_text())
    for item in queue:
        if item["pmid"] == pmid:
            item["used"] = True
    QUEUE_PATH.write_text(json.dumps(queue, indent=2))


if __name__ == "__main__":
    from dotenv import load_dotenv
    load_dotenv()

    import yaml
    config_path = ROOT / "config.yaml"
    if config_path.exists():
        config = yaml.safe_load(config_path.read_text())
        refresh_research_queue(
            topics=config.get("research", {}).get("topics"),
            brand_voice=config.get("brand_voice", ""),
            brand_context=config.get("brand_context", ""),
            per_topic=config.get("research", {}).get("per_topic", 2),
        )
    else:
        refresh_research_queue()
