"""Static figures for the report. Every number drawn here is also written to a CSV table."""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.colors import LinearSegmentedColormap
from matplotlib.patches import FancyBboxPatch, Rectangle

from aeroverse.config import Setup
from aeroverse.evalx.questions import Category
from aeroverse.layer.review import FixCategory

INK = "#191919"
MUTED = "#666666"
GRID = "#e7e7e7"
AXIS = "#c2c2c2"
# One colour and marker per model, in configured order, so identity never rests on colour alone.
SERIES = (("#257de0", "o"), ("#f47230", "s"), ("#00b894", "D"))
BLUES = LinearSegmentedColormap.from_list("blues", ["#cce3fd", "#338ced", "#0e3d7e"])

LABELS = {
    Setup.A.value: "A  bare schema",
    Setup.B.value: "B  column notes",
    Setup.C.value: "C  curated layer",
    Setup.D_RAW.value: "D  AI-drafted layer",
    Setup.D_REVIEWED.value: "D  drafted, reviewed",
    Setup.E.value: "E  strong prompt",
    Setup.F.value: "F  layer as prose",
}
CATEGORIES = tuple(category.value for category in Category)


def _style(axes: plt.Axes) -> None:
    for side in ("top", "right", "left"):
        axes.spines[side].set_visible(False)
    axes.spines["bottom"].set_color(AXIS)
    axes.tick_params(colors=MUTED, length=0)
    axes.grid(axis="x", color=GRID, linewidth=0.8)
    axes.set_axisbelow(True)


def _save(figure: plt.Figure, path: Path, dpi: int = 200) -> Path:
    # No software or date stamp, so the same results give the same bytes.
    path.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(path, dpi=dpi, bbox_inches="tight", metadata={"Software": None})
    plt.close(figure)
    return path


def _intervals(
    table: pd.DataFrame,
    key: str,
    value: str,
    rows: list[str],
    models: tuple[str, ...],
    axes: plt.Axes,
) -> None:
    """Dots with confidence intervals, one line per row and model."""
    present = [m for m in models if (table.model == m).any()]
    step = 0.3
    for index, model in enumerate(present):
        colour, marker = SERIES[index % len(SERIES)]
        data = table[table.model == model].set_index(key).reindex(rows).dropna(subset=[value])
        offset = (index - (len(present) - 1) / 2) * step
        y = np.array([rows.index(name) for name in data.index]) + offset
        x = data[value].to_numpy() * 100
        low, high = data["ci_low"].to_numpy() * 100, data["ci_high"].to_numpy() * 100
        axes.hlines(y, low, high, color=colour, linewidth=2, capstyle="round")
        axes.plot(
            x,
            y,
            marker,
            color=colour,
            markersize=8,
            markeredgecolor="white",
            markeredgewidth=1.2,
            linestyle="none",
            label=model,
        )
        if index == 0:  # selective labels: the primary model only
            for xi, yi, right in zip(x, y, high, strict=True):
                axes.annotate(
                    f"{xi:.0f}",
                    (right, yi),
                    xytext=(5, 0),
                    textcoords="offset points",
                    va="center",
                    fontsize=8,
                    color=INK,
                )
    axes.set_ylim(len(rows) - 0.4, -0.6)
    if len(present) > 1:
        axes.legend(
            loc="lower left",
            bbox_to_anchor=(0, 1.0),
            ncols=len(present),
            frameon=False,
            fontsize=8,
            labelcolor=MUTED,
        )


def accuracy_figure(accuracy: pd.DataFrame, models: tuple[str, ...], path: Path) -> Path:
    rows = [s.value for s in Setup if s.value in set(accuracy.setup)]
    figure, axes = plt.subplots(figsize=(6.4, 0.45 * len(rows) + 1.1))
    _style(axes)
    _intervals(accuracy, "setup", "execution_accuracy", rows, models, axes)
    axes.set_yticks(range(len(rows)), [LABELS[row] for row in rows], color=INK, fontsize=9)
    axes.set_xlim(0, 108)
    axes.set_xticks(range(0, 101, 20))
    axes.set_xlabel("Execution accuracy, % (95% bootstrap interval over questions)", color=MUTED)
    return _save(figure, path)


