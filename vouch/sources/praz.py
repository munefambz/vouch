"""Public bulletin-board adapter for the PRAZ e-GP portal.

PRAZ does not publish a documented public API. This adapter reads only the
publicly accessible Bulletin Board HTML pages and tender detail pages, at a low
request rate with an identifying User-Agent. It does not authenticate, bypass
access controls, or claim to be an official API. Manual import remains available.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import time
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from tempfile import gettempdir
from urllib.parse import urljoin

import certifi
import requests
from bs4 import BeautifulSoup
from flask import current_app

from .base import SourceAdapter

DATE_FORMATS = ("%d-%b-%Y %I:%M %p", "%d-%b-%Y", "%d-%m-%Y %I:%M %p", "%d/%m/%Y")

# PRAZ serves only its leaf certificate, omitting the intermediate CA. Systems that
# do not fetch the issuer from the certificate's AIA URL (e.g. Linux/curl) then fail
# with "unable to get local issuer certificate". This public intermediate was
# downloaded from the leaf's AIA URI; the matching root is already in certifi.
# Bundling the intermediate keeps TLS verification fully enabled everywhere.
_INTERMEDIATE_PEM = Path(__file__).with_name("certs") / "SectigoPublicServerAuthenticationCADVR36.pem"


@lru_cache(maxsize=1)
def praz_ca_bundle() -> str:
    """Path to a CA bundle containing certifi's roots plus the PRAZ intermediate."""
    content = Path(certifi.where()).read_text() + "\n" + _INTERMEDIATE_PEM.read_text()
    path = Path(gettempdir()) / "vouch-praz-ca-bundle.pem"
    if not path.exists() or path.read_text() != content:
        # Atomic replace so concurrent workers never read a half-written bundle.
        pending = path.with_suffix(".pem.tmp")
        pending.write_text(content)
        os.replace(pending, path)
    return str(path)


def parse_date(value: str):
    value = (value or "").strip()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            continue
    return None


