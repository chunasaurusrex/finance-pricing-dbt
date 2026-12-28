# HarborPractice Data Dictionary

This document defines the grain, keys, business metrics, and automated reconciliation rules for every dbt model and seed in the HarborPractice Finance & Pricing warehouse (`data/harborpractice.duckdb`).
All models use standard ANSI / Kimball SQL designed to run identically on DuckDB, Snowflake, or BigQuery.

## 1. Warehouse Architecture & Lineage

The warehouse follows a three-layer Kimball architecture backed by deterministic synthetic raw tables (`raw_*`) and two auditable finance assumption seeds (`seed_*`).

```text
raw_customers       -> stg_customers      -> dim_customers
raw_subscriptions   -> stg_subscriptions  -> dim_customers, fct_customer_monthly_pnl
raw_billing_events  -> stg_billing_events -> fct_billing_events -> fct_customer_monthly_pnl, mart_pricing_scenarios
raw_usage_cogs      -> stg_usage_cogs     -> fct_customer_monthly_pnl

fct_customer_monthly_pnl + seed_plan_targets      -> mart_gross_profit_variance
fct_customer_monthly_pnl + fct_billing_events
  + seed_pricing_scenarios                        -> mart_pricing_scenarios
```

### Materialization Strategy

- **Staging (`stg_*`):** Views.
  Clean source casing, cast types, deduplicate webhooks, and flag/coalesce null COGS without duplicating storage.
- **Core (`dim_*`, `fct_*`):** Tables.
  Enforce conformed dimensions, atomic billing auditability, and 1-row-per-customer-month P&L grain.
- **Marts (`mart_*`):** Tables.
  Pre-compute executive Gross Profit variance bridges and Q4 2026 pricing scenario projections for BI and reporting.
- **Seeds (`seed_*`):** Tables loaded from version-controlled CSVs in `seeds/`.

---

## 2. Seed Reference Tables (Auditable Finance Assumptions)

| Seed | Exact Grain | Primary Key | Row Count | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| `seed_plan_targets` | 1 row per `billing_month` x `plan_tier` | (`billing_month`, `plan_tier`) | 72 (24 months x 3 tiers) | Monthly financial plan targets (`plan_customers`, `plan_net_revenue`, `plan_total_cogs`, `plan_gross_profit`). Enforces `plan_customers >= 1` per row. |
| `seed_pricing_scenarios` | 1 row per `scenario_id` | `scenario_id` | 4 | Executive pricing, discount-cap, elasticity, and payment-rail COGS assumptions (`baseline_q4`, `cap_promo_discounts`, `growth_tier_price_increase`, `combined_price_plus_ach_shift`). |

---

## 3. Staging Models (Views)

### `stg_customers`
- **Grain:** 1 row per `customer_id`.
- **Primary Key:** `customer_id` (`unique`, `not_null`).
- **Upstream Source:** `raw.raw_customers`.
- **Key Transformations:** Trims `company_name`; standardizes `segment` into canonical values (`SMB`, `Mid-Market`, `Enterprise`); standardizes `region` into canonical values (`Midwest`, `Northeast`, `South`, `West`); casts `signup_date` to `date`.
- **Schema Tests:** `unique` and `not_null` on `customer_id`; `not_null` and `accepted_values` on `segment` and `region`.

### `stg_subscriptions`
- **Grain:** 1 row per `subscription_id` (subscription plan period).
- **Primary Key:** `subscription_id` (`unique`, `not_null`).
- **Foreign Keys:** `customer_id` -> `stg_customers.customer_id`.
- **Upstream Source:** `raw.raw_subscriptions`.
- **Key Transformations:** Standardizes `plan_tier` (`Starter`, `Growth`, `Enterprise`); casts `monthly_list_price` (`decimal(18,2)`), `discount_pct` (`decimal(10,4)`), `effective_start_date` (`date`), and `effective_end_date` (`date`, nullable for open-ended active periods).
- **Grain Note:** A customer can have multiple overlapping or consecutive rows in the same calendar month due to mid-month upgrades or downgrades.
  Downstream models must resolve a single active period per month before joining to monthly facts.