def comparison_figure(comparisons: pd.DataFrame, models: tuple[str, ...], path: Path) -> Path:
    table = comparisons.assign(row=comparisons.comparison + "  (" + comparisons.hypothesis + ")")
    rows = list(dict.fromkeys(table.row))
    figure, axes = plt.subplots(figsize=(6.4, 0.45 * len(rows) + 1.1))
    _style(axes)
    axes.axvline(0, color=AXIS, linewidth=1)
    _intervals(table, "row", "difference", rows, models, axes)
    axes.set_yticks(range(len(rows)), rows, color=INK, fontsize=9)
    axes.set_xlabel("Paired difference in execution accuracy, percentage points", color=MUTED)
    axes.margins(x=0.1)
    return _save(figure, path)


def category_figure(
    categories: pd.DataFrame,
    models: tuple[str, ...],
    path: Path,
    key: str = "category",
    order: tuple[str, ...] = CATEGORIES,
    *,
    dpi: int = 200,
    note: str = "",
) -> Path:
    """Setup by question category (or another grouping), one panel per model."""
    present = [m for m in models if (categories.model == m).any()]
    rows = [s.value for s in Setup if s.value in set(categories.setup)]
    columns = [c for c in order if c in set(categories[key])]
    figure, panels = plt.subplots(
        1,
        len(present),
        figsize=(max(4.6, 1.1 * len(columns)) * len(present), 0.42 * len(rows) + 1.3),
        squeeze=False,
        sharey=True,
    )
    for axes, model in zip(panels[0], present, strict=True):
        data = categories[categories.model == model]
        grid = data.pivot(index="setup", columns=key, values="execution_accuracy")
        grid = grid.reindex(index=rows, columns=columns).to_numpy() * 100
        counts = data.groupby(key)["questions"].max()
        axes.pcolormesh(
            np.ma.masked_invalid(grid), cmap=BLUES, vmin=0, vmax=100, edgecolors="white", lw=2
        )
        for (row, column), value in np.ndenumerate(grid):
            if not np.isnan(value):
                axes.text(
                    column + 0.5,
                    row + 0.5,
                    f"{value:.0f}",
                    ha="center",
                    va="center",
                    fontsize=9,
                    color="white" if value > 40 else INK,
                )
        axes.set_title(model, fontsize=9, color=INK, loc="left")
        axes.set_xticks(
            np.arange(len(columns)) + 0.5,
            [f"{c.replace('_', ' ')}\n(n={counts[c]})" for c in columns],
            fontsize=8,
        )
        axes.set_yticks(np.arange(len(rows)) + 0.5, [LABELS[r] for r in rows], fontsize=9)
        axes.tick_params(length=0, colors=INK)
        for spine in axes.spines.values():
            spine.set_visible(False)
    panels[0][0].invert_yaxis()
    caption = "Execution accuracy, % of questions"
    figure.supxlabel(f"{caption}\n{note}" if note else caption, fontsize=9, color=MUTED)
    figure.tight_layout()
    return _save(figure, path, dpi)


