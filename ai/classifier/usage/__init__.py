"""The llm_calls table: which job / unit a call belongs to, one row per model request, its DDL and
SQL fragments (usage.queries; UsageStore writes its eight statements inline), the never-raising
UsageStore, a job's usage totals.
"""
