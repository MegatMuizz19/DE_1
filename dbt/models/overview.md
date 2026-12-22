{% docs __overview__ %}

# DE_1: retail sales platform

Synthetic retail transactions flow from a mock API, through an S3 landing bucket, into PostgreSQL.
dbt then builds three layers:

| Layer | Job |
|---|---|
| staging | Real data types; no rows removed |
| intermediate | Quality rules, quarantine, newest version of each sale |
| marts | Star schema for analysis |

**Star schema:** `fct_sales` links to `dim_customers`, `dim_products`, `dim_date` and
`dim_location`.

`fct_sales` holds sales in every order status. For revenue, filter `order_status = 'completed'`.

Click the round blue button at the bottom right to see how the models connect.

{% enddocs %}
