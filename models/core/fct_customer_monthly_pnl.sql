with billings as (

    select *
    from {{ ref('fct_billing_events') }}

),


customers as (

    select *
    from {{ ref('dim_customers') }}

),

usage as (

    select *
    from {{ ref('stg_usage_cogs')}}
),

subscriptions as (

    select *
    from {{ ref('stg_subscriptions')}}
),

billing_monthly as (

    select 
        customer_id,
        billing_month,
        sum(case when event_type in ('subscription_fee', 'processing_fee') then gross_amount else 0 end) as gross_revenue,
        sum(discount_amount) as discount_amount,
        sum(case when event_type in ('credit_memo', 'refund') then net_amount else 0 end) as credit_refund_amount,
        sum(net_amount) as net_revenue
    from billings
    group by customer_id, billing_month
),


usage_monthly as (

    select
        customer_id,
        usage_month as billing_month,
        sum(transaction_count) as transaction_count,
        sum(payment_volume_usd) as payment_volume_usd,
        sum(processing_cogs_usd) as processing_cogs_usd,
        sum(hosting_cogs_usd) as hosting_cogs_usd,
        sum(total_cogs_usd) as total_cogs
    from usage
    group by customer_id, usage_month

),


customer_month_spine as (

    select customer_id, billing_month from billing_monthly
    union
    select customer_id, billing_month from usage_monthly

),

monthly_active_plan_ranked as (

    select
        spine.customer_id as customer_id,
        spine.billing_month as billing_month,
        s.plan_tier as plan_tier,
        row_number() over(
            partition by spine.customer_id, spine.billing_month
            order by s.effective_start_date desc, s.subscription_id desc
        ) as rn
   
    from customer_month_spine as spine
    left join subscriptions as s
    on s.customer_id = spine.customer_id
    and date_trunc('month', s.effective_start_date) <= spine.billing_month
    and coalesce(s.effective_end_date, date '9999-12-31') >= spine.billing_month




),

monthly_active_plan as (

    select
        customer_id,
        billing_month,
        plan_tier
    
    from monthly_active_plan_ranked where rn = 1
),





final as (

    -- CTE 5: Join all 1-row-per-customer-month CTEs onto customer_month_spine,
    --        plus dim_customers for segment and region.
    -- Left join:
    --   - monthly_active_plan (p) on customer_id and billing_month
    --   - billing_monthly (b) on customer_id and billing_month
    --   - usage_monthly (u) on customer_id and billing_month
    --   - {{ ref('dim_customers') }} (c) on customer_id
    -- Columns to output:
    --   - customer_id || '|' || cast(billing_month as varchar) as customer_month_key
    --   - customer_id, billing_month, plan_tier, segment, region
    --   - coalesce(..., 0.00) on revenue/COGS measures (gross_revenue, discount_amount,
    --     credit_refund_amount, net_revenue, transaction_count, payment_volume_usd,
    --     processing_cogs_usd, hosting_cogs_usd, total_cogs)
    --   - gross_profit: net_revenue - total_cogs
    --   - gross_margin_pct: gross_profit / nullif(net_revenue, 0)

    -- TODO (CTE 5): write final here


    select

        spine.customer_id || '|' || cast(spine.billing_month as varchar) as customer_month_key,
        spine.customer_id as customer_id,
        spine.billing_month as billing_month,
        p.plan_tier as plan_tier,
        c.segment as segment,
        c.region as region,
        coalesce(b.gross_revenue, 0.00) as gross_revenue,
        coalesce(b.discount_amount, 0.00) as discount_amount,
        coalesce(b.credit_refund_amount, 0.00) as credit_refund_amount,
        coalesce(b.net_revenue, 0.00) as net_revenue,
        coalesce(u.transaction_count, 0) as transaction_count,
        coalesce(u.payment_volume_usd, 0.00) as payment_volume_usd,
        coalesce(u.processing_cogs_usd, 0.00) as processing_cogs_usd,
        coalesce(u.hosting_cogs_usd, 0.00) as hosting_cogs_usd,
        coalesce(u.total_cogs, 0.00) as total_cogs        


    from customer_month_spine as spine
    left join monthly_active_plan as p
    on spine.customer_id = p.customer_id and spine.billing_month = p.billing_month
    left join billing_monthly as b
    on spine.customer_id = b.customer_id and spine.billing_month = b.billing_month
    left join usage_monthly as u
    on spine.customer_id = u.customer_id and spine.billing_month = u.billing_month
    left join customers as c
    on spine.customer_id = c.customer_id

)

select
    *,
    net_revenue - total_cogs as gross_profit,
    (net_revenue - total_cogs) / nullif(net_revenue, 0) as gross_margin_pct
from final
