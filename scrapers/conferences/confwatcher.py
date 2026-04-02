"""ConfWatcher conference scraper.

Fetches conferences from confwatcher.b2ideas.eu via its static JSON search index.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone

from scrapers.base import BaseScraper, Conference
from scrapers.conferences.inomics import ALLOWED_COUNTRIES

logger = logging.getLogger(__name__)


class ConfWatcherScraper(BaseScraper):
    SOURCE_NAME = "ConfWatcher"
    BASE_URL = "https://confwatcher.b2ideas.eu"
    MANIFEST_URL = f"{BASE_URL}/search-index-manifest.json"

    def scrape_conferences(self) -> list[Conference]:
        conferences = []

        # Step 1: fetch manifest to get current index filename
        try:
            manifest = self.fetch(self.MANIFEST_URL).json()
            index_file = manifest["file"]
        except Exception as e:
            logger.warning(f"[ConfWatcher] Failed to fetch manifest: {e}")
            return conferences

        # Step 2: fetch the full search index
        try:
            data = self.fetch(f"{self.BASE_URL}/{index_file}").json()
        except Exception as e:
            logger.warning(f"[ConfWatcher] Failed to fetch index: {e}")
            return conferences

        now = datetime.now(timezone.utc)
        entries = data.get("docs", {}).get("docs", {})

        for entry in entries.values():
            try:
                if entry.get("special_issue"):
                    continue

                title = (entry.get("Titre") or "").strip()
                if len(title) < 5:
                    continue

                url = (entry.get("Lien") or "").strip()
                if not url:
                    continue

                start_date = self._ms_to_datetime(entry.get("Date", 0))
                if not start_date or start_date < now:
                    continue

                deadline = self._ms_to_datetime(
                    entry.get("Deadline_Submission_analyse", 0)
                )
                if deadline and deadline < now:
                    deadline = None

                raw_location = (entry.get("Lieu") or "").strip()
                country = self._extract_country(raw_location)
                if not country:
                    continue

                description = self._clean_description(entry.get("Data") or "")

                conferences.append(
                    Conference(
                        name=title,
                        url=url,
                        source=self.SOURCE_NAME,
                        deadline=deadline,
                        start_date=start_date,
                        location=country,
                        description=description,
                        phd_friendly=True,
                    )
                )
            except Exception as e:
                logger.debug(f"[ConfWatcher] Skipping entry: {e}")
                continue

        logger.info(f"[ConfWatcher] Found {len(conferences)} conferences")
        return conferences

    _COUNTRY_NORMALIZE = {
        "usa": "United States", "us": "United States",
        "uk": "United Kingdom", "england": "United Kingdom",
        "scotland": "United Kingdom", "wales": "United Kingdom",
        "czechia": "Czech Republic",
    }

    @staticmethod
    def _extract_country(raw_location: str) -> str:
        """Extract country from 'City, Country' if in allowed list."""
        loc_lower = raw_location.lower()
        best = ""
        for country in ALLOWED_COUNTRIES:
            if country in loc_lower and len(country) > len(best):
                best = country
        if not best:
            return ""
        return ConfWatcherScraper._COUNTRY_NORMALIZE.get(best, best.title())

    @staticmethod
    def _ms_to_datetime(ms: int) -> datetime | None:
        if not ms:
            return None
        return datetime.fromtimestamp(ms / 1000, tz=timezone.utc)

    @staticmethod
    def _clean_description(text: str) -> str:
        text = re.sub(r"\s+", " ", text).strip()
        if len(text) < 20:
            return ""
        if len(text) > 500:
            text = text[:497] + "..."
        return text
