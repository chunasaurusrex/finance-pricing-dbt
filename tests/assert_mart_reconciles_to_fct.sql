with fct_totals as (

    select
        sum(net_revenue) as fct_net_revenue,
        sum(total_cogs) as fct_total_cogs
    from {{ ref('fct_customer_monthly_pnl') }}

),

mart_totals as (

    select
        sum(actual_net_revenue) as mart_net_revenue,
        sum(actual_total_cogs) as mart_total_cogs
    from {{ ref('mart_gross_profit_variance') }}

)

select
    f.fct_net_revenue,
    m.mart_net_revenue,
    abs(m.mart_net_revenue - f.fct_net_revenue) as rev_abs_diff,
    f.fct_total_cogs,
    m.mart_total_cogs,
    abs(m.mart_total_cogs - f.fct_total_cogs) as cogs_abs_diff
from fct_totals as f
cross join mart_totals as m
where abs(m.mart_net_revenue - f.fct_net_revenue) >= 0.01
   or abs(m.mart_total_cogs - f.fct_total_cogs) >= 0.01