- **Schema Tests:** `unique` and `not_null` on `subscription_id`; `not_null` on `customer_id` and `effective_start_date`; `not_null` and `accepted_values` on `plan_tier`.

### `stg_billing_events`
- **Grain:** 1 row per `billing_event_id` (deduplicated invoice line, credit memo, or refund).
- **Primary Key:** `billing_event_id` (`unique`, `not_null`).
- **Foreign Keys:** `customer_id` -> `stg_customers.customer_id`.
- **Upstream Source:** `raw.raw_billing_events`.
- **Key Transformations:**
  - Deduplicates webhook replays via `ROW_NUMBER() OVER (PARTITION BY billing_event_id ORDER BY ingested_at DESC) = 1`.
  - Lowercases and trims `event_type` (`subscription_fee`, `processing_fee`, `credit_memo`, `refund`).
  - Preserves negative `credit_memo` and `refund` rows intact (`raw_net_amount`).
  - Recomputes `net_amount = gross_amount - discount_amount` (`decimal(18,2)`) for `subscription_fee` and `processing_fee` rows.
- **Schema Tests:** `unique` and `not_null` on `billing_event_id`; `not_null` on `customer_id` and `net_amount`; `not_null` and `accepted_values` on `event_type`.

### `stg_usage_cogs`
- **Grain:** 1 row per `customer_id` x `usage_month` x `payment_rail` (identified by `usage_id`).
- **Primary Key:** `usage_id` (`unique`, `not_null`).
- **Foreign Keys:** `customer_id` -> `stg_customers.customer_id`.
- **Upstream Source:** `raw.raw_usage_cogs`.
- **Key Transformations:**
  - Standardizes `payment_rail` (`ach`, `card_standard`, `card_amex`).
  - Captures null hosting cost records explicitly with boolean `had_null_hosting_cogs` (`hosting_cogs_usd IS NULL`).
  - Coalesces null `hosting_cogs_usd` to `0.00` (`decimal(18,2)`).
  - Computes `total_cogs_usd = processing_cogs_usd + coalesce(hosting_cogs_usd, 0.00)`.
- **Schema Tests:** `unique` and `not_null` on `usage_id`; `not_null` on `customer_id`, `usage_month`, `hosting_cogs_usd`, and `total_cogs_usd`; `not_null` and `accepted_values` on `payment_rail`.

---

## 4. Core Dimensional & Fact Models (Tables)

### `dim_customers`
- **Grain:** 1 row per `customer_id`.
- **Primary Key:** `customer_id` (`unique`, `not_null`).
- **Upstream Models:** `stg_customers`, `stg_subscriptions`.
- **Key Columns:** `customer_id`, `company_name`, `segment`, `region`, `signup_date`, `initial_plan_tier`, `latest_plan_tier`.
- **Business Logic:** Derives `initial_plan_tier` (earliest `effective_start_date`, tie-broken by `subscription_id ASC`) and `latest_plan_tier` (latest `effective_start_date`, tie-broken by `subscription_id DESC`) from `stg_subscriptions` using window functions, then left-joins onto `stg_customers`.
- **Schema Tests:** `unique` and `not_null` on `customer_id`; `not_null` and `accepted_values` on `segment`, `region`, `initial_plan_tier`, and `latest_plan_tier`.

### `fct_billing_events`
- **Grain:** 1 row per `billing_event_id`.
- **Primary Key:** `billing_event_id` (`unique`, `not_null`).
- **Foreign Keys:** `customer_id` -> `dim_customers.customer_id` (enforced via dbt `relationships` test).
- **Upstream Models:** `stg_billing_events`, `dim_customers`.
- **Key Columns:** `billing_event_id`, `invoice_id`, `customer_id`, `event_date`, `billing_month`, `event_type`, `gross_amount`, `discount_amount`, `net_amount`, `ingested_at`, `segment`, `region`.
- **Business Logic:** Atomic billing ledger enriched with customer `segment` and `region` for penny-level reconciliation against raw billing and credit/refund drill-down.
- **Schema Tests:** `unique` and `not_null` on `billing_event_id`; `not_null` and `relationships` on `customer_id`; `not_null` and `accepted_values` on `event_type`; `not_null` on `net_amount`.

