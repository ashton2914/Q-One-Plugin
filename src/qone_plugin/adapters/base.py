"""Base contracts for Q-One-Plugin engineering adapters."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class CapabilityTier(str, Enum):
    """Capability tier classification for engineering adapters."""

    OPENSOURCE = "opensource"
    COMMERCIAL = "commercial"
    COTS = "cots"
    SIMULATION = "simulation"
    ECAD = "ecad"


@dataclass(frozen=True)
class HealthStatus:
    """Uniform health status returned by every EngineeringAdapter."""

    adapter_id: str
    domain: str
    tier: CapabilityTier
    available: bool
    status: str
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Serialize health status to a JSON-safe dictionary."""
        return {
            "adapter_id": self.adapter_id,
            "domain": self.domain,
            "tier": self.tier.value,
            "available": self.available,
            "status": self.status,
            "details": dict(self.details),
        }


class EngineeringAdapter(ABC):
    """Abstract base class for all Q-One-Plugin engineering domain adapters."""

    id: str
    domain: str
    tier: CapabilityTier

    @abstractmethod
    def probe(self) -> dict[str, Any]:
        """Probe local packages, binaries, or bridges required by this adapter."""

    @abstractmethod
    def health(self) -> HealthStatus:
        """Return the current availability and readiness status of this adapter."""

    @abstractmethod
    def register_tools(self, mcp: Any) -> list[str]:
        """Register adapter MCP tools on the given FastMCP server and return tool names."""
