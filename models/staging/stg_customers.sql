with source as (

    select *
    from {{source('raw', 'raw_customers')}}
),

trimmed_customers as (
    select
    customer_id,
    trim(company_name) as company_name,
    case lower(trim(segment))
        when 'smb' then 'SMB'
        when 'mid-market' then 'Mid-Market'
        when 'enterprise' then 'Enterprise'
        else trim(segment)
    end as segment,
    case lower(trim(region))
        when 'midwest' then 'Midwest'
        when 'northeast' then 'Northeast'
        when 'south' then 'South'
        when 'west' then 'West'
        else trim(region)
    end as region,
    cast(signup_date as date) as signup_date
    from source
)

select * from trimmed_customers