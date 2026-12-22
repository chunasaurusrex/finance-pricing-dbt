select
    customer_id,
    billing_month,
    count(*) as row_count
from {{ ref('fct_customer_monthly_pnl')}}
group by customer_id, billing_month
having count(*) > 1

