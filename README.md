# HarborPractice Finance & Pricing dbt + SQL Proof Repo

A local, fully reproducible Kimball finance warehouse built with `dbt-duckdb` and portable ANSI SQL (Snowflake/BigQuery compatible).
It diagnoses a Q3-Q4 2026 gross margin shock for **HarborPractice** (a fictional B2B clinic management SaaS and integrated payments platform) using an exact 4-bucket Gross Profit variance bridge (`Volume + Mix + Price + COGS = Total GP Variance` with `$0.00` plug) and models Q4 2026 pricing and payment-rail recovery scenarios.

- **Warehouse stack:** Python (`uv`), `dbt-core`, `dbt-duckdb`, DuckDB, Matplotlib/Streamlit (`app.py`).
- **Automated verification:** `uv run dbt build --no-partial-parse` passes **104/104** checks (`2` auditable finance seeds, `4` staging views, `5` core/mart tables, `89` schema tests, and `4` custom singular reconciliation tests).
- **Documentation:** See [`DATA_DICTIONARY.md`](DATA_DICTIONARY.md) for table grains, formulas, and sign conventions, and [`SPEC.md`](SPEC.md) for project scope and design decisions.

---

## Executive Diagnostic & Pricing Scenarios (Q4 2026)

![HarborPractice Q4 2026 Executive Margin Diagnostic and Pricing Scenarios](docs/executive_summary.png)

### Key Findings & Pricing Recommendation

- **Severe margin compression despite steady clinic growth:** Q4 2026 Actual Net Revenue finished `6.6%` below Plan (`$1,728.9K` vs. `$1,851.9K`, `-$123.0K`), while Actual Gross Profit fell `47.1%` (`$568.3K` vs. `$1,075.2K`, `-$506.9K`).
  Gross Margin dropped `25.2` percentage points from `58.06%` Plan to `32.87%` Actual, even as clinic volume added `+$38.2K` of favorable Gross Profit variance.
- **Payment-rail COGS drove nearly 80% of the shortfall:** The exact 4-bucket variance bridge (`$0.00` plug) isolates Unit COGS (`-$400.3K`, `79.0%` of the net miss) as the primary driver, caused by Q3-Q4 card-rail processor fee hikes (`card_standard` and `card_amex`) and volume shifting away from low-cost ACH into higher-cost cards.
  Price & Discounts (`-$89.5K`, concentrated in `Growth` and `Starter`) and tier Mix (`-$55.3K`) accounted for the remaining drag, partially offset by Volume (`+$38.2K`).
- **Recommendation (lead with ACH rail recovery, decouple low-yield pricing levers):** Standalone pricing actions barely move Gross Profit because they do not address payment COGS: raising `Growth` list prices by `10%` adds `+$3.2K` GP (`+43 bps` GM to `33.30%`) and capping `Enterprise` promo discounts at `15%` adds `+$4.2K` GP (`+47 bps` GM to `33.34%`), each recovering less than `1%` of the `-$506.9K` shortfall.
  Only the combined scenario with an ACH payment shift (`-25 bps` processing COGS) delivers meaningful recovery at `+$155.9K` GP (`+9.9` percentage points GM to `42.75%`).
  Management should scope the ACH migration and processor-cost initiative first, and evaluate decoupling the list-price increase and discount cap so HarborPractice avoids customer goodwill and churn risk for less than `50 bps` of standalone margin lift.

---

## Warehouse Architecture & Lineage

The warehouse separates raw ingestion and auditable finance assumption seeds from staging views (`stg_*`), conformed core tables (`dim_*`, `fct_*`), and executive marts (`mart_*`).

