"""Base abstract collector interface."""

from __future__ import annotations

from abc import ABC, abstractmethod

from ..models import RawDeal, SourceConfig


class DealCollector(ABC):
    """Base class for all deal source collectors."""

    def __init__(self, source: SourceConfig) -> None:
        self.source = source

    @abstractmethod
    async def fetch(self, client: object) -> list[RawDeal]:
        """Fetch raw candidate deals from this source."""
