# HarborPractice Finance & Pricing dbt + SQL Proof Repo (v0.8 Spec)

**Repo path:** `C:\Users\kevin\projects\finance-pricing-dbt`
**Stack:** Local Python (`uv`), `dbt-duckdb`, deterministic synthetic data generator, lightweight Streamlit app (`app.py`) for README visual.
**Target:** Shippable v0.8 in 6-8 modular 45-minute sessions (target completion: Dec 31, 2026 - Jan 2, 2027).
**SQL portability rule:** Write standard ANSI / Kimball SQL that translates directly to Snowflake or BigQuery without DuckDB-only shortcuts.

---

## 1. Company & Planted Shock

**Company:** **HarborPractice**, a fictional B2B clinic management SaaS and integrated payment processing platform.
It operates over a 24-month history (Jan 2025 - Dec 2026) with ~250 active clinics across three plan tiers (`Starter`, `Growth`, `Enterprise`) and three payment rails (`ach`, `card_standard`, `card_amex`).

**Business model:**
- **Subscription revenue:** Monthly base fee by plan tier, subject to promotional discounts and mid-month tier upgrades or downgrades.
- **Usage / payment revenue:** Transaction processing fee tied to clinic payment volume.
- **Variable COGS:** Payment-processor interchange/processing fees by rail plus monthly per-clinic hosting COGS.

**Planted Q3-Q4 2026 margin shock (the executive mystery):**
Top-line customer count and payment volume continue growing in Q3-Q4 2026, so surface-level revenue looks healthy.
Gross profit and gross margin miss Plan sharply due to four simultaneous drivers:
1. **Promo discounting (Price drag):** Sales ramps up aggressive Q3-Q4 discounts on `Enterprise` and `Growth` renewals/signups.
2. **Tier & rail mix shift (Mix + COGS drag):** New volume skews toward lower-margin tiers and shifts away from low-cost `ach` into higher-cost `card_standard` and `card_amex`.
3. **Processor rate hike (COGS drag):** Payment-processor fees increase on card rails starting July 2026.
4. **Elevated billing credits and refunds (Price / billing-hygiene drag):** Credit memos and refunds spike in Q3-Q4, compressing net realized revenue per clinic.

---

## 2. Raw Tables, Seeds & Model Grains

### Raw Source Tables (Generated deterministically by `scripts/generate_data.py`)

| Table | Exact Grain | Key Columns | Planted Messiness & Edge-Case Guards |
| :--- | :--- | :--- | :--- |
| `raw_customers` | 1 row per `customer_id` | `customer_id`, `company_name`, `segment` (`SMB`, `Mid-Market`, `Enterprise`), `region`, `signup_date` | Inconsistent casing and trailing whitespace in `segment` and `region`. |
| `raw_subscriptions` | 1 row per subscription plan period | `subscription_id`, `customer_id`, `plan_tier` (`Starter`, `Growth`, `Enterprise`), `monthly_list_price`, `discount_pct`, `effective_start_date`, `effective_end_date` | **Mid-month plan changes** (two effective windows for one customer in the same calendar month), creating a fan-out trap if joined naively on `customer_id`. |
| `raw_billing_events` | 1 row per invoice line, credit memo, or refund | `billing_event_id`, `invoice_id`, `customer_id`, `event_date`, `billing_month`, `event_type` (`subscription_fee`, `processing_fee`, `credit_memo`, `refund`), `gross_amount`, `discount_amount`, `net_amount`, `ingested_at` | **Duplicate webhook rows** (identical `billing_event_id` with two `ingested_at` timestamps) and **negative credit/refund amounts** that must be netted cleanly, never filtered out. |
| `raw_usage_cogs` | 1 row per `customer_id` x `usage_month` x `payment_rail` | `usage_id`, `customer_id`, `usage_month`, `payment_rail` (`ach`, `card_standard`, `card_amex`), `transaction_count`, `payment_volume_usd`, `processing_cogs_usd`, `hosting_cogs_usd` | Occasional `NULL` values in `hosting_cogs_usd` (handled explicitly in staging) and Q3-Q4 card-rail processor fee hike. |

**Data generator non-zero guard:** `scripts/generate_data.py` enforces at least 1 active clinic in every `plan_tier` for every `billing_month` (all 24 months), and `seed_plan_targets.csv` enforces `plan_customers >= 1` for every row.
This guarantees per-customer ratios (`Plan_GP_per_Customer`, `Actual_Net_Rev_per_Customer`, `Actual_COGS_per_Customer`) never divide by zero, backed by defensive `NULLIF(..., 0)` in SQL.

### dbt Seeds (Auditable Finance Assumptions)

