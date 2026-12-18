"""Deterministic synthetic data generator for HarborPractice (Jan 2025 - Dec 2026).

Generates 4 raw operational tables into a local DuckDB database (schema: `raw`)
and matching CSV extracts under `data/raw/`:
  1. raw.raw_customers
  2. raw.raw_subscriptions
  3. raw.raw_billing_events
  4. raw.raw_usage_cogs

Planted Q3-Q4 2026 margin shock (4 simultaneous drivers):
  1. Aggressive promo discounting on Growth & Enterprise renewals/signups
  2. Tier mix shift toward Starter + payment rail shift away from ACH into cards
  3. Payment-processor rate hike on card rails starting July 2026
  4. Elevated billing credits and refunds in Q3-Q4 2026

Planted data-quality traps for downstream dbt staging/core models:
  - Inconsistent casing & whitespace in segment, region, and plan_tier
  - Mid-month plan upgrades/downgrades (2 active subscription windows in 1 month)
  - Duplicate webhook rows in raw_billing_events (same billing_event_id, later ingested_at)
  - Negative credit_memo and refund rows (must be netted, never filtered out)
  - Occasional NULL hosting_cogs_usd values in raw_usage_cogs
"""

from __future__ import annotations

import argparse
import calendar
import csv
import random
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional

import duckdb

SEED = 20260701

MONTHS: list[date] = [
    date(year, month, 1)
    for year in (2025, 2026)
    for month in range(1, 13)
]

TIERS = ("Starter", "Growth", "Enterprise")
RAILS = ("ach", "card_standard", "card_amex")
REGIONS = ("Northeast", "Midwest", "South", "West")

TIER_CONFIG = {
    "Starter": {
        "segment": "SMB",
        "list_price": 199.00,
        "base_vol_min": 18000.0,
        "base_vol_max": 32000.0,
        "take_rate": 0.0260,
        "monthly_hosting_cogs": 22.00,
        "avg_ticket": 145.0,
    },
    "Growth": {
        "segment": "Mid-Market",
        "list_price": 599.00,
        "base_vol_min": 55000.0,
        "base_vol_max": 95000.0,
        "take_rate": 0.0245,
        "monthly_hosting_cogs": 55.00,
        "avg_ticket": 185.0,
    },
    "Enterprise": {
        "segment": "Enterprise",
        "list_price": 1499.00,
        "base_vol_min": 150000.0,
        "base_vol_max": 245000.0,
        "take_rate": 0.0230,
        "monthly_hosting_cogs": 140.00,
        "avg_ticket": 230.0,
    },
}

CLINIC_PREFIXES = (
    "Harbor", "Oakridge", "Summit", "Bayside", "Cedar", "Meadow", "Northstar",
    "Riverview", "Beacon", "Crestview", "Lakeside", "Pinehurst", "Westbrook",
    "Parkside", "Clearwater", "Redwood", "Maple", "Coastal", "Highland", "Valley",
)
CLINIC_SUFFIXES = (
    "Dental Group", "Family Clinic", "Health Partners", "Medical Associates",
    "Care Collective", "Pediatrics", "Orthopedics", "Wellness Center",
    "Dermatology", "Physical Therapy", "Primary Care", "Eye Institute",
)


@dataclass
class SubscriptionPeriod:
    subscription_id: str
    customer_id: str
    plan_tier: str
    monthly_list_price: float
    discount_pct: float
    effective_start_date: date
    effective_end_date: Optional[date]


def month_end(d: date) -> date:
    last_day = calendar.monthrange(d.year, d.month)[1]
    return date(d.year, d.month, last_day)


def is_shock_month(m: date) -> bool:
    return m >= date(2026, 7, 1)


def mess_up_text(rng: random.Random, value: str, prob: float = 0.18) -> str:
    """Introduce realistic casing and whitespace inconsistencies."""
    if rng.random() >= prob:
        return value
    style = rng.choice(("lower", "upper", "lead_space", "trail_space", "both_lower"))
    if style == "lower":
        return value.lower()
    if style == "upper":
        return value.upper()
    if style == "lead_space":
        return f"  {value}"
    if style == "trail_space":
        return f"{value}  "
    return f" {value.lower()} "


