with billings as (

    select *
    from {{ ref('stg_billing_events') }}

),


customers as (

    select *
    from {{ ref('dim_customers') }}

)


select
    b.billing_event_id,
    b.invoice_id,
    b.customer_id,
    b.event_date,
    b.billing_month,
    b.event_type,
    b.gross_amount,
    b.discount_amount,
    b.net_amount,
    b.ingested_at,
    c.segment,
    c.region

from billings as b
left join customers as c
    on b.customer_id = c.customer_id
