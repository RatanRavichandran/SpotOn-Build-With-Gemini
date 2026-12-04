"""BigQuery schemas for the Spot On log tables. Plain constants: (name, type, mode) tuples."""

STATEMENTS_COLUMNS = [
    ("call_id", "STRING", "REQUIRED"),
    ("ts", "TIMESTAMP", "REQUIRED"),
    ("source", "STRING", "NULLABLE"),  # test|replay|talk|live
    ("lang", "STRING", "NULLABLE"),
    ("noise", "STRING", "NULLABLE"),
    ("speaker", "STRING", "NULLABLE"),
    ("type", "STRING", "NULLABLE"),
    ("product_id", "STRING", "NULLABLE"),
    ("text", "STRING", "NULLABLE"),
    ("result", "STRING", "NULLABLE"),
    ("confidence", "FLOAT", "NULLABLE"),
    ("seriousness", "STRING", "NULLABLE"),
    ("action", "STRING", "NULLABLE"),
    ("note_color", "STRING", "NULLABLE"),
    ("fixed", "BOOL", "NULLABLE"),
    ("latency_ms", "INTEGER", "NULLABLE"),
    ("stage_ms", "JSON", "NULLABLE"),
    ("source_record", "STRING", "NULLABLE"),
]

CALLS_COLUMNS = [
    ("call_id", "STRING", "REQUIRED"),
    ("ts", "TIMESTAMP", "REQUIRED"),
    ("source", "STRING", "NULLABLE"),
    ("lang", "STRING", "NULLABLE"),
    ("noise", "STRING", "NULLABLE"),
    ("duration_s", "FLOAT", "NULLABLE"),
    ("checked", "INTEGER", "NULLABLE"),
    ("notes", "INTEGER", "NULLABLE"),
    ("fixed", "INTEGER", "NULLABLE"),
    ("alerts", "INTEGER", "NULLABLE"),
    ("ended_by", "STRING", "NULLABLE"),
]

TABLES = {"statements": STATEMENTS_COLUMNS, "calls": CALLS_COLUMNS}
