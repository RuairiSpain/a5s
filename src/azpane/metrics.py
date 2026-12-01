"""Azure Monitor metrics, shared by plugins."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from .api import (
    Context,
    Panel,
    PanelInput,
    PanelsView,
    Row,
    Split,
    TableView,
    TrendView,
    View,
)

API = "2023-10-01"


@dataclass(frozen=True)
class Range:
    label: str
    days: int
    interval: str


RANGES = (
    Range("Last 24 hours", 1, "PT1H"),
    Range("Last 7 days", 7, "PT6H"),
    Range("Last 30 days", 30, "P1D"),
)

# metric name -> dimension values joined by " / " ("" without a split) -> points, oldest first
Series = dict[str, dict[str, list[float]]]


async def query(
    ctx: Context,
    resource_id: str,
    names: list[str],
    period: Range,
    aggregation: str = "Total",
    split: tuple[str, ...] = (),
    now: datetime | None = None,
) -> Series:
    end = (now or datetime.now(timezone.utc)).replace(second=0, microsecond=0)
    start = end - timedelta(days=period.days)
    stamp = "%Y-%m-%dT%H:%M:%SZ"
    params = {
        "metricnames": ",".join(names),
        "aggregation": aggregation,
        "interval": period.interval,
        "timespan": f"{start.strftime(stamp)}/{end.strftime(stamp)}",
    }
    if split:
        params["$filter"] = " and ".join(f"{name} eq '*'" for name in split)
        params["top"] = "1000"  # the default is only 10 series
    body = await ctx.arm_get(f"{resource_id}/providers/Microsoft.Insights/metrics", API, params)
    return parse(body, aggregation.lower(), split)


def parse(body: dict, field: str, split: tuple[str, ...] = ()) -> Series:
    """Intervals with no data are kept as zero so trends line up."""
    result: Series = {}
    for metric in body.get("value", []):
        by_dimension = result.setdefault(metric["name"]["value"], {})
        for series in metric.get("timeseries", []):
            found = {
                m["name"]["value"].lower(): m.get("value", "")
                for m in series.get("metadatavalues", [])
            }
            label = " / ".join(found.get(name.lower(), "") for name in split)
            by_dimension[label] = [float(point.get(field) or 0) for point in series.get("data", [])]
    return result


def mean(values: list[float]) -> float:
    """Average of the intervals that had traffic."""
    used = [v for v in values if v]
    return sum(used) / len(used) if used else 0.0


# panel title, metric names, aggregation
Group = tuple[str, Sequence[str], str]


def charts(ctx: Context, resource_id: str, groups: Sequence[Group]) -> PanelsView:
    """A time range picker and one trend panel per group of metrics."""

    async def ranges(_: PanelInput) -> View:
        return TableView(["Period"], [Row([r.label], data=r) for r in RANGES])

    def trend(names: Sequence[str], aggregation: str):
        async def load(request: PanelInput) -> View:
            found = await query(ctx, resource_id, list(names), request.selected, aggregation)
            series = [(name, split.get("", [])) for name, split in found.items()]
            note = f"{aggregation} per {request.selected.interval}. Gaps show as zero."
            return TrendView([s for s in series if s[1]], note=note)

        return load

    panels = [
        Panel(f"metric{i}", title, trend(names, aggregation), follows="range")
        for i, (title, names, aggregation) in enumerate(groups)
    ]
    return PanelsView(
        Split([Panel("range", "Period", ranges), Split(panels, direction="column", size=4)])
    )
