"""HarborPractice Q4 2026 Executive Margin Diagnostic & Pricing Scenarios.

Reads directly from data/harborpractice.duckdb's two executive marts:
  - main.mart_gross_profit_variance (Panel A: Q4 2026 GP Variance Waterfall)
  - main.mart_pricing_scenarios     (Panel B: Pricing & COGS Scenario Comparison)

Usage:
  Export static PNG + print DuckDB verification numbers:
      uv run python app.py --export

  Launch interactive local Streamlit dashboard:
      uv run streamlit run app.py
"""

from __future__ import annotations

import argparse
from pathlib import Path

import duckdb
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import FuncFormatter


REPO_ROOT = Path(__file__).resolve().parent
DB_PATH = REPO_ROOT / "data" / "harborpractice.duckdb"
DEFAULT_OUTPUT_PATH = REPO_ROOT / "docs" / "executive_summary.png"

SCENARIO_ORDER = [
    "baseline_q4",
    "growth_tier_price_increase",
    "cap_promo_discounts",
    "combined_price_plus_ach_shift",
]

SCENARIO_SHORT_LABELS = {
    "baseline_q4": "Q4 Baseline\n(No Action)",
    "growth_tier_price_increase": "Growth Tier\n+10% List Price",
    "cap_promo_discounts": "Cap Promo\nDiscounts (15%)",
    "combined_price_plus_ach_shift": "Combined:\nPrice + Cap + ACH",
}


def load_mart_data(db_path: Path = DB_PATH) -> tuple[dict[str, float], list[dict[str, float | str]]]:
    """Query Q4 2026 GP variance bridge and pricing scenarios from DuckDB."""
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        variance_sql = """
            select
                cast(sum(plan_gross_profit) as double) as plan_gp,
                cast(sum(volume_var) as double) as volume_var,
                cast(sum(mix_var) as double) as mix_var,
                cast(sum(price_var) as double) as price_var,
                cast(sum(cogs_var) as double) as cogs_var,
                cast(sum(actual_gross_profit) as double) as actual_gp,
                cast(sum(total_gp_var) as double) as total_gp_var,
                cast(sum(actual_net_revenue) as double) as actual_net_rev,
                cast(sum(plan_net_revenue) as double) as plan_net_rev
            from main.mart_gross_profit_variance
            where billing_month between date '2026-10-01' and date '2026-12-01'
        """
        v_rows = con.sql(variance_sql).fetchall()
        if not v_rows or v_rows[0][0] is None:
            raise ValueError("No Q4 2026 rows found in main.mart_gross_profit_variance.")
        v_row = v_rows[0]

        variance = {
            "plan_gp": float(v_row[0]),
            "volume_var": float(v_row[1]),
            "mix_var": float(v_row[2]),
            "price_var": float(v_row[3]),
            "cogs_var": float(v_row[4]),
            "actual_gp": float(v_row[5]),
            "total_gp_var": float(v_row[6]),
            "actual_net_rev": float(v_row[7]),
            "plan_net_rev": float(v_row[8]),
        }
        bridge_sum = (
            variance["volume_var"]
            + variance["mix_var"]
            + variance["price_var"]
            + variance["cogs_var"]
        )
        raw_plug = bridge_sum - variance["total_gp_var"]
        variance["plug"] = 0.0 if abs(raw_plug) < 1e-9 else raw_plug
        if abs(variance["plug"]) >= 0.01:
            raise ValueError(
                f"Q4 GP variance bridge failed to close: plug = {variance['plug']:.4f}"
            )

        scenarios_sql = """
            select
                scenario_id,
                scenario_name,
                cast(sum(projected_net_revenue) as double) as projected_net_revenue,
                cast(sum(projected_cogs) as double) as projected_cogs,
                cast(sum(projected_gross_profit) as double) as projected_gross_profit,
                cast(sum(projected_gross_profit) / nullif(sum(projected_net_revenue), 0) as double) as projected_gross_margin_pct,
                cast(sum(gp_delta_vs_baseline) as double) as gp_delta_vs_baseline
            from main.mart_pricing_scenarios
            group by scenario_id, scenario_name
        """
        raw_scenarios = con.sql(scenarios_sql).fetchall()
    finally:
        con.close()

    by_id = {
        row[0]: {
            "scenario_id": row[0],
            "scenario_name": row[1],
            "projected_net_revenue": float(row[2]),
            "projected_cogs": float(row[3]),
            "projected_gross_profit": float(row[4]),
            "projected_gross_margin_pct": float(row[5]),
            "gp_delta_vs_baseline": float(row[6]),
        }
        for row in raw_scenarios
    }
    scenarios = [by_id[sid] for sid in SCENARIO_ORDER if sid in by_id]
    return variance, scenarios