| Seed CSV | Exact Grain | Key Columns |
| :--- | :--- | :--- |
| `seed_plan_targets.csv` | 1 row per `billing_month` x `plan_tier` (72 rows) | `billing_month`, `plan_tier`, `plan_customers`, `plan_net_revenue`, `plan_total_cogs`, `plan_gross_profit` |
| `seed_pricing_scenarios.csv` | 1 row per `scenario_id` (4 rows) | `scenario_id`, `scenario_name`, `target_tier`, `list_price_change_pct`, `discount_cap_pct`, `volume_elasticity_pct`, `cogs_rate_change_bps` |

Scenarios in `seed_pricing_scenarios.csv`: `baseline_q4`, `cap_promo_discounts`, `growth_tier_price_increase`, `combined_price_plus_ach_shift`.

### Kimball dbt Layers (Staging -> Core -> Marts)

| Layer | Model | Exact Grain | Join Keys & Purpose |
| :--- | :--- | :--- | :--- |
| **Staging** (views) | `stg_customers` | `customer_id` | Standardizes casing/whitespace, casts dates, defines canonical customer attributes. |
| **Staging** (views) | `stg_subscriptions` | `subscription_id` | Cleans tier names, validates date windows, exposes active plan periods. |
| **Staging** (views) | `stg_billing_events` | `billing_event_id` | Deduplicates webhook rows (`ROW_NUMBER() OVER (PARTITION BY billing_event_id ORDER BY ingested_at DESC) = 1`), preserves negative credits/refunds, enforces `net_amount = gross_amount - discount_amount` for fees. |
| **Staging** (views) | `stg_usage_cogs` | `customer_id` x `usage_month` x `payment_rail` | Coalesces null `hosting_cogs_usd` to `0.00` (with a boolean data-quality flag `had_null_hosting_cogs`), computes `total_cogs_usd`. |
| **Core Dim** (table) | `dim_customers` | `customer_id` | Current customer profile (segment, region, signup date, initial tier, latest tier). |
| **Core Fact** (table) | `fct_billing_events` | `billing_event_id` | Atomic billing ledger joined to `dim_customers`; enables penny-level audit against raw billing and credit/refund drill-down. |
| **Core Fact** (table) | `fct_customer_monthly_pnl` | `customer_id` x `billing_month` | Resolves the month-end active `plan_tier` from `stg_subscriptions` (preventing mid-month fan-out), aggregates `fct_billing_events` and `stg_usage_cogs` in **separate CTEs before joining** (preventing the chasm trap), and computes monthly `gross_revenue`, `discount_amount`, `credit_refund_amount`, `net_revenue`, `total_cogs`, `gross_profit`, and `gross_margin_pct`. |
| **Mart** (table) | `mart_gross_profit_variance` | `billing_month` x `plan_tier` | Joins rolled-up `fct_customer_monthly_pnl` to `seed_plan_targets` and prior-period actuals (`LAG` by `plan_tier`). Computes exact 4-bucket additive GP variance bridge vs. Plan and vs. Prior Period. |
| **Mart** (table) | `mart_pricing_scenarios` | `scenario_id` x `plan_tier` | Joins Q4 2026 actual baseline from `fct_customer_monthly_pnl` to `seed_pricing_scenarios`. Outputs `projected_net_revenue`, `projected_cogs`, `projected_gross_profit`, `projected_gross_margin_pct`, and `gp_delta_vs_baseline`. |

### Exact 4-Bucket Additive GP Variance Math (`mart_gross_profit_variance`)
For each `billing_month` and `plan_tier` (comparing Actual vs. Plan, and identically vs. Prior Period):
1. **Volume variance:** `(Total_Actual_Customers - Total_Plan_Customers) * Plan_Mix_Share * Plan_GP_per_Customer`
2. **Mix variance:** `Total_Actual_Customers * (Actual_Mix_Share - Plan_Mix_Share) * Plan_GP_per_Customer`
3. **Price / Discount & Credit variance:** `Actual_Tier_Customers * (Actual_Net_Rev_per_Customer - Plan_Net_Rev_per_Customer)`
4. **COGS / Unit Cost variance:** `-1 * Actual_Tier_Customers * (Actual_COGS_per_Customer - Plan_COGS_per_Customer)`

Algebraic identity: `Volume + Mix + Price + COGS = Actual_GP - Plan_GP` with zero unexplained plug.

---

## 3. Automated Verification & Reconciliation Tests

All tests run via a single `dbt build` command.

### Schema Tests (`schema.yml`)
- `unique` and `not_null` on primary keys (and composite grain keys via `dbt_utils.unique_combination_of_columns` or surrogate key) across every `stg_*`, `dim_*`, `fct_*`, and `mart_*` model.
- `relationships` tests verifying foreign keys (`customer_id` in facts -> `dim_customers`).
- `accepted_values` tests on `plan_tier`, `event_type`, `payment_rail`, and `segment`.

