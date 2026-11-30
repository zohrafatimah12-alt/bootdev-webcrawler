"""Plotly figures as JSON. Every chart describes the research, never invented
company performance. A chart that cannot be drawn says why."""

import json

import pandas as pd
import plotly.graph_objects as go

from bizlens import datasets
from bizlens.research import VERIFICATION, all_statements, verification

# Checked with a colour-vision validator on white; labels and tables back them up.
SERIES = ("#2149d6", "#c8318b", "#b86e00", "#0c9fb5")
INK = "#1d1420"
MUTED = "#6a5f6e"
GRID = "#ece6ed"


def _figure(traces, rows: int, **layout) -> dict:
    figure = go.Figure(traces)
    figure.update_layout(
        template=None, paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        font={"family": "Inter, system-ui, sans-serif", "color": INK, "size": 12},
        margin={"l": 8, "r": 36, "t": 8, "b": 28}, height=max(190, 40 * rows + 60),
        bargap=0.38, barcornerradius=4,
        hoverlabel={"bgcolor": "#1f0f22", "font": {"color": "#ffffff"}}, **layout)
    figure.update_xaxes(gridcolor=GRID, zeroline=False, tickfont={"color": MUTED},
                        fixedrange=True, rangemode="tozero", dtick=None)
    figure.update_yaxes(autorange="reversed", automargin=True, fixedrange=True,
                        ticksuffix="  ", tickfont={"color": INK})
    return json.loads(figure.to_json())


def unavailable(title: str, reason: str) -> dict:
    return {"title": title, "unavailable": reason}


def _bars(title: str, labels: list, values: list, hover: str) -> dict:
    trace = go.Bar(x=values, y=labels, orientation="h", marker={"color": SERIES[0]},
                   text=values, textposition="outside", cliponaxis=False,
                   hovertemplate=hover + "<extra></extra>")
    return {"title": title, "figure": _figure([trace], len(labels)),
            "columns": ["Item", "Count"], "rows": [list(r) for r in zip(labels, values)]}


def verification_status(context: dict) -> dict:
    title = "Statements by verification state"
    found = [verification(c) for c in all_statements(context)]
    if not found:
        return unavailable(title, "There are no saved statements: this company has not "
                                  "been analyzed.")
    keys = [k for k in VERIFICATION if k in found]
    return _bars(title, [VERIFICATION[k].split(" (")[0] for k in keys],
                 [found.count(k) for k in keys], "%{y}: %{x} statement(s)")


def coverage(context: dict) -> dict:
    title = "Report fields with information"
    frame = datasets.coverage(context)
    frame = frame[frame["analyzed"] > 0]
    if frame.empty:
        return unavailable(title, "No report area has been analyzed yet.")
    chart = _bars(title, frame["area"].tolist(), frame["found"].tolist(),
                  "%{y}: %{x} field(s) with information")
    chart["columns"] = ["Area", "With information", "Fields analyzed"]
    chart["rows"] = frame[["area", "found", "analyzed"]].values.tolist()
    return chart


def page_types(pages: list[dict]) -> dict:
    title = "Saved pages by type"
    if not pages:
        return unavailable(title, "No pages are saved for this collection.")
    counts = pd.Series([p["page_type"] for p in pages]).value_counts()
    return _bars(title, [str(i).title() for i in counts.index],
                 [int(v) for v in counts], "%{y}: %{x} page(s)")


def comparison_coverage(contexts: list[dict], labels: list[str]) -> dict:
    title = "Research coverage (not company performance)"
    # An unanalyzed company must not be drawn as zero.
    missing = [label for label, c in zip(labels, contexts) if not c["profile"]]
    if missing:
        return unavailable(
            title, f"Not drawn because {', '.join(missing)} has not been analyzed. An "
                   "empty bar would look like zero, which is not what is known.")
    frames = [datasets.coverage(c) for c in contexts]
    keep = sum(f["analyzed"] for f in frames) > 0
    if not keep.any():
        return unavailable(title, "No report area has been analyzed yet.")
    frames = [f[keep] for f in frames]

    def values(frame, blank):
        return [int(found) if analyzed else blank
                for found, analyzed in zip(frame["found"], frame["analyzed"])]
    traces = [
        go.Bar(name=label, y=frame["area"].tolist(), x=values(frame, None),
               orientation="h", marker={"color": colour}, text=values(frame, ""),
               textposition="outside", cliponaxis=False,
               hovertemplate=f"{label}<br>%{{y}}: %{{x}} field(s)<extra></extra>")
        for label, frame, colour in zip(labels, frames, SERIES)]
    figure = _figure(traces, len(frames[0]) * len(frames), barmode="group", bargroupgap=0.12,
                     showlegend=True,
                     legend={"orientation": "h", "y": 1.14, "x": 0, "font": {"color": INK}})
    areas = frames[0]["area"].tolist()
    columns = [values(f, "Not analyzed yet") for f in frames]
    return {"title": title, "figure": figure, "columns": ["Area", *labels],
            "rows": [[area, *(c[i] for c in columns)] for i, area in enumerate(areas)]}


REVENUE_REASON = (
    "A revenue chart would need verified revenue figures for each stream. BizLens does "
    "not collect or estimate amounts or shares, so the streams are listed with their "
    "evidence instead.")