def format_k_dollars(value: float, signed: bool = False) -> str:
    """Format dollar values in thousands (e.g., $1,075.2K or -$400.3K)."""
    scaled = value / 1000.0
    if signed:
        sign = "+" if scaled >= 0 else "-"
        return f"{sign}${abs(scaled):,.1f}K"
    return f"${scaled:,.1f}K"


def build_executive_figure(
    variance: dict[str, float],
    scenarios: list[dict[str, float | str]],
) -> plt.Figure:
    """Build the two-panel executive summary figure."""
    plt.rcParams.update(
        {
            "font.family": "DejaVu Sans",
            "axes.edgecolor": "#CBD5E1",
            "axes.linewidth": 0.8,
        }
    )

    fig, (ax_wf, ax_sc) = plt.subplots(
        1,
        2,
        figsize=(15.5, 6.6),
        gridspec_kw={"width_ratios": [1.05, 1.05], "wspace": 0.28},
        facecolor="white",
    )

    # ------------------------------------------------------------------
    # Panel A: Q4 2026 Gross Profit Variance Waterfall (Actual vs. Plan)
    # ------------------------------------------------------------------
    labels = [
        "Plan GP",
        "Volume",
        "Mix",
        "Price &\nDiscounts",
        "Unit\nCOGS",
        "Actual GP",
    ]
    plan_gp = variance["plan_gp"]
    steps = [
        variance["volume_var"],
        variance["mix_var"],
        variance["price_var"],
        variance["cogs_var"],
    ]
    actual_gp = variance["actual_gp"]

    bottoms = [0.0]
    heights = [plan_gp]
    colors = ["#1E3A5F"]
    running = plan_gp

    for delta in steps:
        if delta >= 0:
            bottoms.append(running)
            heights.append(delta)
            colors.append("#2E8B57")
        else:
            bottoms.append(running + delta)
            heights.append(abs(delta))
            colors.append("#C0392B")
        running += delta

    bottoms.append(0.0)
    heights.append(actual_gp)
    colors.append("#1E3A5F")

    x_pos = list(range(len(labels)))
    bar_width = 0.56
    ax_wf.bar(
        x_pos,
        [h / 1000.0 for h in heights],
        bottom=[b / 1000.0 for b in bottoms],
        width=bar_width,
        color=colors,
        edgecolor="white",
        linewidth=0.8,
        zorder=3,
    )

    # Connector lines showing cumulative running total between bars
    running_levels = [plan_gp]
    curr = plan_gp
    for delta in steps:
        curr += delta
        running_levels.append(curr)

    for idx, level in enumerate(running_levels):
        ax_wf.plot(
            [idx + bar_width / 2.0, idx + 1 - bar_width / 2.0],
            [level / 1000.0, level / 1000.0],
            color="#94A3B8",
            linestyle="--",
            linewidth=0.9,
            zorder=2,
        )

    # Value labels on waterfall bars
    bar_values = [plan_gp, *steps, actual_gp]
    for idx, (val, btm, hgt) in enumerate(zip(bar_values, bottoms, heights)):
        is_total = idx in (0, len(labels) - 1)
        text = format_k_dollars(val, signed=not is_total)
        top_k = (btm + hgt) / 1000.0
        btm_k = btm / 1000.0

        if is_total or val >= 0:
            y_text = top_k + 22
            va = "bottom"
            txt_color = "#0F172A" if is_total else "#1E6B43"
        else:
            y_text = btm_k - 22
            va = "top"
            txt_color = "#991B1B"

        ax_wf.text(
            idx,
            y_text,
            text,
            ha="center",
            va=va,
            fontsize=9.5,
            fontweight="bold",
            color=txt_color,
        )

    ax_wf.set_title(
        "Panel A: Q4 2026 Gross Profit Variance Bridge (vs. Plan)",
        fontsize=12,
        fontweight="bold",
        color="#0F172A",
        pad=14,
        loc="left",
    )
    ax_wf.set_xticks(x_pos)
    ax_wf.set_xticklabels(labels, fontsize=9.5, color="#1E293B")
    ax_wf.set_ylabel("Gross Profit ($ Thousands)", fontsize=10, color="#334155")
    ax_wf.set_ylim(0, 1280)
    ax_wf.yaxis.set_major_formatter(FuncFormatter(lambda y, _: f"${y:,.0f}K"))
    ax_wf.grid(axis="y", linestyle=":", color="#E2E8F0", zorder=0)
    ax_wf.spines["top"].set_visible(False)
    ax_wf.spines["right"].set_visible(False)

    # Reconciliation callout badge
    ax_wf.text(
        0.98,
        0.95,
        f"Total GP Variance: {format_k_dollars(variance['total_gp_var'], signed=True)}\n"
        f"Bridge Plug: ${abs(variance['plug']):.2f}",
        transform=ax_wf.transAxes,
        ha="right",
        va="top",
        fontsize=9,
        color="#1E293B",
        bbox={
            "boxstyle": "round,pad=0.45",
            "facecolor": "#F8FAFC",
            "edgecolor": "#CBD5E1",
            "linewidth": 0.9,
        },
    )

    # ------------------------------------------------------------------
    # Panel B: Q4 2026 Pricing & COGS Scenario Comparison
    # ------------------------------------------------------------------
    sc_x = list(range(len(scenarios)))
    sc_labels = [
        SCENARIO_SHORT_LABELS.get(str(s["scenario_id"]), str(s["scenario_name"]))
        for s in scenarios
    ]
    net_revs_k = [float(s["projected_net_revenue"]) / 1000.0 for s in scenarios]
    gm_pcts = [float(s["projected_gross_margin_pct"]) * 100.0 for s in scenarios]
    gp_deltas = [float(s["gp_delta_vs_baseline"]) for s in scenarios]

    bar_colors = ["#CBD5E1", "#94A3B8", "#94A3B8", "#1E3A5F"]
    bars = ax_sc.bar(
        sc_x,
        net_revs_k,
        width=0.52,
        color=bar_colors,
        edgecolor="white",
        linewidth=0.8,
        label="Projected Net Revenue ($K)",
        zorder=2,
    )

    for idx, (bar, rev_k) in enumerate(zip(bars, net_revs_k)):
        txt_color = "white" if idx == len(scenarios) - 1 else "#1E293B"
        ax_sc.text(
            bar.get_x() + bar.get_width() / 2.0,
            rev_k - 140,
            f"${rev_k:,.1f}K\nNet Rev",
            ha="center",
            va="top",
            fontsize=8.5,
            fontweight="bold",
            color=txt_color,
        )

    ax_sc.set_title(
        "Panel B: Q4 2026 Pricing & COGS Lever Scenarios",
        fontsize=12,
        fontweight="bold",
        color="#0F172A",
        pad=14,
        loc="left",
    )
    ax_sc.set_xticks(sc_x)
    ax_sc.set_xticklabels(sc_labels, fontsize=9, color="#1E293B")
    ax_sc.set_ylabel("Projected Net Revenue ($ Thousands)", fontsize=10, color="#334155")
    ax_sc.set_ylim(0, 3250)
    ax_sc.yaxis.set_major_formatter(FuncFormatter(lambda y, _: f"${y:,.0f}K"))
    ax_sc.grid(axis="y", linestyle=":", color="#E2E8F0", zorder=0)
    ax_sc.spines["top"].set_visible(False)

    # Secondary axis: Gross Margin % line + GP Dollar Delta callouts
    ax_gm = ax_sc.twinx()
    ax_gm.plot(
        sc_x,
        gm_pcts,
        color="#D97706",
        marker="o",
        markersize=8,
        linewidth=2.4,
        label="Projected Gross Margin %",
        zorder=4,
    )
    ax_gm.set_ylabel("Projected Gross Margin (%)", fontsize=10, color="#B45309")
    ax_gm.set_ylim(0, 54)
    ax_gm.yaxis.set_major_formatter(FuncFormatter(lambda y, _: f"{y:.0f}%"))
    ax_gm.spines["top"].set_visible(False)
    ax_gm.spines["right"].set_color("#D97706")
    ax_gm.tick_params(axis="y", colors="#B45309")

    for idx, (gm, delta) in enumerate(zip(gm_pcts, gp_deltas)):
        delta_line = (
            "Baseline ($0.0K)"
            if abs(delta) < 0.01
            else f"{format_k_dollars(delta, signed=True)} GP"
        )
        is_best = idx == len(scenarios) - 1
        ax_gm.text(
            idx,
            gm + 2.1,
            f"{gm:.2f}% GM\n{delta_line}",
            ha="center",
            va="bottom",
            fontsize=8.5,
            fontweight="bold",
            color="#92400E" if not is_best else "#065F46",
            bbox={
                "boxstyle": "round,pad=0.3",
                "facecolor": "#FFFBEB" if not is_best else "#ECFDF5",
                "edgecolor": "#F59E0B" if not is_best else "#10B981",
                "linewidth": 0.9,
            },
            zorder=5,
        )

    # Combined legend for Panel B
    handles_l, labels_l = ax_sc.get_legend_handles_labels()
    handles_r, labels_r = ax_gm.get_legend_handles_labels()
    ax_sc.legend(
        handles_l + handles_r,
        labels_l + labels_r,
        loc="upper left",
        frameon=True,
        facecolor="white",
        edgecolor="#E2E8F0",
        fontsize=8.5,
    )

    fig.suptitle(
        "HarborPractice Q4 2026 Executive Margin Diagnostic & Pricing Scenarios",
        fontsize=14.5,
        fontweight="bold",
        color="#0F172A",
        y=0.98,
    )
    fig.text(
        0.5,
        0.925,
        "Source: data/harborpractice.duckdb (main.mart_gross_profit_variance & main.mart_pricing_scenarios)",
        ha="center",
        fontsize=9.5,
        color="#64748B",
    )

    fig.subplots_adjust(top=0.84, bottom=0.14, left=0.07, right=0.93)
    return fig


