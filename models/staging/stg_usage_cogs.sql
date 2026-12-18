with source as (
    select *
    from {{source('raw', 'raw_usage_cogs')}}
),

cleaned_usage_cogs as (

    select

    usage_id,
    customer_id,
    cast(usage_month as date) as usage_month,
    lower(trim(payment_rail)) as payment_rail,
    cast(transaction_count as integer) as transaction_count,
    cast(payment_volume_usd as decimal(18,2)) as payment_volume_usd,
    cast(processing_cogs_usd as decimal(18,2)) as processing_cogs_usd,
    hosting_cogs_usd is null as had_null_hosting_cogs,
    cast(coalesce(hosting_cogs_usd, 0.00) as decimal(18, 2)) as hosting_cogs_usd,
    cast(processing_cogs_usd + coalesce(hosting_cogs_usd, 0.00) as decimal(18, 2)) as total_cogs_usd

    from source
)

select * from cleaned_usage_cogs