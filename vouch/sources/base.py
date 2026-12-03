"""Interface for public tender source adapters."""
from __future__ import annotations

from abc import ABC, abstractmethod


class SourceAdapter(ABC):
    name: str = "base"

    @abstractmethod
    def fetch_listings(self, max_pages: int = 1) -> list[dict]:
        """Return public listing records. Never bypass authentication or access controls."""

    @abstractmethod
    def fetch_detail(self, external_id: str) -> dict:
        """Return detail fields for one public listing."""