```mermaid
flowchart LR
    subgraph Sources["Raw Sources & Seeds"]
        raw_cust["raw_customers"]
        raw_sub["raw_subscriptions"]
        raw_bill["raw_billing_events"]
        raw_use["raw_usage_cogs"]
        seed_plan["seed_plan_targets"]
        seed_scen["seed_pricing_scenarios"]
    end

    subgraph Staging["Staging Layer (Views)"]
        stg_cust["stg_customers"]
        stg_sub["stg_subscriptions"]
        stg_bill["stg_billing_events"]
        stg_use["stg_usage_cogs"]
    end

    subgraph Core["Core Kimball Layer (Tables)"]
        dim_cust["dim_customers"]
        fct_bill["fct_billing_events"]
        fct_pnl["fct_customer_monthly_pnl"]
    end

    subgraph Marts["Executive Marts (Tables)"]
        mart_var["mart_gross_profit_variance"]
        mart_scen["mart_pricing_scenarios"]
    end

    raw_cust --> stg_cust
    raw_sub --> stg_sub
    raw_bill --> stg_bill
    raw_use --> stg_use

    stg_cust --> dim_cust
    stg_sub --> dim_cust
    stg_sub --> fct_pnl
    stg_bill --> fct_bill
    dim_cust --> fct_bill
    dim_cust --> fct_pnl
    fct_bill --> fct_pnl
    stg_use --> fct_pnl

    fct_pnl --> mart_var
    seed_plan --> mart_var
    fct_pnl --> mart_scen
    fct_bill --> mart_scen
    seed_scen --> mart_scen
```

### Financial Integrity & Automated Reconciliation

Every `dbt build` runs `89` schema tests (`unique`, `not_null`, `accepted_values`, `relationships`) plus `4` custom singular reconciliation tests (`tests/*.sql`, each passing only when returning 0 rows):

| Test | What It Proves |
| :--- | :--- |
| `assert_fct_billing_reconciles_to_raw` | Total `net_amount` in `fct_billing_events` ties to deduplicated `raw_billing_events` within `$0.01` (zero dropped credits/refunds, zero webhook fan-out). |
| `assert_no_midmonth_plan_fanout` | `fct_customer_monthly_pnl` has strictly 1 row per `customer_id` x `billing_month`, preventing mid-month plan-change fan-out and billing/usage chasm traps. |
| `assert_mart_reconciles_to_fct` | `mart_gross_profit_variance` ties to `fct_customer_monthly_pnl` on both `net_revenue` and `total_cogs` within `$0.01` across all 24 months. |
| `assert_variance_bridge_closes` | `volume_var + mix_var + price_var + cogs_var = total_gp_var` within `$0.01` on every `billing_month` x `plan_tier` row (`$0.00` plug). |

---

## Quickstart: Reproduce Locally

No cloud warehouse account or credentials are required.
The synthetic dataset is deterministic, so running the commands below reproduces the exact DuckDB warehouse, test results, and Q4 2026 visual.

**Prerequisites:** Python `3.11`-`3.13` and [`uv`](https://docs.astral.sh/uv/).

```bash
# 1. Install pinned dependencies
uv sync

# 2. Generate deterministic raw DuckDB tables (Jan 2025 - Dec 2026)
uv run python scripts/generate_data.py

# 3. Build all seeds, models, schema tests, and reconciliation tests from scratch
uv run dbt build --no-partial-parse

# 4. Re-export the static executive summary chart and print DuckDB verification metrics
uv run python app.py --export

# Optional: launch the interactive local Streamlit dashboard
uv run streamlit run app.py
```

---

## Repository Structure

```text
finance-pricing-dbt/
|-- models/
|   |-- staging/        # stg_* views (cleaning, webhook dedup, null COGS flags)
|   |-- core/           # dim_customers, fct_billing_events, fct_customer_monthly_pnl
|   `-- marts/          # mart_gross_profit_variance, mart_pricing_scenarios
|-- seeds/              # Auditable plan targets and pricing scenario CSVs
|-- tests/              # 4 custom singular financial reconciliation tests
|-- scripts/            # Deterministic synthetic data generator (generate_data.py)
|-- docs/               # Static executive summary PNG (executive_summary.png)
|-- app.py              # Local Streamlit dashboard & PNG exporter
|-- DATA_DICTIONARY.md  # Model grains, join keys, formulas, and test rules
`-- SPEC.md             # Project spec, planted margin shock, and scope guardrails
```
