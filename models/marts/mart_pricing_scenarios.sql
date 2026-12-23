with q4_billing_split as (

    -- CTE 1a: Pre-aggregate Q4 2026 subscription vs. processing gross revenue to customer_id x billing_month
    --         so joining to fct_customer_monthly_pnl is strictly 1:1 (zero fan-out) and discount rates use
    --         the true subscription-only denominator rather than blended total gross revenue.

    select
        customer_id,
        billing_month,
        sum(case when event_type = 'subscription_fee' then gross_amount else 0 end) as sub_gross_revenue,
        sum(case when event_type = 'processing_fee' then gross_amount else 0 end) as proc_gross_revenue
    from {{ ref('fct_billing_events') }}
    where billing_month between date '2026-10-01' and date '2026-12-01'
    group by customer_id, billing_month

),

q4_baseline_by_tier as (

    -- CTE 1b: Aggregate Q4 2026 actuals from {{ ref('fct_customer_monthly_pnl') }}
    --         to 1 row per plan_tier (3 rows total: Starter, Growth, Enterprise).

    select
        p.plan_tier,
        count(*) as baseline_customers,
        sum(coalesce(bs.sub_gross_revenue, 0.00)) as baseline_sub_gross_revenue,
        sum(coalesce(bs.proc_gross_revenue, 0.00)) as baseline_proc_gross_revenue,
        sum(p.gross_revenue) as baseline_gross_revenue,
        sum(p.discount_amount) as baseline_discount_amount,
        sum(p.credit_refund_amount) as baseline_credit_refund_amount,
        sum(p.net_revenue) as baseline_net_revenue,
        sum(p.payment_volume_usd) as baseline_payment_volume_usd,
        sum(p.total_cogs) as baseline_total_cogs,
        sum(p.gross_profit) as baseline_gross_profit
    from {{ ref('fct_customer_monthly_pnl') }} as p
    left join q4_billing_split as bs
        on p.customer_id = bs.customer_id
        and p.billing_month = bs.billing_month
    where p.billing_month between date '2026-10-01' and date '2026-12-01'
    group by p.plan_tier

),

scenario_grid as (

    -- CTE 2: Cross-join q4_baseline_by_tier (3 tiers) to {{ ref('seed_pricing_scenarios') }} (4 scenarios)
    --        to produce the 12-row scenario_id x plan_tier grid.

    select
        s.scenario_id,
        s.scenario_name,
        s.target_tier,
        b.*,
        b.baseline_discount_amount / nullif(b.baseline_sub_gross_revenue, 0) as baseline_discount_rate,
        case
            when s.target_tier = 'All' or s.target_tier = b.plan_tier
            then s.list_price_change_pct
            else 0.0
        end as effective_list_price_change_pct,
        case
            when s.target_tier = 'All' or s.target_tier = b.plan_tier
            then s.discount_cap_pct
            else 1.0
        end as effective_discount_cap_pct,
        case
            when s.target_tier = 'All' or s.target_tier = b.plan_tier
            then s.volume_elasticity_pct
            else 0.0
        end as effective_volume_elasticity_pct,
        case
            when s.target_tier = 'All' or s.target_tier = b.plan_tier
            then s.cogs_rate_change_bps
            else 0
        end as effective_cogs_rate_change_bps
    from q4_baseline_by_tier as b
    cross join {{ ref('seed_pricing_scenarios') }} as s

),

projected_rates_and_gross as (

    -- CTE 3a: Compute reusable volume factor, projected subscription/processing gross revenue,
    --         and capped subscription discount rate with zero same-SELECT alias reuse.

    select
        sg.*,
        (1.0 + sg.effective_volume_elasticity_pct) as volume_factor,
        sg.baseline_sub_gross_revenue
            * (1.0 + sg.effective_list_price_change_pct)
            * (1.0 + sg.effective_volume_elasticity_pct) as projected_sub_gross_revenue,
        sg.baseline_proc_gross_revenue
            * (1.0 + sg.effective_volume_elasticity_pct) as projected_proc_gross_revenue,
        case
            when sg.baseline_discount_rate > sg.effective_discount_cap_pct
            then sg.effective_discount_cap_pct
            else sg.baseline_discount_rate
        end as projected_discount_rate
    from scenario_grid as sg

),

projected_components as (

    -- CTE 3b: Apply projected rates and volume factor to compute gross revenue, discounts, credits, and COGS.

    select
        prg.*,
        prg.projected_sub_gross_revenue + prg.projected_proc_gross_revenue as projected_gross_revenue,
        prg.projected_sub_gross_revenue * prg.projected_discount_rate as projected_discount_amount,
        prg.baseline_credit_refund_amount * prg.volume_factor as projected_credit_refund_amount,
        (prg.baseline_total_cogs * prg.volume_factor)
            + (prg.baseline_payment_volume_usd * prg.volume_factor * (prg.effective_cogs_rate_change_bps / 10000.0)) as projected_cogs
    from projected_rates_and_gross as prg

),

projected_revenue as (

    -- CTE 4a: Roll up projected gross revenue, discounts, and credits/refunds into projected_net_revenue.

    select
        pc.*,
        pc.projected_gross_revenue
            - pc.projected_discount_amount
            + pc.projected_credit_refund_amount as projected_net_revenue
    from projected_components as pc

),

projected_profit as (

    -- CTE 4b: Compute projected gross profit so final margin and delta math stay flat and ANSI-portable.

    select
        pr.*,
        pr.projected_net_revenue - pr.projected_cogs as projected_gross_profit
    from projected_revenue as pr

),

final as (

    -- CTE 5: Output final scenario_id x plan_tier executive table matching models/marts/schema.yml.

    select
        scenario_id || '|' || plan_tier as scenario_tier_key,
        scenario_id,
        scenario_name,
        target_tier,
        plan_tier,
        baseline_customers,
        baseline_gross_revenue,
        baseline_discount_amount,
        baseline_net_revenue,
        baseline_total_cogs,
        baseline_gross_profit,
        projected_net_revenue,
        projected_cogs,
        projected_gross_profit,
        projected_gross_profit / nullif(projected_net_revenue, 0) as projected_gross_margin_pct,
        projected_gross_profit - baseline_gross_profit as gp_delta_vs_baseline
    from projected_profit

)

select *
from final
order by scenario_id, plan_tier