def sample_discount(rng: random.Random, tier: str, shock: bool) -> float:
    if not shock:
        low, high = {
            "Starter": (0.00, 0.05),
            "Growth": (0.04, 0.10),
            "Enterprise": (0.06, 0.12),
        }[tier]
    else:
        low, high = {
            "Starter": (0.05, 0.10),
            "Growth": (0.22, 0.34),
            "Enterprise": (0.28, 0.42),
        }[tier]
    return round(rng.uniform(low, high), 4)


def build_dataset() -> dict[str, list[dict]]:
    rng = random.Random(SEED)

    raw_customers: list[dict] = []
    raw_subscriptions: list[dict] = []
    raw_billing_events: list[dict] = []
    raw_usage_cogs: list[dict] = []

    # Track clean customer metadata and subscription periods for simulation
    customer_periods: dict[str, list[SubscriptionPeriod]] = {}
    customer_base_vol: dict[str, float] = {}

    sub_counter = 1
    cust_counter = 1

    def next_sub_id() -> str:
        nonlocal sub_counter
        sid = f"SUB-{sub_counter:05d}"
        sub_counter += 1
        return sid

    def add_customer(signup_date: date, initial_tier: str) -> str:
        nonlocal cust_counter
        cid = f"CUST-{cust_counter:04d}"
        cust_counter += 1

        prefix = rng.choice(CLINIC_PREFIXES)
        suffix = rng.choice(CLINIC_SUFFIXES)
        company_name = f"{prefix} {suffix} #{cust_counter - 1:03d}"
        clean_segment = TIER_CONFIG[initial_tier]["segment"]
        clean_region = rng.choice(REGIONS)

        raw_customers.append(
            {
                "customer_id": cid,
                "company_name": company_name,
                "segment": mess_up_text(rng, clean_segment, prob=0.20),
                "region": mess_up_text(rng, clean_region, prob=0.20),
                "signup_date": signup_date,
            }
        )

        cfg = TIER_CONFIG[initial_tier]
        customer_base_vol[cid] = rng.uniform(cfg["base_vol_min"], cfg["base_vol_max"])

        shock = is_shock_month(date(signup_date.year, signup_date.month, 1))
        period = SubscriptionPeriod(
            subscription_id=next_sub_id(),
            customer_id=cid,
            plan_tier=initial_tier,
            monthly_list_price=cfg["list_price"],
            discount_pct=sample_discount(rng, initial_tier, shock=shock),
            effective_start_date=signup_date,
            effective_end_date=None,
        )
        customer_periods[cid] = [period]
        return cid

    # 1. Seed initial cohort active as of Jan 2025 (150 clinics)
    # Tier mix: 55% Starter (82), 30% Growth (45), 15% Enterprise (23)
    initial_tiers = ["Starter"] * 82 + ["Growth"] * 45 + ["Enterprise"] * 23
    rng.shuffle(initial_tiers)
    for tier in initial_tiers:
        days_before = rng.randint(15, 360)
        signup = date(2025, 1, 1) - timedelta(days=days_before)
        add_customer(signup, tier)

    # 2. Monthly new clinic acquisitions across the 24 months (~135 new clinics)
    # Pre-shock (Jan 2025 - Jun 2026): healthy mix (50% Starter, 33% Growth, 17% Enterprise)
    # Shock (Jul 2026 - Dec 2026): stronger volume growth skewed to Starter (72% Starter, 22% Growth, 6% Enterprise)
    for m in MONTHS:
        if not is_shock_month(m):
            new_count = 5
            weights = (0.50, 0.33, 0.17)
        else:
            new_count = 8
            weights = (0.72, 0.22, 0.06)

        for _ in range(new_count):
            tier = rng.choices(TIERS, weights=weights, k=1)[0]
            # Signups land on day 1-5 so they are active in that billing month
            signup = date(m.year, m.month, rng.randint(1, 5))
            add_customer(signup, tier)

    all_customer_ids = list(customer_periods.keys())

    # 3. Plant ~24 mid-month plan changes (upgrades and downgrades)
    # This deliberately creates 2 overlapping subscription rows in the same calendar month.
    switch_candidates = [
        cid for cid in all_customer_ids
        if customer_periods[cid][0].effective_start_date <= date(2025, 9, 1)
    ]
    rng.shuffle(switch_candidates)
    mid_month_switchers = switch_candidates[:24]

    for idx, cid in enumerate(mid_month_switchers):
        orig = customer_periods[cid][0]
        # Pick a switch month between Mar 2025 and Nov 2026
        switch_month = MONTHS[rng.randint(2, 22)]
        switch_day = rng.randint(10, 18)
        end_old = date(switch_month.year, switch_month.month, switch_day)
        start_new = end_old + timedelta(days=1)

        if orig.plan_tier == "Starter":
            new_tier = "Growth"
        elif orig.plan_tier == "Growth":
            new_tier = "Enterprise" if idx % 3 != 0 else "Starter"
        else:
            new_tier = "Growth"

        orig.effective_end_date = end_old
        new_cfg = TIER_CONFIG[new_tier]
        new_period = SubscriptionPeriod(
            subscription_id=next_sub_id(),
            customer_id=cid,
            plan_tier=new_tier,
            monthly_list_price=new_cfg["list_price"],
            discount_pct=sample_discount(rng, new_tier, shock=is_shock_month(switch_month)),
            effective_start_date=start_new,
            effective_end_date=None,
        )
        customer_periods[cid].append(new_period)

        # Scale base volume gently to match new tier
        customer_base_vol[cid] = rng.uniform(new_cfg["base_vol_min"], new_cfg["base_vol_max"])

    # 4. Plant Q3-Q4 2026 aggressive promo renewals on existing Growth & Enterprise clinics
    # Gives existing accounts a new subscription period starting in Jul-Oct 2026 with steep promo discounts.
    promo_candidates = [
        cid for cid in all_customer_ids
        if cid not in mid_month_switchers
        and customer_periods[cid][-1].plan_tier in ("Growth", "Enterprise")
        and customer_periods[cid][-1].effective_start_date < date(2026, 7, 1)
    ]
    rng.shuffle(promo_candidates)
    for cid in promo_candidates[:52]:
        latest = customer_periods[cid][-1]
        renewal_month = rng.choice((date(2026, 7, 1), date(2026, 8, 1), date(2026, 9, 1), date(2026, 10, 1)))
        latest.effective_end_date = renewal_month - timedelta(days=1)
        cfg = TIER_CONFIG[latest.plan_tier]
        customer_periods[cid].append(
            SubscriptionPeriod(
                subscription_id=next_sub_id(),
                customer_id=cid,
                plan_tier=latest.plan_tier,
                monthly_list_price=cfg["list_price"],
                discount_pct=sample_discount(rng, latest.plan_tier, shock=True),
                effective_start_date=renewal_month,
                effective_end_date=None,
            )
        )

    # 5. Plant ~28 churns (mostly Starter/Growth) so active clinics end near ~250 in Dec 2026
    churn_candidates = [
        cid for cid in all_customer_ids
        if cid not in mid_month_switchers
        and customer_periods[cid][-1].effective_start_date <= date(2025, 10, 1)
        and customer_periods[cid][-1].plan_tier != "Enterprise"
    ]
    rng.shuffle(churn_candidates)
    for cid in churn_candidates[:28]:
        latest = customer_periods[cid][-1]
        churn_month = MONTHS[rng.randint(6, 21)]
        if churn_month > latest.effective_start_date:
            latest.effective_end_date = month_end(churn_month)

    # Emit raw_subscriptions (with realistic casing/whitespace noise on plan_tier)
    for cid in all_customer_ids:
        for p in customer_periods[cid]:
            raw_subscriptions.append(
                {
                    "subscription_id": p.subscription_id,
                    "customer_id": p.customer_id,
                    "plan_tier": mess_up_text(rng, p.plan_tier, prob=0.08),
                    "monthly_list_price": p.monthly_list_price,
                    "discount_pct": p.discount_pct,
                    "effective_start_date": p.effective_start_date,
                    "effective_end_date": p.effective_end_date,
                }
            )

    # 6. Simulate monthly usage/COGS and billing events across all 24 months
    bev_counter = 1
    usg_counter = 1
    tier_month_active_counts: dict[tuple[date, str], int] = {
        (m, t): 0 for m in MONTHS for t in TIERS
    }

    for m_idx, m in enumerate(MONTHS):
        m_end = month_end(m)
        shock = is_shock_month(m)

        # Gentle organic payment-volume growth over time (+0.6% per month) + mild seasonality
        seasonality = 1.0 + 0.04 * (1 if m.month in (3, 6, 9, 11, 12) else -0.5 if m.month in (1, 2) else 0.0)
        growth_factor = (1.006 ** m_idx) * seasonality

        # Payment rail mix & processor COGS rates
        if not shock:
            rail_shares = {"ach": 0.45, "card_standard": 0.43, "card_amex": 0.12}
            rail_cogs_rates = {"ach": 0.0035, "card_standard": 0.0175, "card_amex": 0.0255}
        else:
            # Progressive deterioration across Q3-Q4 2026
            shock_step = (m.month - 6) / 6.0  # 0.167 in Jul -> 1.0 in Dec
            ach_share = 0.30 - 0.08 * shock_step       # 0.287 -> 0.22
            amex_share = 0.19 + 0.06 * shock_step      # 0.200 -> 0.25
            std_share = 1.0 - ach_share - amex_share   # 0.513 -> 0.53
            rail_shares = {"ach": ach_share, "card_standard": std_share, "card_amex": amex_share}
            rail_cogs_rates = {"ach": 0.0035, "card_standard": 0.0205, "card_amex": 0.0295}

        for cid in all_customer_ids:
            # Resolve month-end active subscription (matches fct_customer_monthly_pnl rule)
            active_in_month = [
                p for p in customer_periods[cid]
                if p.effective_start_date <= m_end
                and (p.effective_end_date is None or p.effective_end_date >= m)
            ]
            if not active_in_month:
                continue

            # Month-end active period is the one with the latest effective_start_date
            active_period = max(active_in_month, key=lambda p: p.effective_start_date)
            tier = active_period.plan_tier
            cfg = TIER_CONFIG[tier]
            tier_month_active_counts[(m, tier)] += 1

            # --- Usage & COGS (3 rows per active customer-month: ach, card_standard, card_amex) ---
            monthly_vol = customer_base_vol[cid] * growth_factor * rng.uniform(0.92, 1.08)

            # Jitter rail shares slightly per clinic while preserving sum = 1.0
            raw_weights = {
                r: max(0.05, rail_shares[r] * rng.uniform(0.85, 1.15))
                for r in RAILS
            }
            w_sum = sum(raw_weights.values())
            norm_weights = {r: raw_weights[r] / w_sum for r in RAILS}

            hosting_per_rail = round(cfg["monthly_hosting_cogs"] / len(RAILS), 2)
            total_month_vol = 0.0

            for rail in RAILS:
                rail_vol = round(monthly_vol * norm_weights[rail], 2)
                total_month_vol += rail_vol
                txn_count = max(1, int(round(rail_vol / cfg["avg_ticket"])))
                proc_cogs = round(rail_vol * rail_cogs_rates[rail], 2)

                # Plant ~4.5% NULL hosting_cogs_usd values
                hosting_val: Optional[float] = (
                    None if rng.random() < 0.045 else hosting_per_rail
                )

                raw_usage_cogs.append(
                    {
                        "usage_id": f"USG-{usg_counter:06d}",
                        "customer_id": cid,
                        "usage_month": m,
                        "payment_rail": rail,
                        "transaction_count": txn_count,
                        "payment_volume_usd": rail_vol,
                        "processing_cogs_usd": proc_cogs,
                        "hosting_cogs_usd": hosting_val,
                    }
                )
                usg_counter += 1

            # --- Billing Events ---
            invoice_id = f"INV-{m.strftime('%Y%m')}-{cid.split('-')[1]}"
            base_ingested = datetime(m.year, m.month, 2, 8, 0, 0) + timedelta(
                minutes=rng.randint(0, 720)
            )

            # 1) Subscription fee
            sub_gross = round(active_period.monthly_list_price, 2)
            sub_disc = round(sub_gross * active_period.discount_pct, 2)
            sub_net = round(sub_gross - sub_disc, 2)

            sub_event = {
                "billing_event_id": f"BEV-{bev_counter:06d}",
                "invoice_id": invoice_id,
                "customer_id": cid,
                "event_date": date(m.year, m.month, 1),
                "billing_month": m,
                "event_type": "subscription_fee",
                "gross_amount": sub_gross,
                "discount_amount": sub_disc,
                "net_amount": sub_net,
                "ingested_at": base_ingested,
            }
            raw_billing_events.append(sub_event)
            bev_counter += 1

            # Plant ~3.5% duplicate webhook delivery (same billing_event_id, later ingested_at)
            if rng.random() < 0.035:
                dup = dict(sub_event)
                dup["ingested_at"] = base_ingested + timedelta(minutes=rng.randint(5, 95))
                raw_billing_events.append(dup)

            # 2) Processing fee (usage revenue)
            proc_gross = round(total_month_vol * cfg["take_rate"], 2)
            proc_disc = 0.00
            proc_net = proc_gross
            proc_ingested = datetime(m_end.year, m_end.month, m_end.day, 23, 5, 0) + timedelta(
                minutes=rng.randint(0, 50)
            )

            proc_event = {
                "billing_event_id": f"BEV-{bev_counter:06d}",
                "invoice_id": invoice_id,
                "customer_id": cid,
                "event_date": m_end,
                "billing_month": m,
                "event_type": "processing_fee",
                "gross_amount": proc_gross,
                "discount_amount": proc_disc,
                "net_amount": proc_net,
                "ingested_at": proc_ingested,
            }
            raw_billing_events.append(proc_event)
            bev_counter += 1

            if rng.random() < 0.035:
                dup = dict(proc_event)
                dup["ingested_at"] = proc_ingested + timedelta(minutes=rng.randint(3, 60))
                raw_billing_events.append(dup)

            # 3) Billing credits & refunds (low pre-shock, elevated in Q3-Q4 2026)
            credit_prob = 0.03 if not shock else 0.22
            if rng.random() < credit_prob:
                ev_type = rng.choice(("credit_memo", "refund"))
                pct_of_rev = rng.uniform(0.02, 0.05) if not shock else rng.uniform(0.09, 0.17)
                credit_amt = -round((sub_net + proc_net) * pct_of_rev, 2)
                ev_day = rng.randint(10, 26)
                ev_date = date(m.year, m.month, ev_day)
                cred_ingested = datetime(m.year, m.month, ev_day, 14, 0, 0) + timedelta(
                    minutes=rng.randint(0, 180)
                )

                cred_event = {
                    "billing_event_id": f"BEV-{bev_counter:06d}",
                    "invoice_id": invoice_id,
                    "customer_id": cid,
                    "event_date": ev_date,
                    "billing_month": m,
                    "event_type": ev_type,
                    "gross_amount": credit_amt,
                    "discount_amount": 0.00,
                    "net_amount": credit_amt,
                    "ingested_at": cred_ingested,
                }
                raw_billing_events.append(cred_event)
                bev_counter += 1

                if rng.random() < 0.03:
                    dup = dict(cred_event)
                    dup["ingested_at"] = cred_ingested + timedelta(minutes=rng.randint(10, 120))
                    raw_billing_events.append(dup)

    # Explicit non-zero guard required by SPEC.md
    for m in MONTHS:
        for tier in TIERS:
            cnt = tier_month_active_counts[(m, tier)]
            if cnt < 1:
                raise AssertionError(
                    f"Non-zero tier guard failed: {m} / {tier} has {cnt} active clinics."
                )

    return {
        "raw_customers": raw_customers,
        "raw_subscriptions": raw_subscriptions,
        "raw_billing_events": raw_billing_events,
        "raw_usage_cogs": raw_usage_cogs,
    }