### `fct_customer_monthly_pnl`
- **Grain:** 1 row per `customer_id` x `billing_month`.
- **Primary Key:** `customer_month_key` (`customer_id || '|' || cast(billing_month as varchar)`, `unique`, `not_null`).
- **Foreign Keys:** `customer_id` -> `dim_customers.customer_id` (enforced via dbt `relationships` test).
- **Upstream Models:** `fct_billing_events`, `stg_usage_cogs`, `stg_subscriptions`, `dim_customers`.
- **Key Columns:** `customer_month_key`, `customer_id`, `billing_month`, `plan_tier`, `segment`, `region`, `gross_revenue`, `discount_amount`, `credit_refund_amount`, `net_revenue`, `transaction_count`, `payment_volume_usd`, `processing_cogs_usd`, `hosting_cogs_usd`, `total_cogs`, `gross_profit`, `gross_margin_pct`.
- **Chasm-Trap & Fan-Out Prevention:**
  - Pre-aggregates `fct_billing_events` (`billing_monthly`) and `stg_usage_cogs` (`usage_monthly`) to `customer_id` x `billing_month` in separate CTEs before joining onto a unified `customer_month_spine` (`UNION` of both keys).
  - Resolves a single month-end active `plan_tier` per customer-month from `stg_subscriptions` (`date_trunc('month', effective_start_date) <= billing_month` and `coalesce(effective_end_date, date '9999-12-31') >= billing_month`, ranked by `effective_start_date DESC, subscription_id DESC` where `rn = 1`).
  - Coalesces all revenue, volume, and COGS measures to `0.00` (or `0` for `transaction_count`) when a customer has activity in only one of billing or usage.
- **Schema Tests:** `unique` and `not_null` on `customer_month_key`; `not_null` and `relationships` on `customer_id`; `not_null` on `billing_month`, `net_revenue`, `total_cogs`, `gross_profit`; `not_null` and `accepted_values` on `plan_tier`.

---

## 5. Executive Mart Models (Tables)

### `mart_gross_profit_variance`
- **Grain:** 1 row per `billing_month` x `plan_tier` (72 rows covering Jan 2025 through Dec 2026 across 3 tiers).
- **Primary Key:** `month_tier_key` (`cast(billing_month as varchar) || '|' || plan_tier`, `unique`, `not_null`).
- **Foreign / Join Keys:** (`billing_month`, `plan_tier`) joins `fct_customer_monthly_pnl` (rolled up) to `seed_plan_targets`.
- **Upstream Models:** `fct_customer_monthly_pnl`, `seed_plan_targets`.
- **Key Columns:**
  - Actuals: `actual_customers`, `actual_gross_revenue`, `actual_discount_amount`, `actual_credit_refund_amount`, `actual_net_revenue`, `actual_total_cogs`, `actual_gross_profit`, `actual_gross_margin_pct`.
  - Plan: `plan_customers`, `plan_net_revenue`, `plan_total_cogs`, `plan_gross_profit`, `plan_gross_margin_pct`.
  - Totals & Unit Economics: `total_actual_customers`, `total_plan_customers`, `actual_mix_share`, `plan_mix_share`, `actual_net_rev_per_customer`, `actual_cogs_per_customer`, `actual_gp_per_customer`, `plan_net_rev_per_customer`, `plan_cogs_per_customer`, `plan_gp_per_customer`.
  - Prior Period (`LAG` by `plan_tier` ordered by `billing_month ASC`): `prior_customers`, `prior_net_revenue`, `prior_total_cogs`, `prior_gross_profit`, `total_prior_customers`, `prior_mix_share`, `prior_net_rev_per_customer`, `prior_cogs_per_customer`, `prior_gp_per_customer`.
  - Actual vs. Plan GP Bridge: `total_gp_var`, `volume_var`, `mix_var`, `price_var`, `cogs_var`.
  - Month-over-Month GP Bridge: `mom_gp_var`, `mom_volume_var`, `mom_mix_var`, `mom_price_var`, `mom_cogs_var` (null in Jan 2025 where no prior month exists).
- **Schema Tests:** `unique` and `not_null` on `month_tier_key`; `not_null` and `accepted_values` on `plan_tier`; `not_null` on `billing_month`, customer counts, actual/plan revenue, COGS, GP, and all 5 Actual-vs-Plan variance columns.

