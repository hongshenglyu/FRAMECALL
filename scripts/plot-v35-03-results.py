#!/usr/bin/env python3
"""Plot archived FRAMECALL formal results; never run inference or alter scoring."""
import argparse
import csv
import hashlib
import math
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager

ROOT = Path(__file__).resolve().parents[1]
METHODS = [
    ("distance-baseline", "距离基线"),
    ("combined", "组合 A"),
    ("without-closing-speed", "去接近速度"),
    ("without-relative-velocity-change", "去相对速度变化"),
    ("V1", "V1 可选精选"),
]
COLORS = ["#778899", "#CC5C37", "#778899", "#778899", "#228B82"]
Y = [0, 1, 2, 3, 4.8]


def load_metrics(path):
    rows = []
    with path.open(encoding="utf-8-sig", newline="") as handle:
        for raw in csv.DictReader(handle):
            row = {k: v if k in ("scope", "method") else float(v) for k, v in raw.items()}
            rows.append(row)
    if len(rows) != 15 or len({(r["scope"], r["method"]) for r in rows}) != 15:
        raise ValueError("Expected fifteen distinct archived method/scope rows.")
    for row in rows:
        calculated = {
            "precision": row["tp"] / (row["tp"] + row["fp"]),
            "recall": row["tp"] / (row["tp"] + row["fn"]),
            "f1": 2 * row["tp"] / (2 * row["tp"] + row["fp"] + row["fn"]),
            "completeOfPositive": row["complete"] / row["positive"],
            "watchShare": row["unionMs"] / row["eligibleMs"],
        }
        for key, expected in calculated.items():
            if not math.isclose(row[key], expected, rel_tol=1e-10, abs_tol=1e-12):
                raise ValueError(f"Inconsistent archived value: {row['scope']}/{row['method']}/{key}")
    micro = {r["method"]: r for r in rows if r["scope"] == "TEST_MICRO"}
    for method, _ in METHODS:
        if micro[method]["positive"] != 171:
            raise ValueError("This figure is defined for the frozen 171-positive two-match test.")
        parts = [r for r in rows if r["method"] == method and r["scope"] != "TEST_MICRO"]
        for key in ("tp", "fp", "fn", "complete", "unionMs", "eligibleMs"):
            if not math.isclose(micro[method][key], sum(r[key] for r in parts),
                                rel_tol=1e-10, abs_tol=1e-6):
                raise ValueError(f"Inconsistent micro aggregate: {method}/{key}")
    return micro


def set_style():
    installed = {f.name for f in font_manager.fontManager.ttflist}
    preferred = ["Noto Sans CJK SC", "Noto Sans CJK JP", "Microsoft YaHei",
                 "SimHei", "PingFang SC"]
    chinese = [name for name in preferred if name in installed]
    if not chinese:
        raise RuntimeError("Install a Chinese font: Noto Sans CJK SC or Microsoft YaHei.")
    plt.rcParams.update({
        "font.family": chinese + ["DejaVu Sans"],
        "font.size": 10.5,
        "axes.unicode_minus": False,
        "svg.fonttype": "none",
        "svg.hashsalt": "FRAMECALL-v35-03-frozen-results",
        "figure.facecolor": "white",
        "axes.facecolor": "white",
        "text.color": "#25394D",
        "axes.labelcolor": "#25394D",
        "xtick.color": "#516274",
        "ytick.color": "#25394D",
    })