class PrazAdapter(SourceAdapter):
    name = "PRAZ e-GP public bulletin board"

    def __init__(self):
        cfg = current_app.config
        self.base_url = cfg["PRAZ_BULLETIN_URL"]
        self.detail_url = cfg["PRAZ_DETAIL_URL"]
        self.max_pages = int(cfg["PRAZ_MAX_PAGES"])
        self.user_agent = cfg["PRAZ_USER_AGENT"]
        self.delay = 1.0  # polite delay between requests
        # An explicit path overrides the default bundle; the default adds the
        # intermediate PRAZ omits instead of disabling certificate validation.
        configured_ca = cfg.get("PRAZ_CA_BUNDLE")
        self.ca_bundle = (configured_ca if isinstance(configured_ca, str) and configured_ca.strip()
                          else praz_ca_bundle())
        self.curl_fallback = bool(cfg.get("PRAZ_CURL_FALLBACK", True))
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": self.user_agent,
            "Accept": "text/html,application/xhtml+xml",
        })

    def _get(self, url: str, *, attempts: int = 2) -> str:
        last = None
        for i in range(attempts + 1):
            try:
                response = self.session.get(url, timeout=20, allow_redirects=True,
                                            verify=self.ca_bundle)
                if response.status_code == 200:
                    time.sleep(self.delay)
                    return response.text
                last = f"HTTP {response.status_code} from {url}"
            except requests.exceptions.SSLError as exc:
                # Retry with curl using the same CA bundle (intermediate included).
                # Verification stays on — no -k/--insecure fallback.
                last = str(exc)
                if self.curl_fallback and shutil.which("curl"):
                    result = subprocess.run(
                        ["curl", "--fail", "--silent", "--show-error", "--location",
                         "--max-time", "25", "--user-agent", self.user_agent,
                         "--cacert", str(self.ca_bundle), url],
                        capture_output=True, text=True, timeout=30, check=False,
                    )
                    if result.returncode == 0 and result.stdout:
                        time.sleep(self.delay)
                        return result.stdout
                    last = result.stderr.strip() or last
            except requests.RequestException as exc:
                last = str(exc)
            if i < attempts:
                time.sleep(2 ** i)
        raise RuntimeError(last or "Unable to retrieve public page")

    def fetch_listings(self, max_pages: int | None = None) -> list[dict]:
        pages = min(max_pages or self.max_pages, self.max_pages)
        url = self.base_url
        listings: list[dict] = []
        for page in range(1, pages + 1):
            if page > 1:
                url = f"{self.base_url}?url=Indexes%2Findex&page={page}&direction=BulletinBoardLive.id"
            soup = BeautifulSoup(self._get(url), "html.parser")
            rows = soup.select("tr")
            found = 0
            for row in rows:
                link = row.select_one('a[href*="viewLiveTenderDetails"]')
                if not link:
                    continue
                href = link.get("href", "")
                external_id = href.rstrip("/").split("/")[-1]
                cells = {}
                entity_cells = []
                for td in row.select("td[data-label]"):
                    key = td.get("data-label", "").strip()
                    value = td.get_text(" ", strip=True)
                    if key == "Procuring Entity":
                        entity_cells.append(value)
                    elif key and key not in cells:
                        cells[key] = value
                title_key = next((k for k in cells if "Tender Reference Number" in k), None)
                entity_key = "Procuring Entity" if entity_cells else None
                listings.append({
                    "external_id": external_id,
                    "reference": cells.get("Control Number", ""),
                    "title": cells.get(title_key, "") if title_key else "",
                    "supplier_category_code": cells.get("Required Supplier Categories Code", ""),
                    "supplier_category_name": cells.get("Required Supplier Categories Name", ""),
                    "procuring_entity": entity_cells[0] if entity_cells else "",
                    "status": (entity_cells[1].strip() if len(entity_cells) > 1 and entity_cells[1].strip() else "Published"),
                    "publish_date": parse_date(cells.get("Publish Date", "")),
                    "closing_date": parse_date(cells.get("Closing date", "")),
                    "detail_url": urljoin(self.base_url, href),
                })
                found += 1
            if found == 0:
                break
        # de-duplicate across pages
        seen = set()
        unique = []
        for item in listings:
            if item["external_id"] in seen:
                continue
            seen.add(item["external_id"])
            unique.append(item)
        return unique

    @staticmethod
    def _status(cells: dict) -> str:
        # The board repeats "Procuring Entity" as the data-label for the status column.
        values = [v for k, v in cells.items() if k == "Procuring Entity"]
        for v in values[1:]:
            if v.strip():
                return v.strip()
        return "Published"

    def fetch_detail(self, external_id: str) -> dict:
        url = self.detail_url.format(id=external_id)
        soup = BeautifulSoup(self._get(url), "html.parser")
        labels: dict[str, str] = {}
        for label in soup.find_all("label"):
            key = label.get_text(" ", strip=True).rstrip(":").strip()
            if not key:
                continue
            parts: list[str] = []
            node = label.next_sibling
            while node is not None and len(" ".join(parts)) < 500:
                name = getattr(node, "name", None)
                if name == "label":
                    break
                text = node.get_text(" ", strip=True) if hasattr(node, "get_text") else str(node).strip()
                if text:
                    parts.append(text)
                node = node.next_sibling
            if parts:
                labels[key] = " ".join(parts).strip()
        for bold in soup.find_all("b"):
            key = bold.get_text(" ", strip=True).rstrip(":").strip()
            if key in {"Description", "Project Name"}:
                text = bold.next_sibling
                parts = []
                while text is not None and len(" ".join(parts)) < 1200:
                    value = text.get_text(" ", strip=True) if hasattr(text, "get_text") else str(text).strip()
                    if value:
                        parts.append(value)
                    text = text.next_sibling
                labels[key] = " ".join(parts).strip()

        def get(*names):
            for name in names:
                if name in labels and labels[name]:
                    return labels[name]
            return ""

        # Lots and item descriptions strengthen semantic matching.
        body = soup.get_text(" ", strip=True)
        return {
            "external_id": external_id,
            "reference": get("Tender Reference Number"),
            "title": get("Project Name", "Description"),
            "description": get("Description", "Project Name"),
            "scope": get("Description", "Project Name"),
            "procuring_entity": get("Procuring Entity"),
            "supplier_category_name": get("Required Supplier Categories"),
            "location": get("Delivery/Project Location"),
            "procurement_method": get("Procurement Method"),
            "procurement_class": get("Class of Procurement"),
            "funding_source": get("Funding Source"),
            "status": get("Status") or "Published",
            "raw_detail": labels,
            "detail_text": body[:12000],
            "detail_url": url,
        }