### `mart_pricing_scenarios`
- **Grain:** 1 row per `scenario_id` x `plan_tier` (12 rows: 4 scenarios x 3 plan tiers).
- **Primary Key:** `scenario_tier_key` (`scenario_id || '|' || plan_tier`, `unique`, `not_null`).
- **Foreign / Join Keys:** `scenario_id` -> `seed_pricing_scenarios.scenario_id`; `plan_tier` -> Q4 2026 baseline rolled up from `fct_customer_monthly_pnl` (`2026-10-01` through `2026-12-01`).
- **Upstream Models:** `fct_customer_monthly_pnl`, `fct_billing_events`, `seed_pricing_scenarios`.
- **Key Columns:** `scenario_tier_key`, `scenario_id`, `scenario_name`, `target_tier`, `plan_tier`, `baseline_customers`, `baseline_gross_revenue`, `baseline_discount_amount`, `baseline_net_revenue`, `baseline_total_cogs`, `baseline_gross_profit`, `projected_net_revenue`, `projected_cogs`, `projected_gross_profit`, `projected_gross_margin_pct`, `gp_delta_vs_baseline`.
- **Business Logic:**
  - Pre-aggregates Q4 2026 `fct_billing_events` to `customer_id` x `billing_month` to separate `sub_gross_revenue` (`subscription_fee`) from `proc_gross_revenue` (`processing_fee`) with zero fan-out.
  - Cross-joins the 3-tier Q4 baseline to `seed_pricing_scenarios` and applies each scenario's levers only when `target_tier = 'All'` or `target_tier = plan_tier`.
  - Uses subscription-only gross revenue as the denominator for `baseline_discount_rate` so discount caps act on true subscription promo rates rather than blended revenue.
- **Schema Tests:** `unique` and `not_null` on `scenario_tier_key`; `not_null` and `accepted_values` on `scenario_id` and `plan_tier`; `not_null` on all baseline and projected financial output columns.

---

## 6. Business Metric Definitions & Sign Conventions

### Core P&L Metrics (`fct_customer_monthly_pnl`)

| Metric | Exact SQL Formula | Sign Convention & Notes |
| :--- | :--- | :--- |
| `gross_revenue` | `SUM(CASE WHEN event_type IN ('subscription_fee', 'processing_fee') THEN gross_amount ELSE 0 END)` | Positive USD. Excludes `credit_memo` and `refund` events. |
| `discount_amount` | `SUM(discount_amount)` | Positive USD reduction applied to fee invoices. |
| `credit_refund_amount` | `SUM(CASE WHEN event_type IN ('credit_memo', 'refund') THEN net_amount ELSE 0 END)` | Negative USD (or `0.00`). Represents contra-revenue from credits and refunds. |
| `net_revenue` | `SUM(net_amount)` (equivalently `gross_revenue - discount_amount + credit_refund_amount`) | Net realized revenue after discounts, credits, and refunds. |
| `total_cogs` | `SUM(processing_cogs_usd + COALESCE(hosting_cogs_usd, 0.00))` | Positive USD variable cost (payment processor fees plus hosting). |
| `gross_profit` | `net_revenue - total_cogs` | USD contribution after direct variable COGS. |
| `gross_margin_pct` | `gross_profit / NULLIF(net_revenue, 0)` | Decimal ratio (e.g., `0.3287` = 32.87%). Protected against zero division. |

### Exact 4-Bucket Additive GP Variance Bridge (`mart_gross_profit_variance`)

For every `billing_month` x `plan_tier` row, comparing Actual vs. Plan (and identically for `mom_*` comparing Actual vs. Prior Period):

