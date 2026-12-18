with source as (

    select *
    from {{source('raw', 'raw_subscriptions')}}
),


cleaned_subscriptions as (
    select
    subscription_id,
    customer_id,
    case lower(trim(plan_tier))
        when 'starter' then 'Starter'
        when 'growth' then 'Growth'
        when 'enterprise' then 'Enterprise'
        else trim(plan_tier)
    end as plan_tier,
    cast(monthly_list_price as decimal(18,2)) as monthly_list_price,
    cast(discount_pct as decimal(10,4)) as discount_pct,
    cast(effective_start_date as date) as effective_start_date,
    cast(effective_end_date as date) as effective_end_date
    from source
)

select * from cleaned_subscriptions