def write_csvs(tables: dict[str, list[dict]], csv_dir: Path) -> None:
    csv_dir.mkdir(parents=True, exist_ok=True)
    for name, rows in tables.items():
        path = csv_dir / f"{name}.csv"
        fieldnames = list(rows[0].keys())
        with path.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)


def load_duckdb(tables: dict[str, list[dict]], db_path: Path, csv_dir: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(db_path))
    try:
        con.execute("CREATE SCHEMA IF NOT EXISTS raw;")

        con.execute(
            f"""
            CREATE OR REPLACE TABLE raw.raw_customers AS
            SELECT
                CAST(customer_id AS VARCHAR) AS customer_id,
                CAST(company_name AS VARCHAR) AS company_name,
                CAST(segment AS VARCHAR) AS segment,
                CAST(region AS VARCHAR) AS region,
                CAST(signup_date AS DATE) AS signup_date
            FROM read_csv('{ (csv_dir / "raw_customers.csv").as_posix() }', header=true, auto_detect=true);
            """
        )

        con.execute(
            f"""
            CREATE OR REPLACE TABLE raw.raw_subscriptions AS
            SELECT
                CAST(subscription_id AS VARCHAR) AS subscription_id,
                CAST(customer_id AS VARCHAR) AS customer_id,
                CAST(plan_tier AS VARCHAR) AS plan_tier,
                CAST(monthly_list_price AS DOUBLE) AS monthly_list_price,
                CAST(discount_pct AS DOUBLE) AS discount_pct,
                CAST(effective_start_date AS DATE) AS effective_start_date,
                CAST(NULLIF(CAST(effective_end_date AS VARCHAR), '') AS DATE) AS effective_end_date
            FROM read_csv('{ (csv_dir / "raw_subscriptions.csv").as_posix() }', header=true, all_varchar=true);
            """
        )

        con.execute(
            f"""
            CREATE OR REPLACE TABLE raw.raw_billing_events AS
            SELECT
                CAST(billing_event_id AS VARCHAR) AS billing_event_id,
                CAST(invoice_id AS VARCHAR) AS invoice_id,
                CAST(customer_id AS VARCHAR) AS customer_id,
                CAST(event_date AS DATE) AS event_date,
                CAST(billing_month AS DATE) AS billing_month,
                CAST(event_type AS VARCHAR) AS event_type,
                CAST(gross_amount AS DOUBLE) AS gross_amount,
                CAST(discount_amount AS DOUBLE) AS discount_amount,
                CAST(net_amount AS DOUBLE) AS net_amount,
                CAST(ingested_at AS TIMESTAMP) AS ingested_at
            FROM read_csv('{ (csv_dir / "raw_billing_events.csv").as_posix() }', header=true, all_varchar=true);
            """
        )

        con.execute(
            f"""
            CREATE OR REPLACE TABLE raw.raw_usage_cogs AS
            SELECT
                CAST(usage_id AS VARCHAR) AS usage_id,
                CAST(customer_id AS VARCHAR) AS customer_id,
                CAST(usage_month AS DATE) AS usage_month,
                CAST(payment_rail AS VARCHAR) AS payment_rail,
                CAST(transaction_count AS INTEGER) AS transaction_count,
                CAST(payment_volume_usd AS DOUBLE) AS payment_volume_usd,
                CAST(processing_cogs_usd AS DOUBLE) AS processing_cogs_usd,
                CAST(NULLIF(CAST(hosting_cogs_usd AS VARCHAR), '') AS DOUBLE) AS hosting_cogs_usd
            FROM read_csv('{ (csv_dir / "raw_usage_cogs.csv").as_posix() }', header=true, all_varchar=true);
            """
        )
    finally:
        con.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate HarborPractice raw tables in DuckDB.")
    parser.add_argument(
        "--db-path",
        type=Path,
        default=Path("data/harborpractice.duckdb"),
        help="Path to output DuckDB database file.",
    )
    parser.add_argument(
        "--csv-dir",
        type=Path,
        default=Path("data/raw"),
        help="Directory for raw CSV extracts.",
    )
    args = parser.parse_args()

    tables = build_dataset()
    write_csvs(tables, args.csv_dir)
    load_duckdb(tables, args.db_path, args.csv_dir)

    print("HarborPractice raw data generated successfully.")
    print(f"DuckDB path: {args.db_path}")
    print(f"CSV directory: {args.csv_dir}")
    for name, rows in tables.items():
        print(f"  raw.{name}: {len(rows):,} rows")


if __name__ == "__main__":
    main()
