select *
from (
    values
        ('A', 'Carrier'),
        ('B', 'Weather'),
        ('C', 'National Air System'),
        ('D', 'Security')
) as reasons (cancellation_code, cancel_reason)
