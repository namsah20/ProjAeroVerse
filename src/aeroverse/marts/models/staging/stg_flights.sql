select *
from read_parquet(
    '{{ var("parquet_dir") | replace("'", "''") }}/flights/*/*/*.parquet',
    hive_partitioning = true
)
