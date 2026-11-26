"""Chart builders for the AI agent. A chart is plain JSON that the browser draws as SVG:

    {"type": "bar" | "line" | "histogram" | "pie", "title": ..., "x": [labels], "series": [{"name": ..., "values": [...]}],
     "x_label": ..., "y_label": ..., "x_status": [...]  (optional: per-label status letters P/L/A/V)}

The model only picks the chart *type*; the numbers always come from the database tools, never from the model.
"""
import math
from typing import Optional

# Chart styles each kind of chart supports (anything else raises ChartError).
WORK_CHART_TYPES = ("bar", "line", "histogram", "pie")
DWELL_CHART_TYPES = ("bar", "pie")


# Raised when the model asks for a chart style that is not supported.
class ChartError(ValueError):
    pass


# Normalise/validate the requested chart style ('Bar chart' -> 'bar'). Empty = use the default.
def check_type(chart_type: Optional[str], allowed: tuple[str, ...]) -> Optional[str]:
    if chart_type in (None, ""):
        return None
    value = str(chart_type).strip().lower()
    value = {"histogram chart": "histogram", "bar chart": "bar", "line chart": "line", "pie chart": "pie", "donut": "pie"}.get(value, value)
    if value not in allowed:
        raise ChartError(f"chart_type must be one of: {', '.join(allowed)}")
    return value


def _histogram(values: list[float], width: float = 1.0) -> tuple[list[str], list[int]]:
    """Count values in bins of `width` hours: 0-1h, 1-2h, ..."""
    top = max(values) if values else 0
    n = max(1, math.ceil(top / width + 1e-9))
    counts = [0] * n
    for v in values:
        counts[min(n - 1, int(v // width))] += 1
    labels = [f"{i * width:g}-{(i + 1) * width:g}h" for i in range(n)]
    return labels, counts


def work_chart(summary: dict, chart_type: Optional[str] = None) -> Optional[dict]:
    """Chart for employee_work_summary. Default: bars of hours worked per day next to the shift length."""
    chart_type = check_type(chart_type, WORK_CHART_TYPES) or "bar"
    rows = [r for r in summary["rows"] if r["status"] not in ("off", "upcoming")]
    if not rows:
        return None
    name, span = summary["employee"], f'{summary["from"]} to {summary["to"]}'
    if chart_type == "pie":
        order = [("present", "Present"), ("late", "Late"), ("absent", "Absent"), ("leave", "On leave")]
        pairs = [(label, sum(1 for r in rows if r["status"] == key)) for key, label in order]
        pairs = [p for p in pairs if p[1] > 0]
        return {"type": "pie", "title": f"{name}: attendance days ({span})", "x": [p[0] for p in pairs],
                "series": [{"name": "Days", "values": [p[1] for p in pairs]}]}
    if chart_type == "histogram":
        worked = [r["worked_hours"] for r in rows if r["status"] in ("present", "late")]
        if not worked:
            return None
        labels, counts = _histogram(worked)
        return {"type": "histogram", "title": f"{name}: how many days had how many hours of work ({span})", "x": labels,
                "series": [{"name": "Days", "values": counts}], "x_label": "Hours worked in a day", "y_label": "Number of days"}
    series = [{"name": "Hours worked", "values": [r["worked_hours"] for r in rows]}]
    if summary["shift"]:
        series.append({"name": f'Shift length ({summary["shift"]["name"]}, {summary["shift"]["start"]}-{summary["shift"]["end"]})',
                       "values": [r["planned_hours"] for r in rows]})
    letter = {"present": "P", "late": "L", "absent": "A", "leave": "V"}
    return {"type": chart_type, "title": f"{name}: hours worked per day ({span})", "x": [r["day"] for r in rows], "series": series,
            "x_status": [letter.get(r["status"], "") for r in rows], "x_label": "Day  (P present, L late, A absent, V leave)",
            "y_label": "Hours"}


def dwell_chart(res: dict, name: str, chart_type: Optional[str] = None) -> Optional[dict]:
    """Chart for employee_dwell_time: hours per location as bars (default) or as a pie of shares."""
    chart_type = check_type(chart_type, DWELL_CHART_TYPES) or "bar"
    if not res["locations"]:
        return None
    return {"type": chart_type, "title": f"{name}: hours per location", "x": [x["location"] for x in res["locations"]],
            "series": [{"name": "Hours", "values": [x["hours"] for x in res["locations"]]}], "y_label": "Hours"}


# Simple one-series bar chart used by headcount and team summaries.
def bar_chart(title: str, labels: list[str], values: list[float], series_name: str = "Count", y_label: str = "") -> dict:
    return {"type": "bar", "title": title, "x": labels, "series": [{"name": series_name, "values": values}], "y_label": y_label}