### Custom Singular Reconciliation Tests (`tests/*.sql`, return 0 rows to pass)
1. `assert_fct_billing_reconciles_to_raw.sql`: Proves total `net_amount` in `fct_billing_events` equals deduplicated `raw_billing_events` within `$0.01` (verifies no dropped credits/refunds and no duplicate fan-out).
2. `assert_mart_reconciles_to_fct.sql`: Proves total `actual_net_revenue` and `actual_total_cogs` in `mart_gross_profit_variance` equal `fct_customer_monthly_pnl` within `$0.01` across all 24 months.
3. `assert_variance_bridge_closes.sql`: Proves `ABS((volume_var + mix_var + price_var + cogs_var) - total_gp_var) < 0.01` for every `billing_month` x `plan_tier` row.
4. `assert_no_midmonth_plan_fanout.sql`: Proves `fct_customer_monthly_pnl` has strictly 1 row per `customer_id` x `billing_month`, specifically catching duplicate rows from mid-month plan changes.

---

## 4. Build Order & Learning / Scaffolding Protocol

**Timeline:** 6-8 modular 45-minute sessions (targeting v0.8 shipped by Dec 31, 2026 - Jan 2, 2027).
Every future build chat must follow this Learning & Scaffolding Protocol so Kevin genuinely owns every table grain, join key, SQL pattern, and test.

| Session(s) | Focus | Who Writes What | Done-Check |
| :--- | :--- | :--- | :--- |
| **Session 1 (Done)** | Scope & Spec | Interactive design interview -> `SPEC.md` committed. | `SPEC.md` approved. |
| **Session 2** | Repo Scaffold & Data Generator | Agent writes `uv` + `dbt-duckdb` boilerplate (`pyproject.toml`, `dbt_project.yml`, `profiles.yml`) and `scripts/generate_data.py` + the 2 seed CSVs. Kevin runs the generator, inspects the generated DuckDB/CSV tables, and verifies the planted Q3-Q4 shock and non-zero tier guard. | `uv run python scripts/generate_data.py` succeeds; DuckDB spot-check confirms Q3-Q4 margin compression and >=1 clinic per tier-month. |
| **Sessions 3-4** | Staging & Core Facts | Walk through `stg_billing_events` together as 1 worked example (dedup window function + credit preservation). Kevin writes `stg_customers`, `stg_subscriptions`, and `stg_usage_cogs` himself. Agent scaffolds `sources.yml` and `schema.yml` YAML boilerplate. For `fct_customer_monthly_pnl` (mid-month switchers + chasm-trap prevention), agent provides a named CTE skeleton with plain-English comments so Kevin writes and verifies one CTE at a time via `dbt show`. | `dbt build --select stg_* dim_* fct_*` passes, including `assert_fct_billing_reconciles_to_raw` and `assert_no_midmonth_plan_fanout`. |
| **Sessions 5-6** | Executive Marts & Reconciliation Tests | Agent provides named CTE skeletons with plain-English comments for `mart_gross_profit_variance` and `mart_pricing_scenarios` so Kevin fills in and inspects each CTE step-by-step via `dbt show`. Kevin writes 1-2 singular reconciliation tests (including `assert_variance_bridge_closes`) by hand so dbt's 0-row passing test model sticks. | Full `dbt build` passes green with all 4 singular reconciliation tests returning 0 rows. |
| **Sessions 7-8** | Docs, Visual, README & PR | Write `DATA_DICTIONARY.md` (grains, business definitions, join keys, reconciliation rules). Build 1 thin Streamlit mini-app (`app.py`) reading the two DuckDB marts (Panel A: Q4 GP Variance Waterfall; Panel B: Pricing Scenario Comparison) and capture 1 clean static screenshot (`docs/executive_summary.png`) for `README.md`. Final fresh `dbt build`, polish `README.md`, and publish via GitHub PR. | Fresh `dbt build` green; `README.md` renders cleanly with chart, architecture lineage, and executive findings. |

**Mandatory End-of-Session Check (every SQL session):**
Reserve the last 5 minutes of Sessions 3, 4, 5, and 6 for a closed-book **Interview Defense check**: 2 plain-English questions on the models, joins, or tests built in that session (for example, explaining why a direct join between billing and usage creates a chasm trap, or how `assert_variance_bridge_closes` proves zero plug).

---

## 5. Explicit "NOT in v0.8" Cut List

To protect the 6-8 session budget and keep signal high, the following are explicitly out of scope for v0.8:
- **No cloud warehouse or billing:** Zero Snowflake, BigQuery, or MotherDuck accounts (portable SQL only).
- **No orchestration or CI/CD sprawl:** No Airflow, Dagster, or Prefect pipelines.
- **No dbt Semantic Layer / MetricFlow:** Keep metric logic transparent in standard dbt SQL models.
- **No full 3-statement financial model:** No OpEx/SG&A, Balance Sheet, or Cash Flow statement.
- **No ASC 606 daily deferred-revenue amortization:** Monthly billing period alignment only.
- **No cohort retention or A/B experimentation tables:** Focused strictly on Gross Profit variance and pricing scenarios.
- **No LLM / AI narrative agent inside v0.8:** Keep v0.8 pure SQL + dbt verification proof (AI reporting automation can be a v1.0 follow-on).