def export_static_chart(output_path: Path = DEFAULT_OUTPUT_PATH) -> None:
    """Export the 300-DPI executive PNG and print DuckDB verification numbers."""
    variance, scenarios = load_mart_data()
    output_path.parent.mkdir(parents=True, exist_ok=True)

    fig = build_executive_figure(variance, scenarios)
    fig.savefig(output_path, dpi=300, facecolor="white")
    plt.close(fig)

    print(f"Saved executive chart to: {output_path}")
    print("\n--- Panel A: Q4 2026 GP Variance Bridge (DuckDB Verification) ---")
    print(f"Plan GP:           ${variance['plan_gp']:>12,.2f}")
    print(f"Volume Variance:   ${variance['volume_var']:>+12,.2f}")
    print(f"Mix Variance:      ${variance['mix_var']:>+12,.2f}")
    print(f"Price/Disc Var:    ${variance['price_var']:>+12,.2f}")
    print(f"Unit COGS Var:     ${variance['cogs_var']:>+12,.2f}")
    print(f"Actual GP:         ${variance['actual_gp']:>12,.2f}")
    print(f"Total GP Variance: ${variance['total_gp_var']:>+12,.2f}")
    print(f"Bridge Plug:       ${variance['plug']:>12,.2f}")

    print("\n--- Panel B: Q4 2026 Pricing & COGS Scenarios (DuckDB Verification) ---")
    for s in scenarios:
        print(
            f"{s['scenario_name']:<42} | "
            f"Net Rev: ${float(s['projected_net_revenue']):>11,.2f} | "
            f"GM: {float(s['projected_gross_margin_pct']) * 100:>5.2f}% | "
            f"GP Delta: ${float(s['gp_delta_vs_baseline']):>+10,.2f}"
        )


