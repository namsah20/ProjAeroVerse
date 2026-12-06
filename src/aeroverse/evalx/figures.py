"""Static figures for the report. Every number drawn here is also written to a CSV table."""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.colors import LinearSegmentedColormap

from aeroverse.config import Setup
from aeroverse.evalx.questions import Category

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


def _save(figure: plt.Figure, path: Path) -> Path:
    # No software or date stamp, so the same results give the same bytes.
    figure.savefig(path, dpi=200, bbox_inches="tight", metadata={"Software": None})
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
    figure.supxlabel("Execution accuracy, % of questions", fontsize=9, color=MUTED)
    figure.tight_layout()
    return _save(figure, path)
