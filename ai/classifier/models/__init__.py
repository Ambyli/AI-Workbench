"""The model registry, models.yaml: its schema (each block beside its keys: models.confidence for
confidence:, models._fast for fast:, the entry and the file), the load checks, Registry /
get_registry / use_registry (models.registry), ModelSpec (an entry ready to call, its reasoning line
included), check_model_id and model_id_field. Which model a unit runs on is models.registry.model_for;
the system prompt that carries a reasoning line is prompt.frame._system_prompt.
"""
