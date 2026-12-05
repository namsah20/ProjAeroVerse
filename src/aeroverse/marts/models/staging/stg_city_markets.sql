select cast(code as integer) as code, description
from read_parquet('{{ var("parquet_dir") | replace("'", "''") }}/lookups/city_markets.parquet')
