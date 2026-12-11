"""The llm_calls table: which job / unit a call belongs to, one row per model request, its SQL
(usage.queries: the DDL, every statement UsageStore runs, its filters and groupings), the
never-raising UsageStore, a job's usage totals.
"""