def table_figure(
    header: list[str], rows: list[list[str]], footnote: str, path: Path, dpi: int
) -> Path:
    """A plain table as an image, for slides. The first column holds the row names."""
    widths = [2.0] + [2.2 if index % 2 == 0 else 0.9 for index in range(len(header) - 1)]
    edges = np.concatenate([[0], np.cumsum(widths)])
    height = 0.36 * len(rows) + 1.25
    figure, axes = plt.subplots(figsize=(edges[-1], height))
    axes.set_xlim(0, edges[-1])
    axes.set_ylim(len(rows) + 0.9, -1.7)
    axes.axis("off")

    def write(column: int, y: float, text: str, **style: object) -> None:
        left = column == 0
        x = edges[column] + 0.08 if left else (edges[column] + edges[column + 1]) / 2
        axes.text(x, y, text, ha="left" if left else "center", va="center", **style)

    for column, text in enumerate(header):
        write(column, -0.95, text, fontsize=8.5, color=INK, fontweight="bold")
    axes.hlines(-0.25, 0, edges[-1], color=INK, linewidth=1)
    for index, row in enumerate(rows):
        if index % 2:
            axes.axhspan(index - 0.25, index + 0.75, color="#f4f4f4", linewidth=0)
        for column, text in enumerate(row):
            write(column, index + 0.25, text, fontsize=9.5, color=INK)
    axes.hlines(len(rows) - 0.25, 0, edges[-1], color=INK, linewidth=1)
    axes.text(0.08, len(rows) + 0.35, footnote, ha="left", va="center", fontsize=7.5, color=MUTED)
    return _save(figure, path, dpi)


def review_figure(reviews: list, path: Path, dpi: int) -> Path:
    """Fixes by category, one panel per review, with the totals in the title."""
    names = [category.value for category in FixCategory]
    figure, panels = plt.subplots(
        len(reviews), 1, figsize=(6.4, 2.3 * len(reviews)), squeeze=False, sharex=True
    )
    most = max(max(review.fixes.values()) for review in reviews)
    for axes, review in zip(panels[:, 0], reviews, strict=True):
        counts = [review.fixes.get(name, 0) for name in names]
        _style(axes)
        axes.grid(visible=False)
        axes.barh(range(len(names)), counts, height=0.62, color=SERIES[0][0])
        for position, count in enumerate(counts):
            axes.annotate(
                str(count),
                (count, position),
                xytext=(5, 0),
                textcoords="offset points",
                va="center",
                fontsize=9,
                color=INK,
            )
        axes.set_yticks(range(len(names)), names, color=INK, fontsize=9)
        axes.set_ylim(len(names) - 0.5, -0.5)
        axes.set_xlim(0, most * 1.15)
        axes.set_xticks([])
        axes.spines["bottom"].set_visible(False)
        minutes = (
            "minutes not recorded" if review.minutes is None else f"{review.minutes:g} minutes"
        )
        title = f"{review.title}: {review.total} fixes, {minutes}"
        if review.categories_assigned_later:
            title += "\ncategories assigned after the review"
        axes.set_title(title, fontsize=9, color=INK, loc="left")
    figure.tight_layout()
    return _save(figure, path, dpi)


