with actuals_by_tier as (

    -- CTE 1: Aggregate {{ ref('fct_customer_monthly_pnl') }} to billing_month x plan_tier.

    select
        billing_month,
        plan_tier,
        count(*) as actual_customers,
        sum(gross_revenue) as actual_gross_revenue,
        sum(discount_amount) as actual_discount_amount,
        sum(credit_refund_amount) as actual_credit_refund_amount,
        sum(net_revenue) as actual_net_revenue,
        sum(total_cogs) as actual_total_cogs,
        sum(gross_profit) as actual_gross_profit
    from {{ ref('fct_customer_monthly_pnl') }}
    group by billing_month, plan_tier

),





actuals_and_plan as (

    -- CTE 2: Join actuals_by_tier to {{ ref('seed_plan_targets') }} on billing_month and plan_tier,

    select
        s.billing_month,
        s.plan_tier,
        tier.actual_customers,
        tier.actual_gross_revenue,
        tier.actual_discount_amount,
        tier.actual_credit_refund_amount,
        tier.actual_net_revenue,
        tier.actual_total_cogs,
        tier.actual_gross_profit,
        s.plan_customers,
        s.plan_net_revenue,
        s.plan_total_cogs,
        s.plan_gross_profit,
        sum (tier.actual_customers) over(
            partition by s.billing_month) as total_actual_customers,
        sum(s.plan_customers) over(
            partition by s.billing_month) as total_plan_customers


    from {{ ref('seed_plan_targets') }} as s
    left join actuals_by_tier as tier
    on s.billing_month = tier.billing_month and s.plan_tier = tier.plan_tier

),


unit_economics as (

    -- CTE 3: Compute tier mix shares and per-customer unit economics with NULLIF(..., 0) guards.

    select
        ap.billing_month,
        ap.plan_tier,
        ap.actual_customers,
        ap.actual_gross_revenue,
        ap.actual_discount_amount,
        ap.actual_credit_refund_amount,
        ap.actual_net_revenue,
        ap.actual_total_cogs,
        ap.actual_gross_profit,
        ap.plan_customers,
        ap.plan_net_revenue,
        ap.plan_total_cogs,
        ap.plan_gross_profit,
        ap.total_actual_customers,
        ap.total_plan_customers,
        ap.actual_customers / nullif(cast(ap.total_actual_customers as double), 0) as actual_mix_share,
        ap.plan_customers / nullif(cast(ap.total_plan_customers as double), 0) as plan_mix_share,
        ap.actual_net_revenue / nullif(cast(ap.actual_customers as double), 0) as actual_net_rev_per_customer,
        ap.actual_total_cogs / nullif(cast(ap.actual_customers as double), 0) as actual_cogs_per_customer,
        ap.actual_gross_profit / nullif(cast(ap.actual_customers as double), 0) as actual_gp_per_customer,
        ap.plan_net_revenue / nullif(cast(ap.plan_customers as double), 0) as plan_net_rev_per_customer,
        ap.plan_total_cogs / nullif(cast(ap.plan_customers as double), 0) as plan_cogs_per_customer,
        ap.plan_gross_profit / nullif(cast(ap.plan_customers as double), 0) as plan_gp_per_customer


    from actuals_and_plan as ap




),




with_prior_period as (


    -- CTE 4: Pull prior-month actuals, company totals, mix share, and unit economics using LAG()

    select
        ue.*,
        lag(ue.actual_customers) over (
            partition by ue.plan_tier
            order by ue.billing_month asc
        ) as prior_customers,
        lag(ue.actual_net_revenue) over (
            partition by ue.plan_tier
            order by ue.billing_month asc
        ) as prior_net_revenue,
        lag(ue.actual_total_cogs) over (
            partition by ue.plan_tier
            order by ue.billing_month asc
        ) as prior_total_cogs,
        lag(ue.actual_gross_profit) over (
            partition by ue.plan_tier
            order by ue.billing_month asc
        ) as prior_gross_profit,
        lag(ue.total_actual_customers) over (
            partition by ue.plan_tier
            order by ue.billing_month asc
        ) as total_prior_customers,
        lag(ue.actual_mix_share) over (
            partition by ue.plan_tier
            order by ue.billing_month asc
        ) as prior_mix_share,
        lag(ue.actual_net_rev_per_customer) over (
            partition by ue.plan_tier
            order by ue.billing_month asc
        ) as prior_net_rev_per_customer,
        lag(ue.actual_cogs_per_customer) over (
            partition by ue.plan_tier
            order by ue.billing_month asc
        ) as prior_cogs_per_customer,
        lag(ue.actual_gp_per_customer) over (
            partition by ue.plan_tier
            order by ue.billing_month asc
        ) as prior_gp_per_customer
    from unit_economics as ue

),

final as (

    -- CTE 5: Compute composite grain key, gross margins, exact 4-bucket additive GP bridge vs. Plan,
    --        and MoM GP bridge vs. Prior Period.
    -- Output columns:
    --   - cast(billing_month as varchar) || '|' || plan_tier as month_tier_key
    --   - All base actuals, plan, and prior-period columns from with_prior_period
    --   - actual_gross_margin_pct, plan_gross_margin_pct (using nullif(..., 0))
    --   - total_gp_var: actual_gross_profit - plan_gross_profit
    --   - volume_var: (total_actual_customers - total_plan_customers) * plan_mix_share * plan_gp_per_customer
    --   - mix_var:    total_actual_customers * (actual_mix_share - plan_mix_share) * plan_gp_per_customer
    --   - price_var:  actual_customers * (actual_net_rev_per_customer - plan_net_rev_per_customer)
    --   - cogs_var:   -1 * actual_customers * (actual_cogs_per_customer - plan_cogs_per_customer)
    --   - mom_gp_var: actual_gross_profit - prior_gross_profit
    --   - mom_volume_var, mom_mix_var, mom_price_var, mom_cogs_var (same 4-bucket math vs. prior period)

    -- TODO (CTE 5): write final here

    select
    cast(p.billing_month as varchar) || '|' || p.plan_tier as month_tier_key,
    p.*,
    p.actual_gross_profit / nullif(p.actual_net_revenue, 0) as actual_gross_margin_pct,
    p.plan_gross_profit / nullif(p.plan_net_revenue, 0) as plan_gross_margin_pct,
    p.actual_gross_profit - p.plan_gross_profit as total_gp_var,
    (p.total_actual_customers - p.total_plan_customers) * p.plan_mix_share * p.plan_gp_per_customer as volume_var,
    p.total_actual_customers * (p.actual_mix_share - p.plan_mix_share) * p.plan_gp_per_customer as mix_var,
    p.actual_customers * (p.actual_net_rev_per_customer - p.plan_net_rev_per_customer) as price_var,
    -1 * p.actual_customers * (p.actual_cogs_per_customer - p.plan_cogs_per_customer) as cogs_var,
    p.actual_gross_profit - p.prior_gross_profit as mom_gp_var,
    (p.total_actual_customers - p.total_prior_customers) * p.prior_mix_share * p.prior_gp_per_customer as mom_volume_var,
    p.total_actual_customers * (p.actual_mix_share - p.prior_mix_share) * p.prior_gp_per_customer as mom_mix_var,
    p.actual_customers * (p.actual_net_rev_per_customer - p.prior_net_rev_per_customer) as mom_price_var,
    -1 * p.actual_customers * (p.actual_cogs_per_customer - p.prior_cogs_per_customer) as mom_cogs_var



    from with_prior_period as p



)

select *
from final

