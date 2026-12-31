"""Results of parsing one public page or feed."""

from dataclasses import dataclass, field


@dataclass
class Page:
    items: list = field(default_factory=list)
    links: list = field(default_factory=list)
    candidates: list = field(default_factory=list)
    indexed: bool = False
    quiet: bool = False
    evidence: str = ""
    checks: list = field(default_factory=list)
    priority_links: list = field(default_factory=list)
    cancelled_events: set = field(default_factory=set)
    event_summary: tuple | None = None
