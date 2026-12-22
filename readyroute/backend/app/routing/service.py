"""RoutingService interface (§7.2). Engines: GraphRoutingService (OSMnx/NetworkX, default) or GraphHopper."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol


@dataclass(frozen=True)
class TrafficContext:
    """Conditions a travel time is computed under."""
    when: datetime                      # local city time
    rain: bool = False
    active_floods: frozenset[str] = frozenset()

    @property
    def bucket(self) -> int:
        return (self.when.hour * 60 + self.when.minute) // 15

    @property
    def day_type(self) -> str:
        return "weekend" if self.when.weekday() >= 5 else "weekday"

    def key(self) -> tuple:
        return (self.bucket, self.day_type, self.rain, self.active_floods, self.when.month, self.when.day)


@dataclass
class Route:
    origin: tuple[float, float]
    dest: tuple[float, float]
    nodes: list[int]
    coords: list[tuple[float, float]]          # (lat, lon) polyline
    length_m: float
    eta_min: float                             # expected (mean) travel time
    eta_p90_min: float                         # 90th percentile travel time
    cum_time_min: list[float] = field(default_factory=list)  # mean time at each coord
    road_names: list[str] = field(default_factory=list)
    flooded_nearby: list[str] = field(default_factory=list)   # active hotspots avoided/penalised on route
    node_coord_idx: list[int] = field(default_factory=list)   # index in coords where each node sits

    def summary(self) -> dict:
        return {"length_km": round(self.length_m / 1000, 2), "eta_min": round(self.eta_min, 1),
                "eta_p90_min": round(self.eta_p90_min, 1), "via": self.road_names[:4]}


class RoutingService(Protocol):
    def route(self, origin: tuple[float, float], dest: tuple[float, float], ctx: TrafficContext) -> Route | None: ...

    def eta_p90(self, origin: tuple[float, float], dest: tuple[float, float], ctx: TrafficContext) -> float | None: ...

    def isochrone(self, origin: tuple[float, float], minutes: list[int], ctx: TrafficContext) -> dict: ...

    def routes_from(self, origin: tuple[float, float], dests: dict[str, tuple[float, float]],
                    ctx: TrafficContext) -> dict[str, Route | None]: ...

    def continue_route(self, old: Route, elapsed_min: float, ctx: TrafficContext) -> Route | None:
        """Re-plan from the next node ahead on `old`, keeping the partly driven edge (for re-routing)."""
        ...


class GraphHopperRoutingService:  # pragma: no cover - documented upgrade path, not used in the prototype
    """Adapter for a self-hosted GraphHopper (custom models + isochrones) on a Mumbai OSM extract.

    Not wired up in the prototype: the India extract (~1 GB) + import is heavy for a laptop demo.
    Implement route() via POST /route with a custom_model carrying time-of-day speed factors and
    `areas` for active flood polygons; isochrone() via GET /isochrone?time_limit=...; eta_p90() by
    applying the same lognormal aggregation used in GraphRoutingService to the returned path details.
    """

    def __init__(self, base_url: str):
        self.base_url = base_url

    def route(self, origin, dest, ctx):
        raise NotImplementedError

    def eta_p90(self, origin, dest, ctx):
        raise NotImplementedError

    def isochrone(self, origin, minutes, ctx):
        raise NotImplementedError

    def routes_from(self, origin, dests, ctx):
        raise NotImplementedError

    def continue_route(self, old, elapsed_min, ctx):
        raise NotImplementedError
