with raw_ranked as (

    select
        billing_event_id,
        cast(net_amount as decimal(18, 2)) as net_amount,
        row_number() over (
            partition by billing_event_id
            order by ingested_at desc
        ) as rn
    from {{ source('raw', 'raw_billing_events') }}

),

raw_total as (

    select sum(net_amount) as raw_net_total
    from raw_ranked
    where rn = 1
    
),

fct_total as (

    select
        sum(net_amount) as fct_net_total
    from {{ ref('fct_billing_events') }}

)

select
    r.raw_net_total,
    f.fct_net_total,
    abs(f.fct_net_total - r.raw_net_total) as abs_diff
from raw_total as r
cross join fct_total as f
where abs(f.fct_net_total-r.raw_net_total) > 0.01