def run_streamlit_app() -> None:
    """Render the interactive local Streamlit dashboard."""
    import streamlit as st

    st.set_page_config(
        page_title="HarborPractice Q4 2026 Margin Diagnostic",
        layout="wide",
    )
    st.title("HarborPractice Q4 2026 Margin Diagnostic & Pricing Scenarios")
    st.caption(
        "Live read-only view over data/harborpractice.duckdb "
        "(main.mart_gross_profit_variance & main.mart_pricing_scenarios)"
    )

    variance, scenarios = load_mart_data()
    best = scenarios[-1]

    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Q4 Plan Gross Profit", f"${variance['plan_gp']:,.2f}")
    col2.metric(
        "Q4 Actual Gross Profit",
        f"${variance['actual_gp']:,.2f}",
        f"${variance['total_gp_var']:+,.2f} vs. Plan",
    )
    col3.metric("Largest Drag (Unit COGS)", f"${variance['cogs_var']:+,.2f}")
    col4.metric(
        "Combined Lever GP Upside",
        f"${float(best['gp_delta_vs_baseline']):+,.2f}",
        f"{float(best['projected_gross_margin_pct']) * 100:.2f}% Projected GM",
    )

    fig = build_executive_figure(variance, scenarios)
    st.pyplot(fig)
    plt.close(fig)

    st.subheader("Underlying DuckDB Scenario Summary")
    st.dataframe(
        [
            {
                "Scenario": s["scenario_name"],
                "Projected Net Revenue ($)": round(float(s["projected_net_revenue"]), 2),
                "Projected COGS ($)": round(float(s["projected_cogs"]), 2),
                "Projected Gross Profit ($)": round(float(s["projected_gross_profit"]), 2),
                "Projected Gross Margin (%)": round(
                    float(s["projected_gross_margin_pct"]) * 100.0, 2
                ),
                "GP Delta vs. Baseline ($)": round(float(s["gp_delta_vs_baseline"]), 2),
            }
            for s in scenarios
        ],
        use_container_width=True,
        hide_index=True,
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="HarborPractice executive summary chart and Streamlit dashboard."
    )
    parser.add_argument(
        "--export",
        action="store_true",
        help="Export static 300-DPI PNG to docs/executive_summary.png and exit.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT_PATH,
        help="Output path when running with --export.",
    )
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
    if args.export:
        export_static_chart(args.output)
    else:
        run_streamlit_app()
