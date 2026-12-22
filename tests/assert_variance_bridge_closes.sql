select
    billing_month,
    plan_tier,
    total_gp_var,
    (volume_var + mix_var + price_var + cogs_var) as bridge_sum,
    abs((volume_var + mix_var + price_var + cogs_var) - total_gp_var) as abs_diff
from {{ ref('mart_gross_profit_variance') }}
where abs((volume_var + mix_var + price_var + cogs_var) - total_gp_var) >= 0.01
