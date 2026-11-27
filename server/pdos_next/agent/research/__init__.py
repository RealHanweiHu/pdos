"""Public research: trusted host ports, isolated reads and verified immutable ledgers."""

from .pdf import ContainerPDFAdapter
from .providers import (
    FallbackSearchAdapter,
    FirecrawlPageReader,
    FirecrawlSearchAdapter,
    TavilySearchAdapter,
)
from .search import SearxSearchAdapter
from .service import ResearchChild, ResearchService
from .tools import ResearchToolHost, research_tools
from .types import (
    FanoutResult,
    LedgerDraft,
    ParameterVersion,
    ParsedDocument,
    ResearchTask,
    SearchHit,
    SearchOptions,
    Snapshot,
)
from .web import HostRateLimiter, HTTPResponse, PinnedHTTPTransport, ResearchError, ResourceLimits

__all__ = [
    "FallbackSearchAdapter",
    "FanoutResult",
    "FirecrawlPageReader",
    "FirecrawlSearchAdapter",
    "ContainerPDFAdapter",
    "HTTPResponse",
    "HostRateLimiter",
    "LedgerDraft",
    "ParameterVersion",
    "ParsedDocument",
    "PinnedHTTPTransport",
    "ResearchChild",
    "ResearchError",
    "ResearchService",
    "ResearchTask",
    "ResearchToolHost",
    "ResourceLimits",
    "SearchHit",
    "SearchOptions",
    "SearxSearchAdapter",
    "Snapshot",
    "TavilySearchAdapter",
    "research_tools",
]