def panel(ax, values, title, maximum, labels=False):
    ax.barh(Y, values, height=.60, color=COLORS)
    ax.set_xlim(0, maximum)
    ax.set_ylim(5.5, -.8)
    ax.set_yticks(Y, [label for _, label in METHODS])
    ax.tick_params(axis="y", length=0, labelleft=labels, pad=12)
    ax.set_title(title, loc="left", fontsize=12.5, fontweight="bold", pad=14)
    ax.set_xlabel("%", loc="right", labelpad=1)
    ax.xaxis.grid(True, color="#E4E9EE", linewidth=.7)
    ax.set_axisbelow(True)
    ax.axhline(3.85, color="#A7B3C1", linewidth=.8, linestyle=(0, (4, 4)))
    for spine in ("top", "right", "left"):
        ax.spines[spine].set_visible(False)
    ax.spines["bottom"].set_color("#B8C4CF")
    for y, value in zip(Y, values):
        inside = value > maximum * .85
        ax.text(value - maximum*.025 if inside else value + maximum*.025, y,
                f"{value:.3f}%", va="center", ha="right" if inside else "left",
                fontsize=10, color="white" if inside else "#25394D")


def save(fig, directory, name, preview):
    target = directory / f"{name}.svg"
    fig.savefig(target, format="svg", metadata={"Date": None, "Creator": "FRAMECALL"})
    if preview:
        fig.savefig(directory / f"{name}.png", dpi=170)
    plt.close(fig)
    print(target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", type=Path, default=ROOT / "docs/experiments/V3.5-03-test-metrics.csv")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "docs/experiments/figures")
    parser.add_argument("--preview", action="store_true", help="Also create PNG preview copies.")
    args = parser.parse_args()
    data = load_metrics(args.csv)
    set_style()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    source_sha = hashlib.sha256(args.csv.read_bytes()).hexdigest()
    print(f"CSV SHA256: {source_sha}; 15 archived rows verified.")

    fig, axes = plt.subplots(1, 3, figsize=(13.8, 5.5), sharey=True)
    fig.subplots_adjust(left=.20, right=.975, top=.78, bottom=.21, wspace=.26)
    for index, (key, title, maximum) in enumerate([
        ("precision", "查准率 Precision", 9),
        ("recall", "查全率 Recall", 100),
        ("f1", "F1", 9),
    ]):
        panel(axes[index], [100*data[m][key] for m, _ in METHODS], title, maximum, index == 0)
    fig.text(.035, .945, "两场独立测试：事件级评价", fontsize=19, fontweight="bold")
    fig.text(.035, .885, "0E06 + 3299 · 171 次可见接触 · 保守主结果 · 逐场匹配后合并微平均", fontsize=11)
    fig.text(.035, .12, "虚线下方为 V1 可选精选，单列解释；各面板横轴范围不同，条形长度不能跨指标比较。", fontsize=10)
    fig.text(.035, .065, "数据：V3.5-03-test-metrics.csv / TEST_MICRO。指标评价接触候选定位，未评价自动犯规判罚。", fontsize=9, color="#647487")
    save(fig, args.output_dir, "v35-03-test-event-metrics", args.preview)

    fig, axes = plt.subplots(1, 2, figsize=(13.8, 5.5), sharey=True)
    fig.subplots_adjust(left=.20, right=.975, top=.78, bottom=.21, wspace=.22)
    panel(axes[0], [100*data[m]["completeOfPositive"] for m, _ in METHODS],
          "完整单窗覆盖率（全部 171 个正例为分母）", 100, True)
    panel(axes[1], [100*data[m]["watchShare"] for m, _ in METHODS],
          "去重媒体观看占比（有效区间内窗口并集）", 100)
    fig.text(.035, .945, "两场独立测试：片段完整性与观看素材", fontsize=19, fontweight="bold")
    fig.text(.035, .885, "0E06 + 3299 · 有效录像 8,864.205 秒 · 关联窗口覆盖完整争抢才计完整", fontsize=11)
    fig.text(.035, .12, "完整覆盖数：距离 49、A 52、去接近 47、去相对变化 51、V1 2；V1 事件召回率仅 7.018%。", fontsize=10)
    fig.text(.035, .065, "观看占比衡量素材长度，不等于实际操作人时；本图不纳入五分钟速览或交付后新增时段筛选。", fontsize=9, color="#647487")
    save(fig, args.output_dir, "v35-03-test-review-burden", args.preview)


if __name__ == "__main__":
    main()