# Boxes of the architecture diagram: name -> (centre x, centre y, width, height, text).
_BOXES = {
    "raw": (11, 63, 16, 7, "BTS files\npinned checksums"),
    "ingest": (31, 63, 16, 7, "Ingest and\nquality contracts"),
    "parquet": (51, 63, 16, 7, "Parquet by\nyear and month"),
    "dbt": (71, 63, 16, 7, "dbt star\nschema"),
    "marts": (90, 63, 14, 7, "DuckDB\nmarts"),
    "curated": (17, 45.5, 20, 7, "Curated layer\n(C; as prose in F)"),
    "draft": (42, 45.5, 20, 7, "AI-drafted layer\n(D-raw)"),
    "reviewed": (67, 45.5, 20, 7, "Reviewed draft\n(D-reviewed)"),
    "question": (8, 27, 12, 9, "Question"),
    "builder": (24, 27, 14, 9, "Context\nbuilder\n(one per setup)"),
    "model": (41, 27, 14, 9, "Model\ntemperature 0\nJSON, cached"),
    "validator": (57.5, 27, 13, 9, "SQL\nvalidator"),
    "executor": (74, 27, 14, 9, "DuckDB\nexecutor\ntimeout, row limit"),
    "answer": (91, 27, 14, 9, "Answer: rows,\nSQL, reading"),
    "questions": (13, 8.5, 20, 7, "Frozen questions\nand reference SQL"),
    "harness": (40, 8.5, 20, 7, "Evaluation\nharness"),
    "statistics": (66, 8.5, 20, 7, "Bootstrap, McNemar,\nHolm"),
    "results": (90, 8.5, 16, 7, "Results, tables,\nfigures"),
}
# Zones: bottom, top, height of the title, title. Titles sit where no arrow crosses them.
_ZONES = (
    (55.5, 72.5, 70.8, "1  Build the data (once per data load)"),
    (37.5, 54.5, 52.8, "2  Meaning, kept in Git as YAML (A, B and E use no layer)"),
    (15.5, 36.5, 34.8, "3  Answer a question"),
    (0.0, 14.5, 2.2, "4  Test it (outside the pipeline)"),
)
_FLOWS = (
    ("raw", "ingest"),
    ("ingest", "parquet"),
    ("parquet", "dbt"),
    ("dbt", "marts"),
    ("draft", "reviewed"),
    ("question", "builder"),
    ("builder", "model"),
    ("model", "validator"),
    ("validator", "executor"),
    ("executor", "answer"),
    ("questions", "harness"),
    ("harness", "statistics"),
    ("statistics", "results"),
)


def architecture_figure(path: Path, dpi: int) -> Path:
    """The four zones and what flows between them."""
    figure, axes = plt.subplots(figsize=(10, 7.3))
    axes.set_xlim(-1, 101)
    axes.set_ylim(-1, 74)
    axes.axis("off")
    for bottom, top, height, title in _ZONES:
        axes.add_patch(Rectangle((-0.5, bottom), 101, top - bottom, color="#f4f4f4", linewidth=0))
        axes.text(0.8, height, title, fontsize=9.5, color=INK, fontweight="bold", va="center")
    axes.text(0.8, 32.9, "the same steps in every setup", fontsize=7.5, color=MUTED, va="center")
    for x, y, width, height, text in _BOXES.values():
        axes.add_patch(
            FancyBboxPatch(
                (x - width / 2, y - height / 2),
                width,
                height,
                boxstyle="round,pad=0,rounding_size=1",
                facecolor="white",
                edgecolor=SERIES[0][0],
                linewidth=1.3,
            )
        )
        axes.text(x, y, text, ha="center", va="center", fontsize=8, color=INK)

    def arrow(
        start: tuple, end: tuple, label: str = "", at: tuple = (0, 0), **style: object
    ) -> None:
        axes.annotate(
            "",
            xy=end,
            xytext=start,
            arrowprops={"arrowstyle": "->", "color": MUTED, "linewidth": 1.1, **style},
        )
        if label:
            axes.text(*at, label, fontsize=7.5, color=MUTED, ha="center", va="center")

    for first, second in _FLOWS:
        x1, y1, width1, _, _ = _BOXES[first]
        x2, _, width2, _, _ = _BOXES[second]
        arrow((x1 + width1 / 2, y1), (x2 - width2 / 2, y1))
    # The layers feed the context builder; the marts feed the executor.
    for x in (17, 42, 67):
        axes.plot([x, x], [42, 39.8], color=MUTED, linewidth=1.1)
    axes.plot([17, 67], [39.8, 39.8], color=MUTED, linewidth=1.1)
    arrow((24, 39.8), (24, 31.5), "layer", (27, 34.5))
    arrow((87, 59.5), (76, 31.5), "tables", (86.5, 45))
    arrow(
        (57.5, 22.5),
        (41, 22.5),
        "one retry with the error",
        (49, 18),
        connectionstyle="arc3,rad=-0.35",
    )
    arrow((33, 12), (9, 22.5), "asks", (23.5, 18.2))
    arrow((89, 22.5), (47, 12), "scores", (75, 17.2))
    return _save(figure, path, dpi)
