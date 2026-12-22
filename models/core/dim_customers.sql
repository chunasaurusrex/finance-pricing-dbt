with customers as (

    select *
    from {{ ref('stg_customers') }}

),

ranked_subscriptions as (

    select
        customer_id,
        plan_tier,
        row_number() over (
            partition by customer_id
            order by effective_start_date asc, subscription_id asc
        ) as rn_asc,
        row_number() over (
            partition by customer_id
            order by effective_start_date desc, subscription_id desc
        ) as rn_desc


    from {{ ref('stg_subscriptions') }}

),

customer_tiers as (

    select
        customer_id,
        max(case when rn_asc = 1 then plan_tier end) as initial_plan_tier,
        max(case when rn_desc = 1 then plan_tier end)  as latest_plan_tier

    from ranked_subscriptions
    group by customer_id

)

select
    c.customer_id,
    c.company_name,
    c.segment,
    c.region,
    c.signup_date,
    t.initial_plan_tier,
    t.latest_plan_tier

from customers as c
left join customer_tiers as t
    on c.customer_id = t.customer_id