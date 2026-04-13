"""IZA Discussion Papers scraper via HTML page.

As of 2026, IZA has rebranded to "IZA@LISER Network" after the IZA Institute
in Bonn closed and the network moved to LISER in Luxembourg.  The site remains
at iza.org but the HTML structure changed — we now rely on URL-pattern matching
(links to /publications/dp/<number>) to discover papers, with cascading
fallbacks for authors, dates, and abstracts from detail pages.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone

from bs4 import BeautifulSoup

from scrapers.base import BaseScraper, Paper

logger = logging.getLogger(__name__)


class IZAScraper(BaseScraper):
    SOURCE_NAME = "IZA"
    LISTING_URL = "https://www.iza.org/publications/dp"
    _PAPER_URL_RE = re.compile(r"/publications/dp/(\d+)")

    def scrape_papers(self, lookback_days: int = 8) -> list[Paper]:
        try:
            resp = self.fetch(self.LISTING_URL)
        except Exception as e:
            logger.warning(f"[IZA] Failed to fetch listings: {e}")
            return []

        soup = BeautifulSoup(resp.text, "html.parser")

        # Tier 1: URL-pattern based (most resilient to HTML changes)
        papers = self._parse_listing_by_links(soup)

        # Tier 2: CSS-selector based (legacy fallback)
        if not papers:
            papers = self._parse_listing_by_selectors(soup)

        # Tier 3: API fallback
        if not papers:
            papers = self._try_api(lookback_days)

        logger.info(f"[IZA] Found {len(papers)} discussion papers")
        return papers

    # ---- Tier 1: URL-pattern based parsing --------------------------------

    def _parse_listing_by_links(self, soup: BeautifulSoup) -> list[Paper]:
        """Find papers by matching <a> hrefs to /publications/dp/<number>."""
        papers: list[Paper] = []
        seen: set[str] = set()

        for a_tag in soup.find_all("a", href=self._PAPER_URL_RE):
            href = a_tag.get("href", "")
            m = self._PAPER_URL_RE.search(href)
            if not m:
                continue

            paper_num = m.group(1)
            if paper_num in seen:
                continue
            seen.add(paper_num)

            title = a_tag.get_text(strip=True)
            if len(title) < 10:
                continue

            url = href if href.startswith("http") else f"https://www.iza.org{href}"

            # Fetch detail page for authors, abstract, and date
            authors: list[str] = []
            abstract = ""
            pub_date = None
            try:
                authors, abstract, pub_date = self._fetch_detail(url)
            except Exception as e:
                logger.debug(f"[IZA] Detail fetch failed for {url}: {e}")

            papers.append(Paper(
                title=title,
                authors=authors,
                abstract=abstract,
                url=url,
                source=self.SOURCE_NAME,
                date=pub_date,
            ))

        return papers

    # ---- Tier 2: CSS-selector based parsing (legacy) ----------------------

    def _parse_listing_by_selectors(self, soup: BeautifulSoup) -> list[Paper]:
        """Legacy CSS-selector approach for older HTML layouts."""
        papers: list[Paper] = []

        for item in soup.select(
            "article, .pub-item, .result-item, .views-row, "
            "tr, .list-group-item, div[class*='paper'], div[class*='pub']"
        ):
            try:
                title_el = item.select_one(
                    "h2 a, h3 a, h4 a, .title a, td a, a[class*='title']"
                )
                if not title_el:
                    continue

                title = title_el.get_text(strip=True)
                if len(title) < 10:
                    continue

                link = title_el.get("href", "")
                if link and not link.startswith("http"):
                    link = f"https://www.iza.org{link}"

                if "/dp" not in link and "/publications" not in link:
                    continue

                author_el = item.select_one(
                    ".authors, .author, span[class*='author'], td:nth-child(2)"
                )
                authors_raw = author_el.get_text(strip=True) if author_el else ""
                authors = [a.strip() for a in authors_raw.split(",") if a.strip()]

                date_el = item.select_one(
                    "time, .date, span[class*='date'], td:last-child"
                )
                pub_date = None
                if date_el:
                    pub_date = self._parse_date(date_el.get_text(strip=True))

                abstract = ""
                if link:
                    try:
                        _, abstract, _ = self._fetch_detail(link)
                    except Exception as e:
                        logger.debug(f"[IZA] Detail fetch failed for {link}: {e}")

                papers.append(Paper(
                    title=title,
                    authors=authors,
                    abstract=abstract,
                    url=link,
                    source=self.SOURCE_NAME,
                    date=pub_date,
                ))
            except Exception as e:
                logger.debug(f"[IZA] Skipping item: {e}")
                continue

        return papers

    # ---- Detail page fetching ---------------------------------------------

    def _fetch_detail(self, url: str) -> tuple[list[str], str, datetime | None]:
        """Fetch an IZA paper detail page for authors, abstract, and date."""
        resp = self.fetch(url)
        soup = BeautifulSoup(resp.text, "html.parser")

        authors = self._extract_authors(soup)
        abstract = self._extract_abstract(soup)
        pub_date = self._extract_date(soup)

        return authors, abstract, pub_date

    def _extract_authors(self, soup: BeautifulSoup) -> list[str]:
        """Extract author names from a detail page."""
        authors: list[str] = []

        # Try meta tags first (most reliable for academic pages)
        for meta in soup.select("meta[name='citation_author']"):
            name = meta.get("content", "").strip()
            if name and name not in authors:
                authors.append(name)
        if authors:
            return authors

        # IZA@LISER renders the paper title in a large div (text-[28px]),
        # immediately followed by a div with comma-separated author names
        # (some as <a> links, some as plain text).
        title_div = soup.find("div", class_=re.compile(r"text-\[28px\]"))
        if title_div:
            for sib in title_div.find_next_siblings("div"):
                text = sib.get_text(strip=True)
                if not text or len(text) > 500:
                    continue
                # Split the full text on commas to get all author names
                names = [n.strip() for n in text.split(",") if n.strip()]
                # Filter to plausible person names (2+ chars, no digits)
                names = [
                    n for n in names
                    if len(n) > 2 and len(n) < 60 and not re.search(r"\d", n)
                ]
                if names:
                    return names

        # Fallback: links to author/person profile pages
        for a_tag in soup.select("a[href*='/person/'], a[href*='/author/']"):
            name = a_tag.get_text(strip=True)
            if name and len(name) > 2 and name not in authors:
                authors.append(name)
        if authors:
            return authors

        # Fallback: elements with author-related classes
        for sel in [
            ".authors", ".author", "div[class*='author']",
            "span[class*='author']",
        ]:
            el = soup.select_one(sel)
            if el:
                raw = el.get_text(strip=True)
                authors = [a.strip() for a in raw.split(",") if a.strip()]
                if authors:
                    return authors

        return authors

    def _extract_abstract(self, soup: BeautifulSoup) -> str:
        """Extract abstract from a detail page with cascading strategies."""
        # Strategy 1: CSS selectors for abstract containers
        for sel in [
            ".element-copyexpandable", ".cms-richtext",
            ".abstract", "div[class*='abstract']", ".paper-abstract",
            "#abstract", ".field-body",
        ]:
            el = soup.select_one(sel)
            if el:
                return el.get_text(strip=True)

        # Strategy 2: heading containing "Abstract" followed by content
        for tag in ["h2", "h3", "h4", "h5", "strong"]:
            heading = soup.find(tag, string=re.compile(r"abstract", re.I))
            if heading:
                # Collect text from following siblings until next heading
                parts = []
                for sib in heading.find_next_siblings():
                    if sib.name and sib.name in ("h1", "h2", "h3", "h4"):
                        break
                    text = sib.get_text(strip=True)
                    if text:
                        parts.append(text)
                if parts:
                    return " ".join(parts)

        # Strategy 3: meta description
        meta = soup.select_one("meta[name='description']")
        if meta:
            content = meta.get("content", "").strip()
            if len(content) > 100:
                return content

        # Strategy 4: first substantial paragraph
        for p in soup.select("article p, .content p, main p, section p, div p"):
            text = p.get_text(strip=True)
            if len(text) > 100:
                return text

        return ""

    def _extract_date(self, soup: BeautifulSoup) -> datetime | None:
        """Extract publication date from a detail page."""
        # Try citation meta tag
        meta = soup.select_one("meta[name='citation_date'], meta[name='DC.date']")
        if meta:
            date = self._parse_date(meta.get("content", ""))
            if date:
                return date

        # Try <time> elements
        time_el = soup.select_one("time")
        if time_el:
            date = self._parse_date(
                time_el.get("datetime", "") or time_el.get_text(strip=True)
            )
            if date:
                return date

        # Try text near paper number like "March 2026"
        text = soup.get_text()
        m = re.search(
            r"IZA Discussion Paper No\.\s*\d+\s*[,\-\s]*"
            r"((?:January|February|March|April|May|June|July|August|"
            r"September|October|November|December)\s+\d{4})",
            text,
        )
        if m:
            return self._parse_date(m.group(1))

        return None

    # ---- API fallback (Tier 3) --------------------------------------------

    def _try_api(self, lookback_days: int) -> list[Paper]:
        """Try IZA's internal API as fallback."""
        papers = []
        try:
            resp = self.fetch(
                "https://www.iza.org/api/publications",
                params={"type": "dp", "limit": "50", "sort": "date"},
            )
            if resp.headers.get("content-type", "").startswith("application/json"):
                data = resp.json()
                for item in data if isinstance(data, list) else data.get("items", []):
                    title = item.get("title", "")
                    link = f"https://www.iza.org/publications/dp/{item.get('id', '')}"
                    authors = item.get("authors", [])
                    if isinstance(authors, list) and authors and isinstance(authors[0], dict):
                        authors = [a.get("name", "") for a in authors]
                    abstract = item.get("abstract", "")

                    papers.append(Paper(
                        title=title,
                        authors=authors,
                        abstract=abstract,
                        url=link,
                        source=self.SOURCE_NAME,
                    ))
        except Exception as e:
            logger.debug(f"[IZA] API fallback failed: {e}")

        return papers

    # ---- Helpers ----------------------------------------------------------

    def _parse_date(self, text: str) -> datetime | None:
        if not text:
            return None

        text = text.strip()
        formats = [
            "%B %Y",
            "%b %Y",
            "%Y-%m-%d",
            "%d %b %Y",
            "%d %B %Y",
        ]
        for fmt in formats:
            try:
                return datetime.strptime(text, fmt).replace(tzinfo=timezone.utc)
            except ValueError:
                continue
        return None
