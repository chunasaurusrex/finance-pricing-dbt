with source as (

    select *
    from {{ source('raw', 'raw_billing_events') }}

),

ranked as (

    select
        billing_event_id,
        invoice_id,
        customer_id,
        cast(event_date as date) as event_date,
        cast(billing_month as date) as billing_month,
        lower(trim(event_type)) as event_type,
        cast(gross_amount as decimal(18, 2)) as gross_amount,
        cast(discount_amount as decimal(18, 2)) as discount_amount,
        cast(net_amount as decimal(18, 2)) as raw_net_amount,
        cast(ingested_at as timestamp) as ingested_at,
        row_number() over (
            partition by billing_event_id
            order by ingested_at desc
        ) as row_num
    from source

),

deduplicated as (

    select
        billing_event_id,
        invoice_id,
        customer_id,
        event_date,
        billing_month,
        event_type,
        gross_amount,
        discount_amount,
        case
            when event_type in ('subscription_fee', 'processing_fee')
                then cast(gross_amount - discount_amount as decimal(18, 2))
            else raw_net_amount
        end as net_amount,
        ingested_at
    from ranked
    where row_num = 1

)

select * from deduplicated