| Bucket | Exact SQL Formula | Business Interpretation |
| :--- | :--- | :--- |
| `volume_var` | `(total_actual_customers - total_plan_customers) * plan_mix_share * plan_gp_per_customer` | GP impact of total company clinic-count growth or shortfall, holding tier mix and per-clinic unit economics at Plan. |
| `mix_var` | `total_actual_customers * (actual_mix_share - plan_mix_share) * plan_gp_per_customer` | GP impact of shifts in customer share across `Starter`, `Growth`, and `Enterprise`, valued at Plan GP per customer. |
| `price_var` | `actual_customers * (actual_net_rev_per_customer - plan_net_rev_per_customer)` | GP impact of net realized revenue per clinic vs. Plan (captures list price, promo discounting, credits/refunds, and processing fee yield). |
| `cogs_var` | `-1 * actual_customers * (actual_cogs_per_customer - plan_cogs_per_customer)` | GP impact of unit COGS per clinic vs. Plan (negative when card-rail mix shift or processor rate hikes increase COGS per clinic). |
| `total_gp_var` | `actual_gross_profit - plan_gross_profit` | Total Gross Profit dollar variance vs. Plan. |

**Exact Closure Identity:** `volume_var + mix_var + price_var + cogs_var = total_gp_var` on every row and in any rollup across months or tiers, with `$0.00` unexplained plug.

### Pricing Scenario Projection Mechanics (`mart_pricing_scenarios`)

For each targeted `plan_tier` in Q4 2026 (`baseline_customers` = sum of active customer-months across Oct-Dec 2026):

- `volume_factor = 1.0 + effective_volume_elasticity_pct`
- `baseline_discount_rate = baseline_discount_amount / NULLIF(baseline_sub_gross_revenue, 0)`
- `projected_discount_rate = LEAST(baseline_discount_rate, effective_discount_cap_pct)` (implemented via ANSI `CASE WHEN`)
- `projected_sub_gross_revenue = baseline_sub_gross_revenue * (1.0 + effective_list_price_change_pct) * volume_factor`
- `projected_proc_gross_revenue = baseline_proc_gross_revenue * volume_factor`
- `projected_discount_amount = projected_sub_gross_revenue * projected_discount_rate`
- `projected_credit_refund_amount = baseline_credit_refund_amount * volume_factor`
- `projected_net_revenue = (projected_sub_gross_revenue + projected_proc_gross_revenue) - projected_discount_amount + projected_credit_refund_amount`
- `projected_cogs = (baseline_total_cogs * volume_factor) + (baseline_payment_volume_usd * volume_factor * (effective_cogs_rate_change_bps / 10000.0))`
- `projected_gross_profit = projected_net_revenue - projected_cogs`
- `projected_gross_margin_pct = projected_gross_profit / NULLIF(projected_net_revenue, 0)`
- `gp_delta_vs_baseline = projected_gross_profit - baseline_gross_profit`

---

## 7. Automated Singular Reconciliation Rules (`tests/*.sql`)

All four singular tests run automatically inside `dbt build` and follow dbt's 0-row pass convention (returning 1 or more rows fails the build).

| Test File | Models Checked | Exact Failure Condition | What It Proves |
| :--- | :--- | :--- | :--- |
| `tests/assert_fct_billing_reconciles_to_raw.sql` | `raw.raw_billing_events` vs. `fct_billing_events` | `ABS(fct_net_total - raw_net_total) > 0.01` (after deduplicating raw by latest `ingested_at`) | Zero dropped credits/refunds and zero duplicate webhook fan-out between raw billing and the atomic billing fact table. |
| `tests/assert_mart_reconciles_to_fct.sql` | `fct_customer_monthly_pnl` vs. `mart_gross_profit_variance` | `ABS(mart_net_revenue - fct_net_revenue) >= 0.01` OR `ABS(mart_total_cogs - fct_total_cogs) >= 0.01` | Executive variance mart ties to the monthly customer P&L fact table across all 24 months with zero dropped or duplicated tiers. |
| `tests/assert_variance_bridge_closes.sql` | `mart_gross_profit_variance` | `ABS((volume_var + mix_var + price_var + cogs_var) - total_gp_var) >= 0.01` on any `billing_month` x `plan_tier` row | The 4-bucket GP variance decomposition is algebraically exact on every row with zero unexplained plug. |
| `tests/assert_no_midmonth_plan_fanout.sql` | `fct_customer_monthly_pnl` | `COUNT(*) > 1` grouped by `(customer_id, billing_month)` | Mid-month plan upgrades/downgrades resolve cleanly to strictly 1 row per customer-month with no join fan-out. |
