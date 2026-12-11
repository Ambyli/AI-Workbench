# classifier request and response schemas

Generated from [`classifier.schemas.json`](classifier.schemas.json) by `uv run --no-sync python scripts/api_schemas.py render` (root `CLAUDE.md` § Postman collections) — edit that file, never this one; an entry whose `$comment` says `generated from …` comes from the code and is rewritten by the service's `test_api_schemas.py`. An error status not listed under an endpoint answers the generic error body the Postman collection's description names. Each endpoint's prose: [`API.md`](API.md).

## `GET /v1/classifier/health`

Liveness only.

Response `200` (`application/json`):

```json
{
  "type": "object",
  "additionalProperties": false,
  "required": ["status"],
  "properties": {
    "status": {"const": "ok"}
  }
}
```

## `GET /v1/classifier/models`

Never a key value.

Response `200` (`application/json`):

```json
{
  "type": "object",
  "additionalProperties": false,
  "required": ["default", "escalation", "models"],
  "properties": {
    "default": {"type": "string", "description": "The registry default"},
    "escalation": {
      "type": "object",
      "description": "The ONE entry an options.mode \"adaptive\" criterion escalates to (CLASSIFIER_ESCALATION_MODEL, else the default; `Registry.escalation`, `ModelSpec.where`) — where adaptive may send pages, an external host included",
      "additionalProperties": false,
      "required": ["id", "host", "authenticated", "available"],
      "properties": {
        "id": {"type": "string", "description": "Its registry id (one of `models`)"},
        "host": {"type": ["string", "null"], "description": "Where its requests' pages and text GO"},
        "authenticated": {"type": "boolean", "description": "Whether a key is sent (never the key)"},
        "available": {
          "type": "boolean",
          "description": "False while its API key variable is unset: adaptive is then a 400 at submit"
        }
      }
    },
    "models": {
      "type": "array",
      "items": {
        "type": "object",
        "description": "One models.yaml entry (`models.runtime.ModelSpec.public`)",
        "additionalProperties": false,
        "required": [
          "id",
          "description",
          "served_name",
          "endpoint",
          "authenticated",
          "available",
          "unavailable_reason",
          "vision",
          "max_images_per_prompt",
          "supports",
          "reasoning",
          "text_char_budget",
          "max_tokens",
          "timeout_s",
          "max_concurrent",
          "in_flight",
          "confidence",
          "fast"
        ],
        "properties": {
          "id": {
            "type": "string",
            "description": "What a request's `model` and a criterion's `options.model` name"
          },
          "description": {"type": "string"},
          "served_name": {"type": "string", "description": "Sent as the body's `model`"},
          "endpoint": {
            "type": "object",
            "description": "Where a request's pages and text GO",
            "additionalProperties": false,
            "required": ["scheme", "host", "port"],
            "properties": {
              "scheme": {"type": "string"},
              "host": {"type": ["string", "null"]},
              "port": {"type": ["integer", "null"]}
            }
          },
          "authenticated": {
            "type": "boolean",
            "description": "Whether a key is sent (never the key)"
          },
          "available": {"type": "boolean"},
          "unavailable_reason": {"type": ["string", "null"]},
          "vision": {"type": "boolean"},
          "max_images_per_prompt": {"type": "integer", "minimum": 0},
          "supports": {
            "type": "object",
            "additionalProperties": false,
            "required": [
              "boxes",
              "references",
              "contrastive_references",
              "text_only_scoring",
              "fast"
            ],
            "properties": {
              "boxes": {"type": "boolean"},
              "references": {"type": "boolean"},
              "contrastive_references": {"type": "boolean"},
              "text_only_scoring": {"type": "boolean"},
              "fast": {
                "type": "boolean",
                "description": "options.mode \"fast\" may run here: the entry has a models.yaml `fast` block"
              }
            }
          },
          "reasoning": {
            "type": "object",
            "additionalProperties": false,
            "required": ["style"],
            "properties": {
              "style": {"enum": ["chat_template_kwargs", "system_line", "none"]},
              "key": {"type": "string"},
              "value": {"type": "string"}
            }
          },
          "text_char_budget": {"type": "integer"},
          "max_tokens": {
            "type": "object",
            "additionalProperties": false,
            "required": ["score", "box", "select", "describe"],
            "properties": {
              "score": {"type": "integer"},
              "box": {"type": "integer"},
              "select": {"type": "integer"},
              "describe": {"type": "integer"}
            }
          },
          "timeout_s": {"type": "number"},
          "max_concurrent": {"type": "integer", "minimum": 1},
          "in_flight": {"type": "integer", "minimum": 0, "description": "Requests in flight now"},
          "confidence": {
            "type": "object",
            "additionalProperties": false,
            "required": ["method", "headline", "calibrated"],
            "properties": {
              "method": {"enum": ["logprobs", "sampling", "stated"]},
              "headline": {"enum": ["stated", "calibrated"]},
              "calibrated": {"type": "boolean", "description": "A calibration is fitted"}
            }
          },
          "fast": {
            "type": ["object", "null"],
            "description": "The one-token readout (options.mode \"fast\", and the readout an \"adaptive\" criterion starts with; `FastConfig.public`): null without a models.yaml `fast` block — never the body extras",
            "additionalProperties": false,
            "required": [
              "top_logprobs",
              "min_coverage",
              "max_unseen_mass",
              "alphabet",
              "label_cap",
              "calibrated",
              "escalate_below",
              "prefill"
            ],
            "properties": {
              "top_logprobs": {
                "type": "integer",
                "minimum": 11,
                "description": "Alternatives asked for at the answer position (never above the server's --max-logprobs)"
              },
              "min_coverage": {
                "type": "number",
                "minimum": 0,
                "maximum": 1,
                "description": "Below this share of the answer position's probability on the labels, the readout is incomplete (the unit errors in mode fast; mode adaptive escalates)"
              },
              "max_unseen_mass": {
                "type": "number",
                "exclusiveMinimum": 0,
                "maximum": 1,
                "description": "The probability cap: at or above it, the readout's estimate of what labels missing from the top-k hold (unseen_bound, a heuristic), the readout is refused (the unit errors in mode fast; mode adaptive escalates)"
              },
              "alphabet": {
                "type": "string",
                "minLength": 2,
                "description": "The readout letters a label answer's labels are listed with, in order (fast.alphabet; default A-Z then a-z)"
              },
              "label_cap": {
                "type": "integer",
                "minimum": 1,
                "description": "The most labels a label answer's fast readout names with one letter each: min(len(alphabet), top_logprobs - 1); above it the readout writes number codes (GET /answer-types readout)"
              },
              "calibrated": {
                "type": "object",
                "description": "Which fast.calibration leaves are fitted, keyed by answer type, then a label's kind (fast.calibration's own nesting), plus `value` (always false: no leaf yet) and `verify` (the box loop's fast verify)",
                "additionalProperties": false,
                "required": ["rating", "hits", "label", "value", "verify"],
                "properties": {
                  "rating": {"type": "boolean"},
                  "hits": {
                    "type": "boolean",
                    "description": "the one-digit hits readout's temperature"
                  },
                  "label": {
                    "type": "object",
                    "additionalProperties": false,
                    "required": ["yesno", "choice", "levels"],
                    "properties": {
                      "yesno": {"type": "boolean"},
                      "choice": {"type": "boolean"},
                      "levels": {"type": "boolean"}
                    }
                  },
                  "value": {
                    "type": "boolean",
                    "const": false,
                    "description": "always false: a value answer's fast confidence (the probability of the whole written answer) is uncalibrated — fast.calibration has no value leaf yet (its form is left to its fitting step); shown like the other unfitted leaves"
                  },
                  "verify": {
                    "type": "boolean",
                    "description": "the box loop's fast verify readout's temperature (options.boxes.mode fast; not an answer type, so no escalate_below)"
                  }
                }
              },
              "escalate_below": {
                "type": "object",
                "description": "The 0-100 readout confidence under which an options.mode \"adaptive\" criterion on this entry escalates (its options.escalate_below wins), keyed by answer type, then a label's kind (a value answer's leaf beside them); every leaf is filled in at load (one the entry leaves out is the service default, 80). A fitted rating threshold holds for the default bands only.",
                "additionalProperties": false,
                "required": ["rating", "hits", "label", "value"],
                "properties": {
                  "rating": {"type": "integer", "minimum": 0, "maximum": 100},
                  "hits": {"type": "integer", "minimum": 0, "maximum": 100},
                  "label": {
                    "type": "object",
                    "additionalProperties": false,
                    "required": ["yesno", "choice", "levels"],
                    "properties": {
                      "yesno": {"type": "integer", "minimum": 0, "maximum": 100},
                      "choice": {"type": "integer", "minimum": 0, "maximum": 100},
                      "levels": {"type": "integer", "minimum": 0, "maximum": 100}
                    }
                  },
                  "value": {
                    "type": "integer",
                    "minimum": 0,
                    "maximum": 100,
                    "description": "a value answer's written readout (the probability of the whole written answer)"
                  }
                }
              },
              "prefill": {
                "type": ["object", "null"],
                "description": "null = no number path on this entry (a hits readout that needs the number written out, more than one digit, is a 400); else the digit branches the readout did not write are resolved by prefilled continuation readouts (call kind resolve) — never the body extras",
                "additionalProperties": false,
                "required": ["min_mass", "max_calls", "end_tokens"],
                "properties": {
                  "min_mass": {
                    "type": "number",
                    "exclusiveMinimum": 0,
                    "exclusiveMaximum": 1,
                    "description": "an open branch under this path probability is not followed (it stays unresolved, toward the probability cap)"
                  },
                  "max_calls": {
                    "type": "integer",
                    "minimum": 1,
                    "description": "the most continuation readouts one unit may post"
                  },
                  "end_tokens": {
                    "type": "array",
                    "minItems": 1,
                    "items": {"type": "string", "minLength": 1},
                    "description": "token texts that end a written number besides an empty / whitespace-only token"
                  }
                }
              }
            }
          }
        }
      },
      "description": "In models.yaml order"
    }
  }
}
```

## `GET /v1/classifier/criterion-types`

Response `200` (`application/json`):

```json
{
  "type": "object",
  "description": "Every criterion type's options (JSON Schema, defaults, caps) and the shape of its `detail` — the live answer for THIS container",
  "additionalProperties": false,
  "required": [
    "shared_fields",
    "aggregate",
    "types",
    "reference",
    "box_loop",
    "model",
    "mode",
    "answer",
    "detector_configured",
    "aggregate_detail"
  ],
  "properties": {
    "shared_fields": {
      "type": "object",
      "additionalProperties": {"type": "string"}
    },
    "aggregate": {
      "type": "object",
      "additionalProperties": false,
      "required": [
        "levels",
        "rules",
        "defaults",
        "excluded",
        "text_scope_document",
        "label_answers"
      ],
      "properties": {
        "levels": {
          "type": "object",
          "additionalProperties": {"type": "string"}
        },
        "rules": {
          "type": "object",
          "additionalProperties": {"type": "string"}
        },
        "defaults": {
          "type": "object",
          "additionalProperties": {
            "type": "object",
            "additionalProperties": false,
            "required": ["pages", "documents"],
            "properties": {
              "pages": {"type": "string"},
              "documents": {"type": "string"}
            }
          }
        },
        "excluded": {"type": "string"},
        "text_scope_document": {"type": "string"},
        "label_answers": {
          "type": "string",
          "description": "How the rules read a label answer (options.answer {type: label}): any / worst keep the member their rule picks by its verdict, whole — its own probability and confidence; mean mixes the members' distributions and judges the mixture — GET /answer-types"
        }
      }
    },
    "types": {
      "type": "object",
      "additionalProperties": false,
      "required": ["llm", "text", "detector", "cv"],
      "properties": {
        "llm": {
          "type": "object",
          "additionalProperties": false,
          "required": ["options_schema", "defaults", "caps", "result"],
          "properties": {
            "options_schema": {
              "type": "object",
              "additionalProperties": true,
              "description": "A JSON Schema: the type's options model (pydantic)"
            },
            "defaults": {
              "type": "object",
              "additionalProperties": true,
              "description": "The type's options as resolved for a criterion named `<name>`"
            },
            "caps": {
              "type": "object",
              "additionalProperties": {"type": "number"},
              "description": "The server's caps"
            },
            "result": {
              "type": "object",
              "description": "A type's `detail` declaration (`results.specification.ResultSpec.as_dict`)",
              "additionalProperties": false,
              "required": ["metric", "metric_from", "fields", "notes"],
              "properties": {
                "metric": {"type": "string"},
                "metric_from": {"enum": ["detail", "measurements", "score"]},
                "fields": {
                  "type": "object",
                  "additionalProperties": {
                    "type": "object",
                    "additionalProperties": false,
                    "required": ["kind", "description"],
                    "properties": {
                      "kind": {
                        "enum": [
                          "number",
                          "integer",
                          "string",
                          "boolean",
                          "array",
                          "object",
                          "string_or_number"
                        ]
                      },
                      "description": {"type": "string"},
                      "when": {"type": "string", "description": "Present only in this case"},
                      "stable": {"const": true},
                      "rebuilt": {
                        "const": true,
                        "description": "Rebuilt by every aggregate from all its members, under every rule (never one member's), and kept under `mean`"
                      },
                      "nullable": {"const": true}
                    }
                  }
                },
                "notes": {
                  "type": "array",
                  "items": {"type": "string"}
                }
              }
            }
          }
        },
        "text": {
          "type": "object",
          "additionalProperties": false,
          "required": ["options_schema", "defaults", "caps", "result"],
          "properties": {
            "options_schema": {
              "type": "object",
              "additionalProperties": true,
              "description": "A JSON Schema: the type's options model (pydantic)"
            },
            "defaults": {
              "type": "object",
              "additionalProperties": true,
              "description": "The type's options as resolved for a criterion named `<name>`"
            },
            "caps": {
              "type": "object",
              "additionalProperties": {"type": "number"},
              "description": "The server's caps"
            },
            "result": {
              "type": "object",
              "description": "A type's `detail` declaration (`results.specification.ResultSpec.as_dict`)",
              "additionalProperties": false,
              "required": ["metric", "metric_from", "fields", "notes"],
              "properties": {
                "metric": {"type": "string"},
                "metric_from": {"enum": ["detail", "measurements", "score"]},
                "fields": {
                  "type": "object",
                  "additionalProperties": {
                    "type": "object",
                    "additionalProperties": false,
                    "required": ["kind", "description"],
                    "properties": {
                      "kind": {
                        "enum": [
                          "number",
                          "integer",
                          "string",
                          "boolean",
                          "array",
                          "object",
                          "string_or_number"
                        ]
                      },
                      "description": {"type": "string"},
                      "when": {"type": "string", "description": "Present only in this case"},
                      "stable": {"const": true},
                      "rebuilt": {
                        "const": true,
                        "description": "Rebuilt by every aggregate from all its members, under every rule (never one member's), and kept under `mean`"
                      },
                      "nullable": {"const": true}
                    }
                  }
                },
                "notes": {
                  "type": "array",
                  "items": {"type": "string"}
                }
              }
            }
          }
        },
        "detector": {
          "type": "object",
          "additionalProperties": false,
          "required": ["options_schema", "defaults", "caps", "result"],
          "properties": {
            "options_schema": {
              "type": "object",
              "additionalProperties": true,
              "description": "A JSON Schema: the type's options model (pydantic)"
            },
            "defaults": {
              "type": "object",
              "additionalProperties": true,
              "description": "The type's options as resolved for a criterion named `<name>`"
            },
            "caps": {
              "type": "object",
              "additionalProperties": {"type": "number"},
              "description": "The server's caps"
            },
            "result": {
              "type": "object",
              "description": "A type's `detail` declaration (`results.specification.ResultSpec.as_dict`)",
              "additionalProperties": false,
              "required": ["metric", "metric_from", "fields", "notes"],
              "properties": {
                "metric": {"type": "string"},
                "metric_from": {"enum": ["detail", "measurements", "score"]},
                "fields": {
                  "type": "object",
                  "additionalProperties": {
                    "type": "object",
                    "additionalProperties": false,
                    "required": ["kind", "description"],
                    "properties": {
                      "kind": {
                        "enum": [
                          "number",
                          "integer",
                          "string",
                          "boolean",
                          "array",
                          "object",
                          "string_or_number"
                        ]
                      },
                      "description": {"type": "string"},
                      "when": {"type": "string", "description": "Present only in this case"},
                      "stable": {"const": true},
                      "rebuilt": {
                        "const": true,
                        "description": "Rebuilt by every aggregate from all its members, under every rule (never one member's), and kept under `mean`"
                      },
                      "nullable": {"const": true}
                    }
                  }
                },
                "notes": {
                  "type": "array",
                  "items": {"type": "string"}
                }
              }
            }
          }
        },
        "cv": {
          "type": "object",
          "additionalProperties": false,
          "required": ["options_schema", "defaults", "caps", "result"],
          "properties": {
            "options_schema": {
              "type": "object",
              "additionalProperties": true,
              "description": "A JSON Schema: the type's options model (pydantic)"
            },
            "defaults": {
              "type": "object",
              "additionalProperties": true,
              "description": "The type's options as resolved for a criterion named `<name>`"
            },
            "caps": {
              "type": "object",
              "additionalProperties": {"type": "number"},
              "description": "The server's caps"
            },
            "result": {
              "type": "object",
              "description": "A type's `detail` declaration (`results.specification.ResultSpec.as_dict`)",
              "additionalProperties": false,
              "required": ["metric", "metric_from", "fields", "notes"],
              "properties": {
                "metric": {"type": "string"},
                "metric_from": {"enum": ["detail", "measurements", "score"]},
                "fields": {
                  "type": "object",
                  "additionalProperties": {
                    "type": "object",
                    "additionalProperties": false,
                    "required": ["kind", "description"],
                    "properties": {
                      "kind": {
                        "enum": [
                          "number",
                          "integer",
                          "string",
                          "boolean",
                          "array",
                          "object",
                          "string_or_number"
                        ]
                      },
                      "description": {"type": "string"},
                      "when": {"type": "string", "description": "Present only in this case"},
                      "stable": {"const": true},
                      "rebuilt": {
                        "const": true,
                        "description": "Rebuilt by every aggregate from all its members, under every rule (never one member's), and kept under `mean`"
                      },
                      "nullable": {"const": true}
                    }
                  }
                },
                "notes": {
                  "type": "array",
                  "items": {"type": "string"}
                }
              }
            }
          }
        }
      }
    },
    "reference": {
      "type": "object",
      "additionalProperties": false,
      "required": [
        "options_schema",
        "defaults",
        "applies_to",
        "guided",
        "requires",
        "match",
        "caps",
        "requires_model",
        "fits",
        "combine"
      ],
      "properties": {
        "options_schema": {
          "type": "object",
          "additionalProperties": true,
          "description": "A JSON Schema: `ReferenceOptions`"
        },
        "defaults": {
          "type": "object",
          "description": "options.reference `{}` resolved for an llm criterion named `<name>` with the box loop on (its `boxes` the service defaults; null with the loop off, absent on cv)",
          "additionalProperties": false,
          "required": ["criterion", "combine", "boxes"],
          "properties": {
            "criterion": {"type": "string"},
            "combine": {"enum": ["any", "all", "mean"]},
            "boxes": {
              "type": "object",
              "additionalProperties": false,
              "required": ["ask", "refine", "verify", "text"],
              "properties": {
                "ask": {"type": "boolean"},
                "refine": {"type": "boolean"},
                "verify": {"type": "boolean"},
                "text": {"type": "boolean"}
              }
            }
          }
        },
        "applies_to": {"type": "string"},
        "guided": {
          "type": "string",
          "description": "Which criteria the references guide: only those with options.reference"
        },
        "requires": {"type": "string"},
        "match": {"type": "string"},
        "caps": {
          "type": "object",
          "additionalProperties": false,
          "required": ["max_per_request", "max_per_criterion"],
          "properties": {
            "max_per_request": {"type": "integer"},
            "max_per_criterion": {"type": "integer"}
          }
        },
        "requires_model": {"type": "string"},
        "fits": {
          "type": "string",
          "description": "Which stored examples guide which criterion (the fit rule)"
        },
        "combine": {
          "type": "object",
          "description": "How each answer type combines its guided calls (options.reference.combine; null = the type's default)",
          "additionalProperties": false,
          "required": ["rules", "label_choice_without_pass_labels", "default"],
          "properties": {
            "rules": {
              "type": "object",
              "description": "The rules each answer type takes, by type",
              "additionalProperties": false,
              "required": ["rating", "hits", "label", "value"],
              "properties": {
                "rating": {
                  "type": "array",
                  "items": {"enum": ["any", "all", "mean"]}
                },
                "hits": {
                  "type": "array",
                  "items": {"enum": ["any", "all", "mean"]}
                },
                "label": {
                  "type": "array",
                  "items": {"enum": ["any", "all", "mean"]}
                },
                "value": {
                  "type": "array",
                  "items": {"enum": ["any", "all", "mean"]}
                }
              }
            },
            "label_choice_without_pass_labels": {
              "type": "array",
              "items": {"enum": ["any", "all", "mean"]},
              "description": "The only rule of a choice without pass.labels (no verdict); its default too"
            },
            "default": {
              "enum": ["any", "all", "mean"],
              "description": "Every other answer's default"
            }
          }
        }
      }
    },
    "box_loop": {
      "type": "object",
      "additionalProperties": false,
      "required": [
        "applies_to",
        "options",
        "options_schema",
        "precedence",
        "service_defaults",
        "mode",
        "fast_marks_max_tokens",
        "marks_max",
        "score"
      ],
      "properties": {
        "applies_to": {"type": "string"},
        "options": {
          "type": "object",
          "description": "One line per setting, keyed by its path under options (boxes.* and reference.boxes.*)",
          "additionalProperties": {"type": "string"}
        },
        "options_schema": {
          "type": "object",
          "additionalProperties": true,
          "description": "A JSON Schema: `BoxOptions` (options.boxes as an object)"
        },
        "precedence": {"type": "string"},
        "service_defaults": {
          "type": "object",
          "description": "This container's env-var defaults, by path (boxes.mode has none)",
          "additionalProperties": false,
          "required": [
            "boxes.max_attempts",
            "boxes.refine",
            "boxes.verify_partial",
            "boxes.verify_min_span",
            "reference.boxes"
          ],
          "properties": {
            "boxes.max_attempts": {"type": "integer", "minimum": 1},
            "boxes.refine": {"enum": ["grid", "marks"]},
            "boxes.verify_partial": {"type": "boolean"},
            "boxes.verify_min_span": {"type": "number", "minimum": 0, "maximum": 1},
            "reference.boxes": {
              "type": "object",
              "additionalProperties": false,
              "required": ["ask", "refine", "verify", "text"],
              "properties": {
                "ask": {"type": "boolean"},
                "refine": {"type": "boolean"},
                "verify": {"type": "boolean"},
                "text": {"type": "boolean"}
              }
            }
          }
        },
        "mode": {
          "type": "object",
          "description": "options.boxes.mode: how the loop's calls answer",
          "additionalProperties": false,
          "required": ["values", "default", "fast_models", "fast", "identity"],
          "properties": {
            "values": {
              "type": "array",
              "items": {"enum": ["reasoned", "fast"]}
            },
            "default": {"const": "reasoned"},
            "fast_models": {
              "type": "array",
              "items": {"type": "string"},
              "description": "Where \"fast\" may run on THIS container: the available entries with a models.yaml `fast` block and vision, in file order"
            },
            "fast": {"type": "string", "description": "What boxes.mode \"fast\" does"},
            "identity": {"type": "string"}
          }
        },
        "fast_marks_max_tokens": {
          "type": "integer",
          "minimum": 2,
          "description": "The fast marks answer's token ceiling (CLASSIFIER_LLM_BBOX_FAST_MARKS_MAX_TOKENS)"
        },
        "marks_max": {"type": "integer"},
        "score": {"type": "string"}
      }
    },
    "model": {
      "type": "object",
      "additionalProperties": false,
      "required": ["applies_to", "precedence", "default", "models", "catalog", "identity"],
      "properties": {
        "applies_to": {"type": "string"},
        "precedence": {"type": "string"},
        "default": {"type": "string"},
        "models": {
          "type": "array",
          "items": {"type": "string"}
        },
        "catalog": {"type": "string"},
        "identity": {"type": "string"}
      }
    },
    "mode": {
      "type": "object",
      "description": "options.mode on llm criteria — per criterion only",
      "additionalProperties": false,
      "required": [
        "applies_to",
        "values",
        "default",
        "request_level",
        "fast_models",
        "fast",
        "adaptive",
        "escalation",
        "escalate_below",
        "identity",
        "box_loop"
      ],
      "properties": {
        "applies_to": {"type": "string"},
        "values": {
          "type": "array",
          "items": {"enum": ["reasoned", "fast", "adaptive"]}
        },
        "default": {"const": "reasoned"},
        "request_level": {"const": false, "description": "There is no request-level mode"},
        "fast_models": {
          "type": "array",
          "items": {"type": "string"},
          "description": "Where \"fast\" (and adaptive's readout) may run on THIS container: the available entries with a models.yaml `fast` block (GET /models supports.fast), in file order"
        },
        "fast": {"type": "string", "description": "What mode \"fast\" does"},
        "adaptive": {"type": "string", "description": "What mode \"adaptive\" does"},
        "escalation": {
          "type": "object",
          "description": "Where an adaptive criterion escalates on THIS container",
          "additionalProperties": false,
          "required": ["id", "available", "env", "catalog"],
          "properties": {
            "id": {"type": "string", "description": "The escalation model's registry id"},
            "available": {"type": "boolean", "description": "False: adaptive is a 400 at submit"},
            "env": {"type": "string", "description": "The env var that names it"},
            "catalog": {
              "type": "string",
              "description": "Where its host is shown (GET /models escalation)"
            }
          }
        },
        "escalate_below": {
          "type": "object",
          "description": "options.escalate_below: its bounds, the service default and how it resolves",
          "additionalProperties": false,
          "required": ["minimum", "maximum", "default", "resolution"],
          "properties": {
            "minimum": {"type": "integer"},
            "maximum": {"type": "integer"},
            "default": {
              "type": "integer",
              "description": "A models.yaml fast.escalate_below type the entry leaves out"
            },
            "resolution": {"type": "string"}
          }
        },
        "identity": {"type": "string"},
        "box_loop": {
          "type": "string",
          "description": "The box loop's own mode is options.boxes.mode (box_loop.mode)"
        }
      }
    },
    "answer": {
      "type": "object",
      "description": "options.answer: the answer types per criterion type — a pointer to GET /answer-types",
      "additionalProperties": false,
      "required": [
        "applies_to",
        "defaults",
        "types",
        "kinds",
        "rules",
        "catalog",
        "max_labels",
        "hits_max",
        "identity",
        "unit"
      ],
      "properties": {
        "applies_to": {"type": "string"},
        "defaults": {
          "type": "object",
          "description": "What options.answer null means, per criterion type",
          "additionalProperties": false,
          "required": ["llm", "text", "cv", "detector"],
          "properties": {
            "llm": {"enum": ["rating", "hits", "label", "value"]},
            "text": {"enum": ["rating", "hits", "label", "value"]},
            "cv": {"enum": ["rating", "hits", "label", "value"]},
            "detector": {"enum": ["rating", "hits", "label", "value"]}
          }
        },
        "types": {
          "type": "object",
          "additionalProperties": {
            "type": "array",
            "items": {"enum": ["rating", "hits", "label", "value"]}
          },
          "description": "The answer types each criterion type that takes options.answer takes, its default first (cv / detector: none — a fixed rating)"
        },
        "kinds": {
          "type": "array",
          "items": {"enum": ["yesno", "choice", "levels"]}
        },
        "rules": {
          "type": "object",
          "description": "The aggregate rules each answer type combines with",
          "additionalProperties": false,
          "required": ["rating", "hits", "label", "value"],
          "properties": {
            "rating": {
              "type": "array",
              "items": {"enum": ["any", "worst", "all", "mean", "sum"]}
            },
            "hits": {
              "type": "array",
              "items": {"enum": ["any", "worst", "all", "mean", "sum"]}
            },
            "label": {
              "type": "array",
              "items": {"enum": ["any", "worst", "all", "mean", "sum"]}
            },
            "value": {
              "type": "array",
              "items": {"enum": ["any", "worst", "all", "mean", "sum"]}
            }
          }
        },
        "catalog": {
          "type": "string",
          "description": "Where each type is described (GET /answer-types)"
        },
        "max_labels": {
          "type": "integer",
          "minimum": 2,
          "description": "CLASSIFIER_ANSWER_MAX_LABELS on THIS container"
        },
        "hits_max": {
          "type": "integer",
          "minimum": 1,
          "description": "CLASSIFIER_HITS_CAP on THIS container"
        },
        "identity": {
          "type": "string",
          "description": "How options.answer enters a criterion's identity"
        },
        "unit": {
          "type": "string",
          "description": "What detail.unit / aggregate.units report (units.wording.UNIT_NOTE)"
        }
      }
    },
    "detector_configured": {"type": "boolean", "description": "DETECTOR_URL is set"},
    "aggregate_detail": {
      "type": "object",
      "additionalProperties": {"type": "string"}
    }
  }
}
```

## `GET /v1/classifier/hints`

Response `200` (`application/json`):

```json
{
  "type": "object",
  "additionalProperties": false,
  "required": ["hints"],
  "properties": {
    "hints": {
      "type": "object",
      "additionalProperties": {
        "type": "object",
        "additionalProperties": false,
        "required": ["heading", "rubric", "extra"],
        "properties": {
          "heading": {"type": "string"},
          "rubric": {"type": "string"},
          "extra": {"type": "string"}
        }
      },
      "description": "Each hint value and the LLM rubric it selects"
    }
  }
}
```

## `GET /v1/classifier/answer-types`

Response `200` (`application/json`):

```json
{
  "type": "object",
  "description": "Every options.answer type — from its @answer_spec declaration (llm.answers) — with which criterion types take it, THIS container's caps, and what detail.unit / detail.answer report",
  "additionalProperties": false,
  "required": ["criterion_types", "applies_to", "caps", "unit", "result", "types"],
  "properties": {
    "criterion_types": {
      "type": "object",
      "description": "Which answer types each criterion type takes, its default first",
      "additionalProperties": false,
      "required": ["llm", "text", "cv", "detector"],
      "properties": {
        "llm": {
          "type": "object",
          "additionalProperties": false,
          "required": ["types", "default", "settable"],
          "properties": {
            "types": {
              "type": "array",
              "items": {"enum": ["rating", "hits", "label", "value"]},
              "minItems": 1
            },
            "default": {
              "enum": ["rating", "hits", "label", "value"],
              "description": "What options.answer null means on it"
            },
            "settable": {
              "type": "boolean",
              "description": "Whether it takes options.answer (cv / detector: a fixed rating, a 400)"
            }
          }
        },
        "text": {
          "type": "object",
          "additionalProperties": false,
          "required": ["types", "default", "settable"],
          "properties": {
            "types": {
              "type": "array",
              "items": {"enum": ["rating", "hits", "label", "value"]},
              "minItems": 1
            },
            "default": {
              "enum": ["rating", "hits", "label", "value"],
              "description": "What options.answer null means on it"
            },
            "settable": {
              "type": "boolean",
              "description": "Whether it takes options.answer (cv / detector: a fixed rating, a 400)"
            }
          }
        },
        "cv": {
          "type": "object",
          "additionalProperties": false,
          "required": ["types", "default", "settable"],
          "properties": {
            "types": {
              "type": "array",
              "items": {"enum": ["rating", "hits", "label", "value"]},
              "minItems": 1
            },
            "default": {
              "enum": ["rating", "hits", "label", "value"],
              "description": "What options.answer null means on it"
            },
            "settable": {
              "type": "boolean",
              "description": "Whether it takes options.answer (cv / detector: a fixed rating, a 400)"
            }
          }
        },
        "detector": {
          "type": "object",
          "additionalProperties": false,
          "required": ["types", "default", "settable"],
          "properties": {
            "types": {
              "type": "array",
              "items": {"enum": ["rating", "hits", "label", "value"]},
              "minItems": 1
            },
            "default": {
              "enum": ["rating", "hits", "label", "value"],
              "description": "What options.answer null means on it"
            },
            "settable": {
              "type": "boolean",
              "description": "Whether it takes options.answer (cv / detector: a fixed rating, a 400)"
            }
          }
        }
      }
    },
    "applies_to": {"type": "string"},
    "caps": {
      "type": "object",
      "additionalProperties": false,
      "required": [
        "hits_max",
        "min_labels",
        "max_labels",
        "fast_max_labels",
        "label_chars",
        "means_chars",
        "list_chars"
      ],
      "properties": {
        "hits_max": {
          "type": "integer",
          "minimum": 1,
          "description": "CLASSIFIER_HITS_CAP on THIS container: the largest pass.min / up_to"
        },
        "min_labels": {"type": "integer", "minimum": 2},
        "max_labels": {
          "type": "integer",
          "minimum": 2,
          "description": "CLASSIFIER_ANSWER_MAX_LABELS on THIS container"
        },
        "fast_max_labels": {
          "type": "integer",
          "minimum": 1,
          "description": "The most labels a fast / adaptive readout can number (the last code tier)"
        },
        "label_chars": {"type": "integer", "minimum": 1},
        "means_chars": {"type": "integer", "minimum": 1},
        "list_chars": {"type": "integer", "minimum": 1}
      }
    },
    "unit": {
      "type": "string",
      "description": "What detail.unit / aggregate.units report (units.wording.UNIT_NOTE)"
    },
    "result": {
      "type": "object",
      "additionalProperties": false,
      "required": ["unit", "answer"],
      "properties": {
        "unit": {
          "type": "object",
          "description": "detail.unit's keys per answer type (units.detail.UNIT_DETAIL)",
          "additionalProperties": false,
          "required": ["rating", "hits", "label", "value"],
          "properties": {
            "rating": {
              "type": "object",
              "additionalProperties": {
                "type": "object",
                "description": "One `detail.unit` key as GET /answer-types serves it (`units.detail.UNIT_DETAIL`): its JSON kind, what it holds, whether it may be null, and when it is present",
                "additionalProperties": false,
                "required": ["kind", "description"],
                "properties": {
                  "kind": {
                    "enum": [
                      "number",
                      "integer",
                      "string",
                      "boolean",
                      "array",
                      "object",
                      "string_or_number"
                    ]
                  },
                  "description": {"type": "string"},
                  "nullable": {"const": true},
                  "when": {
                    "type": "string",
                    "description": "When the key is present (absent: always)"
                  }
                }
              }
            },
            "hits": {
              "type": "object",
              "additionalProperties": {
                "type": "object",
                "description": "One `detail.unit` key as GET /answer-types serves it (`units.detail.UNIT_DETAIL`): its JSON kind, what it holds, whether it may be null, and when it is present",
                "additionalProperties": false,
                "required": ["kind", "description"],
                "properties": {
                  "kind": {
                    "enum": [
                      "number",
                      "integer",
                      "string",
                      "boolean",
                      "array",
                      "object",
                      "string_or_number"
                    ]
                  },
                  "description": {"type": "string"},
                  "nullable": {"const": true},
                  "when": {
                    "type": "string",
                    "description": "When the key is present (absent: always)"
                  }
                }
              }
            },
            "label": {
              "type": "object",
              "additionalProperties": {
                "type": "object",
                "description": "One `detail.unit` key as GET /answer-types serves it (`units.detail.UNIT_DETAIL`): its JSON kind, what it holds, whether it may be null, and when it is present",
                "additionalProperties": false,
                "required": ["kind", "description"],
                "properties": {
                  "kind": {
                    "enum": [
                      "number",
                      "integer",
                      "string",
                      "boolean",
                      "array",
                      "object",
                      "string_or_number"
                    ]
                  },
                  "description": {"type": "string"},
                  "nullable": {"const": true},
                  "when": {
                    "type": "string",
                    "description": "When the key is present (absent: always)"
                  }
                }
              }
            },
            "value": {
              "type": "object",
              "additionalProperties": {
                "type": "object",
                "description": "One `detail.unit` key as GET /answer-types serves it (`units.detail.UNIT_DETAIL`): its JSON kind, what it holds, whether it may be null, and when it is present",
                "additionalProperties": false,
                "required": ["kind", "description"],
                "properties": {
                  "kind": {
                    "enum": [
                      "number",
                      "integer",
                      "string",
                      "boolean",
                      "array",
                      "object",
                      "string_or_number"
                    ]
                  },
                  "description": {"type": "string"},
                  "nullable": {"const": true},
                  "when": {
                    "type": "string",
                    "description": "When the key is present (absent: always)"
                  }
                }
              }
            }
          }
        },
        "answer": {
          "type": "object",
          "description": "detail.answer's keys per answer type (an llm hits, label or value answer)",
          "additionalProperties": false,
          "required": ["hits", "label", "value"],
          "properties": {
            "hits": {
              "type": "object",
              "additionalProperties": {
                "type": "object",
                "description": "One `detail.answer` key as GET /answer-types serves it (`llm.answers.LABEL_DETAIL` / `HITS_DETAIL` / `VALUE_DETAIL`); kind string_or_number: a string or a number (a value answer's value, by its format)",
                "additionalProperties": false,
                "required": ["kind", "description"],
                "properties": {
                  "kind": {
                    "enum": [
                      "number",
                      "integer",
                      "string",
                      "boolean",
                      "array",
                      "object",
                      "string_or_number"
                    ]
                  },
                  "description": {"type": "string"},
                  "nullable": {"const": true},
                  "when": {
                    "type": "string",
                    "description": "When the key is present (absent: always)"
                  }
                }
              }
            },
            "label": {
              "type": "object",
              "additionalProperties": {
                "type": "object",
                "description": "One `detail.answer` key as GET /answer-types serves it (`llm.answers.LABEL_DETAIL` / `HITS_DETAIL` / `VALUE_DETAIL`); kind string_or_number: a string or a number (a value answer's value, by its format)",
                "additionalProperties": false,
                "required": ["kind", "description"],
                "properties": {
                  "kind": {
                    "enum": [
                      "number",
                      "integer",
                      "string",
                      "boolean",
                      "array",
                      "object",
                      "string_or_number"
                    ]
                  },
                  "description": {"type": "string"},
                  "nullable": {"const": true},
                  "when": {
                    "type": "string",
                    "description": "When the key is present (absent: always)"
                  }
                }
              }
            },
            "value": {
              "type": "object",
              "additionalProperties": {
                "type": "object",
                "description": "One `detail.answer` key as GET /answer-types serves it (`llm.answers.LABEL_DETAIL` / `HITS_DETAIL` / `VALUE_DETAIL`); kind string_or_number: a string or a number (a value answer's value, by its format)",
                "additionalProperties": false,
                "required": ["kind", "description"],
                "properties": {
                  "kind": {
                    "enum": [
                      "number",
                      "integer",
                      "string",
                      "boolean",
                      "array",
                      "object",
                      "string_or_number"
                    ]
                  },
                  "description": {"type": "string"},
                  "nullable": {"const": true},
                  "when": {
                    "type": "string",
                    "description": "When the key is present (absent: always)"
                  }
                }
              }
            }
          }
        }
      }
    },
    "types": {
      "type": "object",
      "additionalProperties": false,
      "required": ["rating", "hits", "label", "value"],
      "properties": {
        "rating": {
          "type": "object",
          "description": "One answer type's declaration (`llm.answers.AnswerSpec.as_dict`)",
          "additionalProperties": false,
          "required": [
            "description",
            "answer_schema",
            "accepts",
            "pass_rule",
            "defaults",
            "rules",
            "aggregate",
            "judging",
            "readout",
            "allows",
            "signal_floor",
            "result"
          ],
          "properties": {
            "description": {"type": "string"},
            "answer_schema": {
              "type": "object",
              "additionalProperties": true,
              "description": "A JSON Schema: the type's options.answer model (pydantic; a label's, the union on kind)"
            },
            "accepts": {
              "type": "string",
              "description": "The accepted-schema sentence every refusal of the type ends with (config.ANSWER_ACCEPTS)"
            },
            "pass_rule": {"type": "string"},
            "defaults": {
              "type": "object",
              "additionalProperties": true,
              "description": "What resolve() fills in when unset (rating pass {min, marginal_min}, hits pass {min}, value {format}; a label's are its kinds')"
            },
            "rules": {
              "type": "array",
              "items": {"enum": ["any", "worst", "all", "mean", "sum"]},
              "minItems": 1,
              "description": "The aggregate rules the type combines with (vocabulary.ruleset.ANSWER_RULES)"
            },
            "aggregate": {
              "type": "object",
              "additionalProperties": true,
              "description": "The default aggregate rules, keyed by the criterion types that take the type (an llm rating's {by_hint}; a value's {llm: any / any}; a label's {judged, unjudged} — unjudged: a choice / levels without pass.labels)"
            },
            "judging": {
              "type": "object",
              "additionalProperties": false,
              "required": ["pass", "verdict", "score", "confidence", "score_false"],
              "properties": {
                "pass": {"type": "string"},
                "verdict": {"type": "string"},
                "score": {"type": "string"},
                "confidence": {"type": "string"},
                "score_false": {"type": "string"}
              }
            },
            "readout": {
              "type": "object",
              "additionalProperties": false,
              "required": ["fast", "reasoned", "paths"],
              "properties": {
                "fast": {
                  "type": "string",
                  "description": "How a fast / adaptive readout reads the answer"
                },
                "reasoned": {
                  "type": "string",
                  "description": "How a reasoned call writes the answer"
                },
                "paths": {
                  "type": "object",
                  "additionalProperties": {"type": "string"},
                  "description": "The fast paths' rules (config.ANSWER_READOUT_SUMMARY[type])"
                }
              }
            },
            "allows": {
              "type": "object",
              "additionalProperties": {"type": "string"},
              "description": "hint, boxes, references, score_false, debias — what the type takes"
            },
            "signal_floor": {
              "type": "string",
              "description": "The lowest adaptive signal the answer can have"
            },
            "result": {"type": "string", "description": "Where the answer is in a unit's detail"},
            "kinds": {
              "type": "object",
              "description": "label only: each kind's declaration",
              "additionalProperties": false,
              "required": ["yesno", "choice", "levels"],
              "properties": {
                "yesno": {
                  "type": "object",
                  "description": "One label kind's declaration (`llm.answers.KindSpec.as_dict`)",
                  "additionalProperties": false,
                  "required": [
                    "description",
                    "answer_schema",
                    "accepts",
                    "pass_rule",
                    "defaults",
                    "readout",
                    "allows"
                  ],
                  "properties": {
                    "description": {"type": "string"},
                    "answer_schema": {
                      "type": "object",
                      "additionalProperties": true,
                      "description": "A JSON Schema: the kind's options.answer model (pydantic)"
                    },
                    "accepts": {
                      "type": "string",
                      "description": "The accepted-schema sentence a refusal of this kind ends with (config.ANSWER_ACCEPTS_KIND)"
                    },
                    "pass_rule": {"type": "string"},
                    "defaults": {
                      "type": "object",
                      "additionalProperties": true,
                      "description": "What resolve() fills in when unset (yesno: pass {labels: [\"yes\"]}; choice / levels: nothing — without pass.labels they have no verdict)"
                    },
                    "readout": {
                      "type": "object",
                      "additionalProperties": false,
                      "required": ["fast", "reasoned"],
                      "properties": {
                        "fast": {
                          "type": "string",
                          "description": "How a fast / adaptive readout reads the answer"
                        },
                        "reasoned": {
                          "type": "string",
                          "description": "How a reasoned call writes the answer"
                        }
                      }
                    },
                    "allows": {
                      "type": "object",
                      "additionalProperties": {"type": "string"},
                      "description": "hint, boxes, references, score_false, debias — what the kind takes"
                    }
                  }
                },
                "choice": {
                  "type": "object",
                  "description": "One label kind's declaration (`llm.answers.KindSpec.as_dict`)",
                  "additionalProperties": false,
                  "required": [
                    "description",
                    "answer_schema",
                    "accepts",
                    "pass_rule",
                    "defaults",
                    "readout",
                    "allows"
                  ],
                  "properties": {
                    "description": {"type": "string"},
                    "answer_schema": {
                      "type": "object",
                      "additionalProperties": true,
                      "description": "A JSON Schema: the kind's options.answer model (pydantic)"
                    },
                    "accepts": {
                      "type": "string",
                      "description": "The accepted-schema sentence a refusal of this kind ends with (config.ANSWER_ACCEPTS_KIND)"
                    },
                    "pass_rule": {"type": "string"},
                    "defaults": {
                      "type": "object",
                      "additionalProperties": true,
                      "description": "What resolve() fills in when unset (yesno: pass {labels: [\"yes\"]}; choice / levels: nothing — without pass.labels they have no verdict)"
                    },
                    "readout": {
                      "type": "object",
                      "additionalProperties": false,
                      "required": ["fast", "reasoned"],
                      "properties": {
                        "fast": {
                          "type": "string",
                          "description": "How a fast / adaptive readout reads the answer"
                        },
                        "reasoned": {
                          "type": "string",
                          "description": "How a reasoned call writes the answer"
                        }
                      }
                    },
                    "allows": {
                      "type": "object",
                      "additionalProperties": {"type": "string"},
                      "description": "hint, boxes, references, score_false, debias — what the kind takes"
                    }
                  }
                },
                "levels": {
                  "type": "object",
                  "description": "One label kind's declaration (`llm.answers.KindSpec.as_dict`)",
                  "additionalProperties": false,
                  "required": [
                    "description",
                    "answer_schema",
                    "accepts",
                    "pass_rule",
                    "defaults",
                    "readout",
                    "allows"
                  ],
                  "properties": {
                    "description": {"type": "string"},
                    "answer_schema": {
                      "type": "object",
                      "additionalProperties": true,
                      "description": "A JSON Schema: the kind's options.answer model (pydantic)"
                    },
                    "accepts": {
                      "type": "string",
                      "description": "The accepted-schema sentence a refusal of this kind ends with (config.ANSWER_ACCEPTS_KIND)"
                    },
                    "pass_rule": {"type": "string"},
                    "defaults": {
                      "type": "object",
                      "additionalProperties": true,
                      "description": "What resolve() fills in when unset (yesno: pass {labels: [\"yes\"]}; choice / levels: nothing — without pass.labels they have no verdict)"
                    },
                    "readout": {
                      "type": "object",
                      "additionalProperties": false,
                      "required": ["fast", "reasoned"],
                      "properties": {
                        "fast": {
                          "type": "string",
                          "description": "How a fast / adaptive readout reads the answer"
                        },
                        "reasoned": {
                          "type": "string",
                          "description": "How a reasoned call writes the answer"
                        }
                      }
                    },
                    "allows": {
                      "type": "object",
                      "additionalProperties": {"type": "string"},
                      "description": "hint, boxes, references, score_false, debias — what the kind takes"
                    }
                  }
                }
              }
            }
          }
        },
        "hits": {
          "type": "object",
          "description": "One answer type's declaration (`llm.answers.AnswerSpec.as_dict`)",
          "additionalProperties": false,
          "required": [
            "description",
            "answer_schema",
            "accepts",
            "pass_rule",
            "defaults",
            "rules",
            "aggregate",
            "judging",
            "readout",
            "allows",
            "signal_floor",
            "result"
          ],
          "properties": {
            "description": {"type": "string"},
            "answer_schema": {
              "type": "object",
              "additionalProperties": true,
              "description": "A JSON Schema: the type's options.answer model (pydantic; a label's, the union on kind)"
            },
            "accepts": {
              "type": "string",
              "description": "The accepted-schema sentence every refusal of the type ends with (config.ANSWER_ACCEPTS)"
            },
            "pass_rule": {"type": "string"},
            "defaults": {
              "type": "object",
              "additionalProperties": true,
              "description": "What resolve() fills in when unset (rating pass {min, marginal_min}, hits pass {min}, value {format}; a label's are its kinds')"
            },
            "rules": {
              "type": "array",
              "items": {"enum": ["any", "worst", "all", "mean", "sum"]},
              "minItems": 1,
              "description": "The aggregate rules the type combines with (vocabulary.ruleset.ANSWER_RULES)"
            },
            "aggregate": {
              "type": "object",
              "additionalProperties": true,
              "description": "The default aggregate rules, keyed by the criterion types that take the type (an llm rating's {by_hint}; a value's {llm: any / any}; a label's {judged, unjudged} — unjudged: a choice / levels without pass.labels)"
            },
            "judging": {
              "type": "object",
              "additionalProperties": false,
              "required": ["pass", "verdict", "score", "confidence", "score_false"],
              "properties": {
                "pass": {"type": "string"},
                "verdict": {"type": "string"},
                "score": {"type": "string"},
                "confidence": {"type": "string"},
                "score_false": {"type": "string"}
              }
            },
            "readout": {
              "type": "object",
              "additionalProperties": false,
              "required": ["fast", "reasoned", "paths"],
              "properties": {
                "fast": {
                  "type": "string",
                  "description": "How a fast / adaptive readout reads the answer"
                },
                "reasoned": {
                  "type": "string",
                  "description": "How a reasoned call writes the answer"
                },
                "paths": {
                  "type": "object",
                  "additionalProperties": {"type": "string"},
                  "description": "The fast paths' rules (config.ANSWER_READOUT_SUMMARY[type])"
                }
              }
            },
            "allows": {
              "type": "object",
              "additionalProperties": {"type": "string"},
              "description": "hint, boxes, references, score_false, debias — what the type takes"
            },
            "signal_floor": {
              "type": "string",
              "description": "The lowest adaptive signal the answer can have"
            },
            "result": {"type": "string", "description": "Where the answer is in a unit's detail"},
            "kinds": {
              "type": "object",
              "description": "label only: each kind's declaration",
              "additionalProperties": false,
              "required": ["yesno", "choice", "levels"],
              "properties": {
                "yesno": {
                  "type": "object",
                  "description": "One label kind's declaration (`llm.answers.KindSpec.as_dict`)",
                  "additionalProperties": false,
                  "required": [
                    "description",
                    "answer_schema",
                    "accepts",
                    "pass_rule",
                    "defaults",
                    "readout",
                    "allows"
                  ],
                  "properties": {
                    "description": {"type": "string"},
                    "answer_schema": {
                      "type": "object",
                      "additionalProperties": true,
                      "description": "A JSON Schema: the kind's options.answer model (pydantic)"
                    },
                    "accepts": {
                      "type": "string",
                      "description": "The accepted-schema sentence a refusal of this kind ends with (config.ANSWER_ACCEPTS_KIND)"
                    },
                    "pass_rule": {"type": "string"},
                    "defaults": {
                      "type": "object",
                      "additionalProperties": true,
                      "description": "What resolve() fills in when unset (yesno: pass {labels: [\"yes\"]}; choice / levels: nothing — without pass.labels they have no verdict)"
                    },
                    "readout": {
                      "type": "object",
                      "additionalProperties": false,
                      "required": ["fast", "reasoned"],
                      "properties": {
                        "fast": {
                          "type": "string",
                          "description": "How a fast / adaptive readout reads the answer"
                        },
                        "reasoned": {
                          "type": "string",
                          "description": "How a reasoned call writes the answer"
                        }
                      }
                    },
                    "allows": {
                      "type": "object",
                      "additionalProperties": {"type": "string"},
                      "description": "hint, boxes, references, score_false, debias — what the kind takes"
                    }
                  }
                },
                "choice": {
                  "type": "object",
                  "description": "One label kind's declaration (`llm.answers.KindSpec.as_dict`)",
                  "additionalProperties": false,
                  "required": [
                    "description",
                    "answer_schema",
                    "accepts",
                    "pass_rule",
                    "defaults",
                    "readout",
                    "allows"
                  ],
                  "properties": {
                    "description": {"type": "string"},
                    "answer_schema": {
                      "type": "object",
                      "additionalProperties": true,
                      "description": "A JSON Schema: the kind's options.answer model (pydantic)"
                    },
                    "accepts": {
                      "type": "string",
                      "description": "The accepted-schema sentence a refusal of this kind ends with (config.ANSWER_ACCEPTS_KIND)"
                    },
                    "pass_rule": {"type": "string"},
                    "defaults": {
                      "type": "object",
                      "additionalProperties": true,
                      "description": "What resolve() fills in when unset (yesno: pass {labels: [\"yes\"]}; choice / levels: nothing — without pass.labels they have no verdict)"
                    },
                    "readout": {
                      "type": "object",
                      "additionalProperties": false,
                      "required": ["fast", "reasoned"],
                      "properties": {
                        "fast": {
                          "type": "string",
                          "description": "How a fast / adaptive readout reads the answer"
                        },
                        "reasoned": {
                          "type": "string",
                          "description": "How a reasoned call writes the answer"
                        }
                      }
                    },
                    "allows": {
                      "type": "object",
                      "additionalProperties": {"type": "string"},
                      "description": "hint, boxes, references, score_false, debias — what the kind takes"
                    }
                  }
                },
                "levels": {
                  "type": "object",
                  "description": "One label kind's declaration (`llm.answers.KindSpec.as_dict`)",
                  "additionalProperties": false,
                  "required": [
                    "description",
                    "answer_schema",
                    "accepts",
                    "pass_rule",
                    "defaults",
                    "readout",
                    "allows"
                  ],
                  "properties": {
                    "description": {"type": "string"},
                    "answer_schema": {
                      "type": "object",
                      "additionalProperties": true,
                      "description": "A JSON Schema: the kind's options.answer model (pydantic)"
                    },
                    "accepts": {
                      "type": "string",
                      "description": "The accepted-schema sentence a refusal of this kind ends with (config.ANSWER_ACCEPTS_KIND)"
                    },
                    "pass_rule": {"type": "string"},
                    "defaults": {
                      "type": "object",
                      "additionalProperties": true,
                      "description": "What resolve() fills in when unset (yesno: pass {labels: [\"yes\"]}; choice / levels: nothing — without pass.labels they have no verdict)"
                    },
                    "readout": {
                      "type": "object",
                      "additionalProperties": false,
                      "required": ["fast", "reasoned"],
                      "properties": {
                        "fast": {
                          "type": "string",
                          "description": "How a fast / adaptive readout reads the answer"
                        },
                        "reasoned": {
                          "type": "string",
                          "description": "How a reasoned call writes the answer"
                        }
                      }
                    },
                    "allows": {
                      "type": "object",
                      "additionalProperties": {"type": "string"},
                      "description": "hint, boxes, references, score_false, debias — what the kind takes"
                    }
                  }
                }
              }
            }
          }
        },
        "label": {
          "type": "object",
          "description": "One answer type's declaration (`llm.answers.AnswerSpec.as_dict`)",
          "additionalProperties": false,
          "required": [
            "description",
            "answer_schema",
            "accepts",
            "pass_rule",
            "defaults",
            "rules",
            "aggregate",
            "judging",
            "readout",
            "allows",
            "signal_floor",
            "result"
          ],
          "properties": {
            "description": {"type": "string"},
            "answer_schema": {
              "type": "object",
              "additionalProperties": true,
              "description": "A JSON Schema: the type's options.answer model (pydantic; a label's, the union on kind)"
            },
            "accepts": {
              "type": "string",
              "description": "The accepted-schema sentence every refusal of the type ends with (config.ANSWER_ACCEPTS)"
            },
            "pass_rule": {"type": "string"},
            "defaults": {
              "type": "object",
              "additionalProperties": true,
              "description": "What resolve() fills in when unset (rating pass {min, marginal_min}, hits pass {min}, value {format}; a label's are its kinds')"
            },
            "rules": {
              "type": "array",
              "items": {"enum": ["any", "worst", "all", "mean", "sum"]},
              "minItems": 1,
              "description": "The aggregate rules the type combines with (vocabulary.ruleset.ANSWER_RULES)"
            },
            "aggregate": {
              "type": "object",
              "additionalProperties": true,
              "description": "The default aggregate rules, keyed by the criterion types that take the type (an llm rating's {by_hint}; a value's {llm: any / any}; a label's {judged, unjudged} — unjudged: a choice / levels without pass.labels)"
            },
            "judging": {
              "type": "object",
              "additionalProperties": false,
              "required": ["pass", "verdict", "score", "confidence", "score_false"],
              "properties": {
                "pass": {"type": "string"},
                "verdict": {"type": "string"},
                "score": {"type": "string"},
                "confidence": {"type": "string"},
                "score_false": {"type": "string"}
              }
            },
            "readout": {
              "type": "object",
              "additionalProperties": false,
              "required": ["fast", "reasoned", "paths"],
              "properties": {
                "fast": {
                  "type": "string",
                  "description": "How a fast / adaptive readout reads the answer"
                },
                "reasoned": {
                  "type": "string",
                  "description": "How a reasoned call writes the answer"
                },
                "paths": {
                  "type": "object",
                  "additionalProperties": {"type": "string"},
                  "description": "The fast paths' rules (config.ANSWER_READOUT_SUMMARY[type])"
                }
              }
            },
            "allows": {
              "type": "object",
              "additionalProperties": {"type": "string"},
              "description": "hint, boxes, references, score_false, debias — what the type takes"
            },
            "signal_floor": {
              "type": "string",
              "description": "The lowest adaptive signal the answer can have"
            },
            "result": {"type": "string", "description": "Where the answer is in a unit's detail"},
            "kinds": {
              "type": "object",
              "description": "label only: each kind's declaration",
              "additionalProperties": false,
              "required": ["yesno", "choice", "levels"],
              "properties": {
                "yesno": {
                  "type": "object",
                  "description": "One label kind's declaration (`llm.answers.KindSpec.as_dict`)",
                  "additionalProperties": false,
                  "required": [
                    "description",
                    "answer_schema",
                    "accepts",
                    "pass_rule",
                    "defaults",
                    "readout",
                    "allows"
                  ],
                  "properties": {
                    "description": {"type": "string"},
                    "answer_schema": {
                      "type": "object",
                      "additionalProperties": true,
                      "description": "A JSON Schema: the kind's options.answer model (pydantic)"
                    },
                    "accepts": {
                      "type": "string",
                      "description": "The accepted-schema sentence a refusal of this kind ends with (config.ANSWER_ACCEPTS_KIND)"
                    },
                    "pass_rule": {"type": "string"},
                    "defaults": {
                      "type": "object",
                      "additionalProperties": true,
                      "description": "What resolve() fills in when unset (yesno: pass {labels: [\"yes\"]}; choice / levels: nothing — without pass.labels they have no verdict)"
                    },
                    "readout": {
                      "type": "object",
                      "additionalProperties": false,
                      "required": ["fast", "reasoned"],
                      "properties": {
                        "fast": {
                          "type": "string",
                          "description": "How a fast / adaptive readout reads the answer"
                        },
                        "reasoned": {
                          "type": "string",
                          "description": "How a reasoned call writes the answer"
                        }
                      }
                    },
                    "allows": {
                      "type": "object",
                      "additionalProperties": {"type": "string"},
                      "description": "hint, boxes, references, score_false, debias — what the kind takes"
                    }
                  }
                },
                "choice": {
                  "type": "object",
                  "description": "One label kind's declaration (`llm.answers.KindSpec.as_dict`)",
                  "additionalProperties": false,
                  "required": [
                    "description",
                    "answer_schema",
                    "accepts",
                    "pass_rule",
                    "defaults",
                    "readout",
                    "allows"
                  ],
                  "properties": {
                    "description": {"type": "string"},
                    "answer_schema": {
                      "type": "object",
                      "additionalProperties": true,
                      "description": "A JSON Schema: the kind's options.answer model (pydantic)"
                    },
                    "accepts": {
                      "type": "string",
                      "description": "The accepted-schema sentence a refusal of this kind ends with (config.ANSWER_ACCEPTS_KIND)"
                    },
                    "pass_rule": {"type": "string"},
                    "defaults": {
                      "type": "object",
                      "additionalProperties": true,
                      "description": "What resolve() fills in when unset (yesno: pass {labels: [\"yes\"]}; choice / levels: nothing — without pass.labels they have no verdict)"
                    },
                    "readout": {
                      "type": "object",
                      "additionalProperties": false,
                      "required": ["fast", "reasoned"],
                      "properties": {
                        "fast": {
                          "type": "string",
                          "description": "How a fast / adaptive readout reads the answer"
                        },
                        "reasoned": {
                          "type": "string",
                          "description": "How a reasoned call writes the answer"
                        }
                      }
                    },
                    "allows": {
                      "type": "object",
                      "additionalProperties": {"type": "string"},
                      "description": "hint, boxes, references, score_false, debias — what the kind takes"
                    }
                  }
                },
                "levels": {
                  "type": "object",
                  "description": "One label kind's declaration (`llm.answers.KindSpec.as_dict`)",
                  "additionalProperties": false,
                  "required": [
                    "description",
                    "answer_schema",
                    "accepts",
                    "pass_rule",
                    "defaults",
                    "readout",
                    "allows"
                  ],
                  "properties": {
                    "description": {"type": "string"},
                    "answer_schema": {
                      "type": "object",
                      "additionalProperties": true,
                      "description": "A JSON Schema: the kind's options.answer model (pydantic)"
                    },
                    "accepts": {
                      "type": "string",
                      "description": "The accepted-schema sentence a refusal of this kind ends with (config.ANSWER_ACCEPTS_KIND)"
                    },
                    "pass_rule": {"type": "string"},
                    "defaults": {
                      "type": "object",
                      "additionalProperties": true,
                      "description": "What resolve() fills in when unset (yesno: pass {labels: [\"yes\"]}; choice / levels: nothing — without pass.labels they have no verdict)"
                    },
                    "readout": {
                      "type": "object",
                      "additionalProperties": false,
                      "required": ["fast", "reasoned"],
                      "properties": {
                        "fast": {
                          "type": "string",
                          "description": "How a fast / adaptive readout reads the answer"
                        },
                        "reasoned": {
                          "type": "string",
                          "description": "How a reasoned call writes the answer"
                        }
                      }
                    },
                    "allows": {
                      "type": "object",
                      "additionalProperties": {"type": "string"},
                      "description": "hint, boxes, references, score_false, debias — what the kind takes"
                    }
                  }
                }
              }
            }
          }
        },
        "value": {
          "type": "object",
          "description": "One answer type's declaration (`llm.answers.AnswerSpec.as_dict`)",
          "additionalProperties": false,
          "required": [
            "description",
            "answer_schema",
            "accepts",
            "pass_rule",
            "defaults",
            "rules",
            "aggregate",
            "judging",
            "readout",
            "allows",
            "signal_floor",
            "result"
          ],
          "properties": {
            "description": {"type": "string"},
            "answer_schema": {
              "type": "object",
              "additionalProperties": true,
              "description": "A JSON Schema: the type's options.answer model (pydantic; a label's, the union on kind)"
            },
            "accepts": {
              "type": "string",
              "description": "The accepted-schema sentence every refusal of the type ends with (config.ANSWER_ACCEPTS)"
            },
            "pass_rule": {"type": "string"},
            "defaults": {
              "type": "object",
              "additionalProperties": true,
              "description": "What resolve() fills in when unset (rating pass {min, marginal_min}, hits pass {min}, value {format}; a label's are its kinds')"
            },
            "rules": {
              "type": "array",
              "items": {"enum": ["any", "worst", "all", "mean", "sum"]},
              "minItems": 1,
              "description": "The aggregate rules the type combines with (vocabulary.ruleset.ANSWER_RULES)"
            },
            "aggregate": {
              "type": "object",
              "additionalProperties": true,
              "description": "The default aggregate rules, keyed by the criterion types that take the type (an llm rating's {by_hint}; a value's {llm: any / any}; a label's {judged, unjudged} — unjudged: a choice / levels without pass.labels)"
            },
            "judging": {
              "type": "object",
              "additionalProperties": false,
              "required": ["pass", "verdict", "score", "confidence", "score_false"],
              "properties": {
                "pass": {"type": "string"},
                "verdict": {"type": "string"},
                "score": {"type": "string"},
                "confidence": {"type": "string"},
                "score_false": {"type": "string"}
              }
            },
            "readout": {
              "type": "object",
              "additionalProperties": false,
              "required": ["fast", "reasoned", "paths"],
              "properties": {
                "fast": {
                  "type": "string",
                  "description": "How a fast / adaptive readout reads the answer"
                },
                "reasoned": {
                  "type": "string",
                  "description": "How a reasoned call writes the answer"
                },
                "paths": {
                  "type": "object",
                  "additionalProperties": {"type": "string"},
                  "description": "The fast paths' rules (config.ANSWER_READOUT_SUMMARY[type])"
                }
              }
            },
            "allows": {
              "type": "object",
              "additionalProperties": {"type": "string"},
              "description": "hint, boxes, references, score_false, debias — what the type takes"
            },
            "signal_floor": {
              "type": "string",
              "description": "The lowest adaptive signal the answer can have"
            },
            "result": {"type": "string", "description": "Where the answer is in a unit's detail"},
            "kinds": {
              "type": "object",
              "description": "label only: each kind's declaration",
              "additionalProperties": false,
              "required": ["yesno", "choice", "levels"],
              "properties": {
                "yesno": {
                  "type": "object",
                  "description": "One label kind's declaration (`llm.answers.KindSpec.as_dict`)",
                  "additionalProperties": false,
                  "required": [
                    "description",
                    "answer_schema",
                    "accepts",
                    "pass_rule",
                    "defaults",
                    "readout",
                    "allows"
                  ],
                  "properties": {
                    "description": {"type": "string"},
                    "answer_schema": {
                      "type": "object",
                      "additionalProperties": true,
                      "description": "A JSON Schema: the kind's options.answer model (pydantic)"
                    },
                    "accepts": {
                      "type": "string",
                      "description": "The accepted-schema sentence a refusal of this kind ends with (config.ANSWER_ACCEPTS_KIND)"
                    },
                    "pass_rule": {"type": "string"},
                    "defaults": {
                      "type": "object",
                      "additionalProperties": true,
                      "description": "What resolve() fills in when unset (yesno: pass {labels: [\"yes\"]}; choice / levels: nothing — without pass.labels they have no verdict)"
                    },
                    "readout": {
                      "type": "object",
                      "additionalProperties": false,
                      "required": ["fast", "reasoned"],
                      "properties": {
                        "fast": {
                          "type": "string",
                          "description": "How a fast / adaptive readout reads the answer"
                        },
                        "reasoned": {
                          "type": "string",
                          "description": "How a reasoned call writes the answer"
                        }
                      }
                    },
                    "allows": {
                      "type": "object",
                      "additionalProperties": {"type": "string"},
                      "description": "hint, boxes, references, score_false, debias — what the kind takes"
                    }
                  }
                },
                "choice": {
                  "type": "object",
                  "description": "One label kind's declaration (`llm.answers.KindSpec.as_dict`)",
                  "additionalProperties": false,
                  "required": [
                    "description",
                    "answer_schema",
                    "accepts",
                    "pass_rule",
                    "defaults",
                    "readout",
                    "allows"
                  ],
                  "properties": {
                    "description": {"type": "string"},
                    "answer_schema": {
                      "type": "object",
                      "additionalProperties": true,
                      "description": "A JSON Schema: the kind's options.answer model (pydantic)"
                    },
                    "accepts": {
                      "type": "string",
                      "description": "The accepted-schema sentence a refusal of this kind ends with (config.ANSWER_ACCEPTS_KIND)"
                    },
                    "pass_rule": {"type": "string"},
                    "defaults": {
                      "type": "object",
                      "additionalProperties": true,
                      "description": "What resolve() fills in when unset (yesno: pass {labels: [\"yes\"]}; choice / levels: nothing — without pass.labels they have no verdict)"
                    },
                    "readout": {
                      "type": "object",
                      "additionalProperties": false,
                      "required": ["fast", "reasoned"],
                      "properties": {
                        "fast": {
                          "type": "string",
                          "description": "How a fast / adaptive readout reads the answer"
                        },
                        "reasoned": {
                          "type": "string",
                          "description": "How a reasoned call writes the answer"
                        }
                      }
                    },
                    "allows": {
                      "type": "object",
                      "additionalProperties": {"type": "string"},
                      "description": "hint, boxes, references, score_false, debias — what the kind takes"
                    }
                  }
                },
                "levels": {
                  "type": "object",
                  "description": "One label kind's declaration (`llm.answers.KindSpec.as_dict`)",
                  "additionalProperties": false,
                  "required": [
                    "description",
                    "answer_schema",
                    "accepts",
                    "pass_rule",
                    "defaults",
                    "readout",
                    "allows"
                  ],
                  "properties": {
                    "description": {"type": "string"},
                    "answer_schema": {
                      "type": "object",
                      "additionalProperties": true,
                      "description": "A JSON Schema: the kind's options.answer model (pydantic)"
                    },
                    "accepts": {
                      "type": "string",
                      "description": "The accepted-schema sentence a refusal of this kind ends with (config.ANSWER_ACCEPTS_KIND)"
                    },
                    "pass_rule": {"type": "string"},
                    "defaults": {
                      "type": "object",
                      "additionalProperties": true,
                      "description": "What resolve() fills in when unset (yesno: pass {labels: [\"yes\"]}; choice / levels: nothing — without pass.labels they have no verdict)"
                    },
                    "readout": {
                      "type": "object",
                      "additionalProperties": false,
                      "required": ["fast", "reasoned"],
                      "properties": {
                        "fast": {
                          "type": "string",
                          "description": "How a fast / adaptive readout reads the answer"
                        },
                        "reasoned": {
                          "type": "string",
                          "description": "How a reasoned call writes the answer"
                        }
                      }
                    },
                    "allows": {
                      "type": "object",
                      "additionalProperties": {"type": "string"},
                      "description": "hint, boxes, references, score_false, debias — what the kind takes"
                    }
                  }
                }
              }
            }
          }
        }
      }
    }
  }
}
```

## `GET /v1/classifier/cv-detectors`

Response `200` (`application/json`):

```json
{
  "type": "object",
  "additionalProperties": false,
  "required": ["detectors", "total_names"],
  "properties": {
    "detectors": {
      "type": "array",
      "items": {
        "type": "object",
        "description": "One detector function and the names that select it, with its declaration (`opencv.measurement.DetectorSpec.as_dict`)",
        "additionalProperties": false,
        "required": ["function", "names"],
        "properties": {
          "function": {"type": "string", "description": "The OpenCV function"},
          "names": {
            "type": "array",
            "items": {"type": "string"}
          },
          "technique": {"type": "string"},
          "metric": {"type": "string"},
          "measurements": {
            "type": "object",
            "additionalProperties": {
              "type": "object",
              "additionalProperties": false,
              "required": ["unit", "description"],
              "properties": {
                "unit": {"type": "string"},
                "description": {"type": "string"}
              }
            }
          },
          "thresholds": {
            "type": "object",
            "additionalProperties": {"type": "string"}
          },
          "parameters": {
            "type": "array",
            "items": {"type": "string"}
          },
          "states": {
            "type": "object",
            "additionalProperties": {"type": "string"}
          },
          "regions": {"type": ["string", "null"], "description": "What its regions are"}
        }
      },
      "description": "One per detector function, by function name"
    },
    "total_names": {"type": "integer", "minimum": 0}
  }
}
```

## `GET /v1/classifier/document-kinds`

Response `200` (`application/json`):

```json
{
  "type": "object",
  "description": "The upload kinds, the text-match modes, the live OCR and detector status, the limits — the honest answer for THIS container",
  "additionalProperties": false,
  "required": [
    "kinds",
    "unsupported",
    "text_match_modes",
    "inputs",
    "ocr",
    "limits",
    "regions",
    "references"
  ],
  "properties": {
    "kinds": {
      "type": "array",
      "items": {
        "type": "object",
        "additionalProperties": false,
        "required": [
          "kind",
          "extensions",
          "content_types",
          "detection",
          "pages",
          "has_page_images",
          "native_text",
          "notes"
        ],
        "properties": {
          "kind": {"enum": ["image", "pdf", "svg", "txt", "docx"]},
          "extensions": {
            "type": "array",
            "items": {"type": "string"}
          },
          "content_types": {
            "type": "array",
            "items": {"type": "string"}
          },
          "detection": {"type": "string"},
          "pages": {"type": "string"},
          "has_page_images": {"type": "boolean"},
          "native_text": {"type": "boolean"},
          "notes": {"type": "string"},
          "formats": {
            "type": "array",
            "items": {"type": "string"}
          },
          "external_images": {
            "type": "object",
            "additionalProperties": false,
            "required": [
              "fetch",
              "max_images",
              "max_bytes",
              "timeout_s",
              "accepted",
              "redirects",
              "when"
            ],
            "properties": {
              "fetch": {"type": "boolean"},
              "max_images": {"type": "integer"},
              "max_bytes": {"type": "integer"},
              "timeout_s": {"type": "number"},
              "accepted": {
                "type": "array",
                "items": {"type": "string"}
              },
              "redirects": {"type": "string"},
              "when": {"type": "string"}
            }
          }
        }
      }
    },
    "unsupported": {
      "type": "array",
      "items": {
        "type": "object",
        "additionalProperties": false,
        "required": ["kind", "reason", "detection"],
        "properties": {
          "kind": {"type": "string"},
          "reason": {"type": "string"},
          "detection": {"type": "string"}
        }
      }
    },
    "text_match_modes": {
      "type": "object",
      "additionalProperties": {"type": "string"}
    },
    "inputs": {
      "type": "object",
      "additionalProperties": false,
      "required": ["json", "json_shape", "multipart"],
      "properties": {
        "json": {
          "type": "array",
          "items": {"type": "string"}
        },
        "json_shape": {"type": "string"},
        "multipart": {
          "type": "array",
          "items": {"type": "string"}
        }
      }
    },
    "ocr": {
      "type": "object",
      "additionalProperties": false,
      "required": [
        "engine",
        "available",
        "min_native_chars",
        "modes",
        "default",
        "set_on",
        "text_layer_artifact"
      ],
      "properties": {
        "engine": {"type": "string"},
        "available": {"type": "boolean"},
        "min_native_chars": {"type": "integer"},
        "modes": {
          "type": "array",
          "items": {"type": "string"}
        },
        "default": {"type": "string"},
        "set_on": {"type": "string"},
        "text_layer_artifact": {"type": "string"}
      }
    },
    "limits": {
      "type": "object",
      "additionalProperties": false,
      "required": [
        "max_items",
        "items",
        "pdf_render_dpi",
        "svg_max_render_pixels",
        "max_concurrent_jobs",
        "queue_limit",
        "queue",
        "max_units_per_job",
        "ocr_workers",
        "models",
        "default_model"
      ],
      "properties": {
        "max_items": {"type": "integer"},
        "items": {"type": "string"},
        "pdf_render_dpi": {"type": "integer"},
        "svg_max_render_pixels": {"type": "integer"},
        "max_concurrent_jobs": {"type": "integer"},
        "queue_limit": {
          "type": ["integer", "null"],
          "description": "CLASSIFIER_QUEUE_LIMIT; null: no limit"
        },
        "queue": {"type": "string"},
        "max_units_per_job": {"type": "integer"},
        "ocr_workers": {"type": "integer"},
        "models": {"type": "string"},
        "default_model": {
          "type": "object",
          "additionalProperties": false,
          "required": ["id", "llm_text_char_budget", "images_per_llm_prompt", "max_concurrent"],
          "properties": {
            "id": {"type": "string"},
            "llm_text_char_budget": {"type": "integer"},
            "images_per_llm_prompt": {"type": "integer"},
            "max_concurrent": {"type": "integer"}
          }
        }
      }
    },
    "regions": {
      "type": "object",
      "additionalProperties": false,
      "required": [
        "always_stored",
        "layers",
        "layers_rendered",
        "sources",
        "llm_boxes",
        "detector",
        "inline_max_per_criterion",
        "artifact_dir",
        "artifact_max_bytes_per_item",
        "artifact_ttl_hours",
        "sweep_interval_seconds"
      ],
      "properties": {
        "always_stored": {"const": true},
        "layers": {
          "type": "array",
          "items": {"type": "string"}
        },
        "layers_rendered": {"type": "string"},
        "sources": {
          "type": "array",
          "items": {"type": "string"}
        },
        "llm_boxes": {
          "type": "object",
          "additionalProperties": false,
          "required": [
            "set_on",
            "max_attempts",
            "verify_pass",
            "min_area",
            "max_area",
            "presence_gate",
            "grid"
          ],
          "properties": {
            "set_on": {"type": "string"},
            "max_attempts": {"type": "integer"},
            "verify_pass": {"type": "integer"},
            "min_area": {"type": "number"},
            "max_area": {"type": "number"},
            "grid": {"type": "integer"},
            "presence_gate": {
              "type": "string",
              "description": "Which score the box loop locates from: the criterion's answer.pass.min"
            }
          }
        },
        "detector": {
          "type": "object",
          "additionalProperties": false,
          "required": [
            "configured",
            "url_host",
            "min_score",
            "timeout_seconds",
            "max_labels_per_call"
          ],
          "properties": {
            "configured": {"type": "boolean"},
            "url_host": {"type": ["string", "null"]},
            "min_score": {"type": "number"},
            "timeout_seconds": {"type": "number"},
            "max_labels_per_call": {"type": "integer"}
          }
        },
        "inline_max_per_criterion": {"type": "integer"},
        "artifact_dir": {"type": "string"},
        "artifact_max_bytes_per_item": {"type": "integer"},
        "artifact_ttl_hours": {"type": "number"},
        "sweep_interval_seconds": {"type": "number"}
      }
    },
    "references": {
      "type": "object",
      "additionalProperties": false,
      "required": [
        "enabled",
        "images_per_llm_prompt",
        "contrastive",
        "per_model",
        "max_count",
        "max_per_request",
        "max_per_criterion",
        "auto",
        "auto_pool_max",
        "auto_min_confidence",
        "applies_to",
        "dir",
        "retention"
      ],
      "properties": {
        "enabled": {"type": "boolean"},
        "images_per_llm_prompt": {"type": "integer"},
        "contrastive": {"type": "boolean"},
        "per_model": {"type": "string"},
        "max_count": {"type": "integer"},
        "max_per_request": {"type": "integer"},
        "max_per_criterion": {"type": "integer"},
        "auto": {"const": true},
        "auto_pool_max": {"type": "integer"},
        "auto_min_confidence": {"type": "number"},
        "applies_to": {"type": "string"},
        "dir": {"type": "string"},
        "retention": {"type": "string"}
      }
    }
  }
}
```

## `POST /v1/classifier/assess`

Every error is the generic `{"detail": "<message>"}` -- the body is parsed by hand, so a validation failure is a 400, never FastAPI's 422: 400 every request rule (§ Request), 409 a listed reference not ready, 415 a Content-Type that is neither JSON nor multipart, 429 + `Retry-After` the queue is full (CLASSIFIER_QUEUE_LIMIT), 500 the payload could not be persisted, 502 a document URL could not be fetched.

Request body (`application/json`):

```json
{
  "$comment": "generated from api.schemas.AssessRequest — do not edit",
  "additionalProperties": false,
  "description": "The whole /assess request — JSON and multipart both land here.\n\nAfter validation ``documents`` is ALWAYS the list and ``document`` is\nNone: the single-document shorthand is normalised into a one-item list,\nso nothing downstream has two shapes to handle.",
  "properties": {
    "documents": {
      "anyOf": [
        {
          "items": {
            "additionalProperties": false,
            "description": "One document: base64 bytes, a URL to fetch, or inline text.\n\nThe kind (a JPEG/PNG/HEIC/HEIF/AVIF photo, PDF, SVG, .txt, .docx) is\ndetermined from the BYTES, never from a filename or content type.\n``text`` is plain text treated as a .txt\ndocument. A URL is SSRF-checked (``common.net``) before it is fetched, at\nsubmit time — the item cap needs the bytes (a PDF counts its pages).",
            "properties": {
              "type": {
                "description": "'base64': data is the file base64-encoded. 'url': data is an http(s) URL. 'text': data is the document text itself.",
                "enum": ["base64", "url", "text"],
                "type": "string"
              },
              "data": {"description": "The payload for `type`.", "minLength": 1, "type": "string"},
              "filename": {
                "anyOf": [
                  {"maxLength": 255, "type": "string"},
                  {"type": "null"}
                ],
                "default": null,
                "description": "Recorded in document_info; never used to detect the kind."
              }
            },
            "required": ["type", "data"],
            "type": "object"
          },
          "minItems": 1,
          "type": "array"
        },
        {"type": "null"}
      ],
      "default": null,
      "description": "The documents, in order. Every page of every document is one item; the total is capped at CLASSIFIER_MAX_ITEMS."
    },
    "document": {
      "anyOf": [
        {
          "additionalProperties": false,
          "description": "One document: base64 bytes, a URL to fetch, or inline text.\n\nThe kind (a JPEG/PNG/HEIC/HEIF/AVIF photo, PDF, SVG, .txt, .docx) is\ndetermined from the BYTES, never from a filename or content type.\n``text`` is plain text treated as a .txt\ndocument. A URL is SSRF-checked (``common.net``) before it is fetched, at\nsubmit time — the item cap needs the bytes (a PDF counts its pages).",
          "properties": {
            "type": {
              "description": "'base64': data is the file base64-encoded. 'url': data is an http(s) URL. 'text': data is the document text itself.",
              "enum": ["base64", "url", "text"],
              "type": "string"
            },
            "data": {"description": "The payload for `type`.", "minLength": 1, "type": "string"},
            "filename": {
              "anyOf": [
                {"maxLength": 255, "type": "string"},
                {"type": "null"}
              ],
              "default": null,
              "description": "Recorded in document_info; never used to detect the kind."
            }
          },
          "required": ["type", "data"],
          "type": "object"
        },
        {"type": "null"}
      ],
      "default": null,
      "description": "Shorthand for a one-item 'documents' list. Not with 'documents'."
    },
    "criteria": {
      "description": "What to evaluate. Omitted: the criteria of the listed `references`, merged by name — or, without references, the four default quality criteria.",
      "items": {
        "additionalProperties": false,
        "description": "One criterion: shared fields at the top, type-specific ones in options.\n\n``options`` arrives as a plain object and is replaced, during validation,\nby the options model for ``type`` — so every consumer reads\n``c.options.hint`` on an ``llm`` criterion and never a dict.",
        "properties": {
          "name": {
            "description": "The criterion to evaluate; unique within the request.",
            "maxLength": 200,
            "minLength": 1,
            "type": "string"
          },
          "key": {
            "anyOf": [
              {"maxLength": 200, "minLength": 1, "type": "string"},
              {"type": "null"}
            ],
            "default": null,
            "description": "Optional label used ONLY to find reference examples: the criterion is guided by the reference criteria with the same key (case-insensitive), whatever either is named, and never falls back to its name. options.reference.criterion wins over it. Never shown to the model; results, depends_on and prompts stay on `name`. May repeat in a request; unique within one reference."
          },
          "type": {
            "default": "llm",
            "description": "'llm': the vision model scores it (one call per criterion). 'text': deterministic search of the text layer. 'cv': a registered OpenCV detector by name (GET /cv-detectors), with options.fallback when none matches. 'detector': the open-vocabulary detector service, using the name as its text prompt.",
            "enum": ["llm", "text", "cv", "detector"],
            "type": "string"
          },
          "weight": {
            "default": 1.0,
            "description": "Relative weight in the overall score. Default 1.",
            "exclusiveMinimum": 0.0,
            "type": "number"
          },
          "depends_on": {
            "anyOf": [
              {"type": "string"},
              {"type": "null"}
            ],
            "default": null,
            "description": "Name of another criterion that must PASS first — one with its own verdict (score: false is fine; a choice / levels without pass.labels has none). Until it does, this criterion is not evaluated at all; if it does not, this one is SKIPPED (no model call spent). Chains propagate."
          },
          "score": {
            "default": true,
            "description": "Whether the criterion counts toward the overall weighted score and verdict (default true). false leaves it out of the overall and changes nothing else: it is evaluated, judged and reported exactly as with true — its score, verdict, confidence, detail.unit, any detail.answer and regions. Required (false) by a label choice / levels without pass.labels, which has no verdict to count.",
            "type": "boolean"
          },
          "options": {
            "default": null,
            "description": "Type-specific options; see GET /criterion-types."
          }
        },
        "required": ["name"],
        "type": "object"
      },
      "minItems": 1,
      "type": "array"
    },
    "references": {
      "anyOf": [
        {
          "items": {"type": "string"},
          "type": "array"
        },
        {"const": "auto", "type": "string"},
        {
          "additionalProperties": false,
          "description": "``references: {\"auto\": true, \"tags\": [...], \"tags_match\": \"all\" | \"any\"}``\n— let the service pick examples from the stored references. ``\"auto\"``\nalone is this with no tag filter.",
          "properties": {
            "auto": {"const": true, "type": "boolean"},
            "tags": {
              "description": "Only references carrying these tags (lowercased).",
              "items": {"type": "string"},
              "type": "array"
            },
            "tags_match": {
              "default": "any",
              "description": "A reference needs all of the tags, or any one.",
              "enum": ["all", "any"],
              "type": "string"
            }
          },
          "required": ["auto"],
          "type": "object"
        },
        {"type": "null"}
      ],
      "default": null,
      "description": "Stored worked examples (POST /references) to show the vision model beside each criterion that has options.reference (a criterion is guided only with it): a list of reference ids, \"auto\", or {\"auto\": true, \"tags\": [...], \"tags_match\": \"all\" | \"any\"}."
    },
    "model": {
      "anyOf": [
        {"maxLength": 64, "minLength": 1, "type": "string"},
        {"type": "null"}
      ],
      "default": null,
      "description": "The job's model — a registry id from GET /models. Used by every llm criterion (and cv llm fallback) without its own options.model, and by the references \"auto\" selection call. Omitted: the registry default."
    }
  },
  "type": "object"
}
```

Request body (`multipart/form-data`):

```json
{
  "type": "object",
  "additionalProperties": false,
  "description": "Each `file` part and each `text` field is one document, in form order; anything else is refused by name (a 400)",
  "properties": {
    "file": {
      "anyOf": [
        {"type": "string", "contentMediaType": "application/octet-stream"},
        {
          "type": "array",
          "items": {"type": "string"}
        }
      ],
      "description": "A document: JPEG, PNG, HEIC / HEIF / AVIF, PDF (any page count), SVG, .txt or .docx — repeat the part for more"
    },
    "text": {
      "anyOf": [
        {"type": "string", "minLength": 1},
        {
          "type": "array",
          "items": {"type": "string", "minLength": 1}
        }
      ],
      "description": "An inline text document — repeat for more"
    },
    "criteria": {
      "type": "string",
      "contentMediaType": "application/json",
      "description": "JSON array of criterion objects (`CriterionInput`); omit to inherit the references' own"
    },
    "references": {
      "type": "string",
      "description": "JSON array of reference ids, the word `auto`, or a JSON `{\"auto\": true, …}`"
    },
    "model": {
      "type": "string",
      "description": "The job's model: a registry id from GET /models (default: the registry's)"
    }
  }
}
```

Response `202` (`application/json`) — Queued: poll GET /jobs/:jobId:

```json
{
  "type": "object",
  "additionalProperties": false,
  "required": ["job_id", "phase"],
  "properties": {
    "job_id": {
      "type": "string",
      "pattern": "^[0-9a-f]{12}$",
      "description": "A job's id: 12 hex characters"
    },
    "phase": {"const": "pending"}
  }
}
```

## `POST /v1/classifier/assess/validate`

The dry run of POST /assess: /assess's JSON body without its documents (`criteria`, `references`, `model`; a `documents` or `document` key is an unknown key, a 400), checked by the same code, in the same order — every request rule (§ Request, § CriterionInput), the model rules (fast / adaptive, readout and hits schemes, the escalation model), the references against the store (unknown ids, not ready, inheritance, the fit rule, the per-criterion cap, the auto pool) and the detector rule. Not run: the documents' checks (the item cap, kinds and pages, URL and SVG fetches, a text-only model on a photo without OCR). No job, no queue slot (never a 429, never counted against CLASSIFIER_QUEUE_LIMIT), no model call. Every error is the generic `{"detail": "<message>"}`, byte for byte /assess's for the same criteria: 400 every request and reference rule, 409 a listed reference not ready; 415 a Content-Type that is not JSON.

Request body (`application/json`):

```json
{
  "$comment": "generated from api.schemas.AssessValidateRequest — do not edit",
  "additionalProperties": false,
  "description": "POST /assess/validate — /assess's JSON body without its documents: ``criteria``,\n``references`` and ``model``, each exactly as /assess takes it (``documents`` or\n``document`` is an unknown key). Every rule /assess applies to them is checked —\n``criteria`` omitted means the default criteria, or with explicit ``references`` theirs —\nand nothing is queued and no model is called.",
  "properties": {
    "criteria": {
      "description": "What to evaluate. Omitted: the criteria of the listed `references`, merged by name — or, without references, the four default quality criteria.",
      "items": {
        "additionalProperties": false,
        "description": "One criterion: shared fields at the top, type-specific ones in options.\n\n``options`` arrives as a plain object and is replaced, during validation,\nby the options model for ``type`` — so every consumer reads\n``c.options.hint`` on an ``llm`` criterion and never a dict.",
        "properties": {
          "name": {
            "description": "The criterion to evaluate; unique within the request.",
            "maxLength": 200,
            "minLength": 1,
            "type": "string"
          },
          "key": {
            "anyOf": [
              {"maxLength": 200, "minLength": 1, "type": "string"},
              {"type": "null"}
            ],
            "default": null,
            "description": "Optional label used ONLY to find reference examples: the criterion is guided by the reference criteria with the same key (case-insensitive), whatever either is named, and never falls back to its name. options.reference.criterion wins over it. Never shown to the model; results, depends_on and prompts stay on `name`. May repeat in a request; unique within one reference."
          },
          "type": {
            "default": "llm",
            "description": "'llm': the vision model scores it (one call per criterion). 'text': deterministic search of the text layer. 'cv': a registered OpenCV detector by name (GET /cv-detectors), with options.fallback when none matches. 'detector': the open-vocabulary detector service, using the name as its text prompt.",
            "enum": ["llm", "text", "cv", "detector"],
            "type": "string"
          },
          "weight": {
            "default": 1.0,
            "description": "Relative weight in the overall score. Default 1.",
            "exclusiveMinimum": 0.0,
            "type": "number"
          },
          "depends_on": {
            "anyOf": [
              {"type": "string"},
              {"type": "null"}
            ],
            "default": null,
            "description": "Name of another criterion that must PASS first — one with its own verdict (score: false is fine; a choice / levels without pass.labels has none). Until it does, this criterion is not evaluated at all; if it does not, this one is SKIPPED (no model call spent). Chains propagate."
          },
          "score": {
            "default": true,
            "description": "Whether the criterion counts toward the overall weighted score and verdict (default true). false leaves it out of the overall and changes nothing else: it is evaluated, judged and reported exactly as with true — its score, verdict, confidence, detail.unit, any detail.answer and regions. Required (false) by a label choice / levels without pass.labels, which has no verdict to count.",
            "type": "boolean"
          },
          "options": {
            "default": null,
            "description": "Type-specific options; see GET /criterion-types."
          }
        },
        "required": ["name"],
        "type": "object"
      },
      "minItems": 1,
      "type": "array"
    },
    "references": {
      "anyOf": [
        {
          "items": {"type": "string"},
          "type": "array"
        },
        {"const": "auto", "type": "string"},
        {
          "additionalProperties": false,
          "description": "``references: {\"auto\": true, \"tags\": [...], \"tags_match\": \"all\" | \"any\"}``\n— let the service pick examples from the stored references. ``\"auto\"``\nalone is this with no tag filter.",
          "properties": {
            "auto": {"const": true, "type": "boolean"},
            "tags": {
              "description": "Only references carrying these tags (lowercased).",
              "items": {"type": "string"},
              "type": "array"
            },
            "tags_match": {
              "default": "any",
              "description": "A reference needs all of the tags, or any one.",
              "enum": ["all", "any"],
              "type": "string"
            }
          },
          "required": ["auto"],
          "type": "object"
        },
        {"type": "null"}
      ],
      "default": null,
      "description": "Stored worked examples (POST /references) to show the vision model beside each criterion that has options.reference (a criterion is guided only with it): a list of reference ids, \"auto\", or {\"auto\": true, \"tags\": [...], \"tags_match\": \"all\" | \"any\"}."
    },
    "model": {
      "anyOf": [
        {"maxLength": 64, "minLength": 1, "type": "string"},
        {"type": "null"}
      ],
      "default": null,
      "description": "The job's model — a registry id from GET /models. Used by every llm criterion (and cv llm fallback) without its own options.model, and by the references \"auto\" selection call. Omitted: the registry default."
    }
  },
  "type": "object"
}
```

Response `200` (`application/json`) — Valid: what POST /assess would run — the effective models, each criterion's options_used and readout, the references plan:

```json
{
  "type": "object",
  "additionalProperties": false,
  "required": ["model", "criteria", "references"],
  "properties": {
    "model": {
      "type": "string",
      "description": "The request's effective model: its `model`, else the registry default (the job result's `request.model`)"
    },
    "criteria": {
      "type": "array",
      "minItems": 1,
      "items": {
        "type": "object",
        "description": "One criterion as POST /assess would run it, in request order (inherited ones included)",
        "additionalProperties": false,
        "required": ["name", "model", "options_used", "readout"],
        "properties": {
          "name": {"type": "string"},
          "model": {
            "type": ["string", "null"],
            "description": "Its effective model — options.model, else the request's `model`, else the registry default; null when no model answers it (text, detector, a cv name an OpenCV detector answers)"
          },
          "options_used": {
            "type": "object",
            "additionalProperties": true,
            "description": "Exactly what the job's result echoes as its `options_used`"
          },
          "readout": {
            "description": "How a criterion that starts with the readout (options.mode fast / adaptive) reads its answer on its effective model — the scheme the run computes with the same functions; null for a reasoned criterion and one no model answers",
            "oneOf": [
              {"type": "null"},
              {
                "type": "object",
                "description": "One token: a rating's digits (0-9, score = digit + 1), or a label answer's letters (the entry's fast.alphabet) — digits when a label is itself a readout letter; one symbol per label, in label order",
                "additionalProperties": false,
                "required": ["kind", "symbols"],
                "properties": {
                  "kind": {"enum": ["letters", "digits"]},
                  "symbols": {
                    "type": "array",
                    "minItems": 1,
                    "items": {"type": "string", "minLength": 1}
                  }
                }
              },
              {
                "type": "object",
                "description": "A label answer with more labels than the entry's label_cap: 2-3 digit number codes code_lo..code_hi, one per label, in label order",
                "additionalProperties": false,
                "required": ["kind", "symbols", "code_lo", "code_hi"],
                "properties": {
                  "kind": {"const": "codes"},
                  "symbols": {
                    "type": "array",
                    "minItems": 1,
                    "items": {"type": "string", "pattern": "^[1-9][0-9]+$"}
                  },
                  "code_lo": {"type": "integer", "minimum": 10},
                  "code_hi": {"type": "integer", "minimum": 10}
                }
              },
              {
                "type": "object",
                "description": "A hits count: `digit` — one digit, 9 = '9 or more' (an entry without fast.prefill, up_to 9 or less); `number` — the number written out, its unwritten digits resolved by prefilled continuations (an entry with fast.prefill). `cap`: the count whose bucket is 'cap or more' (null = the readout's ceiling); `need`: the answer's up_to (null = every count exactly)",
                "additionalProperties": false,
                "required": ["kind", "cap", "need"],
                "properties": {
                  "kind": {"enum": ["digit", "number"]},
                  "cap": {"type": ["integer", "null"], "minimum": 1},
                  "need": {"type": ["integer", "null"], "minimum": 1}
                }
              },
              {
                "type": "object",
                "description": "A value: written out, greedy, at most `max_tokens` tokens (VALUE_FAST_MAX_TOKENS)",
                "additionalProperties": false,
                "required": ["kind", "max_tokens"],
                "properties": {
                  "kind": {"const": "written"},
                  "max_tokens": {"type": "integer", "minimum": 1}
                }
              }
            ]
          }
        }
      }
    },
    "references": {
      "anyOf": [
        {"type": "null"},
        {
          "type": "object",
          "description": "The references as POST /assess's submit resolves them: the job result's `references` block (`references_summary`) without what the run adds — `resolved` (under auto, what each page's selection kept), `selection`, `calls` and `selection_calls`",
          "additionalProperties": false,
          "required": ["mode", "requested", "pool", "pool_truncated", "inherited", "criteria"],
          "properties": {
            "mode": {"enum": ["explicit", "auto"]},
            "requested": {"description": "The ids (or the auto request) as sent"},
            "pool": {
              "anyOf": [
                {"type": "null"},
                {
                  "type": "array",
                  "items": {
                    "type": "string",
                    "pattern": "^r[0-9a-f]{12}$",
                    "description": "A reference's id: `r` and 12 hex characters"
                  }
                }
              ],
              "description": "auto: the ready references a page's selection may pick from (newest first, at most CLASSIFIER_REFERENCE_AUTO_POOL_MAX); null for explicit ids"
            },
            "pool_truncated": {"type": "boolean"},
            "inherited": {
              "type": "boolean",
              "description": "The criteria were inherited from the references (`criteria` omitted)"
            },
            "criteria": {
              "type": "object",
              "description": "Per criterion that uses references (it has options.reference), by name: how it found its examples, the rule its guided calls combine by, the examples planned at submit (under `auto` none — each page's selection picks them) and the matched ones that do not fit it",
              "additionalProperties": {
                "type": "object",
                "additionalProperties": false,
                "required": ["matched", "matched_by", "combine", "examples", "skipped"],
                "properties": {
                  "matched": {"type": ["string", "null"]},
                  "matched_by": {"enum": ["criterion", "key", "name"]},
                  "combine": {
                    "enum": ["any", "all", "mean"],
                    "description": "The rule the criterion's guided calls combine by (options.reference.combine resolved: null = the answer type's default)"
                  },
                  "examples": {
                    "type": "array",
                    "items": {
                      "type": "object",
                      "additionalProperties": false,
                      "required": ["reference_id", "criterion", "polarity", "expected"],
                      "properties": {
                        "reference_id": {
                          "type": "string",
                          "pattern": "^r[0-9a-f]{12}$",
                          "description": "A reference's id: `r` and 12 hex characters"
                        },
                        "criterion": {"type": "string"},
                        "polarity": {
                          "enum": ["pass", "marginal", "fail", "unjudged"],
                          "description": "The example's side, re-judged under the guided criterion's pass block (unjudged: a label when the criterion has no verdict, or a censored hits count below its pass.min)"
                        },
                        "expected": {
                          "type": "object",
                          "description": "The example's stored expected answer as the criterion is shown it, re-judged at submit under the guided criterion's pass block: its verdict, and a hits, label or value answer's score with it (10 PASS, 1 FAIL, null without a verdict; a rating keeps its stored score)",
                          "additionalProperties": false,
                          "required": [
                            "answer",
                            "verdict",
                            "score",
                            "reason",
                            "reason_source",
                            "source"
                          ],
                          "properties": {
                            "answer": {
                              "description": "The expected answer in its type's own fields — `detail.answer`'s vocabulary (API.md § The record)",
                              "anyOf": [
                                {
                                  "type": "object",
                                  "additionalProperties": false,
                                  "required": ["type", "score"],
                                  "properties": {
                                    "type": {"const": "rating"},
                                    "score": {
                                      "type": "number",
                                      "minimum": 1,
                                      "maximum": 10,
                                      "description": "The 1-10 score, as stored (a decimal on its verdict's side of each line)"
                                    }
                                  }
                                },
                                {
                                  "type": "object",
                                  "additionalProperties": false,
                                  "required": ["type", "count", "censored"],
                                  "properties": {
                                    "type": {"const": "hits"},
                                    "count": {
                                      "type": "number",
                                      "minimum": 0,
                                      "description": "The count as observed: a whole count, or a decimal when a guided hits `combine: mean` of reasoned calls answered it — its winning side's mean count (rule C; may be fractional, e.g. 2.5); a caller's (PATCH `answers`) is a whole count"
                                    },
                                    "censored": {
                                      "type": "boolean",
                                      "description": "The count is a lower bound ('9 or more'); a caller's (PATCH) never"
                                    }
                                  }
                                },
                                {
                                  "type": "object",
                                  "additionalProperties": false,
                                  "required": ["type", "kind", "label"],
                                  "properties": {
                                    "type": {"const": "label"},
                                    "kind": {"enum": ["yesno", "choice", "levels"]},
                                    "label": {
                                      "type": "string",
                                      "description": "One of the criterion's labels, in its own spelling"
                                    }
                                  }
                                },
                                {
                                  "type": "object",
                                  "additionalProperties": false,
                                  "required": ["type", "format", "value", "found"],
                                  "properties": {
                                    "type": {"const": "value"},
                                    "format": {"enum": ["text", "number", "date"]},
                                    "value": {
                                      "type": ["string", "number", "null"],
                                      "description": "As its format stores it (text: a string; number: a JSON number; date: YYYY-MM-DD); null when not on the page"
                                    },
                                    "found": {"type": "boolean"}
                                  }
                                }
                              ]
                            },
                            "verdict": {
                              "anyOf": [
                                {"type": "null"},
                                {
                                  "enum": ["PASS", "MARGINAL", "FAIL"],
                                  "description": "From the score: PASS, MARGINAL or FAIL (§ Verdict thresholds)"
                                }
                              ],
                              "description": "Under the reference criterion's own pass block; null for a choice / levels without pass.labels"
                            },
                            "score": {"type": ["number", "null"], "minimum": 1, "maximum": 10},
                            "reason": {
                              "type": ["string", "null"],
                              "minLength": 1,
                              "description": "The caption's why — the model's or the caller's; null for a readout's service sentence, a text / cv / detector reason, or none"
                            },
                            "reason_source": {"enum": ["model", "caller", null]},
                            "source": {
                              "enum": ["pipeline", "caller"],
                              "description": "pipeline: written from the observed answer; caller: PATCH answers"
                            }
                          }
                        }
                      }
                    }
                  },
                  "skipped": {
                    "type": "array",
                    "description": "The matched examples that do not fit the criterion (another answer type or kind, another label set, another value format), each with why",
                    "items": {
                      "type": "object",
                      "additionalProperties": false,
                      "required": ["reference_id", "criterion", "why"],
                      "properties": {
                        "reference_id": {
                          "type": "string",
                          "pattern": "^r[0-9a-f]{12}$",
                          "description": "A reference's id: `r` and 12 hex characters"
                        },
                        "criterion": {"type": "string"},
                        "why": {"type": "string"}
                      }
                    }
                  }
                }
              }
            }
          }
        }
      ],
      "description": "null without `references`"
    }
  }
}
```

## `GET /v1/classifier/jobs`

Response `200` (`application/json`):

```json
{"$ref": "#/$defs/classifier_jobs"}
```

Uses: [`classifier_jobs`](#def-classifier_jobs), [`jobs_list_response`](#def-jobs_list_response), [`classifier_job`](#def-classifier_job), [`JobBase`](#def-JobBase), [`job_base`](#def-job_base), [`job_id`](#def-job_id), [`job_metadata`](#def-job_metadata), [`assess_result`](#def-assess_result), [`reference_result`](#def-reference_result), [`reference_id`](#def-reference_id), [`progress`](#def-progress), [`document_entry`](#def-document_entry), [`item_row`](#def-item_row), [`breakdown`](#def-breakdown), [`criterion_entry`](#def-criterion_entry), [`job_artifacts`](#def-job_artifacts), [`references_summary`](#def-references_summary), [`criterion_input`](#def-criterion_input), [`job_usage_block`](#def-job_usage_block), [`reference_expected`](#def-reference_expected), [`progress_stage`](#def-progress_stage), [`ocr_layer`](#def-ocr_layer), [`document_layer`](#def-document_layer), [`region`](#def-region), [`criterion_artifacts`](#def-criterion_artifacts), [`localization`](#def-localization), [`options_used`](#def-options_used), [`unit_entry`](#def-unit_entry), [`llm_detail`](#def-llm_detail), [`llm_whole_detail`](#def-llm_whole_detail), [`whole_detail_entry`](#def-whole_detail_entry), [`llm_answer_entry`](#def-llm_answer_entry), [`text_detail`](#def-text_detail), [`text_whole_detail`](#def-text_whole_detail), [`text_unit_entry`](#def-text_unit_entry), [`detector_detail`](#def-detector_detail), [`detector_whole_detail`](#def-detector_whole_detail), [`no_sum_entry`](#def-no_sum_entry), [`cv_detail`](#def-cv_detail), [`cv_whole_detail`](#def-cv_whole_detail), [`judged_mean_entry`](#def-judged_mean_entry), [`unit_type_entry`](#def-unit_type_entry), [`no_verdict_entry`](#def-no_verdict_entry), [`file_label`](#def-file_label), [`layer_links`](#def-layer_links), [`reference_plan_criteria`](#def-reference_plan_criteria), [`usage_totals_fields`](#def-usage_totals_fields), [`reference_expected_answer`](#def-reference_expected_answer), [`verdict`](#def-verdict), [`text_link`](#def-text_link), [`box_attempt`](#def-box_attempt), [`detail_llm_mean`](#def-detail_llm_mean), [`llm_mean_detail_aggregate`](#def-llm_mean_detail_aggregate), [`detail_llm`](#def-detail_llm), [`whole_detail_aggregate`](#def-whole_detail_aggregate), [`answer_llm_detail_keys`](#def-answer_llm_detail_keys), [`rating_llm_detail_keys`](#def-rating_llm_detail_keys), [`detail_text_mean`](#def-detail_text_mean), [`mean_detail_aggregate`](#def-mean_detail_aggregate), [`detail_text`](#def-detail_text), [`text_whole_detail_aggregate`](#def-text_whole_detail_aggregate), [`hits_detail_aggregate`](#def-hits_detail_aggregate), [`detail_detector_mean`](#def-detail_detector_mean), [`detail_detector`](#def-detail_detector), [`detail_cv_mean`](#def-detail_cv_mean), [`cv_measurements`](#def-cv_measurements), [`detail_cv`](#def-detail_cv), [`unit_detail`](#def-unit_detail), [`unit_detail_values`](#def-unit_detail_values), [`answer_detail`](#def-answer_detail), [`aggregate_block`](#def-aggregate_block), [`answer_detail_values`](#def-answer_detail_values), [`measurements_check_blur`](#def-measurements_check_blur), [`measurements_check_exposure`](#def-measurements_check_exposure), [`measurements_detect_faces`](#def-measurements_detect_faces), [`measurements_detect_sky`](#def-measurements_detect_sky), [`measurements_detect_text`](#def-measurements_detect_text), [`measurements_detect_vegetation`](#def-measurements_detect_vegetation), [`measurements_detect_water`](#def-measurements_detect_water), [`rating_unit_detail`](#def-rating_unit_detail), [`hits_unit_detail`](#def-hits_unit_detail), [`label_unit_detail`](#def-label_unit_detail), [`value_unit_detail`](#def-value_unit_detail), [`hits_answer_detail`](#def-hits_answer_detail), [`label_answer_detail`](#def-label_answer_detail), [`value_answer_detail`](#def-value_answer_detail) — too large to show inlined (over 64 KiB), so its `$ref`s are kept; each definition is shown once under [Definitions](#definitions).

## `GET /v1/classifier/jobs/:jobId`

`?wait=<s>` holds the request until the job is completed / failed / cancelled (clamped to 60 s; a negative or non-finite one is FastAPI's 422). 404 no such job.

Response `200` (`application/json`):

```json
{"$ref": "#/$defs/classifier_job"}
```

Uses: [`classifier_job`](#def-classifier_job), [`job_base`](#def-job_base), [`job_id`](#def-job_id), [`job_metadata`](#def-job_metadata), [`assess_result`](#def-assess_result), [`reference_result`](#def-reference_result), [`reference_id`](#def-reference_id), [`progress`](#def-progress), [`document_entry`](#def-document_entry), [`item_row`](#def-item_row), [`breakdown`](#def-breakdown), [`criterion_entry`](#def-criterion_entry), [`job_artifacts`](#def-job_artifacts), [`references_summary`](#def-references_summary), [`criterion_input`](#def-criterion_input), [`job_usage_block`](#def-job_usage_block), [`reference_expected`](#def-reference_expected), [`progress_stage`](#def-progress_stage), [`ocr_layer`](#def-ocr_layer), [`document_layer`](#def-document_layer), [`region`](#def-region), [`criterion_artifacts`](#def-criterion_artifacts), [`localization`](#def-localization), [`options_used`](#def-options_used), [`unit_entry`](#def-unit_entry), [`llm_detail`](#def-llm_detail), [`llm_whole_detail`](#def-llm_whole_detail), [`whole_detail_entry`](#def-whole_detail_entry), [`llm_answer_entry`](#def-llm_answer_entry), [`text_detail`](#def-text_detail), [`text_whole_detail`](#def-text_whole_detail), [`text_unit_entry`](#def-text_unit_entry), [`detector_detail`](#def-detector_detail), [`detector_whole_detail`](#def-detector_whole_detail), [`no_sum_entry`](#def-no_sum_entry), [`cv_detail`](#def-cv_detail), [`cv_whole_detail`](#def-cv_whole_detail), [`judged_mean_entry`](#def-judged_mean_entry), [`unit_type_entry`](#def-unit_type_entry), [`no_verdict_entry`](#def-no_verdict_entry), [`file_label`](#def-file_label), [`layer_links`](#def-layer_links), [`reference_plan_criteria`](#def-reference_plan_criteria), [`usage_totals_fields`](#def-usage_totals_fields), [`reference_expected_answer`](#def-reference_expected_answer), [`verdict`](#def-verdict), [`text_link`](#def-text_link), [`box_attempt`](#def-box_attempt), [`detail_llm_mean`](#def-detail_llm_mean), [`llm_mean_detail_aggregate`](#def-llm_mean_detail_aggregate), [`detail_llm`](#def-detail_llm), [`whole_detail_aggregate`](#def-whole_detail_aggregate), [`answer_llm_detail_keys`](#def-answer_llm_detail_keys), [`rating_llm_detail_keys`](#def-rating_llm_detail_keys), [`detail_text_mean`](#def-detail_text_mean), [`mean_detail_aggregate`](#def-mean_detail_aggregate), [`detail_text`](#def-detail_text), [`text_whole_detail_aggregate`](#def-text_whole_detail_aggregate), [`hits_detail_aggregate`](#def-hits_detail_aggregate), [`detail_detector_mean`](#def-detail_detector_mean), [`detail_detector`](#def-detail_detector), [`detail_cv_mean`](#def-detail_cv_mean), [`cv_measurements`](#def-cv_measurements), [`detail_cv`](#def-detail_cv), [`unit_detail`](#def-unit_detail), [`unit_detail_values`](#def-unit_detail_values), [`answer_detail`](#def-answer_detail), [`aggregate_block`](#def-aggregate_block), [`answer_detail_values`](#def-answer_detail_values), [`measurements_check_blur`](#def-measurements_check_blur), [`measurements_check_exposure`](#def-measurements_check_exposure), [`measurements_detect_faces`](#def-measurements_detect_faces), [`measurements_detect_sky`](#def-measurements_detect_sky), [`measurements_detect_text`](#def-measurements_detect_text), [`measurements_detect_vegetation`](#def-measurements_detect_vegetation), [`measurements_detect_water`](#def-measurements_detect_water), [`rating_unit_detail`](#def-rating_unit_detail), [`hits_unit_detail`](#def-hits_unit_detail), [`label_unit_detail`](#def-label_unit_detail), [`value_unit_detail`](#def-value_unit_detail), [`hits_answer_detail`](#def-hits_answer_detail), [`label_answer_detail`](#def-label_answer_detail), [`value_answer_detail`](#def-value_answer_detail) — too large to show inlined (over 64 KiB), so its `$ref`s are kept; each definition is shown once under [Definitions](#definitions).

## `GET /v1/classifier/jobs/:jobId/progress`

404 no such job (its history went with it).

Response `200` (`application/json`):

```json
{
  "type": "object",
  "description": "The snapshot plus a page of the job's checkpoint history (`common.jobs.router.build_progress_router`)",
  "additionalProperties": false,
  "required": ["job_id", "phase", "progress", "attempt", "events", "next_after"],
  "properties": {
    "job_id": {
      "type": "string",
      "pattern": "^[0-9a-f]{12}$",
      "description": "A job's id: 12 hex characters"
    },
    "phase": {"type": "string"},
    "progress": {
      "anyOf": [
        {"type": "null"},
        {
          "type": "object",
          "description": "How far along the job is (`common.jobs.progress`): the snapshot, flushed about once a second (§ Progress)",
          "additionalProperties": false,
          "required": [
            "state",
            "percent",
            "stage",
            "stage_title",
            "label",
            "index",
            "length",
            "attempt",
            "seq",
            "updated_at",
            "stages"
          ],
          "properties": {
            "state": {"enum": ["queued", "running", "done", "failed", "cancelled"]},
            "percent": {
              "type": "number",
              "minimum": 0,
              "maximum": 100,
              "description": "0-100, held just under 100 while the job runs"
            },
            "stage": {"type": ["string", "null"], "description": "The current stage's name"},
            "stage_title": {"type": ["string", "null"]},
            "label": {"type": ["string", "null"], "description": "What is happening now"},
            "index": {
              "type": "integer",
              "minimum": 0,
              "description": "Units done in the current stage"
            },
            "length": {"type": "integer", "minimum": 0, "description": "Units in the current stage"},
            "attempt": {
              "type": "integer",
              "minimum": 0,
              "description": "Which run of the job (a requeue is the next)"
            },
            "seq": {
              "type": "integer",
              "minimum": 0,
              "description": "The snapshot's sequence number in the job's history"
            },
            "updated_at": {"type": "string", "format": "date-time"},
            "stages": {
              "type": "array",
              "items": {
                "type": "object",
                "additionalProperties": false,
                "required": ["name", "title", "weight", "index", "length"],
                "properties": {
                  "name": {"type": "string"},
                  "title": {"type": "string"},
                  "weight": {"type": "number", "minimum": 0},
                  "index": {"type": "integer", "minimum": 0},
                  "length": {"type": "integer", "minimum": 0}
                }
              }
            }
          }
        }
      ]
    },
    "attempt": {
      "type": ["integer", "null"],
      "description": "Which run's history (null: no history yet)"
    },
    "events": {
      "type": "array",
      "items": {
        "type": "object",
        "additionalProperties": false,
        "required": ["seq", "at", "stage", "label", "index", "length", "percent", "state"],
        "properties": {
          "seq": {"type": "integer"},
          "at": {"type": "string", "format": "date-time"},
          "stage": {"type": ["string", "null"]},
          "label": {"type": ["string", "null"]},
          "index": {"type": ["integer", "null"]},
          "length": {"type": ["integer", "null"]},
          "percent": {"type": ["number", "null"]},
          "state": {"enum": ["queued", "running", "done", "failed", "cancelled"]}
        }
      },
      "description": "A page of the history, oldest first"
    },
    "next_after": {"type": "integer", "description": "The `after` for the next page"}
  }
}
```

## `POST /v1/classifier/jobs/:jobId/cancel`

404 no such job; 409 it had already ended (`already_completed` / `already_failed` / `already_cancelled`).

Response `200` (`application/json`):

```json
{
  "type": "object",
  "additionalProperties": false,
  "required": ["job_id", "cancelled", "was_phase"],
  "properties": {
    "job_id": {
      "type": "string",
      "pattern": "^[0-9a-f]{12}$",
      "description": "A job's id: 12 hex characters"
    },
    "cancelled": {"const": true},
    "was_phase": {"enum": ["staging", "pending", "processing"]}
  }
}
```

## `DELETE /v1/classifier/jobs/:jobId`

Deletes the row, its artifact directory, its model-usage rows and its progress history; a running job stops like a cancel. 404 no such job.

Response `204`: no body.

## `POST /v1/classifier/references`

Queues the creation job. Every error is the generic body (parsed by hand): 400 a request rule, 404 / 409 / 410 a `from_job` that is unknown / not completed / swept, 409 CLASSIFIER_REFERENCE_MAX_COUNT reached, 415 another Content-Type, 429 the queue is full.

Request body (`application/json`):

```json
{
  "$comment": "generated from api.reference_schemas.ReferenceRequest — do not edit",
  "additionalProperties": false,
  "description": "The whole POST /references body — JSON and multipart both land here.",
  "properties": {
    "title": {
      "anyOf": [
        {"maxLength": 120, "minLength": 1, "type": "string"},
        {"type": "null"}
      ],
      "default": null
    },
    "description": {
      "anyOf": [
        {"maxLength": 500, "minLength": 1, "type": "string"},
        {"type": "null"}
      ],
      "default": null,
      "description": "Omitted: generated from the page (CLASSIFIER_REFERENCE_DESCRIBE)."
    },
    "tags": {
      "anyOf": [
        {
          "items": {"type": "string"},
          "type": "array"
        },
        {"type": "null"}
      ],
      "default": null,
      "description": "Lowercased; filter GET /references and `auto` by them."
    },
    "document": {
      "anyOf": [
        {
          "additionalProperties": false,
          "description": "One document: base64 bytes, a URL to fetch, or inline text.\n\nThe kind (a JPEG/PNG/HEIC/HEIF/AVIF photo, PDF, SVG, .txt, .docx) is\ndetermined from the BYTES, never from a filename or content type.\n``text`` is plain text treated as a .txt\ndocument. A URL is SSRF-checked (``common.net``) before it is fetched, at\nsubmit time — the item cap needs the bytes (a PDF counts its pages).",
          "properties": {
            "type": {
              "description": "'base64': data is the file base64-encoded. 'url': data is an http(s) URL. 'text': data is the document text itself.",
              "enum": ["base64", "url", "text"],
              "type": "string"
            },
            "data": {"description": "The payload for `type`.", "minLength": 1, "type": "string"},
            "filename": {
              "anyOf": [
                {"maxLength": 255, "type": "string"},
                {"type": "null"}
              ],
              "default": null,
              "description": "Recorded in document_info; never used to detect the kind."
            }
          },
          "required": ["type", "data"],
          "type": "object"
        },
        {"type": "null"}
      ],
      "default": null,
      "description": "The example: a JPEG/PNG/HEIC/HEIF/AVIF photo, an SVG, or a PDF (one page of it)."
    },
    "page": {
      "anyOf": [
        {"minimum": 0, "type": "integer"},
        {"type": "null"}
      ],
      "default": null,
      "description": "Which PDF page (0-based). Default 0; 0 for an image."
    },
    "from_job": {
      "anyOf": [
        {"type": "string"},
        {"type": "null"}
      ],
      "default": null,
      "description": "A completed /assess job whose item to save instead."
    },
    "from_job_item": {
      "anyOf": [
        {"minimum": 0, "type": "integer"},
        {"type": "null"}
      ],
      "default": null,
      "description": "That job's global item index. Default 0."
    },
    "criteria": {
      "anyOf": [
        {
          "items": {
            "additionalProperties": false,
            "description": "One criterion: shared fields at the top, type-specific ones in options.\n\n``options`` arrives as a plain object and is replaced, during validation,\nby the options model for ``type`` — so every consumer reads\n``c.options.hint`` on an ``llm`` criterion and never a dict.",
            "properties": {
              "name": {
                "description": "The criterion to evaluate; unique within the request.",
                "maxLength": 200,
                "minLength": 1,
                "type": "string"
              },
              "key": {
                "anyOf": [
                  {"maxLength": 200, "minLength": 1, "type": "string"},
                  {"type": "null"}
                ],
                "default": null,
                "description": "Optional label used ONLY to find reference examples: the criterion is guided by the reference criteria with the same key (case-insensitive), whatever either is named, and never falls back to its name. options.reference.criterion wins over it. Never shown to the model; results, depends_on and prompts stay on `name`. May repeat in a request; unique within one reference."
              },
              "type": {
                "default": "llm",
                "description": "'llm': the vision model scores it (one call per criterion). 'text': deterministic search of the text layer. 'cv': a registered OpenCV detector by name (GET /cv-detectors), with options.fallback when none matches. 'detector': the open-vocabulary detector service, using the name as its text prompt.",
                "enum": ["llm", "text", "cv", "detector"],
                "type": "string"
              },
              "weight": {
                "default": 1.0,
                "description": "Relative weight in the overall score. Default 1.",
                "exclusiveMinimum": 0.0,
                "type": "number"
              },
              "depends_on": {
                "anyOf": [
                  {"type": "string"},
                  {"type": "null"}
                ],
                "default": null,
                "description": "Name of another criterion that must PASS first — one with its own verdict (score: false is fine; a choice / levels without pass.labels has none). Until it does, this criterion is not evaluated at all; if it does not, this one is SKIPPED (no model call spent). Chains propagate."
              },
              "score": {
                "default": true,
                "description": "Whether the criterion counts toward the overall weighted score and verdict (default true). false leaves it out of the overall and changes nothing else: it is evaluated, judged and reported exactly as with true — its score, verdict, confidence, detail.unit, any detail.answer and regions. Required (false) by a label choice / levels without pass.labels, which has no verdict to count.",
                "type": "boolean"
              },
              "options": {
                "default": null,
                "description": "Type-specific options; see GET /criterion-types."
              }
            },
            "required": ["name"],
            "type": "object"
          },
          "minItems": 1,
          "type": "array"
        },
        {"type": "null"}
      ],
      "default": null,
      "description": "Every criterion /assess accepts (any answer type, any mode), run as sent by the creation job; its answer becomes the expected answer (PATCH answers edits it). Required with `document`; with `from_job`, omitted means the job's own."
    },
    "regions": {
      "additionalProperties": {
        "items": {
          "additionalProperties": false,
          "description": "One region: ``{\"box\": [x1, y1, x2, y2]}`` or ``{\"polygon\": [[x, y], ...]}``,\nin ``region_units``.",
          "properties": {
            "box": {
              "anyOf": [
                {
                  "items": {"type": "number"},
                  "type": "array"
                },
                {"type": "null"}
              ],
              "default": null,
              "description": "[x1, y1, x2, y2]"
            },
            "polygon": {
              "anyOf": [
                {
                  "items": {
                    "items": {"type": "number"},
                    "type": "array"
                  },
                  "type": "array"
                },
                {"type": "null"}
              ],
              "default": null,
              "description": "Three or more [x, y] vertices."
            }
          },
          "type": "object"
        },
        "type": "array"
      },
      "description": "{criterion name: [{box} | {polygon}]} — where. A missing name is located automatically; [] means the whole page is the example.",
      "type": "object"
    },
    "region_units": {
      "default": "px",
      "description": "'px': original page pixels. 'grid': 0-1000 on both axes (recommended for a PDF page, whose pixel size depends on the render DPI).",
      "enum": ["px", "grid"],
      "type": "string"
    },
    "model": {
      "anyOf": [
        {"maxLength": 64, "minLength": 1, "type": "string"},
        {"type": "null"}
      ],
      "default": null,
      "description": "The creation job's model — a registry id from GET /models, and a VISION model: it scores, locates and describes the page. Omitted: the registry default. A criterion's options.model still wins for it."
    }
  },
  "type": "object"
}
```

Request body (`multipart/form-data`):

```json
{
  "type": "object",
  "additionalProperties": false,
  "description": "The JSON body's fields as form values; anything else is refused by name (a 400)",
  "properties": {
    "file": {
      "type": "string",
      "description": "The ONE example page: a JPEG / PNG / HEIC / HEIF / AVIF photo, an SVG, or a PDF with `page`"
    },
    "page": {"type": "string", "description": "An integer: the page of a PDF"},
    "from_job": {"type": "string"},
    "from_job_item": {"type": "string", "description": "An integer"},
    "criteria": {
      "type": "string",
      "contentMediaType": "application/json",
      "description": "JSON array: the same CriterionInput list /assess takes"
    },
    "regions": {
      "type": "string",
      "contentMediaType": "application/json",
      "description": "JSON object: criterion name → [{box | polygon}]"
    },
    "region_units": {"enum": ["px", "grid"]},
    "title": {"type": "string"},
    "description": {"type": "string"},
    "tags": {
      "anyOf": [
        {"type": "string"},
        {
          "type": "array",
          "items": {"type": "string"}
        }
      ],
      "description": "Repeat the field, or one JSON array"
    },
    "model": {"type": "string"}
  }
}
```

Response `202` (`application/json`):

```json
{
  "type": "object",
  "additionalProperties": false,
  "required": ["reference_id", "status", "job_id"],
  "properties": {
    "reference_id": {
      "type": "string",
      "pattern": "^r[0-9a-f]{12}$",
      "description": "A reference's id: `r` and 12 hex characters"
    },
    "status": {"const": "pending"},
    "job_id": {
      "type": "string",
      "pattern": "^[0-9a-f]{12}$",
      "description": "A job's id: 12 hex characters"
    }
  }
}
```

## `GET /v1/classifier/references`

Newest first. 400 an unknown `status`; FastAPI's 422 a `limit` / `offset` out of range.

Response `200` (`application/json`):

```json
{
  "type": "object",
  "additionalProperties": false,
  "required": ["references", "total", "limit", "offset"],
  "properties": {
    "references": {
      "type": "array",
      "items": {
        "type": "object",
        "description": "One reference, without its record (`references.model.Reference.summary`)",
        "additionalProperties": false,
        "required": [
          "reference_id",
          "status",
          "title",
          "description",
          "description_source",
          "tags",
          "job_id",
          "source",
          "error",
          "created_at",
          "updated_at",
          "criteria"
        ],
        "properties": {
          "reference_id": {
            "type": "string",
            "pattern": "^r[0-9a-f]{12}$",
            "description": "A reference's id: `r` and 12 hex characters"
          },
          "status": {"enum": ["pending", "ready", "failed"]},
          "title": {"type": ["string", "null"]},
          "description": {"type": ["string", "null"]},
          "description_source": {"type": ["string", "null"]},
          "tags": {
            "type": "array",
            "items": {"type": "string"}
          },
          "job_id": {
            "anyOf": [
              {"type": "null"},
              {
                "type": "string",
                "pattern": "^[0-9a-f]{12}$",
                "description": "A job's id: 12 hex characters"
              }
            ]
          },
          "source": {
            "type": "object",
            "additionalProperties": false,
            "required": ["kind", "job_id", "item"],
            "properties": {
              "kind": {"type": "string", "description": "document | job"},
              "job_id": {"type": ["string", "null"]},
              "item": {"type": ["integer", "null"]}
            }
          },
          "error": {"type": ["string", "null"]},
          "created_at": {"type": "string"},
          "updated_at": {"type": "string"},
          "criteria": {
            "type": "array",
            "items": {
              "type": "object",
              "additionalProperties": false,
              "required": [
                "name",
                "key",
                "type",
                "guides",
                "usable",
                "answer",
                "verdict",
                "score",
                "region_source"
              ],
              "properties": {
                "name": {"type": "string"},
                "key": {"type": ["string", "null"]},
                "type": {"type": ["string", "null"]},
                "guides": {
                  "type": "boolean",
                  "description": "The model answers it (it can be an example)"
                },
                "usable": {"type": "boolean"},
                "answer": {
                  "anyOf": [
                    {"type": "null"},
                    {
                      "description": "The expected answer in its type's own fields — `detail.answer`'s vocabulary (API.md § The record)",
                      "anyOf": [
                        {
                          "type": "object",
                          "additionalProperties": false,
                          "required": ["type", "score"],
                          "properties": {
                            "type": {"const": "rating"},
                            "score": {
                              "type": "number",
                              "minimum": 1,
                              "maximum": 10,
                              "description": "The 1-10 score, as stored (a decimal on its verdict's side of each line)"
                            }
                          }
                        },
                        {
                          "type": "object",
                          "additionalProperties": false,
                          "required": ["type", "count", "censored"],
                          "properties": {
                            "type": {"const": "hits"},
                            "count": {
                              "type": "number",
                              "minimum": 0,
                              "description": "The count as observed: a whole count, or a decimal when a guided hits `combine: mean` of reasoned calls answered it — its winning side's mean count (rule C; may be fractional, e.g. 2.5); a caller's (PATCH `answers`) is a whole count"
                            },
                            "censored": {
                              "type": "boolean",
                              "description": "The count is a lower bound ('9 or more'); a caller's (PATCH) never"
                            }
                          }
                        },
                        {
                          "type": "object",
                          "additionalProperties": false,
                          "required": ["type", "kind", "label"],
                          "properties": {
                            "type": {"const": "label"},
                            "kind": {"enum": ["yesno", "choice", "levels"]},
                            "label": {
                              "type": "string",
                              "description": "One of the criterion's labels, in its own spelling"
                            }
                          }
                        },
                        {
                          "type": "object",
                          "additionalProperties": false,
                          "required": ["type", "format", "value", "found"],
                          "properties": {
                            "type": {"const": "value"},
                            "format": {"enum": ["text", "number", "date"]},
                            "value": {
                              "type": ["string", "number", "null"],
                              "description": "As its format stores it (text: a string; number: a JSON number; date: YYYY-MM-DD); null when not on the page"
                            },
                            "found": {"type": "boolean"}
                          }
                        }
                      ]
                    }
                  ],
                  "description": "The expected answer in its type's own fields; null without one"
                },
                "verdict": {
                  "anyOf": [
                    {"type": "null"},
                    {"enum": ["PASS", "MARGINAL", "FAIL"]}
                  ]
                },
                "score": {
                  "type": ["number", "null"],
                  "description": "The expected score as stored (a decimal for a guided mean of reasoned calls or a text rating)"
                },
                "region_source": {"type": ["string", "null"]}
              }
            }
          }
        }
      }
    },
    "total": {"type": "integer", "minimum": 0},
    "limit": {"type": "integer", "minimum": 1, "maximum": 200},
    "offset": {"type": "integer", "minimum": 0}
  }
}
```

## `GET /v1/classifier/references/:referenceId`

404 no such reference.

Response `200` (`application/json`):

```json
{"$ref": "#/$defs/reference_full"}
```

Uses: [`reference_full`](#def-reference_full), [`reference_summary_fields`](#def-reference_summary_fields), [`reference_record`](#def-reference_record), [`reference_id`](#def-reference_id), [`job_id`](#def-job_id), [`reference_expected_answer`](#def-reference_expected_answer), [`reference_criterion`](#def-reference_criterion), [`criterion_input`](#def-criterion_input), [`reference_region`](#def-reference_region), [`reference_expected`](#def-reference_expected), [`reference_observed`](#def-reference_observed), [`verdict`](#def-verdict), [`text_link`](#def-text_link), [`localization`](#def-localization), [`llm_whole_detail`](#def-llm_whole_detail), [`text_whole_detail`](#def-text_whole_detail), [`detector_whole_detail`](#def-detector_whole_detail), [`cv_whole_detail`](#def-cv_whole_detail), [`box_attempt`](#def-box_attempt), [`detail_llm`](#def-detail_llm), [`whole_detail_aggregate`](#def-whole_detail_aggregate), [`detail_text`](#def-detail_text), [`text_whole_detail_aggregate`](#def-text_whole_detail_aggregate), [`detail_detector`](#def-detail_detector), [`detail_cv`](#def-detail_cv), [`cv_measurements`](#def-cv_measurements), [`answer_detail`](#def-answer_detail), [`unit_detail`](#def-unit_detail), [`aggregate_block`](#def-aggregate_block), [`hits_detail_aggregate`](#def-hits_detail_aggregate), [`measurements_check_blur`](#def-measurements_check_blur), [`measurements_check_exposure`](#def-measurements_check_exposure), [`measurements_detect_faces`](#def-measurements_detect_faces), [`measurements_detect_sky`](#def-measurements_detect_sky), [`measurements_detect_text`](#def-measurements_detect_text), [`measurements_detect_vegetation`](#def-measurements_detect_vegetation), [`measurements_detect_water`](#def-measurements_detect_water), [`hits_answer_detail`](#def-hits_answer_detail), [`label_answer_detail`](#def-label_answer_detail), [`value_answer_detail`](#def-value_answer_detail), [`rating_unit_detail`](#def-rating_unit_detail), [`hits_unit_detail`](#def-hits_unit_detail), [`label_unit_detail`](#def-label_unit_detail), [`value_unit_detail`](#def-value_unit_detail), [`unit_detail_values`](#def-unit_detail_values) — too large to show inlined (over 64 KiB), so its `$ref`s are kept; each definition is shown once under [Definitions](#definitions).

## `GET /v1/classifier/references/:referenceId/files/:referenceFile`

404 no such reference or file.

Response `200` (`*/*`) — The file, typed by its name: record.json `application/json`, the page and composites `image/jpeg` / `image/png`.

## `PATCH /v1/classifier/references/:referenceId`

Edits title, description, tags and — on a ready reference — criteria_keys, answers (each criterion's expected answer, in the field its answer type takes) and regions (+ region_units, the composite drawn again); the criteria and the page are fixed. 400 an invalid patch (parsed by hand; nothing written); 404 no such reference; 409 a record edit on a reference that is not ready, or one whose criterion no longer validates.

Request body (`application/json`):

```json
{
  "$comment": "generated from api.reference_schemas.ReferencePatch — do not edit",
  "additionalProperties": false,
  "description": "PATCH /references/{id}: the metadata, the criteria's keys, their expected answers and\ntheir regions.\n\nAn explicit null clears a title or description. ``criteria_keys`` maps a criterion name\nto its new key (null clears it): a key changes how the reference is FOUND. ``answers``\nmaps a criterion name to its new expected answer (``AnswerPatch``) or null (no expected\nanswer — the criterion is then no example). ``regions`` maps a criterion name to its new\noutline (``[]`` = the whole page), in ``region_units``; its composite is drawn again. The\ncriteria themselves and the page are fixed — a new question is a new reference. Here only\nthe shapes are checked (``api.schemas.clean_key``, the length cap, ``AnswerPatch``, the\nregion shapes and the grid range); that each name is a criterion, that the reference is\nready, that keys stay unique, which answer field each criterion takes and that a pixel\nregion lies on the page need the record — ``api.references.patch_reference``.",
  "properties": {
    "title": {
      "anyOf": [
        {"maxLength": 120, "minLength": 1, "type": "string"},
        {"type": "null"}
      ],
      "default": null
    },
    "description": {
      "anyOf": [
        {"maxLength": 500, "minLength": 1, "type": "string"},
        {"type": "null"}
      ],
      "default": null,
      "description": "Omitted: generated from the page (CLASSIFIER_REFERENCE_DESCRIBE)."
    },
    "tags": {
      "anyOf": [
        {
          "items": {"type": "string"},
          "type": "array"
        },
        {"type": "null"}
      ],
      "default": null,
      "description": "Lowercased; filter GET /references and `auto` by them."
    },
    "criteria_keys": {
      "anyOf": [
        {
          "additionalProperties": {
            "anyOf": [
              {"maxLength": 200, "type": "string"},
              {"type": "null"}
            ]
          },
          "type": "object"
        },
        {"type": "null"}
      ],
      "default": null,
      "description": "{criterion name: key | null} — set (or, with null, clear) each named criterion's reference-matching key. Ready references only; keys stay unique within the reference."
    },
    "answers": {
      "anyOf": [
        {
          "additionalProperties": {
            "anyOf": [
              {
                "additionalProperties": false,
                "description": "One criterion's new expected answer: the ONE field its answer type takes —\n``score`` (a rating), ``count`` (hits), ``label`` (a label) or ``value`` (a value; null =\nnot on the page) — and an optional ``reason``. Which field the reference criterion takes,\na label among its labels and a value in its format need the record\n(``api.references._caller_expected``); the verdict is always derived there, under the\nreference criterion's own pass block, so a ``verdict`` key is refused by name.",
                "properties": {
                  "score": {
                    "anyOf": [
                      {
                        "anyOf": [
                          {"type": "integer"},
                          {"type": "number"}
                        ],
                        "ge": 1,
                        "le": 10
                      },
                      {"type": "null"}
                    ],
                    "default": null,
                    "description": "A rating's expected 1-10 score (a decimal allowed)."
                  },
                  "count": {
                    "anyOf": [
                      {"maximum": 1000, "minimum": 0, "type": "integer"},
                      {"type": "null"}
                    ],
                    "default": null,
                    "description": "A hits answer's expected count (0 to CLASSIFIER_HITS_CAP)."
                  },
                  "label": {
                    "anyOf": [
                      {"minLength": 1, "type": "string"},
                      {"type": "null"}
                    ],
                    "default": null,
                    "description": "A label answer's expected label — one of its labels (compared as the answer compares them; stored in the criterion's own spelling)."
                  },
                  "value": {
                    "anyOf": [
                      {"type": "string"},
                      {"type": "integer"},
                      {"type": "number"},
                      {"type": "null"}
                    ],
                    "default": null,
                    "description": "A value answer's expected value, parsed as its format (text, number or date); null: the value is not on the page."
                  },
                  "reason": {
                    "anyOf": [
                      {"maxLength": 1000, "minLength": 1, "type": "string"},
                      {"type": "null"}
                    ],
                    "default": null,
                    "description": "Why — shown to the model as the example's caption."
                  }
                },
                "type": "object"
              },
              {"type": "null"}
            ]
          },
          "type": "object"
        },
        {"type": "null"}
      ],
      "default": null,
      "description": "{criterion name: {<its answer field>, reason?} | null} — set each named criterion's expected answer (source: caller), the field its answer type takes: score (rating), count (hits), label (label) or value (value; null = not on the page); the verdict is derived under the criterion's own pass block. null clears the expected answer (the criterion is then no example). Ready references only."
    },
    "regions": {
      "anyOf": [
        {
          "additionalProperties": {
            "items": {
              "additionalProperties": false,
              "description": "One region: ``{\"box\": [x1, y1, x2, y2]}`` or ``{\"polygon\": [[x, y], ...]}``,\nin ``region_units``.",
              "properties": {
                "box": {
                  "anyOf": [
                    {
                      "items": {"type": "number"},
                      "type": "array"
                    },
                    {"type": "null"}
                  ],
                  "default": null,
                  "description": "[x1, y1, x2, y2]"
                },
                "polygon": {
                  "anyOf": [
                    {
                      "items": {
                        "items": {"type": "number"},
                        "type": "array"
                      },
                      "type": "array"
                    },
                    {"type": "null"}
                  ],
                  "default": null,
                  "description": "Three or more [x, y] vertices."
                }
              },
              "type": "object"
            },
            "type": "array"
          },
          "type": "object"
        },
        {"type": "null"}
      ],
      "default": null,
      "description": "{criterion name: [{box} | {polygon}]} — where, in region_units; [] means the whole page is the example. Each named criterion's composite is drawn again; region_source becomes caller (whole_page for []). Ready references only."
    },
    "region_units": {
      "default": "px",
      "description": "'px': original page pixels. 'grid': 0-1000 on both axes (recommended for a PDF page, whose pixel size depends on the render DPI). Only with regions.",
      "enum": ["px", "grid"],
      "type": "string"
    }
  },
  "type": "object"
}
```

Response `200` (`application/json`):

```json
{"$ref": "#/$defs/reference_full"}
```

Uses: [`reference_full`](#def-reference_full), [`reference_summary_fields`](#def-reference_summary_fields), [`reference_record`](#def-reference_record), [`reference_id`](#def-reference_id), [`job_id`](#def-job_id), [`reference_expected_answer`](#def-reference_expected_answer), [`reference_criterion`](#def-reference_criterion), [`criterion_input`](#def-criterion_input), [`reference_region`](#def-reference_region), [`reference_expected`](#def-reference_expected), [`reference_observed`](#def-reference_observed), [`verdict`](#def-verdict), [`text_link`](#def-text_link), [`localization`](#def-localization), [`llm_whole_detail`](#def-llm_whole_detail), [`text_whole_detail`](#def-text_whole_detail), [`detector_whole_detail`](#def-detector_whole_detail), [`cv_whole_detail`](#def-cv_whole_detail), [`box_attempt`](#def-box_attempt), [`detail_llm`](#def-detail_llm), [`whole_detail_aggregate`](#def-whole_detail_aggregate), [`detail_text`](#def-detail_text), [`text_whole_detail_aggregate`](#def-text_whole_detail_aggregate), [`detail_detector`](#def-detail_detector), [`detail_cv`](#def-detail_cv), [`cv_measurements`](#def-cv_measurements), [`answer_detail`](#def-answer_detail), [`unit_detail`](#def-unit_detail), [`aggregate_block`](#def-aggregate_block), [`hits_detail_aggregate`](#def-hits_detail_aggregate), [`measurements_check_blur`](#def-measurements_check_blur), [`measurements_check_exposure`](#def-measurements_check_exposure), [`measurements_detect_faces`](#def-measurements_detect_faces), [`measurements_detect_sky`](#def-measurements_detect_sky), [`measurements_detect_text`](#def-measurements_detect_text), [`measurements_detect_vegetation`](#def-measurements_detect_vegetation), [`measurements_detect_water`](#def-measurements_detect_water), [`hits_answer_detail`](#def-hits_answer_detail), [`label_answer_detail`](#def-label_answer_detail), [`value_answer_detail`](#def-value_answer_detail), [`rating_unit_detail`](#def-rating_unit_detail), [`hits_unit_detail`](#def-hits_unit_detail), [`label_unit_detail`](#def-label_unit_detail), [`value_unit_detail`](#def-value_unit_detail), [`unit_detail_values`](#def-unit_detail_values) — too large to show inlined (over 64 KiB), so its `$ref`s are kept; each definition is shown once under [Definitions](#definitions).

## `DELETE /v1/classifier/references/:referenceId`

404 no such reference; 409 a queued or running job reads it.

Response `204`: no body.

## `GET /v1/classifier/jobs/:jobId/artifacts`

`?criterion=<slug>` (repeatable) scopes it and adds `layers` and `filter`. 400 an unknown slug, 404 an unknown or unfinished job, 410 its directory was swept.

Response `200` (`application/json`):

```json
{
  "type": "object",
  "description": "manifest.json, its files labelled (`artifacts._labelling.FileLabeler`)",
  "additionalProperties": false,
  "required": [
    "job_id",
    "created_at",
    "expires_at",
    "options",
    "criteria",
    "page_geometry",
    "files",
    "total_bytes",
    "dropped",
    "notes",
    "items"
  ],
  "properties": {
    "job_id": {
      "type": "string",
      "pattern": "^[0-9a-f]{12}$",
      "description": "A job's id: 12 hex characters"
    },
    "created_at": {"type": "string", "format": "date-time"},
    "expires_at": {"type": "string", "format": "date-time"},
    "options": {
      "type": "object",
      "additionalProperties": false,
      "required": ["layers", "layers_rendered", "byte_cap"],
      "properties": {
        "layers": {
          "type": "array",
          "items": {"type": "string"}
        },
        "layers_rendered": {"type": "string"},
        "byte_cap": {
          "type": "object",
          "additionalProperties": false,
          "required": ["per_item", "items", "total"],
          "properties": {
            "per_item": {"type": "integer"},
            "items": {"type": "integer"},
            "total": {"type": "integer"}
          }
        }
      }
    },
    "criteria": {
      "type": "object",
      "additionalProperties": {
        "type": "object",
        "additionalProperties": false,
        "required": ["slug", "count", "sources", "text_layers"],
        "properties": {
          "slug": {"type": "string"},
          "count": {"type": "integer", "minimum": 0},
          "sources": {
            "type": "array",
            "items": {"type": "string"}
          },
          "text_layers": {
            "type": "array",
            "items": {"type": "string"}
          }
        }
      }
    },
    "page_geometry": {
      "type": "array",
      "items": {
        "type": "object",
        "additionalProperties": false,
        "required": ["page", "width", "height", "working_scale", "pdf_points"],
        "properties": {
          "page": {"type": "integer"},
          "width": {"type": "integer"},
          "height": {"type": "integer"},
          "working_scale": {"type": "number"},
          "pdf_points": {
            "anyOf": [
              {"type": "null"},
              {
                "type": "array",
                "items": {"type": "number"}
              }
            ]
          }
        }
      }
    },
    "files": {
      "type": "array",
      "items": {
        "type": "object",
        "description": "One file of the artifact directory, labelled (`artifacts._labelling.FileLabeler`); `format` only for a layer or a text file",
        "additionalProperties": false,
        "required": ["name", "bytes", "content_type", "url", "kind", "item", "document", "criteria"],
        "properties": {
          "name": {"type": "string"},
          "bytes": {"type": "integer", "minimum": 0},
          "content_type": {"type": "string"},
          "url": {"type": "string"},
          "kind": {
            "type": "string",
            "description": "What the file is: base image, layer, regions, text, manifest, references"
          },
          "format": {"type": "string"},
          "item": {"type": ["integer", "null"]},
          "document": {"type": ["integer", "null"]},
          "criteria": {
            "type": "array",
            "items": {"type": "string"},
            "description": "The criteria the file belongs to"
          }
        }
      },
      "description": "What is on disk NOW (lazily rendered layers once fetched)"
    },
    "total_bytes": {"type": "integer", "minimum": 0},
    "dropped": {
      "type": "array",
      "items": {"type": "string"}
    },
    "notes": {
      "type": "array",
      "items": {"type": "string"}
    },
    "items": {
      "type": "object",
      "additionalProperties": {
        "type": "object",
        "additionalProperties": false,
        "required": ["document", "page", "filename"],
        "properties": {
          "document": {"type": "integer"},
          "page": {"type": "integer"},
          "filename": {"type": "string"}
        }
      },
      "description": "Item n → where the page came from"
    },
    "layers": {
      "type": "object",
      "additionalProperties": {
        "type": "object",
        "additionalProperties": {
          "type": "object",
          "description": "Layer URLs (rendered on first fetch)",
          "additionalProperties": false,
          "required": [],
          "properties": {
            "svg": {"type": "string"},
            "png": {"type": "string"},
            "preview": {"type": "string"}
          }
        }
      },
      "description": "`?criterion=` only: item → criterion slug → its layer URLs (items it has hits on)"
    },
    "filter": {
      "type": "object",
      "description": "`?criterion=` only: the slugs asked for and the criteria they name",
      "additionalProperties": false,
      "required": ["criterion", "criteria"],
      "properties": {
        "criterion": {
          "type": "array",
          "items": {"type": "string"}
        },
        "criteria": {
          "type": "array",
          "items": {"type": "string"}
        }
      }
    },
    "zip_url": {"type": "string", "description": "`?criterion=` only: the scoped zip"}
  }
}
```

## `GET /v1/classifier/jobs/:jobId/artifacts/:artifactName`

Rendered on first fetch when it is a layer. `criterion` / `source` / `attempt` / `accepted` filter regions.json and the combined layers. 400 an unknown slug or a filter on a name that is not a layer, 404 an unknown or unfinished job or a missing file, 410 its directory was swept.

Response `200` (`*/*`) — The file, typed by its name: `.json` (regions.json, manifest.json, text.*.json) `application/json`, `.svg` `image/svg+xml`, `.png` `image/png`, `.jpg` `image/jpeg`, `text.*.txt` (the text a criterion searched) `text/plain`.

## `GET /v1/classifier/jobs/:jobId/artifacts.zip`

`?criterion=<slug>` (repeatable) zips only those criteria's files. 400 an unknown slug, 404 an unknown or unfinished job, 410 its directory was swept.

Response `200` (`application/zip`) — Every file on disk, streamed; `Content-Disposition: attachment; filename="<job_id>-artifacts.zip"`.

## `DELETE /v1/classifier/jobs/:jobId/artifacts`

Removes the directory; the job row stays. 404 an unknown job, or one with no directory.

Response `204`: no body.

## `GET /v1/classifier/jobs/:jobId/usage`

The calls outlive the job (only DELETE /jobs/:jobId removes them). 404 neither the job nor any call is known.

Response `200` (`application/json`):

```json
{
  "type": "object",
  "additionalProperties": false,
  "required": [
    "job_id",
    "job_present",
    "job_type",
    "totals",
    "by_kind",
    "by_outcome",
    "by_criterion",
    "by_model",
    "calls"
  ],
  "properties": {
    "job_id": {"type": "string"},
    "job_present": {"type": "boolean", "description": "The job row still exists"},
    "job_type": {"type": ["string", "null"]},
    "totals": {
      "type": "object",
      "allOf": [
        {
          "properties": {
            "calls": {"type": "integer", "minimum": 0},
            "errors": {"type": "integer", "minimum": 0},
            "seconds": {"type": "number", "minimum": 0},
            "prompt_tokens": {"type": ["integer", "null"]},
            "cached_tokens": {"type": ["integer", "null"]},
            "completion_tokens": {"type": ["integer", "null"]},
            "reasoning_tokens": {"type": ["integer", "null"]},
            "total_tokens": {"type": ["integer", "null"]}
          }
        }
      ],
      "properties": {
        "models": {
          "type": "array",
          "items": {"type": "string"}
        },
        "first_call_at": {"type": ["string", "null"], "format": "date-time"},
        "last_call_at": {"type": ["string", "null"], "format": "date-time"}
      },
      "required": [
        "calls",
        "errors",
        "seconds",
        "prompt_tokens",
        "cached_tokens",
        "completion_tokens",
        "reasoning_tokens",
        "total_tokens",
        "models",
        "first_call_at",
        "last_call_at"
      ],
      "unevaluatedProperties": false
    },
    "by_kind": {
      "type": "object",
      "additionalProperties": {
        "type": "object",
        "description": "A totals block: the token sums are null when no call reported them",
        "additionalProperties": false,
        "required": [
          "calls",
          "errors",
          "seconds",
          "prompt_tokens",
          "cached_tokens",
          "completion_tokens",
          "reasoning_tokens",
          "total_tokens"
        ],
        "properties": {
          "calls": {"type": "integer", "minimum": 0},
          "errors": {"type": "integer", "minimum": 0},
          "seconds": {"type": "number", "minimum": 0},
          "prompt_tokens": {"type": ["integer", "null"]},
          "cached_tokens": {"type": ["integer", "null"]},
          "completion_tokens": {"type": ["integer", "null"]},
          "reasoning_tokens": {"type": ["integer", "null"]},
          "total_tokens": {"type": ["integer", "null"]}
        }
      }
    },
    "by_outcome": {
      "type": "object",
      "additionalProperties": {
        "type": "object",
        "description": "A totals block: the token sums are null when no call reported them",
        "additionalProperties": false,
        "required": [
          "calls",
          "errors",
          "seconds",
          "prompt_tokens",
          "cached_tokens",
          "completion_tokens",
          "reasoning_tokens",
          "total_tokens"
        ],
        "properties": {
          "calls": {"type": "integer", "minimum": 0},
          "errors": {"type": "integer", "minimum": 0},
          "seconds": {"type": "number", "minimum": 0},
          "prompt_tokens": {"type": ["integer", "null"]},
          "cached_tokens": {"type": ["integer", "null"]},
          "completion_tokens": {"type": ["integer", "null"]},
          "reasoning_tokens": {"type": ["integer", "null"]},
          "total_tokens": {"type": ["integer", "null"]}
        }
      }
    },
    "by_criterion": {
      "type": "array",
      "items": {
        "type": "object",
        "allOf": [
          {
            "properties": {
              "calls": {"type": "integer", "minimum": 0},
              "errors": {"type": "integer", "minimum": 0},
              "seconds": {"type": "number", "minimum": 0},
              "prompt_tokens": {"type": ["integer", "null"]},
              "cached_tokens": {"type": ["integer", "null"]},
              "completion_tokens": {"type": ["integer", "null"]},
              "reasoning_tokens": {"type": ["integer", "null"]},
              "total_tokens": {"type": ["integer", "null"]}
            }
          }
        ],
        "properties": {
          "criterion": {"type": ["string", "null"]}
        },
        "required": [
          "calls",
          "errors",
          "seconds",
          "prompt_tokens",
          "cached_tokens",
          "completion_tokens",
          "reasoning_tokens",
          "total_tokens",
          "criterion"
        ],
        "unevaluatedProperties": false
      }
    },
    "by_model": {
      "type": "array",
      "items": {
        "type": "object",
        "allOf": [
          {
            "properties": {
              "calls": {"type": "integer", "minimum": 0},
              "errors": {"type": "integer", "minimum": 0},
              "seconds": {"type": "number", "minimum": 0},
              "prompt_tokens": {"type": ["integer", "null"]},
              "cached_tokens": {"type": ["integer", "null"]},
              "completion_tokens": {"type": ["integer", "null"]},
              "reasoning_tokens": {"type": ["integer", "null"]},
              "total_tokens": {"type": ["integer", "null"]}
            }
          }
        ],
        "properties": {
          "model": {"type": ["string", "null"]}
        },
        "required": [
          "calls",
          "errors",
          "seconds",
          "prompt_tokens",
          "cached_tokens",
          "completion_tokens",
          "reasoning_tokens",
          "total_tokens",
          "model"
        ],
        "unevaluatedProperties": false
      }
    },
    "calls": {
      "type": "array",
      "items": {
        "type": "object",
        "description": "One `llm_calls` row",
        "additionalProperties": false,
        "required": [
          "id",
          "job_id",
          "job_type",
          "request_id",
          "started_at",
          "label",
          "kind",
          "criterion",
          "item",
          "document",
          "attempt",
          "model_requested",
          "model_reported",
          "api_url",
          "max_tokens",
          "outcome",
          "http_status",
          "error",
          "finish_reason",
          "seconds",
          "prompt_tokens",
          "cached_tokens",
          "completion_tokens",
          "reasoning_tokens",
          "total_tokens",
          "usage",
          "model_id"
        ],
        "properties": {
          "id": {"type": "integer"},
          "job_id": {"type": ["string", "null"]},
          "job_type": {"type": ["string", "null"]},
          "request_id": {"type": ["string", "null"]},
          "started_at": {"type": "string", "format": "date-time"},
          "label": {"type": ["string", "null"]},
          "kind": {"type": "string", "description": "score | box_* | select | describe | …"},
          "criterion": {"type": ["string", "null"]},
          "item": {"type": ["integer", "null"]},
          "document": {"type": ["integer", "null"]},
          "attempt": {"type": ["integer", "null"]},
          "model_requested": {"type": ["string", "null"]},
          "model_reported": {"type": ["string", "null"]},
          "api_url": {"type": ["string", "null"]},
          "max_tokens": {"type": ["integer", "null"]},
          "outcome": {"type": "string", "description": "ok | error | …"},
          "http_status": {"type": ["integer", "null"]},
          "error": {"type": ["string", "null"]},
          "finish_reason": {"type": ["string", "null"]},
          "seconds": {"type": "number", "minimum": 0},
          "prompt_tokens": {"type": ["integer", "null"]},
          "cached_tokens": {"type": ["integer", "null"]},
          "completion_tokens": {"type": ["integer", "null"]},
          "reasoning_tokens": {"type": ["integer", "null"]},
          "total_tokens": {"type": ["integer", "null"]},
          "usage": {
            "anyOf": [
              {"type": "null"},
              {
                "type": "object",
                "additionalProperties": true,
                "description": "The response's `usage` block as the model sent it"
              }
            ]
          },
          "model_id": {
            "type": ["string", "null"],
            "description": "The registry id (null on rows written before the registry)"
          }
        }
      },
      "description": "Every call, in the order made"
    }
  }
}
```

## `GET /v1/classifier/usage`

400 an unreadable `since` / `until`, or `since` not before `until`.

Response `200` (`application/json`):

```json
{
  "type": "object",
  "additionalProperties": false,
  "required": ["filter", "totals", "by_kind", "by_model", "by_day"],
  "properties": {
    "filter": {
      "type": "object",
      "additionalProperties": false,
      "required": ["since", "until", "job_type", "model"],
      "properties": {
        "since": {"type": ["string", "null"]},
        "until": {"type": ["string", "null"]},
        "job_type": {"type": ["string", "null"]},
        "model": {"type": ["string", "null"]}
      }
    },
    "totals": {
      "type": "object",
      "allOf": [
        {
          "properties": {
            "calls": {"type": "integer", "minimum": 0},
            "errors": {"type": "integer", "minimum": 0},
            "seconds": {"type": "number", "minimum": 0},
            "prompt_tokens": {"type": ["integer", "null"]},
            "cached_tokens": {"type": ["integer", "null"]},
            "completion_tokens": {"type": ["integer", "null"]},
            "reasoning_tokens": {"type": ["integer", "null"]},
            "total_tokens": {"type": ["integer", "null"]}
          }
        }
      ],
      "properties": {
        "models": {
          "type": "array",
          "items": {"type": "string"}
        },
        "jobs": {"type": "integer", "minimum": 0}
      },
      "required": [
        "calls",
        "errors",
        "seconds",
        "prompt_tokens",
        "cached_tokens",
        "completion_tokens",
        "reasoning_tokens",
        "total_tokens",
        "models",
        "jobs"
      ],
      "unevaluatedProperties": false
    },
    "by_kind": {
      "type": "object",
      "additionalProperties": {
        "type": "object",
        "description": "A totals block: the token sums are null when no call reported them",
        "additionalProperties": false,
        "required": [
          "calls",
          "errors",
          "seconds",
          "prompt_tokens",
          "cached_tokens",
          "completion_tokens",
          "reasoning_tokens",
          "total_tokens"
        ],
        "properties": {
          "calls": {"type": "integer", "minimum": 0},
          "errors": {"type": "integer", "minimum": 0},
          "seconds": {"type": "number", "minimum": 0},
          "prompt_tokens": {"type": ["integer", "null"]},
          "cached_tokens": {"type": ["integer", "null"]},
          "completion_tokens": {"type": ["integer", "null"]},
          "reasoning_tokens": {"type": ["integer", "null"]},
          "total_tokens": {"type": ["integer", "null"]}
        }
      }
    },
    "by_model": {
      "type": "array",
      "items": {
        "type": "object",
        "allOf": [
          {
            "properties": {
              "calls": {"type": "integer", "minimum": 0},
              "errors": {"type": "integer", "minimum": 0},
              "seconds": {"type": "number", "minimum": 0},
              "prompt_tokens": {"type": ["integer", "null"]},
              "cached_tokens": {"type": ["integer", "null"]},
              "completion_tokens": {"type": ["integer", "null"]},
              "reasoning_tokens": {"type": ["integer", "null"]},
              "total_tokens": {"type": ["integer", "null"]}
            }
          }
        ],
        "properties": {
          "model": {"type": ["string", "null"]}
        },
        "required": [
          "calls",
          "errors",
          "seconds",
          "prompt_tokens",
          "cached_tokens",
          "completion_tokens",
          "reasoning_tokens",
          "total_tokens",
          "model"
        ],
        "unevaluatedProperties": false
      }
    },
    "by_day": {
      "type": "array",
      "items": {
        "type": "object",
        "allOf": [
          {
            "properties": {
              "calls": {"type": "integer", "minimum": 0},
              "errors": {"type": "integer", "minimum": 0},
              "seconds": {"type": "number", "minimum": 0},
              "prompt_tokens": {"type": ["integer", "null"]},
              "cached_tokens": {"type": ["integer", "null"]},
              "completion_tokens": {"type": ["integer", "null"]},
              "reasoning_tokens": {"type": ["integer", "null"]},
              "total_tokens": {"type": ["integer", "null"]}
            }
          }
        ],
        "properties": {
          "day": {"type": "string", "description": "YYYY-MM-DD, UTC"}
        },
        "required": [
          "calls",
          "errors",
          "seconds",
          "prompt_tokens",
          "cached_tokens",
          "completion_tokens",
          "reasoning_tokens",
          "total_tokens",
          "day"
        ],
        "unevaluatedProperties": false
      }
    }
  }
}
```

## Definitions

The definitions (`#/$defs/<name>`) that the schemas above too large to show inlined (over 64 KiB) point to, each shown once, with its own `$ref`s kept. Each such schema's `Uses:` line lists the ones it reaches.

### <a id="def-aggregate_block"></a>`aggregate_block`

```json
{
  "type": "object",
  "description": "`detail.aggregate`: how several members were combined (`AGGREGATE_BLOCK`)",
  "additionalProperties": false,
  "required": ["rule", "level", "from", "values", "units"],
  "properties": {
    "rule": {"enum": ["any", "worst", "all", "mean", "sum"]},
    "level": {"enum": ["pages", "documents"]},
    "from": {
      "type": ["string", "null"],
      "description": "The member whose detail this is: the chosen one (any / worst / all), or the first under a mean of a label without a verdict (a choice / levels without pass.labels); null under a mean of a rating or of a label with a verdict, an llm hits mean / sum, and a text hits mean / sum"
    },
    "values": {
      "type": "object",
      "additionalProperties": {"type": ["number", "null"]},
      "description": "Each member's value, by member label (`item n` / `document n`)"
    },
    "units": {
      "type": "object",
      "additionalProperties": {
        "allOf": [
          {"$ref": "#/$defs/unit_detail"},
          {"$ref": "#/$defs/unit_detail_values"}
        ]
      },
      "description": "Each counted member's unit, by member label, as it was handed up: its detail.unit unchanged and — a member that is itself a level (a document over its pages) — its own members' under `units`, nested"
    }
  }
}
```

### <a id="def-answer_detail"></a>`answer_detail`

```json
{
  "$comment": "generated from analysis.llm_eval.HITS_DETAIL_FIELDS / LABEL_DETAIL_FIELDS / VALUE_DETAIL_FIELDS — do not edit",
  "description": "`detail.answer` — an llm hits, label or value answer, its shape picked by its `type`",
  "type": "object",
  "additionalProperties": true,
  "required": ["type"],
  "properties": {
    "type": {"enum": ["hits", "label", "value"]}
  },
  "allOf": [
    {
      "if": {
        "properties": {
          "type": {"const": "hits"}
        },
        "required": ["type"]
      },
      "then": {"$ref": "#/$defs/hits_answer_detail"}
    },
    {
      "if": {
        "properties": {
          "type": {"const": "label"}
        },
        "required": ["type"]
      },
      "then": {"$ref": "#/$defs/label_answer_detail"}
    },
    {
      "if": {
        "properties": {
          "type": {"const": "value"}
        },
        "required": ["type"]
      },
      "then": {"$ref": "#/$defs/value_answer_detail"}
    }
  ]
}
```

### <a id="def-answer_detail_values"></a>`answer_detail_values`

```json
{
  "description": "The values `detail.answer` (`answer_detail`, generated) may take beyond their JSON types — the enumerations and bounds a FieldSpec kind cannot carry (llm/answers.py HITS_DETAIL / LABEL_DETAIL / VALUE_DETAIL): `type` hits | label | value, `confidence` 0-100, `source` readout | stated | mixed; a label's `kind` yesno | choice | levels, `readout` letters | digits | codes and, debiased, `orders` (given then reversed, each closed) with `calibrated` false; a hits answer's `count` >= 0, `readout` digit | number, `calls` >= 1 (null for a stated answer); a value's `format` text | number | date, `source` readout | stated, `value` null iff not `found` (a number a JSON number, a text a string, a date YYYY-MM-DD), a readout's `written_tokens` [{token, p}] (null for a stated answer)",
  "properties": {
    "type": {"enum": ["hits", "label", "value"]},
    "confidence": {"minimum": 0, "maximum": 100},
    "source": {"enum": ["readout", "stated", "mixed"]}
  },
  "allOf": [
    {
      "if": {
        "properties": {
          "type": {"const": "label"}
        },
        "required": ["type"]
      },
      "then": {
        "required": ["kind"],
        "properties": {
          "kind": {"enum": ["yesno", "choice", "levels"]},
          "readout": {"enum": ["letters", "digits", "codes", null]},
          "orders": {
            "type": "array",
            "description": "A debiased readout's two readouts in call order (given, then reversed): each its own RAW distribution over the labels (label order), coverage and unseen bound; the answer is the mean of the two raw readouts, never calibrated",
            "minItems": 2,
            "maxItems": 2,
            "items": {
              "type": "object",
              "additionalProperties": false,
              "required": ["order", "distribution", "coverage", "unseen_bound"],
              "properties": {
                "order": {"enum": ["given", "reversed"]},
                "distribution": {
                  "type": "object",
                  "additionalProperties": {"type": "number", "minimum": 0, "maximum": 1},
                  "description": "The readout's raw probabilities by label"
                },
                "coverage": {"type": "number", "minimum": 0, "maximum": 1},
                "unseen_bound": {"type": "number", "minimum": 0, "maximum": 1}
              }
            },
            "allOf": [
              {
                "description": "the given order first, then the reversed",
                "prefixItems": [
                  {
                    "properties": {
                      "order": {"const": "given"}
                    }
                  },
                  {
                    "properties": {
                      "order": {"const": "reversed"}
                    }
                  }
                ]
              }
            ]
          }
        },
        "allOf": [
          {
            "description": "a debiased answer (orders present) is the mean of its two raw readouts: never calibrated",
            "if": {"required": ["orders"]},
            "then": {
              "properties": {
                "calibrated": {"const": false}
              }
            }
          }
        ]
      }
    },
    {
      "if": {
        "properties": {
          "type": {"const": "hits"}
        },
        "required": ["type"]
      },
      "then": {
        "not": {"required": ["kind"]},
        "properties": {
          "count": {"minimum": 0},
          "readout": {"enum": ["digit", "number", null]},
          "calls": {
            "anyOf": [
              {"type": "null"},
              {"type": "integer", "minimum": 1}
            ]
          },
          "coverage": {
            "anyOf": [
              {"type": "null"},
              {"type": "number", "minimum": 0, "maximum": 1}
            ]
          },
          "unseen_bound": {
            "anyOf": [
              {"type": "null"},
              {"type": "number", "minimum": 0, "maximum": 1}
            ]
          },
          "unresolved_mass": {
            "anyOf": [
              {"type": "null"},
              {"type": "number", "minimum": 0, "maximum": 1}
            ]
          }
        }
      }
    },
    {
      "if": {
        "properties": {
          "type": {"const": "value"}
        },
        "required": ["type"]
      },
      "then": {
        "not": {
          "anyOf": [
            {"required": ["kind"]},
            {"required": ["count"]},
            {"required": ["label"]}
          ]
        },
        "properties": {
          "format": {"enum": ["text", "number", "date"]},
          "source": {"enum": ["readout", "stated"]},
          "written_tokens": {
            "anyOf": [
              {"type": "null"},
              {
                "type": "array",
                "items": {
                  "type": "object",
                  "additionalProperties": false,
                  "required": ["token", "p"],
                  "properties": {
                    "token": {"type": "string"},
                    "p": {"type": "number", "minimum": 0, "maximum": 1}
                  }
                },
                "description": "a readout's written tokens, in order"
              }
            ]
          }
        },
        "allOf": [
          {
            "description": "found ⇔ a value: null when it is not on the page",
            "if": {
              "properties": {
                "found": {"const": true}
              },
              "required": ["found"]
            },
            "then": {
              "properties": {
                "value": {"type": ["string", "number"]}
              }
            },
            "else": {
              "properties": {
                "value": {"type": "null"}
              }
            }
          },
          {
            "description": "a number is a JSON number; a text or a date a string",
            "if": {
              "properties": {
                "format": {"const": "number"}
              },
              "required": ["format"]
            },
            "then": {
              "properties": {
                "value": {"type": ["number", "null"]}
              }
            },
            "else": {
              "properties": {
                "value": {"type": ["string", "null"]}
              }
            }
          },
          {
            "description": "a date is ISO YYYY-MM-DD",
            "if": {
              "properties": {
                "format": {"const": "date"}
              },
              "required": ["format"]
            },
            "then": {
              "properties": {
                "value": {
                  "anyOf": [
                    {"type": "null"},
                    {"type": "string", "pattern": "^[0-9]{4}-[0-9]{2}-[0-9]{2}$"}
                  ]
                }
              }
            }
          },
          {
            "description": "a readout keeps its written tokens and states no default; a stated answer the reverse",
            "if": {
              "properties": {
                "source": {"const": "readout"}
              },
              "required": ["source"]
            },
            "then": {
              "properties": {
                "written_tokens": {"type": "array"},
                "stated_defaulted": {"type": "null"},
                "written": {"type": "string"}
              }
            },
            "else": {
              "properties": {
                "written_tokens": {"type": "null"},
                "stated_defaulted": {"type": "boolean"}
              }
            }
          }
        ]
      }
    }
  ]
}
```

### <a id="def-answer_llm_detail_keys"></a>`answer_llm_detail_keys`

```json
{
  "description": "An llm detail (or null) of a hits, label or value answer (options.answer): `answer` in place of the rating's `hint` and `confidence` — in both shapes (`answer` is rebuilt, so a `mean` keeps it), its values within `answer_detail_values` (analysis.llm_eval.evaluate_with)",
  "if": {"type": "null"},
  "else": {
    "required": ["answer"],
    "not": {
      "anyOf": [
        {"required": ["hint"]},
        {"required": ["confidence"]}
      ]
    },
    "properties": {
      "answer": {"$ref": "#/$defs/answer_detail_values"}
    }
  }
}
```

### <a id="def-assess_result"></a>`assess_result`

```json
{
  "type": "object",
  "description": "An assess job's result, `schema_version: 3` (§ Result shape)",
  "additionalProperties": false,
  "required": [
    "schema_version",
    "documents",
    "items",
    "assessment",
    "verdict",
    "page_geometry",
    "detector",
    "artifacts",
    "references",
    "request"
  ],
  "properties": {
    "schema_version": {"const": 3},
    "documents": {
      "type": "array",
      "items": {"$ref": "#/$defs/document_entry"},
      "description": "One per document, in request order"
    },
    "items": {
      "type": "array",
      "items": {"$ref": "#/$defs/item_row"},
      "description": "One per item"
    },
    "assessment": {
      "type": "object",
      "additionalProperties": false,
      "required": [
        "overall_score",
        "overall_verdict",
        "complete",
        "weighted_score_breakdown",
        "per_criterion_scores"
      ],
      "properties": {
        "overall_score": {
          "type": ["number", "null"],
          "minimum": 1,
          "maximum": 10,
          "description": "The weighted mean of the band-normalised scores, unrounded (stored on its verdict's side of each default line)"
        },
        "overall_verdict": {
          "anyOf": [
            {"type": "null"},
            {"enum": ["PASS", "MARGINAL", "FAIL"]}
          ]
        },
        "complete": {"type": "boolean", "description": "false when any scored criterion errored"},
        "weighted_score_breakdown": {
          "anyOf": [
            {"type": "null"},
            {"$ref": "#/$defs/breakdown"}
          ]
        },
        "per_criterion_scores": {
          "type": "object",
          "additionalProperties": {"$ref": "#/$defs/criterion_entry"},
          "description": "By criterion name, in request order"
        }
      }
    },
    "verdict": {
      "anyOf": [
        {"type": "null"},
        {"enum": ["PASS", "MARGINAL", "FAIL"]}
      ]
    },
    "page_geometry": {
      "type": "array",
      "items": {
        "type": "object",
        "additionalProperties": false,
        "required": ["item", "page", "width", "height", "working_scale", "pdf_points"],
        "properties": {
          "item": {"type": "integer"},
          "page": {"type": "integer", "description": "Equals `item`"},
          "width": {"type": ["integer", "null"]},
          "height": {"type": ["integer", "null"]},
          "working_scale": {"type": ["number", "null"]},
          "pdf_points": {
            "anyOf": [
              {"type": "null"},
              {
                "type": "array",
                "items": {"type": "number"},
                "minItems": 2,
                "maxItems": 2
              }
            ]
          }
        }
      },
      "description": "One per item; nulls for an item with no page image"
    },
    "detector": {
      "type": "object",
      "description": "What the open-vocabulary detector did for the whole job",
      "additionalProperties": false,
      "required": [
        "configured",
        "url_host",
        "min_score",
        "timeout_seconds",
        "max_labels_per_call",
        "model",
        "device",
        "calls",
        "labels",
        "detections",
        "elapsed_ms",
        "errors",
        "used"
      ],
      "properties": {
        "configured": {"type": "boolean"},
        "url_host": {"type": ["string", "null"]},
        "min_score": {"type": "number"},
        "timeout_seconds": {"type": "number"},
        "max_labels_per_call": {"type": "integer"},
        "model": {"type": ["string", "null"]},
        "device": {"type": ["string", "null"]},
        "calls": {"type": "integer", "minimum": 0},
        "labels": {"type": "integer", "minimum": 0},
        "detections": {"type": "integer", "minimum": 0},
        "elapsed_ms": {"type": "number", "minimum": 0},
        "errors": {
          "type": "array",
          "items": {"type": "string"}
        },
        "used": {"type": "boolean"}
      }
    },
    "artifacts": {
      "anyOf": [
        {"type": "null"},
        {"$ref": "#/$defs/job_artifacts"}
      ]
    },
    "references": {
      "anyOf": [
        {"type": "null"},
        {"$ref": "#/$defs/references_summary"}
      ]
    },
    "request": {
      "type": "object",
      "additionalProperties": false,
      "required": ["criteria", "model"],
      "properties": {
        "criteria": {
          "type": "array",
          "items": {"$ref": "#/$defs/criterion_input"},
          "description": "The criteria exactly as validated"
        },
        "model": {"type": "string", "description": "The job's model, resolved"}
      }
    },
    "usage": {"$ref": "#/$defs/job_usage_block"}
  }
}
```

### <a id="def-box_attempt"></a>`box_attempt`

```json
{
  "type": "object",
  "description": "One box-loop attempt (`llm.boxes.BoxAttempt.as_dict`): keys that never applied are left out; mode, the readouts, their errors, verify_calibration and marks_tokens only on an options.boxes.mode 'fast' attempt (which has no verify_reason)",
  "additionalProperties": false,
  "required": ["attempt", "bbox_grid", "bbox_px", "valid", "accepted"],
  "properties": {
    "item": {
      "type": "integer",
      "description": "The unit's item: present exactly when the record merges several items or documents"
    },
    "attempt": {"type": "integer", "minimum": 1},
    "bbox_grid": {
      "anyOf": [
        {"type": "null"},
        {
          "type": "array",
          "items": {"type": "number"},
          "minItems": 4,
          "maxItems": 4
        }
      ]
    },
    "bbox_px": {
      "anyOf": [
        {"type": "null"},
        {
          "type": "array",
          "items": {"type": "number"},
          "minItems": 4,
          "maxItems": 4
        }
      ]
    },
    "valid": {"type": "boolean"},
    "accepted": {"type": "boolean"},
    "mode": {
      "const": "fast",
      "description": "The attempt ran under options.boxes.mode 'fast' (`llm.boxes.locate_criterion`); absent on a reasoned attempt"
    },
    "reject": {"type": "string", "description": "Why the box was rejected (the retry's feedback)"},
    "verify_score": {"type": "integer"},
    "verify_reason": {"type": "string"},
    "verify_readout": {
      "type": "object",
      "description": "A fast verify's one-digit readout, keyed by score (digit + 1) (`llm.boxes._readout_record`): the readout's own probabilities keyed by score / label, every key present, rounded as detail.confidence rounds them; its coverage and unseen bound (the raw readout, before any calibration); `calibrated` on an entry with fast.calibration.verify. Only under options.boxes.mode 'fast', when the readout was read or refused with a readout",
      "additionalProperties": false,
      "required": ["distribution", "coverage", "unseen_bound"],
      "properties": {
        "distribution": {
          "type": "object",
          "additionalProperties": false,
          "required": ["1", "2", "3", "4", "5", "6", "7", "8", "9", "10"],
          "properties": {
            "1": {"type": "number", "minimum": 0, "maximum": 1},
            "2": {"type": "number", "minimum": 0, "maximum": 1},
            "3": {"type": "number", "minimum": 0, "maximum": 1},
            "4": {"type": "number", "minimum": 0, "maximum": 1},
            "5": {"type": "number", "minimum": 0, "maximum": 1},
            "6": {"type": "number", "minimum": 0, "maximum": 1},
            "7": {"type": "number", "minimum": 0, "maximum": 1},
            "8": {"type": "number", "minimum": 0, "maximum": 1},
            "9": {"type": "number", "minimum": 0, "maximum": 1},
            "10": {"type": "number", "minimum": 0, "maximum": 1}
          }
        },
        "coverage": {"type": "number", "minimum": 0, "maximum": 1},
        "unseen_bound": {"type": "number", "minimum": 0, "maximum": 1},
        "calibrated": {
          "type": "boolean",
          "description": "Only on an entry with models.yaml fast.calibration.verify: whether that temperature rated this readout before the band rule (false when the readout was refused or held no mass); the distribution is always the RAW one"
        }
      }
    },
    "verify_calibration": {
      "const": "unguided",
      "description": "Only under options.boxes.mode 'fast', when the verify readout was GUIDED (shown reference crops — options.reference.boxes.verify) AND the entry's models.yaml fast.calibration.verify, fitted on UNGUIDED readouts, rated it (`llm.boxes._verify_fast`; decision A's mark, as detail.reference.calibration): confidence.wording.REFERENCE_CALIBRATION_UNGUIDED. Absent for an unguided readout, on an entry without the leaf, and for a refused or massless readout; the partial readout is never calibrated"
    },
    "verify_error": {
      "type": "string",
      "description": "Why a fast verify readout could not be read (`llm.boxes._verify_fast`), in the service's words, never the model's: the refusal's service_summary (its summary without the token the model wrote), config.BOX_READOUT_NO_MASS (no probability on the digits), or the call error's message; the attempt is rejected as unreadable"
    },
    "verify_partial": {"type": "boolean"},
    "verify_partial_readout": {
      "type": "object",
      "description": "A fast verify_partial yes / no readout of the same crop, keyed by label (`llm.boxes._readout_record`): the readout's own probabilities keyed by score / label, every key present, rounded as detail.confidence rounds them; its coverage and unseen bound. Only under options.boxes.mode 'fast', when the readout was read or refused with a readout",
      "additionalProperties": false,
      "required": ["distribution", "coverage", "unseen_bound"],
      "properties": {
        "distribution": {
          "type": "object",
          "additionalProperties": false,
          "required": ["yes", "no"],
          "properties": {
            "yes": {"type": "number", "minimum": 0, "maximum": 1},
            "no": {"type": "number", "minimum": 0, "maximum": 1}
          }
        },
        "coverage": {"type": "number", "minimum": 0, "maximum": 1},
        "unseen_bound": {"type": "number", "minimum": 0, "maximum": 1}
      }
    },
    "verify_partial_error": {
      "type": "string",
      "description": "Why a fast verify_partial readout could not be read (`llm.boxes._verify_partial_fast`), in the service's words as verify_error; verify_partial is then absent"
    },
    "detector_iou": {"type": "number"},
    "coarse_bbox_grid": {
      "type": "array",
      "items": {"type": "number"}
    },
    "refine_window_grid": {
      "anyOf": [
        {"type": "null"},
        {
          "type": "array",
          "items": {"type": "number"}
        }
      ]
    },
    "refined": {"type": "boolean"},
    "refine_reject": {"type": "string"},
    "refine_mode": {"enum": ["marks", "grid"]},
    "marks_shown": {"type": "integer"},
    "marks_lines": {"enum": ["native", "ocr", "window"]},
    "marks": {
      "type": "array",
      "items": {"type": "integer"}
    },
    "marks_tokens": {
      "type": "array",
      "description": "A fast marks answer as written (`common.logprobs.written_tokens`, via `inference.reading.call_written`): each generated token and its probability, in order, the end token included where the server lists it; the model's own words",
      "items": {
        "type": "object",
        "additionalProperties": false,
        "required": ["token", "p"],
        "properties": {
          "token": {"type": "string"},
          "p": {"type": "number", "minimum": 0, "maximum": 1}
        }
      }
    },
    "marks_fallback": {"type": "string"}
  }
}
```

### <a id="def-breakdown"></a>`breakdown`

```json
{
  "type": "object",
  "additionalProperties": false,
  "required": [
    "formula",
    "total_weight",
    "weighted_sum",
    "final_score",
    "partial",
    "excluded",
    "per_criterion"
  ],
  "properties": {
    "formula": {"const": "sum(normalised * weight) / total_weight"},
    "total_weight": {"type": "number"},
    "weighted_sum": {"type": "number", "description": "The sum of the normalised contributions"},
    "final_score": {
      "type": "number",
      "minimum": 1,
      "maximum": 10,
      "description": "The weighted mean, unrounded (= overall_score when complete)"
    },
    "partial": {
      "type": "boolean",
      "description": "Some scored criterion errored: this is the score of what succeeded"
    },
    "excluded": {
      "type": "object",
      "additionalProperties": {"type": "string"},
      "description": "Criterion name → why it was left out"
    },
    "per_criterion": {
      "type": "object",
      "additionalProperties": {
        "type": "object",
        "additionalProperties": false,
        "required": ["score", "normalised", "weight", "contribution"],
        "properties": {
          "score": {"type": "number", "description": "The criterion's score"},
          "normalised": {
            "type": "number",
            "minimum": 1,
            "maximum": 10,
            "description": "Its score mapped from its own rating pass block onto the default bands (the score itself at the default block, and for a hits or label answer)"
          },
          "weight": {"type": "number"},
          "contribution": {"type": "number", "description": "normalised × weight"}
        }
      }
    }
  }
}
```

### <a id="def-classifier_job"></a>`classifier_job`

```json
{
  "description": "One job: the shared `common.jobs` `JobBase` with the classifier's metadata and result",
  "allOf": [
    {"$ref": "#/$defs/job_base"}
  ],
  "properties": {
    "job_id": {"$ref": "#/$defs/job_id"},
    "phase": {
      "enum": ["staging", "pending", "processing", "completed", "failed", "cancelled"],
      "description": "`staging` (being written) → `pending` (queued) → `processing` → `completed` | `failed` | `cancelled`"
    },
    "metadata": {"$ref": "#/$defs/job_metadata"},
    "result": {
      "oneOf": [
        {"type": "null"},
        {"$ref": "#/$defs/assess_result"},
        {"$ref": "#/$defs/reference_result"}
      ],
      "description": "Set when the job completed: the assessment (an assess job) or the reference it built"
    },
    "error": {"type": ["string", "null"], "description": "Why a failed job failed"}
  }
}
```

### <a id="def-classifier_jobs"></a>`classifier_jobs`

```json
{
  "description": "The 20 most recently updated jobs, finished ones included (PostgresRegistry.list_all)",
  "allOf": [
    {"$ref": "#/$defs/jobs_list_response"}
  ],
  "properties": {
    "jobs": {
      "items": {"$ref": "#/$defs/classifier_job"}
    },
    "max_concurrent": {"type": "null", "description": "The registry tracks no ceiling"},
    "available": {"type": "null"}
  },
  "required": ["max_concurrent", "available"]
}
```

### <a id="def-criterion_artifacts"></a>`criterion_artifacts`

```json
{
  "type": "object",
  "description": "Per-criterion links; null when there is neither geometry nor text",
  "additionalProperties": false,
  "required": [],
  "properties": {
    "slug": {"type": "string", "description": "The criterion's file-name slug"},
    "regions_url": {"type": "string", "description": "regions.json scoped to the criterion"},
    "items": {
      "type": "array",
      "items": {
        "type": "object",
        "additionalProperties": false,
        "required": ["item", "count", "layers", "attempts"],
        "properties": {
          "item": {"type": "integer"},
          "count": {"type": "integer", "minimum": 0},
          "layers": {"$ref": "#/$defs/layer_links"},
          "attempts": {
            "type": "array",
            "items": {
              "type": "object",
              "additionalProperties": false,
              "required": ["attempt", "accepted"],
              "properties": {
                "attempt": {"type": "integer"},
                "accepted": {"type": "boolean"},
                "svg": {"type": "string"},
                "png": {"type": "string"},
                "preview": {"type": "string"}
              }
            },
            "description": "One per enforcement-loop attempt with a drawable box on the item"
          }
        }
      },
      "description": "Per item it found something on"
    },
    "text": {
      "type": "array",
      "items": {"$ref": "#/$defs/text_link"},
      "description": "One link per text layer its units read"
    }
  }
}
```

### <a id="def-criterion_entry"></a>`criterion_entry`

```json
{
  "type": "object",
  "description": "One criterion: the same keys for every type and status (§ Result shape)",
  "additionalProperties": false,
  "required": [
    "status",
    "type",
    "key",
    "method",
    "scored",
    "score",
    "verdict",
    "confidence",
    "reason",
    "detail",
    "regions",
    "regions_truncated",
    "artifacts",
    "localization",
    "options_used",
    "error",
    "complete",
    "aggregate_used",
    "items"
  ],
  "properties": {
    "status": {
      "enum": ["ok", "error", "skipped"],
      "description": "`ok` when at least one unit answered, `error` when none did and one errored, `skipped` when every unit was skipped"
    },
    "type": {"enum": ["llm", "text", "detector", "cv"]},
    "key": {"type": ["string", "null"], "description": "The criterion's `key` as sent (stripped)"},
    "method": {
      "anyOf": [
        {"type": "null"},
        {
          "enum": ["llm", "text", "detector", "cv"],
          "description": "The path that answered (a cv fallback's); null when skipped by a dependency"
        }
      ]
    },
    "scored": {
      "type": "boolean",
      "description": "The criterion's `score` flag: whether it counts toward the overall weighted score and verdict — nothing else (a `score: false` criterion is judged and reported in full)"
    },
    "score": {
      "type": ["number", "null"],
      "minimum": 1,
      "maximum": 10,
      "description": "1-10; a mean's is unrounded"
    },
    "verdict": {
      "anyOf": [
        {"type": "null"},
        {"enum": ["PASS", "MARGINAL", "FAIL"]}
      ]
    },
    "confidence": {"type": ["integer", "null"], "minimum": 0, "maximum": 100},
    "reason": {"type": "string"},
    "detail": {
      "description": "Structured diagnostics: its method's declared shape (GET /criterion-types `result`), or null"
    },
    "regions": {
      "type": "array",
      "items": {"$ref": "#/$defs/region"},
      "description": "The union over every item, capped at CLASSIFIER_INLINE_REGIONS_MAX"
    },
    "regions_truncated": {"type": "boolean"},
    "artifacts": {
      "anyOf": [
        {"type": "null"},
        {"$ref": "#/$defs/criterion_artifacts"}
      ]
    },
    "localization": {
      "anyOf": [
        {"type": "null"},
        {"$ref": "#/$defs/localization"}
      ]
    },
    "options_used": {"$ref": "#/$defs/options_used"},
    "error": {"type": ["string", "null"]},
    "complete": {"type": "boolean", "description": "false when any of its units errored"},
    "aggregate_used": {
      "type": "object",
      "description": "The rules applied; `pages: null` plus a `note` for a document-scope text criterion",
      "additionalProperties": false,
      "required": ["pages", "documents"],
      "properties": {
        "pages": {"type": ["string", "null"]},
        "documents": {"type": "string"},
        "note": {"type": "string"}
      }
    },
    "items": {
      "type": "array",
      "items": {"$ref": "#/$defs/unit_entry"},
      "description": "One entry per unit"
    }
  },
  "allOf": [
    {
      "if": {
        "properties": {
          "method": {"const": "llm"}
        },
        "required": ["method"]
      },
      "then": {
        "properties": {
          "detail": {"$ref": "#/$defs/llm_detail"},
          "items": {
            "items": {
              "properties": {
                "detail": {
                  "$ref": "#/$defs/llm_whole_detail",
                  "description": "A unit's own detail: the full shape, never an `aggregate` block",
                  "properties": {"aggregate": false}
                }
              }
            }
          }
        },
        "allOf": [
          {
            "if": {"$ref": "#/$defs/whole_detail_entry"},
            "then": {
              "properties": {
                "detail": {"$ref": "#/$defs/llm_whole_detail"}
              }
            }
          },
          {"$ref": "#/$defs/llm_answer_entry"}
        ]
      }
    },
    {
      "if": {
        "properties": {
          "method": {"const": "text"}
        },
        "required": ["method"]
      },
      "then": {
        "properties": {
          "detail": {"$ref": "#/$defs/text_detail"},
          "items": {
            "items": {
              "properties": {
                "detail": {
                  "$ref": "#/$defs/text_whole_detail",
                  "description": "A unit's own detail: the full shape, never an `aggregate` block",
                  "properties": {"aggregate": false}
                }
              }
            }
          }
        },
        "allOf": [
          {
            "if": {"$ref": "#/$defs/whole_detail_entry"},
            "then": {
              "properties": {
                "detail": {"$ref": "#/$defs/text_whole_detail"}
              }
            }
          },
          {"$ref": "#/$defs/text_unit_entry"}
        ]
      }
    },
    {
      "if": {
        "properties": {
          "method": {"const": "detector"}
        },
        "required": ["method"]
      },
      "then": {
        "properties": {
          "detail": {"$ref": "#/$defs/detector_detail"},
          "items": {
            "items": {
              "properties": {
                "detail": {
                  "$ref": "#/$defs/detector_whole_detail",
                  "description": "A unit's own detail: the full shape, never an `aggregate` block",
                  "properties": {"aggregate": false}
                }
              }
            }
          }
        },
        "allOf": [
          {
            "if": {"$ref": "#/$defs/whole_detail_entry"},
            "then": {
              "properties": {
                "detail": {"$ref": "#/$defs/detector_whole_detail"}
              }
            }
          },
          {"$ref": "#/$defs/no_sum_entry"}
        ]
      }
    },
    {
      "if": {
        "properties": {
          "method": {"const": "cv"}
        },
        "required": ["method"]
      },
      "then": {
        "properties": {
          "detail": {"$ref": "#/$defs/cv_detail"},
          "items": {
            "items": {
              "properties": {
                "detail": {
                  "$ref": "#/$defs/cv_whole_detail",
                  "description": "A unit's own detail: the full shape, never an `aggregate` block",
                  "properties": {"aggregate": false}
                }
              }
            }
          }
        },
        "allOf": [
          {
            "if": {"$ref": "#/$defs/whole_detail_entry"},
            "then": {
              "properties": {
                "detail": {"$ref": "#/$defs/cv_whole_detail"}
              }
            }
          },
          {"$ref": "#/$defs/no_sum_entry"}
        ]
      }
    },
    {
      "if": {
        "properties": {
          "method": {"type": "null"}
        },
        "required": ["method"]
      },
      "then": {
        "properties": {
          "detail": {"type": "null"}
        }
      }
    },
    {
      "if": {"$ref": "#/$defs/judged_mean_entry"},
      "then": {
        "properties": {
          "detail": {
            "properties": {
              "aggregate": {
                "properties": {
                  "from": {"type": "null"}
                }
              }
            }
          }
        }
      }
    },
    {"$ref": "#/$defs/unit_type_entry"},
    {
      "description": "An answer with a verdict (every one but `no_verdict_entry`) reports its score and verdict on the entry and on every ok item, whatever `scored` says",
      "if": {
        "required": ["status"],
        "properties": {
          "status": {"const": "ok"}
        },
        "not": {"$ref": "#/$defs/no_verdict_entry"}
      },
      "then": {
        "properties": {
          "score": {"type": "number"},
          "verdict": {"enum": ["PASS", "MARGINAL", "FAIL"]},
          "items": {
            "items": {
              "if": {
                "required": ["status"],
                "properties": {
                  "status": {"const": "ok"}
                }
              },
              "then": {
                "properties": {
                  "score": {"type": "number"},
                  "verdict": {"enum": ["PASS", "MARGINAL", "FAIL"]}
                }
              }
            }
          }
        }
      }
    },
    {
      "description": "An answer without a verdict (`no_verdict_entry`) reports no score or verdict",
      "if": {"$ref": "#/$defs/no_verdict_entry"},
      "then": {
        "properties": {
          "score": {"type": "null"},
          "verdict": {"type": "null"},
          "items": {
            "items": {
              "properties": {
                "score": {"type": "null"},
                "verdict": {"type": "null"}
              }
            }
          }
        }
      }
    }
  ]
}
```

### <a id="def-criterion_input"></a>`criterion_input`

```json
{
  "$comment": "generated from api.schemas.CriterionInput — do not edit",
  "additionalProperties": false,
  "description": "One criterion: shared fields at the top, type-specific ones in options.\n\n``options`` arrives as a plain object and is replaced, during validation,\nby the options model for ``type`` — so every consumer reads\n``c.options.hint`` on an ``llm`` criterion and never a dict.",
  "properties": {
    "name": {
      "description": "The criterion to evaluate; unique within the request.",
      "maxLength": 200,
      "minLength": 1,
      "type": "string"
    },
    "key": {
      "anyOf": [
        {"maxLength": 200, "minLength": 1, "type": "string"},
        {"type": "null"}
      ],
      "default": null,
      "description": "Optional label used ONLY to find reference examples: the criterion is guided by the reference criteria with the same key (case-insensitive), whatever either is named, and never falls back to its name. options.reference.criterion wins over it. Never shown to the model; results, depends_on and prompts stay on `name`. May repeat in a request; unique within one reference."
    },
    "type": {
      "default": "llm",
      "description": "'llm': the vision model scores it (one call per criterion). 'text': deterministic search of the text layer. 'cv': a registered OpenCV detector by name (GET /cv-detectors), with options.fallback when none matches. 'detector': the open-vocabulary detector service, using the name as its text prompt.",
      "enum": ["llm", "text", "cv", "detector"],
      "type": "string"
    },
    "weight": {
      "default": 1.0,
      "description": "Relative weight in the overall score. Default 1.",
      "exclusiveMinimum": 0.0,
      "type": "number"
    },
    "depends_on": {
      "anyOf": [
        {"type": "string"},
        {"type": "null"}
      ],
      "default": null,
      "description": "Name of another criterion that must PASS first — one with its own verdict (score: false is fine; a choice / levels without pass.labels has none). Until it does, this criterion is not evaluated at all; if it does not, this one is SKIPPED (no model call spent). Chains propagate."
    },
    "score": {
      "default": true,
      "description": "Whether the criterion counts toward the overall weighted score and verdict (default true). false leaves it out of the overall and changes nothing else: it is evaluated, judged and reported exactly as with true — its score, verdict, confidence, detail.unit, any detail.answer and regions. Required (false) by a label choice / levels without pass.labels, which has no verdict to count.",
      "type": "boolean"
    },
    "options": {"default": null, "description": "Type-specific options; see GET /criterion-types."}
  },
  "required": ["name"],
  "type": "object"
}
```

### <a id="def-cv_detail"></a>`cv_detail`

```json
{
  "$comment": "generated from analysis.result_specs.specs()['cv'] — do not edit",
  "description": "The `detail` of a criterion answered by `cv`, or null, in the shape its own keys show: with an `aggregate` block and without `measurements` (which only a whole detail carries), the stable-keys shape (`detail_cv_mean`); otherwise the full shape (`cv_whole_detail`, null included)",
  "if": {
    "required": ["aggregate"],
    "not": {
      "anyOf": [
        {"required": ["measurements"]}
      ]
    }
  },
  "then": {
    "$ref": "#/$defs/detail_cv_mean",
    "properties": {
      "aggregate": {"$ref": "#/$defs/mean_detail_aggregate"}
    },
    "allOf": [
      {"$ref": "#/$defs/cv_measurements"}
    ]
  },
  "else": {"$ref": "#/$defs/cv_whole_detail"}
}
```

### <a id="def-cv_measurements"></a>`cv_measurements`

```json
{
  "$comment": "generated from opencv.registry.REGISTRY — do not edit",
  "description": "A cv `detail`'s `measurements` are its own detector's (GET /cv-detectors).",
  "properties": {
    "detector": {
      "enum": [
        "check_blur",
        "check_exposure",
        "detect_faces",
        "detect_sky",
        "detect_text",
        "detect_vegetation",
        "detect_water"
      ]
    }
  },
  "allOf": [
    {
      "if": {
        "properties": {
          "detector": {"const": "check_blur"}
        },
        "required": ["detector"]
      },
      "then": {
        "properties": {
          "measurements": {"$ref": "#/$defs/measurements_check_blur"}
        }
      }
    },
    {
      "if": {
        "properties": {
          "detector": {"const": "check_exposure"}
        },
        "required": ["detector"]
      },
      "then": {
        "properties": {
          "measurements": {"$ref": "#/$defs/measurements_check_exposure"}
        }
      }
    },
    {
      "if": {
        "properties": {
          "detector": {"const": "detect_faces"}
        },
        "required": ["detector"]
      },
      "then": {
        "properties": {
          "measurements": {"$ref": "#/$defs/measurements_detect_faces"}
        }
      }
    },
    {
      "if": {
        "properties": {
          "detector": {"const": "detect_sky"}
        },
        "required": ["detector"]
      },
      "then": {
        "properties": {
          "measurements": {"$ref": "#/$defs/measurements_detect_sky"}
        }
      }
    },
    {
      "if": {
        "properties": {
          "detector": {"const": "detect_text"}
        },
        "required": ["detector"]
      },
      "then": {
        "properties": {
          "measurements": {"$ref": "#/$defs/measurements_detect_text"}
        }
      }
    },
    {
      "if": {
        "properties": {
          "detector": {"const": "detect_vegetation"}
        },
        "required": ["detector"]
      },
      "then": {
        "properties": {
          "measurements": {"$ref": "#/$defs/measurements_detect_vegetation"}
        }
      }
    },
    {
      "if": {
        "properties": {
          "detector": {"const": "detect_water"}
        },
        "required": ["detector"]
      },
      "then": {
        "properties": {
          "measurements": {"$ref": "#/$defs/measurements_detect_water"}
        }
      }
    }
  ]
}
```

### <a id="def-cv_whole_detail"></a>`cv_whole_detail`

```json
{
  "$comment": "generated from analysis.result_specs.specs()['cv'] — do not edit",
  "description": "The `detail` of a criterion answered by `cv`, in the full shape (`detail_cv`) -- a unit's own, a member's kept whole by an aggregate (any / worst / all; `mean` too for a label without a verdict) -- or null (skipped, errored)",
  "anyOf": [
    {"type": "null"},
    {
      "$ref": "#/$defs/detail_cv",
      "properties": {
        "aggregate": {"$ref": "#/$defs/whole_detail_aggregate"}
      },
      "allOf": [
        {"$ref": "#/$defs/cv_measurements"}
      ]
    }
  ]
}
```

### <a id="def-detail_cv"></a>`detail_cv`

```json
{
  "$comment": "generated from analysis.result_specs.specs()['cv'] — do not edit",
  "type": "object",
  "description": "`detail` of a `cv` criterion",
  "additionalProperties": false,
  "required": [
    "metric",
    "value",
    "detector",
    "measurements",
    "thresholds",
    "parameters",
    "image",
    "unit"
  ],
  "properties": {
    "metric": {"type": "string", "description": "Name of the headline number"},
    "value": {
      "type": "number",
      "description": "The headline number: under a `mean` of a rating, the mean of the members' values; under a hits `mean` / `sum`, the combined count; under any / worst / all, the chosen member's"
    },
    "detector": {"type": "string", "description": "The OpenCV function that ran"},
    "measurements": {
      "type": "object",
      "description": "Everything the detector counted — its keys: GET /cv-detectors",
      "additionalProperties": true
    },
    "thresholds": {
      "type": "object",
      "description": "The lines that decide the verdict",
      "additionalProperties": true
    },
    "parameters": {
      "type": "object",
      "description": "Config values it measured with",
      "additionalProperties": true
    },
    "state": {
      "type": "string",
      "description": "A categorical outcome — its values: GET /cv-detectors (present only when the detector declares states)"
    },
    "image": {
      "type": "object",
      "description": "The working-image frame the *_px measurements are in",
      "additionalProperties": true
    },
    "unit": {
      "$ref": "#/$defs/unit_detail",
      "description": "The unit the verdict was judged from — `{type, kind?, point, censored?, distribution?, bands?, rule?}` (`$defs.unit_detail`; GET /answer-types `result.unit`). A unit: its point, its own distribution and P(each verdict) under the criterion's pass block (a guided `mean`'s pool of its calls is one answer's unit). An aggregate level: its rule and that rule's result — a rating / hits point (a label level also the distribution and P(pass) its rule read: the kept member's own, or the mixture); every member's unit is in `aggregate.units`. `score: false` changes none of it."
    },
    "aggregate": {
      "type": "object",
      "description": "How several members were combined — see `aggregate_detail` (present only when the criterion ran on more than one item or document)",
      "additionalProperties": true
    }
  }
}
```

### <a id="def-detail_cv_mean"></a>`detail_cv_mean`

```json
{
  "$comment": "generated from analysis.result_specs.specs()['cv'], the stable keys a `mean` keeps — do not edit",
  "type": "object",
  "description": "`detail` of a `cv` criterion aggregated by a judged `mean` (and kept whole by a documents-level any / worst / all that chose a document whose pages it aggregated): only the stable keys, the rebuilt keys (from every member), `metric`, `value` (the members' mean) and `aggregate`",
  "additionalProperties": false,
  "required": [
    "metric",
    "value",
    "detector",
    "thresholds",
    "parameters",
    "image",
    "unit",
    "aggregate"
  ],
  "properties": {
    "metric": {"type": "string", "description": "Name of the headline number"},
    "value": {
      "type": "number",
      "description": "The headline number: under a `mean` of a rating, the mean of the members' values; under a hits `mean` / `sum`, the combined count; under any / worst / all, the chosen member's"
    },
    "detector": {"type": "string", "description": "The OpenCV function that ran"},
    "thresholds": {
      "type": "object",
      "description": "The lines that decide the verdict",
      "additionalProperties": true
    },
    "parameters": {
      "type": "object",
      "description": "Config values it measured with",
      "additionalProperties": true
    },
    "image": {
      "type": "object",
      "description": "The working-image frame the *_px measurements are in",
      "additionalProperties": true
    },
    "unit": {
      "$ref": "#/$defs/unit_detail",
      "description": "The unit the verdict was judged from — `{type, kind?, point, censored?, distribution?, bands?, rule?}` (`$defs.unit_detail`; GET /answer-types `result.unit`). A unit: its point, its own distribution and P(each verdict) under the criterion's pass block (a guided `mean`'s pool of its calls is one answer's unit). An aggregate level: its rule and that rule's result — a rating / hits point (a label level also the distribution and P(pass) its rule read: the kept member's own, or the mixture); every member's unit is in `aggregate.units`. `score: false` changes none of it."
    },
    "aggregate": {
      "type": "object",
      "description": "How several members were combined — see `aggregate_detail`",
      "additionalProperties": true
    }
  }
}
```

### <a id="def-detail_detector"></a>`detail_detector`

```json
{
  "$comment": "generated from analysis.result_specs.specs()['detector'] — do not edit",
  "type": "object",
  "description": "`detail` of a `detector` criterion",
  "additionalProperties": false,
  "required": ["metric", "value", "detector_matches", "best_score", "min_score", "unit"],
  "properties": {
    "metric": {"type": "string", "description": "Name of the headline number"},
    "value": {
      "type": "number",
      "description": "The headline number: under a `mean` of a rating, the mean of the members' values; under a hits `mean` / `sum`, the combined count; under any / worst / all, the chosen member's"
    },
    "detector_matches": {"type": "integer", "description": "Boxes found at or above min_score"},
    "best_score": {"type": "number", "description": "The best box's confidence, 0-1; 0 when none"},
    "min_score": {"type": "number", "description": "The confidence floor used"},
    "unit": {
      "$ref": "#/$defs/unit_detail",
      "description": "The unit the verdict was judged from — `{type, kind?, point, censored?, distribution?, bands?, rule?}` (`$defs.unit_detail`; GET /answer-types `result.unit`). A unit: its point, its own distribution and P(each verdict) under the criterion's pass block (a guided `mean`'s pool of its calls is one answer's unit). An aggregate level: its rule and that rule's result — a rating / hits point (a label level also the distribution and P(pass) its rule read: the kept member's own, or the mixture); every member's unit is in `aggregate.units`. `score: false` changes none of it."
    },
    "aggregate": {
      "type": "object",
      "description": "How several members were combined — see `aggregate_detail` (present only when the criterion ran on more than one item or document)",
      "additionalProperties": true
    }
  }
}
```

### <a id="def-detail_detector_mean"></a>`detail_detector_mean`

```json
{
  "$comment": "generated from analysis.result_specs.specs()['detector'], the stable keys a `mean` keeps — do not edit",
  "type": "object",
  "description": "`detail` of a `detector` criterion aggregated by a judged `mean` (and kept whole by a documents-level any / worst / all that chose a document whose pages it aggregated): only the stable keys, the rebuilt keys (from every member), `metric`, `value` (the members' mean) and `aggregate`",
  "additionalProperties": false,
  "required": ["metric", "value", "min_score", "unit", "aggregate"],
  "properties": {
    "metric": {"type": "string", "description": "Name of the headline number"},
    "value": {
      "type": "number",
      "description": "The headline number: under a `mean` of a rating, the mean of the members' values; under a hits `mean` / `sum`, the combined count; under any / worst / all, the chosen member's"
    },
    "min_score": {"type": "number", "description": "The confidence floor used"},
    "unit": {
      "$ref": "#/$defs/unit_detail",
      "description": "The unit the verdict was judged from — `{type, kind?, point, censored?, distribution?, bands?, rule?}` (`$defs.unit_detail`; GET /answer-types `result.unit`). A unit: its point, its own distribution and P(each verdict) under the criterion's pass block (a guided `mean`'s pool of its calls is one answer's unit). An aggregate level: its rule and that rule's result — a rating / hits point (a label level also the distribution and P(pass) its rule read: the kept member's own, or the mixture); every member's unit is in `aggregate.units`. `score: false` changes none of it."
    },
    "aggregate": {
      "type": "object",
      "description": "How several members were combined — see `aggregate_detail`",
      "additionalProperties": true
    }
  }
}
```

### <a id="def-detail_llm"></a>`detail_llm`

```json
{
  "$comment": "generated from analysis.result_specs.specs()['llm'] — do not edit",
  "type": "object",
  "description": "`detail` of a `llm` criterion",
  "additionalProperties": false,
  "required": ["metric", "value", "model", "image_sent", "text_sent", "unit"],
  "properties": {
    "metric": {"type": "string", "description": "Name of the headline number"},
    "value": {
      "type": ["number", "null"],
      "description": "The model's score, 1-10; under a rating `mean` the members' mean, unrounded; a hits, label or value answer (options.answer): 10 PASS / 1 FAIL — under a `mean` / `sum` aggregate too, where it is the aggregate's score (never a mean of the members' 10s and 1s); null for a label choice / levels without pass.labels, which has no verdict"
    },
    "hint": {
      "type": "string",
      "description": "The rubric the model was asked to use (present only when the answer is the 1-10 rating (options.answer unset or rating))"
    },
    "model": {
      "type": "string",
      "description": "The registry id of the model that answered (GET /models): options.model, else the request's model, else the registry default — under options.mode 'adaptive', the escalation model's id when it escalated (detail.escalation); under a `mean` aggregate, the first member's (adaptive members may differ — each unit's is in items[])"
    },
    "image_sent": {
      "type": "boolean",
      "description": "Whether the page image was attached to the call that answered (never, for a text-only model); under a `mean` aggregate, the first member's (each unit's is in items[])"
    },
    "text_sent": {
      "type": "object",
      "description": "The text attached to the call that answered: `{chars, truncated, budget, source}` (budget: that model's text_char_budget)",
      "additionalProperties": true
    },
    "confidence": {
      "type": "object",
      "description": "How sure the model was, measured per models.yaml `confidence.method` (confidence.assessment.assess; a fast readout's block: llm.confidence.rate_readout): `{method, source: logprobs | sampling | stated | readout, headline: stated | calibrated | readout, stated, stated_defaulted, calibrated, verdict_probability, band: {PASS, MARGINAL, FAIL}, distribution: {\"1\"..\"10\"}, expected_score, entropy_bits, certainty, coverage, unresolved: [{values, mass}], samples: null | {asked, answered, agreement, stated_mean}, note}` — the distribution keys are null when source is `stated`; under options.mode 'fast' method and source are `readout` (the one-token readout's digit probabilities, score = digit + 1), `stated` is null, headline is `readout` (or `calibrated` after the entry's fast.calibration.rating), and the block adds `unseen_bound` (an estimate of what the digits missing from the top-k hold); under options.mode 'adaptive' it is the readout's block when the readout stood and the escalation model's measured block when it escalated (present only when the answer is the 1-10 rating (options.answer unset or rating))",
      "additionalProperties": true
    },
    "answer": {
      "$ref": "#/$defs/answer_detail",
      "description": "A hits, label or value answer (options.answer {type: hits}, {type: label, kind: yesno / choice / levels} or {type: value, format}) — what the model answered, in place of `hint` and `confidence`: hits `{type, count, censored, confidence, source, calibrated, coverage, unseen_bound, unresolved_mass, readout, calls, tokens, stated_defaulted}`, label `{type, kind, label, index, confidence, source, calibrated, coverage, unseen_bound, readout, tokens, stated_defaulted}` plus, on a debiased readout (options.answer.debias), `orders` — each of its two readouts' own data, raw —, value `{type, format, value, written, found, confidence, source, written_tokens, stated_defaulted}` (`$defs.answer_detail`, the union on `type`; GET /answer-types `result.answer`). A label's distribution and P(pass) are detail.unit's. A readout's (fast, or adaptive when it stood) or a stated answer's (reasoned, or adaptive when it escalated — `source` says which). Rebuilt at every aggregate level by its rule: any / worst / all keep the chosen member's whole (its own confidence; a value's the first member that found it / that did not); a hits mean / sum takes the level's count and the members' lowest confidence, a label mean the mixture's label and confidence. A reference-guided mean (detail.reference) pools its calls as ONE answer judged as one is: readouts their averaged distribution, reasoned calls each one's confidence as support for its own side (present only when options.answer is hits, label or value)"
    },
    "mode": {
      "type": "string",
      "description": "How the model answered: `reasoned` | `fast` — the criterion's options.mode as sent; under 'adaptive', `fast` when the readout stood and `reasoned` when it escalated; under a `mean` aggregate, the first member's (adaptive members may differ — each unit's is in items[], and detail.escalations counts them) (present only when options.mode was sent)"
    },
    "escalation": {
      "type": "object",
      "description": "What the adaptive mode did: `{escalated, model, threshold, signal, why, error, fast}` — `model` the escalation model's id (CLASSIFIER_ESCALATION_MODEL), `threshold` the 0-100 confidence it escalates under (options.escalate_below, else the model's fast.escalate_below.<answer type>[.<label kind>]), `signal` the readout's confidence (null when the readout was incomplete / capped; a label without a verdict — a choice / levels without pass.labels — its label's own probability), `why` null | 'confidence 62 < 80' | the readout's 'readout incomplete: …' / 'probability cap reached: …', `error` null or why the escalation failed (the readout's answer then stands, escalated false), `fast` null or — only when it escalated — the readout it replaced: `{model, score, verdict, confidence, label, count, coverage}` (score / verdict / confidence null when the readout was incomplete, and score / verdict for a label without a verdict; `label` a label answer's label, `count` a hits answer's count, null otherwise; a value answer's adds `value`, the value it read — null when not found or unreadable) (present only when options.mode was 'adaptive')",
      "additionalProperties": true
    },
    "escalations": {
      "type": "object",
      "description": "What the adaptive mode did across the pages this result covers: `{units, escalated, escalation_failed, readout_failed, why: {confidence, incomplete, cap}, models, summary}` — `units` the pages counted (a unit counts itself, units 1; an aggregate sums its members', so a criterion's are its documents' pages added; an errored or skipped unit is excluded, as from the aggregate's `values`), `escalated` those the escalation model answered, `escalation_failed` those whose escalation failed (the readout's answer stood), `readout_failed` those whose readout could not be read (incomplete / capped — each escalated), `why` each page that escalated or tried to, by reason (they add up to escalated + escalation_failed), `models` the escalation model ids that answered, `summary` e.g. 'escalated on 2 of 5 pages' (+ ' and 1 escalation failed'). Rebuilt at every aggregate level from all its members, under every rule (never one member's), and kept under `mean` (present only when options.mode was 'adaptive')",
      "additionalProperties": true
    },
    "reference": {
      "type": "object",
      "description": "What the request's references did for this unit: `{applied, mode, combine, examples: [{reference_id, criterion, expected: {answer, score, verdict}, polarity, region, call}], calls, note, calibration}` plus `escalation_calls` when an adaptive criterion's escalation ran guided. Each example's expected answer is in its type's own fields (`answer`), its verdict re-judged under this criterion's pass block (`polarity` pass | marginal | fail | unjudged — a label without a verdict, or a censored count below pass.min, which rides in a call of its own; a hits, label or value example's `score` follows that verdict — 10 PASS, 1 FAIL, null without one —, a rating's is its stored score). `calls` — one row per example group's call (a reasoned call, or a fast criterion's readout — a debiased label's two orders and a hits number path's continuations are one row; every model call is in GET /jobs/{id}/usage): a rating's `{call, images, score, verdict, confidence, verdict_probability, reason, chosen, error}`; a hits, label or value answer's `{call, images, score, verdict, confidence, reason, answer, unit, chosen, error}` (`answer` / `unit` the call's own detail.answer / detail.unit); `escalation_calls` the same rows on the escalation model plus `examples` (indexes into `examples`). `combine` the rule the calls combined by (any / all the answer type's own aggregate formula, the chosen call kept whole; a `mean` POOLS the calls into one answer judged as one is — readouts their averaged distribution read as one readout, reasoned calls each one's confidence as support for its own verdict band, the most supported band winning with its calls' mean score / count); `note` why nothing applied, the examples skipped because they do not fit, failed calls; `calibration` 'unguided' when the answer's confidence came through a calibration fitted on unguided answers (a readout's fast.calibration leaf, a reasoned answer's confidence.calibration headline), else null (present only when the criterion has options.reference in a request listing `references` (applied: false when no example matched))",
      "additionalProperties": true
    },
    "unit": {
      "$ref": "#/$defs/unit_detail",
      "description": "The unit the verdict was judged from — `{type, kind?, point, censored?, distribution?, bands?, rule?}` (`$defs.unit_detail`; GET /answer-types `result.unit`). A unit: its point, its own distribution and P(each verdict) under the criterion's pass block (a guided `mean`'s pool of its calls is one answer's unit). An aggregate level: its rule and that rule's result — a rating / hits point (a label level also the distribution and P(pass) its rule read: the kept member's own, or the mixture); every member's unit is in `aggregate.units`. `score: false` changes none of it."
    },
    "aggregate": {
      "type": "object",
      "description": "How several members were combined — see `aggregate_detail` (present only when the criterion ran on more than one item or document)",
      "additionalProperties": true
    }
  }
}
```

### <a id="def-detail_llm_mean"></a>`detail_llm_mean`

```json
{
  "$comment": "generated from analysis.result_specs.specs()['llm'], the stable keys a `mean` keeps — do not edit",
  "type": "object",
  "description": "`detail` of a `llm` criterion aggregated by a judged `mean` (and kept whole by a documents-level any / worst / all that chose a document whose pages it aggregated): only the stable keys, the rebuilt keys (from every member), `metric`, `value` (the members' mean) and `aggregate`",
  "additionalProperties": false,
  "required": ["metric", "value", "model", "image_sent", "unit", "aggregate"],
  "properties": {
    "metric": {"type": "string", "description": "Name of the headline number"},
    "value": {
      "type": ["number", "null"],
      "description": "The model's score, 1-10; under a rating `mean` the members' mean, unrounded; a hits, label or value answer (options.answer): 10 PASS / 1 FAIL — under a `mean` / `sum` aggregate too, where it is the aggregate's score (never a mean of the members' 10s and 1s); null for a label choice / levels without pass.labels, which has no verdict"
    },
    "hint": {
      "type": "string",
      "description": "The rubric the model was asked to use (present only when the answer is the 1-10 rating (options.answer unset or rating))"
    },
    "model": {
      "type": "string",
      "description": "The registry id of the model that answered (GET /models): options.model, else the request's model, else the registry default — under options.mode 'adaptive', the escalation model's id when it escalated (detail.escalation); under a `mean` aggregate, the first member's (adaptive members may differ — each unit's is in items[])"
    },
    "image_sent": {
      "type": "boolean",
      "description": "Whether the page image was attached to the call that answered (never, for a text-only model); under a `mean` aggregate, the first member's (each unit's is in items[])"
    },
    "answer": {
      "$ref": "#/$defs/answer_detail",
      "description": "A hits, label or value answer (options.answer {type: hits}, {type: label, kind: yesno / choice / levels} or {type: value, format}) — what the model answered, in place of `hint` and `confidence`: hits `{type, count, censored, confidence, source, calibrated, coverage, unseen_bound, unresolved_mass, readout, calls, tokens, stated_defaulted}`, label `{type, kind, label, index, confidence, source, calibrated, coverage, unseen_bound, readout, tokens, stated_defaulted}` plus, on a debiased readout (options.answer.debias), `orders` — each of its two readouts' own data, raw —, value `{type, format, value, written, found, confidence, source, written_tokens, stated_defaulted}` (`$defs.answer_detail`, the union on `type`; GET /answer-types `result.answer`). A label's distribution and P(pass) are detail.unit's. A readout's (fast, or adaptive when it stood) or a stated answer's (reasoned, or adaptive when it escalated — `source` says which). Rebuilt at every aggregate level by its rule: any / worst / all keep the chosen member's whole (its own confidence; a value's the first member that found it / that did not); a hits mean / sum takes the level's count and the members' lowest confidence, a label mean the mixture's label and confidence. A reference-guided mean (detail.reference) pools its calls as ONE answer judged as one is: readouts their averaged distribution, reasoned calls each one's confidence as support for its own side (present only when options.answer is hits, label or value)"
    },
    "mode": {
      "type": "string",
      "description": "How the model answered: `reasoned` | `fast` — the criterion's options.mode as sent; under 'adaptive', `fast` when the readout stood and `reasoned` when it escalated; under a `mean` aggregate, the first member's (adaptive members may differ — each unit's is in items[], and detail.escalations counts them) (present only when options.mode was sent)"
    },
    "escalations": {
      "type": "object",
      "description": "What the adaptive mode did across the pages this result covers: `{units, escalated, escalation_failed, readout_failed, why: {confidence, incomplete, cap}, models, summary}` — `units` the pages counted (a unit counts itself, units 1; an aggregate sums its members', so a criterion's are its documents' pages added; an errored or skipped unit is excluded, as from the aggregate's `values`), `escalated` those the escalation model answered, `escalation_failed` those whose escalation failed (the readout's answer stood), `readout_failed` those whose readout could not be read (incomplete / capped — each escalated), `why` each page that escalated or tried to, by reason (they add up to escalated + escalation_failed), `models` the escalation model ids that answered, `summary` e.g. 'escalated on 2 of 5 pages' (+ ' and 1 escalation failed'). Rebuilt at every aggregate level from all its members, under every rule (never one member's), and kept under `mean` (present only when options.mode was 'adaptive')",
      "additionalProperties": true
    },
    "unit": {
      "$ref": "#/$defs/unit_detail",
      "description": "The unit the verdict was judged from — `{type, kind?, point, censored?, distribution?, bands?, rule?}` (`$defs.unit_detail`; GET /answer-types `result.unit`). A unit: its point, its own distribution and P(each verdict) under the criterion's pass block (a guided `mean`'s pool of its calls is one answer's unit). An aggregate level: its rule and that rule's result — a rating / hits point (a label level also the distribution and P(pass) its rule read: the kept member's own, or the mixture); every member's unit is in `aggregate.units`. `score: false` changes none of it."
    },
    "aggregate": {
      "type": "object",
      "description": "How several members were combined — see `aggregate_detail`",
      "additionalProperties": true
    }
  }
}
```

### <a id="def-detail_text"></a>`detail_text`

```json
{
  "$comment": "generated from analysis.result_specs.specs()['text'] — do not edit",
  "type": "object",
  "description": "`detail` of a `text` criterion",
  "additionalProperties": false,
  "required": [
    "metric",
    "value",
    "found",
    "count",
    "best_ratio",
    "mode",
    "pattern",
    "snippets",
    "searched_chars",
    "case_sensitive",
    "pass_min",
    "fuzzy_threshold",
    "text_source",
    "unit"
  ],
  "properties": {
    "metric": {"type": "string", "description": "Name of the headline number"},
    "value": {
      "type": "number",
      "description": "The headline number: under a `mean` of a rating, the mean of the members' values; under a hits `mean` / `sum`, the combined count; under any / worst / all, the chosen member's"
    },
    "found": {
      "type": "boolean",
      "description": "Whether count reached answer.pass.min (a rating answer: 1)"
    },
    "count": {
      "type": "number",
      "description": "Hits found — a whole number per unit; under a hits aggregate the combined count: sum adds, mean averages (may be fractional), any / worst the chosen member's"
    },
    "best_ratio": {
      "type": "number",
      "description": "Best similarity seen, 0-1 — 1.0 for a literal/regex hit; under a hits mean / sum the members' best"
    },
    "mode": {"type": "string", "description": "The match mode used"},
    "pattern": {"type": "string", "description": "What was searched for"},
    "snippets": {
      "type": "array",
      "description": "Up to 8 context excerpts around the hits; under a hits mean / sum the members' first, each tagged `from`"
    },
    "searched_chars": {
      "type": "integer",
      "description": "Characters searched; under a hits mean / sum the members' added"
    },
    "case_sensitive": {"type": "boolean", "description": "Whether matching was case-sensitive"},
    "pass_min": {
      "type": ["integer", "null"],
      "description": "answer.pass.min — the hits a hits answer needs to PASS; null for a rating answer"
    },
    "fuzzy_threshold": {
      "type": ["number", "null"],
      "description": "Similarity a fuzzy window must reach; null for other modes"
    },
    "text_source": {
      "type": "string",
      "description": "native | ocr | none — or `mixed` under a hits mean / sum over members that differ"
    },
    "scope": {
      "type": "string",
      "description": "`document` when the pages were searched joined (present only when options.scope is document)"
    },
    "separator": {
      "type": "string",
      "description": "What joined the pages (present only when options.scope is document)"
    },
    "items_with_hits": {
      "type": "array",
      "description": "Items the hits landed on (present only when options.scope is document)"
    },
    "unit": {
      "$ref": "#/$defs/unit_detail",
      "description": "The unit the verdict was judged from — `{type, kind?, point, censored?, distribution?, bands?, rule?}` (`$defs.unit_detail`; GET /answer-types `result.unit`). A unit: its point, its own distribution and P(each verdict) under the criterion's pass block (a guided `mean`'s pool of its calls is one answer's unit). An aggregate level: its rule and that rule's result — a rating / hits point (a label level also the distribution and P(pass) its rule read: the kept member's own, or the mixture); every member's unit is in `aggregate.units`. `score: false` changes none of it."
    },
    "aggregate": {
      "type": "object",
      "description": "How several members were combined — see `aggregate_detail` (present only when the criterion ran on more than one item or document)",
      "additionalProperties": true
    }
  }
}
```

### <a id="def-detail_text_mean"></a>`detail_text_mean`

```json
{
  "$comment": "generated from analysis.result_specs.specs()['text'], the stable keys a `mean` keeps — do not edit",
  "type": "object",
  "description": "`detail` of a `text` criterion aggregated by a judged `mean` (and kept whole by a documents-level any / worst / all that chose a document whose pages it aggregated): only the stable keys, the rebuilt keys (from every member), `metric`, `value` (the members' mean) and `aggregate`",
  "additionalProperties": false,
  "required": [
    "metric",
    "value",
    "mode",
    "pattern",
    "case_sensitive",
    "pass_min",
    "fuzzy_threshold",
    "unit",
    "aggregate"
  ],
  "properties": {
    "metric": {"type": "string", "description": "Name of the headline number"},
    "value": {
      "type": "number",
      "description": "The headline number: under a `mean` of a rating, the mean of the members' values; under a hits `mean` / `sum`, the combined count; under any / worst / all, the chosen member's"
    },
    "mode": {"type": "string", "description": "The match mode used"},
    "pattern": {"type": "string", "description": "What was searched for"},
    "case_sensitive": {"type": "boolean", "description": "Whether matching was case-sensitive"},
    "pass_min": {
      "type": ["integer", "null"],
      "description": "answer.pass.min — the hits a hits answer needs to PASS; null for a rating answer"
    },
    "fuzzy_threshold": {
      "type": ["number", "null"],
      "description": "Similarity a fuzzy window must reach; null for other modes"
    },
    "scope": {
      "type": "string",
      "description": "`document` when the pages were searched joined (present only when options.scope is document)"
    },
    "separator": {
      "type": "string",
      "description": "What joined the pages (present only when options.scope is document)"
    },
    "unit": {
      "$ref": "#/$defs/unit_detail",
      "description": "The unit the verdict was judged from — `{type, kind?, point, censored?, distribution?, bands?, rule?}` (`$defs.unit_detail`; GET /answer-types `result.unit`). A unit: its point, its own distribution and P(each verdict) under the criterion's pass block (a guided `mean`'s pool of its calls is one answer's unit). An aggregate level: its rule and that rule's result — a rating / hits point (a label level also the distribution and P(pass) its rule read: the kept member's own, or the mixture); every member's unit is in `aggregate.units`. `score: false` changes none of it."
    },
    "aggregate": {
      "type": "object",
      "description": "How several members were combined — see `aggregate_detail`",
      "additionalProperties": true
    }
  }
}
```

### <a id="def-detector_detail"></a>`detector_detail`

```json
{
  "$comment": "generated from analysis.result_specs.specs()['detector'] — do not edit",
  "description": "The `detail` of a criterion answered by `detector`, or null, in the shape its own keys show: with an `aggregate` block and without `detector_matches` or `best_score` (which only a whole detail carries), the stable-keys shape (`detail_detector_mean`); otherwise the full shape (`detector_whole_detail`, null included)",
  "if": {
    "required": ["aggregate"],
    "not": {
      "anyOf": [
        {"required": ["detector_matches"]},
        {"required": ["best_score"]}
      ]
    }
  },
  "then": {
    "$ref": "#/$defs/detail_detector_mean",
    "properties": {
      "aggregate": {"$ref": "#/$defs/mean_detail_aggregate"}
    }
  },
  "else": {"$ref": "#/$defs/detector_whole_detail"}
}
```

### <a id="def-detector_whole_detail"></a>`detector_whole_detail`

```json
{
  "$comment": "generated from analysis.result_specs.specs()['detector'] — do not edit",
  "description": "The `detail` of a criterion answered by `detector`, in the full shape (`detail_detector`) -- a unit's own, a member's kept whole by an aggregate (any / worst / all; `mean` too for a label without a verdict) -- or null (skipped, errored)",
  "anyOf": [
    {"type": "null"},
    {
      "$ref": "#/$defs/detail_detector",
      "properties": {
        "aggregate": {"$ref": "#/$defs/whole_detail_aggregate"}
      }
    }
  ]
}
```

### <a id="def-document_entry"></a>`document_entry`

```json
{
  "type": "object",
  "additionalProperties": false,
  "required": ["index", "filename", "kind", "pages", "items", "warnings", "document_info"],
  "properties": {
    "index": {"type": "integer", "minimum": 0},
    "filename": {"type": "string"},
    "kind": {"enum": ["image", "pdf", "svg", "txt", "docx"]},
    "pages": {"type": "integer", "minimum": 1},
    "items": {
      "type": "array",
      "items": {"type": "integer", "minimum": 0},
      "description": "Its global item indices"
    },
    "warnings": {
      "type": "array",
      "items": {"type": "string"},
      "description": "How the document was read that is worth knowing but is not an error (an SVG's external references); [] otherwise"
    },
    "document_info": {
      "type": "object",
      "additionalProperties": false,
      "required": [
        "content_type",
        "size_bytes",
        "has_image",
        "native_text_chars",
        "ocr",
        "llm_text_char_budget"
      ],
      "properties": {
        "content_type": {"type": "string"},
        "size_bytes": {"type": "integer", "minimum": 0},
        "has_image": {"type": "boolean", "description": "Any page has an image"},
        "native_text_chars": {"type": "integer", "minimum": 0},
        "ocr": {
          "type": "object",
          "additionalProperties": false,
          "required": ["engine", "min_native_chars", "layers", "document_layers"],
          "properties": {
            "engine": {"type": "string"},
            "min_native_chars": {"type": "integer"},
            "layers": {
              "type": "array",
              "items": {"$ref": "#/$defs/ocr_layer"}
            },
            "document_layers": {
              "type": "array",
              "items": {"$ref": "#/$defs/document_layer"}
            }
          }
        },
        "llm_text_char_budget": {"type": "integer", "description": "The job model's text budget"}
      }
    }
  }
}
```

### <a id="def-document_layer"></a>`document_layer`

```json
{
  "type": "object",
  "description": "The joined text a `scope: \"document\"` search read",
  "additionalProperties": false,
  "required": ["key", "source", "chars", "file"],
  "properties": {
    "key": {"type": "string"},
    "source": {"type": "string"},
    "chars": {"type": "integer", "minimum": 0},
    "file": {"type": "string", "description": "`text.d{index}.<key>.json`"}
  }
}
```

### <a id="def-file_label"></a>`file_label`

```json
{
  "type": "object",
  "description": "One file of the artifact directory, labelled (`artifacts._labelling.FileLabeler`); `format` only for a layer or a text file",
  "additionalProperties": false,
  "required": ["name", "bytes", "content_type", "url", "kind", "item", "document", "criteria"],
  "properties": {
    "name": {"type": "string"},
    "bytes": {"type": "integer", "minimum": 0},
    "content_type": {"type": "string"},
    "url": {"type": "string"},
    "kind": {
      "type": "string",
      "description": "What the file is: base image, layer, regions, text, manifest, references"
    },
    "format": {"type": "string"},
    "item": {"type": ["integer", "null"]},
    "document": {"type": ["integer", "null"]},
    "criteria": {
      "type": "array",
      "items": {"type": "string"},
      "description": "The criteria the file belongs to"
    }
  }
}
```

### <a id="def-hits_answer_detail"></a>`hits_answer_detail`

```json
{
  "$comment": "generated from analysis.llm_eval.HITS_DETAIL_FIELDS — do not edit",
  "type": "object",
  "description": "`detail.answer` of an llm hits answer (options.answer {type: hits}): the count and how it was read (one digit, or the number with its digit branches resolved) or stated — its distribution and P(pass) are `detail.unit`'s; an aggregate's is rebuilt by its rule (any / worst the kept member's, a mean / sum the level's count)",
  "additionalProperties": false,
  "required": [
    "type",
    "count",
    "censored",
    "confidence",
    "source",
    "calibrated",
    "coverage",
    "unseen_bound",
    "unresolved_mass",
    "readout",
    "calls",
    "tokens",
    "stated_defaulted"
  ],
  "properties": {
    "type": {"type": "string", "description": "hits."},
    "count": {
      "type": "number",
      "description": "The count the verdict was judged from (a readout's likeliest; a stated one as stated); under mean the average (may be fractional), under sum the total. A reference-guided mean (detail.reference) pools its calls as ONE answer: readouts the likeliest count of their averaged distribution; reasoned calls the mean count of the calls on the winning side of pass.min (may be fractional)."
    },
    "censored": {
      "type": "boolean",
      "description": "The count is a lower bound ('9 or more'): the readout's 'C or more' bucket (up_to, or the one-digit path's 9), at or above pass.min; under mean / sum, when any member's is."
    },
    "confidence": {
      "type": "integer",
      "description": "0-100. A readout: 100 × the probability on the verdict's side (may be under 50); a stated answer: the stated number. At an aggregate level: any / worst / all the kept member's own; mean / sum the members' lowest (a text hits sum's rule). A reference-guided mean (detail.reference) pools its calls as ONE answer: readouts 100 × the averaged distribution's probability on the verdict's side; reasoned calls the winning side's support (each call's stated confidence counted for its own side of pass.min, averaged over the calls)."
    },
    "source": {
      "type": "string",
      "description": "readout | stated; an aggregate: the members' common source, else mixed."
    },
    "calibrated": {
      "type": "boolean",
      "description": "fast.calibration.hits was applied (the one-digit path only); under mean / sum: every member's was."
    },
    "coverage": {
      "type": ["number", "null"],
      "description": "The probability on numbers over every readout read: the first readout's, less what its continuations read as no number (the ',' of 1,200) — under fast.min_coverage the readout is incomplete; null for a stated answer; under mean / sum the lowest."
    },
    "unseen_bound": {
      "type": ["number", "null"],
      "description": "What the readout could not place: unresolved branches and counts past its digits, unlisted digits, and a one-digit answer's run past its digit; null for a stated answer; under mean / sum the highest."
    },
    "unresolved_mass": {
      "type": ["number", "null"],
      "description": "The probability left on digit branches no continuation resolved; null for a stated answer; under mean / sum the highest."
    },
    "readout": {
      "type": ["string", "null"],
      "description": "digit | number — the readout's path; null for a stated answer (or members that differ)."
    },
    "calls": {
      "type": ["integer", "null"],
      "description": "Readouts read: the first + each continuation that answered (a failed one, left open, is not counted); null for a stated answer; under mean / sum the members' added."
    },
    "tokens": {
      "type": ["integer", "null"],
      "description": "The generated positions read over every readout; null for a stated answer and under mean / sum."
    },
    "stated_defaulted": {
      "type": ["boolean", "null"],
      "description": "A stated answer's confidence was missing and made up (50); null for a readout."
    }
  }
}
```

### <a id="def-hits_detail_aggregate"></a>`hits_detail_aggregate`

```json
{
  "$ref": "#/$defs/aggregate_block",
  "description": "`detail.aggregate` of a hits record (text, or an llm hits answer): any / worst / all name the member kept (`from` a string); mean / sum build one combined record (`from` null) (analysis.aggregate._hits_level / _answer_level)",
  "allOf": [
    {
      "if": {
        "required": ["rule"],
        "properties": {
          "rule": {"enum": ["any", "worst", "all"]}
        }
      },
      "then": {
        "properties": {
          "from": {"type": "string"}
        }
      }
    },
    {
      "if": {
        "required": ["rule"],
        "properties": {
          "rule": {"enum": ["mean", "sum"]}
        }
      },
      "then": {
        "properties": {
          "from": {"type": "null"}
        }
      }
    }
  ]
}
```

### <a id="def-hits_unit_detail"></a>`hits_unit_detail`

```json
{
  "$comment": "generated from units.detail.UNIT_DETAIL['hits'] — do not edit",
  "type": "object",
  "description": "`detail.unit` of a hits unit or level",
  "additionalProperties": false,
  "required": ["type", "point", "censored"],
  "properties": {
    "type": {"type": "string", "description": "hits."},
    "point": {
      "type": "number",
      "description": "The count the verdict was judged from: a unit's own, the kept member's, a mean's (may be fractional, stored on its side of pass.min) or a sum's."
    },
    "censored": {
      "type": "boolean",
      "description": "The point is a lower bound ('9 or more'); a mean's / sum's when any member's is."
    },
    "best_ratio": {
      "type": "number",
      "description": "text: the best match's similarity ratio (0-1; a literal or regex match 1 or 0), the rubric's second input beside the count — a level's the kept member's (any / worst) or the members' highest (mean / sum); stored on its side of fuzzy_threshold and of the near-miss floor. (present only when a text criterion's unit or level)"
    },
    "distribution": {
      "type": "array",
      "description": "P(count): the bucket list [{lo, hi, p}], lo ascending — lo == hi a point, hi null 'lo or more', else an interval holding the mass somewhere inside — the unit's own, every bucket kept; one point for a text search or a stated count. (present only when a unit — a guided mean's pool included (an aggregate level, and a guided hits answer combined by any / all, reports its rule's result only))"
    },
    "bands": {
      "type": "object",
      "description": "P(each verdict) under the criterion's pass block, read from the unit's own distribution; 'unsettled' is the mass of buckets that straddle a line, never guessed. llm: PASS, FAIL, unsettled — P(count >= pass.min); text: PASS, MARGINAL, FAIL, one-hot on the rubric's verdict. (present only when a unit — a guided mean's pool included (an aggregate level, and a guided hits answer combined by any / all, reports its rule's result only))",
      "additionalProperties": true
    },
    "rule": {
      "type": "string",
      "description": "The level's rule (any, worst — all is its alias —, mean, sum): any / worst kept a member, whose unit is in detail.aggregate.units; mean averaged the members' points, sum added them. A guided answer's rule is options.reference.combine's any / worst (all reads as worst): its calls' own units are in detail.reference.calls[].unit (an adaptive escalation's in detail.reference.escalation_calls[].unit). A guided mean pools its calls into ONE answer judged as one is (units.pooling.pool_readouts / pool_stated): its unit carries no rule. (present only when an aggregate level, or a guided hits / label / value answer (detail.reference applied) combined by options.reference.combine any / all, an item's unit included)"
    },
    "units": {
      "type": "object",
      "description": "This level's members' units, by member label, each as its level handed it up (nested the same way) — every member's own data, for a formula to be computed again. (present only when a level handed up to the next one (an entry of detail.aggregate.units))",
      "additionalProperties": true
    }
  }
}
```

### <a id="def-item_row"></a>`item_row`

```json
{
  "type": "object",
  "description": "One item's own weighted answer, from its per-criterion unit results (§ Scores per item, and overall)",
  "additionalProperties": false,
  "required": [
    "item",
    "document",
    "page",
    "filename",
    "overall_score",
    "overall_verdict",
    "complete"
  ],
  "properties": {
    "item": {"type": "integer", "minimum": 0},
    "document": {"type": "integer", "minimum": 0},
    "page": {"type": "integer", "minimum": 0, "description": "Within its document"},
    "filename": {"type": "string"},
    "overall_score": {
      "type": ["number", "null"],
      "minimum": 1,
      "maximum": 10,
      "description": "The weighted mean of the band-normalised scores, unrounded (stored on its verdict's side of each default line)"
    },
    "overall_verdict": {
      "anyOf": [
        {"type": "null"},
        {"enum": ["PASS", "MARGINAL", "FAIL"]}
      ]
    },
    "complete": {"type": "boolean"}
  }
}
```

### <a id="def-job_artifacts"></a>`job_artifacts`

```json
{
  "type": "object",
  "description": "The job's artifact directory",
  "additionalProperties": false,
  "required": ["dir", "files", "items", "zip_url", "total_bytes", "expires_at", "dropped", "notes"],
  "properties": {
    "dir": {"type": "string"},
    "files": {
      "type": "array",
      "items": {"$ref": "#/$defs/file_label"}
    },
    "items": {
      "type": "array",
      "items": {
        "type": "object",
        "additionalProperties": false,
        "required": ["item", "layers"],
        "properties": {
          "item": {"type": "integer"},
          "layers": {"$ref": "#/$defs/layer_links"}
        }
      },
      "description": "Each item with a page image: its combined layer URLs"
    },
    "zip_url": {"type": "string"},
    "total_bytes": {"type": "integer", "minimum": 0},
    "expires_at": {"type": "string", "format": "date-time"},
    "dropped": {
      "type": "array",
      "items": {"type": "string"},
      "description": "Files the byte cap removed"
    },
    "notes": {
      "type": "array",
      "items": {"type": "string"}
    }
  }
}
```

### <a id="def-job_base"></a>`job_base`

```json
{
  "$comment": "generated from common.jobs.model.JobBase — do not edit",
  "description": "Snapshot of one job at a point in time.\n\nFields:\n    job_id: 12-char hex identifier assigned at registration.\n    phase: Freeform string; each consumer defines its own convention.\n        Interceptor-api uses ``\"cloning\" | \"capturing\" | \"actions\" |\n        \"cleaning_up\"`` (``\"actions\"`` while a capture's\n        ``page_script`` / ``actions`` run);\n        classifier uses ``\"staging\" | \"pending\" | \"processing\" |\n        \"completed\" | \"failed\" | \"cancelled\"``.\n    created_at: ISO-8601 UTC timestamp when the job was registered.\n    updated_at: ISO-8601 UTC timestamp of the last phase / result / error\n        transition. Equals ``created_at`` for a job that hasn't transitioned.\n    elapsed_seconds: Wall-clock seconds since ``created_at``, computed at\n        snapshot time from a monotonic clock. Present for ephemeral jobs;\n        derived from ``created_at`` for persistent (SQLite-backed) jobs\n        where the monotonic anchor is process-local and doesn't survive\n        restarts.\n    metadata: Consumer-defined dict describing the job. Typically the\n        result of a pydantic ``BaseModel.model_dump()``.\n    result: Populated on successful completion for persistent backends.\n        Ephemeral backends never set this — a completed ephemeral job is\n        already gone from the registry.\n    error: Populated on failure for persistent backends. Same caveat as\n        ``result`` for ephemeral.",
  "properties": {
    "job_id": {"type": "string"},
    "phase": {"type": "string"},
    "created_at": {"type": "string"},
    "updated_at": {"type": "string"},
    "elapsed_seconds": {"type": "number"},
    "metadata": {"additionalProperties": true, "type": "object"},
    "result": {
      "anyOf": [
        {"additionalProperties": true, "type": "object"},
        {"type": "null"}
      ],
      "default": null
    },
    "error": {
      "anyOf": [
        {"type": "string"},
        {"type": "null"}
      ],
      "default": null
    }
  },
  "required": ["job_id", "phase", "created_at", "updated_at", "elapsed_seconds", "metadata"],
  "type": "object",
  "additionalProperties": false
}
```

### <a id="def-job_id"></a>`job_id`

```json
{"type": "string", "pattern": "^[0-9a-f]{12}$", "description": "A job's id: 12 hex characters"}
```

### <a id="def-job_metadata"></a>`job_metadata`

```json
{
  "type": "object",
  "description": "`ClassifierMetadata` (left-out keys when unset) plus the progress snapshot",
  "additionalProperties": false,
  "required": ["type", "request_id"],
  "properties": {
    "type": {
      "enum": ["assess", "reference"],
      "description": "assess (POST /assess) or reference (the creation job POST /references queues)"
    },
    "request_id": {
      "type": "string",
      "description": "The correlation id of the request that queued the job"
    },
    "reference_id": {
      "type": "string",
      "pattern": "^r[0-9a-f]{12}$",
      "description": "A reference job: the reference it builds"
    },
    "references": {
      "type": "array",
      "items": {"$ref": "#/$defs/reference_id"},
      "description": "An assess job: the reference ids it reads"
    },
    "progress": {"$ref": "#/$defs/progress"}
  }
}
```

### <a id="def-job_usage_block"></a>`job_usage_block`

```json
{
  "description": "What the job's model requests cost: GET /jobs/{id}/usage's `totals`, plus `usage_url` (added after the runner returns; left out when the read failed)",
  "type": "object",
  "allOf": [
    {"$ref": "#/$defs/usage_totals_fields"}
  ],
  "properties": {
    "models": {
      "type": "array",
      "items": {"type": "string"}
    },
    "first_call_at": {"type": ["string", "null"], "format": "date-time"},
    "last_call_at": {"type": ["string", "null"], "format": "date-time"},
    "usage_url": {"type": "string"}
  },
  "required": [
    "calls",
    "errors",
    "seconds",
    "prompt_tokens",
    "cached_tokens",
    "completion_tokens",
    "reasoning_tokens",
    "total_tokens",
    "models",
    "first_call_at",
    "last_call_at",
    "usage_url"
  ],
  "unevaluatedProperties": false
}
```

### <a id="def-JobBase"></a>`JobBase`

```json
{
  "description": "Snapshot of one job at a point in time.\n\nFields:\n    job_id: 12-char hex identifier assigned at registration.\n    phase: Freeform string; each consumer defines its own convention.\n        Interceptor-api uses ``\"cloning\" | \"capturing\" | \"actions\" |\n        \"cleaning_up\"`` (``\"actions\"`` while a capture's\n        ``page_script`` / ``actions`` run);\n        classifier uses ``\"staging\" | \"pending\" | \"processing\" |\n        \"completed\" | \"failed\" | \"cancelled\"``.\n    created_at: ISO-8601 UTC timestamp when the job was registered.\n    updated_at: ISO-8601 UTC timestamp of the last phase / result / error\n        transition. Equals ``created_at`` for a job that hasn't transitioned.\n    elapsed_seconds: Wall-clock seconds since ``created_at``, computed at\n        snapshot time from a monotonic clock. Present for ephemeral jobs;\n        derived from ``created_at`` for persistent (SQLite-backed) jobs\n        where the monotonic anchor is process-local and doesn't survive\n        restarts.\n    metadata: Consumer-defined dict describing the job. Typically the\n        result of a pydantic ``BaseModel.model_dump()``.\n    result: Populated on successful completion for persistent backends.\n        Ephemeral backends never set this — a completed ephemeral job is\n        already gone from the registry.\n    error: Populated on failure for persistent backends. Same caveat as\n        ``result`` for ephemeral.",
  "properties": {
    "job_id": {"type": "string"},
    "phase": {"type": "string"},
    "created_at": {"type": "string"},
    "updated_at": {"type": "string"},
    "elapsed_seconds": {"type": "number"},
    "metadata": {"additionalProperties": true, "type": "object"},
    "result": {
      "anyOf": [
        {"additionalProperties": true, "type": "object"},
        {"type": "null"}
      ],
      "default": null
    },
    "error": {
      "anyOf": [
        {"type": "string"},
        {"type": "null"}
      ],
      "default": null
    }
  },
  "required": ["job_id", "phase", "created_at", "updated_at", "elapsed_seconds", "metadata"],
  "type": "object",
  "additionalProperties": false
}
```

### <a id="def-jobs_list_response"></a>`jobs_list_response`

```json
{
  "$comment": "generated from common.jobs.model.JobsListResponse — do not edit",
  "description": "Response body for ``GET /jobs``.\n\n``max_concurrent`` and ``available`` are populated by backends that have\na concurrency ceiling (like the in-memory backend fronted by a port pool);\npersistent backends leave them ``None``.",
  "properties": {
    "active_count": {"type": "integer"},
    "jobs": {
      "items": {"$ref": "#/$defs/JobBase"},
      "type": "array"
    },
    "max_concurrent": {
      "anyOf": [
        {"type": "integer"},
        {"type": "null"}
      ],
      "default": null
    },
    "available": {
      "anyOf": [
        {"type": "integer"},
        {"type": "null"}
      ],
      "default": null
    }
  },
  "required": ["active_count", "jobs"],
  "type": "object",
  "additionalProperties": false
}
```

### <a id="def-judged_mean_entry"></a>`judged_mean_entry`

```json
{
  "description": "Holds for a criterion entry with a verdict (not `no_verdict_entry` — `score` plays no part) whose `detail` was aggregated by `mean` or `sum`: it combines its members and keeps no one member's detail, so `from` is null (analysis.aggregate.aggregate_level)",
  "not": {"$ref": "#/$defs/no_verdict_entry"},
  "properties": {
    "detail": {
      "required": ["aggregate"],
      "properties": {
        "aggregate": {
          "required": ["rule"],
          "properties": {
            "rule": {"enum": ["mean", "sum"]}
          }
        }
      }
    }
  }
}
```

### <a id="def-label_answer_detail"></a>`label_answer_detail`

```json
{
  "$comment": "generated from analysis.llm_eval.LABEL_DETAIL_FIELDS — do not edit",
  "type": "object",
  "description": "`detail.answer` of a label answer (options.answer {type: label, kind: yesno / choice / levels}): the label and how it was read (a readout) or stated (a reasoned call) — its distribution and P(pass) are `detail.unit`'s; an aggregate's is rebuilt by its rule (any / worst the kept member's, a mean the mixture's)",
  "additionalProperties": false,
  "required": [
    "type",
    "kind",
    "label",
    "index",
    "confidence",
    "source",
    "calibrated",
    "coverage",
    "unseen_bound",
    "readout",
    "tokens",
    "stated_defaulted"
  ],
  "properties": {
    "type": {"type": "string", "description": "label."},
    "kind": {"type": "string", "description": "The label answer's kind: yesno, choice or levels."},
    "label": {
      "type": "string",
      "description": "The answer: its label's text as resolved (options_used). A reference-guided mean of reasoned calls: the most supported label on the verdict's side (without a verdict: the most supported), the first listed on a tie."
    },
    "index": {
      "type": "integer",
      "description": "The label's position in the labels (yesno: 0 = yes; levels: 0 = the lowest)."
    },
    "confidence": {
      "type": "integer",
      "description": "0-100. A readout: 100 × the probability on the verdict's side — without a verdict (a choice / levels without pass.labels) 100 × the label's probability; a stated answer: the stated number. At an aggregate level: any / worst / all the kept member's own; mean the mixture's, the same way. A reference-guided mean (detail.reference) pools its calls as ONE answer: readouts the averaged distribution's, the same way; reasoned calls the support of the verdict's side (each call's stated confidence counted for its own label's side, averaged over the calls; without a verdict: for its label)."
    },
    "source": {
      "type": "string",
      "description": "readout | stated; an aggregate under mean: the members' common source, else mixed."
    },
    "calibrated": {
      "type": "boolean",
      "description": "The kind's fast.calibration.label was applied (never on a number-code readout, nor on a debiased answer — the mean of its two raw readouts); under mean: every member's was."
    },
    "coverage": {
      "type": ["number", "null"],
      "description": "The readout's coverage (the probability on the labels / on valid codes; a debiased answer: the lower of its two readouts'); null for a stated answer; under mean the lowest."
    },
    "unseen_bound": {
      "type": ["number", "null"],
      "description": "The readout's estimate of what it could not place (codes: unresolved + unlisted; a debiased answer: the higher of its two readouts'); null for a stated answer; under mean the highest."
    },
    "readout": {
      "type": ["string", "null"],
      "description": "letters | digits | codes — how the readout named the labels; null for a stated answer (or members that differ)."
    },
    "tokens": {
      "type": ["integer", "null"],
      "description": "The generated positions read (1 for letters / digits; a code's digits, plus any lead; a debiased answer: both readouts' added); null for a stated answer and under mean."
    },
    "stated_defaulted": {
      "type": ["boolean", "null"],
      "description": "A stated answer's confidence was missing and made up (50); null for a readout."
    },
    "orders": {
      "type": "array",
      "description": "A debiased readout's two readouts, in call order — [{order: given | reversed, distribution: {label: p} in label order (the readout's RAW probabilities, mapped back from its positions), coverage, unseen_bound}] — each readout's own data, unchanged; the answer's distribution (detail.unit) is the mean of the two, never calibrated, so it is recomputable from these alone. Kept by any / worst / all (the member whole), not by a mean level (each member's is in items[]). (present only when options.answer.debias is true and a readout answered)"
    }
  }
}
```

### <a id="def-label_unit_detail"></a>`label_unit_detail`

```json
{
  "$comment": "generated from units.detail.UNIT_DETAIL['label'] — do not edit",
  "type": "object",
  "description": "`detail.unit` of a label unit or level",
  "additionalProperties": false,
  "required": ["type", "kind", "point", "distribution", "bands"],
  "properties": {
    "type": {"type": "string", "description": "label."},
    "kind": {"type": "string", "description": "yesno, choice or levels."},
    "point": {
      "type": "string",
      "description": "The label the verdict was judged from (the most probable label on the verdict's side; without a verdict — a choice / levels without pass.labels — the most probable)."
    },
    "distribution": {
      "type": "object",
      "description": "P(label), {label: p} in label order: the unit's own (one-hot for a stated answer); at a level, what its rule read — the kept member's own (any / worst), the members' mixture (mean).",
      "additionalProperties": true
    },
    "bands": {
      "type": ["object", "null"],
      "description": "P(each verdict) under the criterion's pass block, read from the unit's own distribution; 'unsettled' is the mass of buckets that straddle a line, never guessed. PASS, FAIL — P(pass), which PASSes over 0.5 (rounded first): a unit's own, the kept member's (any / worst), the mixture's (mean). Null for a choice / levels without pass.labels (no verdict).",
      "additionalProperties": true
    },
    "rule": {
      "type": "string",
      "description": "The level's rule (any, worst — all is its alias —, mean, sum): any / worst kept a member, whose unit is in detail.aggregate.units; mean averaged the members' points, sum added them. A label mean mixed the members' distributions. A guided answer's rule is options.reference.combine's any / worst (all reads as worst): its calls' own units are in detail.reference.calls[].unit (an adaptive escalation's in detail.reference.escalation_calls[].unit). A guided mean pools its calls into ONE answer judged as one is (units.pooling.pool_readouts / pool_stated): its unit carries no rule. (present only when an aggregate level, or a guided hits / label / value answer (detail.reference applied) combined by options.reference.combine any / all, an item's unit included)"
    },
    "units": {
      "type": "object",
      "description": "This level's members' units, by member label, each as its level handed it up (nested the same way) — every member's own data, for a formula to be computed again. (present only when a level handed up to the next one (an entry of detail.aggregate.units))",
      "additionalProperties": true
    }
  }
}
```

### <a id="def-layer_links"></a>`layer_links`

```json
{
  "type": "object",
  "description": "Layer URLs (rendered on first fetch)",
  "additionalProperties": false,
  "required": [],
  "properties": {
    "svg": {"type": "string"},
    "png": {"type": "string"},
    "preview": {"type": "string"}
  }
}
```

### <a id="def-llm_answer_entry"></a>`llm_answer_entry`

```json
{
  "description": "Holds for an llm criterion entry: its `options_used.answer` decides which keys its detail and every unit's carry — a hits, label or value answer's (`answer_llm_detail_keys`) or the rating's (`rating_llm_detail_keys`); and `detail.answer.type` (the criterion's and every unit's) is `options_used.answer.type`, a label's `detail.answer.kind` its `options_used.answer.kind`, a value's `detail.answer.format` its `options_used.answer.format`; only a hits answer sums (`no_sum_entry` otherwise), and a value never takes a mean",
  "if": {
    "required": ["options_used"],
    "properties": {
      "options_used": {
        "required": ["answer"],
        "properties": {
          "answer": {
            "required": ["type"],
            "properties": {
              "type": {"enum": ["hits", "label", "value"]}
            }
          }
        }
      }
    }
  },
  "then": {
    "properties": {
      "detail": {"$ref": "#/$defs/answer_llm_detail_keys"},
      "items": {
        "items": {
          "properties": {
            "detail": {"$ref": "#/$defs/answer_llm_detail_keys"}
          }
        }
      }
    }
  },
  "else": {
    "properties": {
      "detail": {"$ref": "#/$defs/rating_llm_detail_keys"},
      "items": {
        "items": {
          "properties": {
            "detail": {"$ref": "#/$defs/rating_llm_detail_keys"}
          }
        }
      }
    }
  },
  "allOf": [
    {
      "if": {
        "required": ["options_used"],
        "properties": {
          "options_used": {
            "required": ["answer"],
            "properties": {
              "answer": {
                "required": ["type"],
                "properties": {
                  "type": {"const": "hits"}
                }
              }
            }
          }
        }
      },
      "then": {
        "properties": {
          "detail": {
            "properties": {
              "answer": {
                "properties": {
                  "type": {"const": "hits"}
                }
              }
            }
          },
          "items": {
            "items": {
              "properties": {
                "detail": {
                  "properties": {
                    "answer": {
                      "properties": {
                        "type": {"const": "hits"}
                      }
                    }
                  }
                }
              }
            }
          }
        }
      }
    },
    {
      "if": {
        "required": ["options_used"],
        "properties": {
          "options_used": {
            "required": ["answer"],
            "properties": {
              "answer": {
                "required": ["type"],
                "properties": {
                  "type": {"const": "label"}
                }
              }
            }
          }
        }
      },
      "then": {
        "properties": {
          "detail": {
            "properties": {
              "answer": {
                "properties": {
                  "type": {"const": "label"}
                }
              }
            }
          },
          "items": {
            "items": {
              "properties": {
                "detail": {
                  "properties": {
                    "answer": {
                      "properties": {
                        "type": {"const": "label"}
                      }
                    }
                  }
                }
              }
            }
          }
        }
      }
    },
    {
      "if": {
        "required": ["options_used"],
        "properties": {
          "options_used": {
            "required": ["answer"],
            "properties": {
              "answer": {
                "required": ["kind"],
                "properties": {
                  "kind": {"const": "yesno"}
                }
              }
            }
          }
        }
      },
      "then": {
        "properties": {
          "detail": {
            "properties": {
              "answer": {
                "properties": {
                  "kind": {"const": "yesno"}
                }
              }
            }
          },
          "items": {
            "items": {
              "properties": {
                "detail": {
                  "properties": {
                    "answer": {
                      "properties": {
                        "kind": {"const": "yesno"}
                      }
                    }
                  }
                }
              }
            }
          }
        }
      }
    },
    {
      "if": {
        "required": ["options_used"],
        "properties": {
          "options_used": {
            "required": ["answer"],
            "properties": {
              "answer": {
                "required": ["kind"],
                "properties": {
                  "kind": {"const": "choice"}
                }
              }
            }
          }
        }
      },
      "then": {
        "properties": {
          "detail": {
            "properties": {
              "answer": {
                "properties": {
                  "kind": {"const": "choice"}
                }
              }
            }
          },
          "items": {
            "items": {
              "properties": {
                "detail": {
                  "properties": {
                    "answer": {
                      "properties": {
                        "kind": {"const": "choice"}
                      }
                    }
                  }
                }
              }
            }
          }
        }
      }
    },
    {
      "if": {
        "required": ["options_used"],
        "properties": {
          "options_used": {
            "required": ["answer"],
            "properties": {
              "answer": {
                "required": ["kind"],
                "properties": {
                  "kind": {"const": "levels"}
                }
              }
            }
          }
        }
      },
      "then": {
        "properties": {
          "detail": {
            "properties": {
              "answer": {
                "properties": {
                  "kind": {"const": "levels"}
                }
              }
            }
          },
          "items": {
            "items": {
              "properties": {
                "detail": {
                  "properties": {
                    "answer": {
                      "properties": {
                        "kind": {"const": "levels"}
                      }
                    }
                  }
                }
              }
            }
          }
        }
      }
    },
    {
      "if": {
        "required": ["options_used"],
        "properties": {
          "options_used": {
            "required": ["answer"],
            "properties": {
              "answer": {
                "required": ["type"],
                "properties": {
                  "type": {"const": "value"}
                }
              }
            }
          }
        }
      },
      "then": {
        "properties": {
          "detail": {
            "properties": {
              "answer": {
                "properties": {
                  "type": {"const": "value"}
                }
              }
            }
          },
          "items": {
            "items": {
              "properties": {
                "detail": {
                  "properties": {
                    "answer": {
                      "properties": {
                        "type": {"const": "value"}
                      }
                    }
                  }
                }
              }
            }
          }
        }
      }
    },
    {
      "if": {
        "required": ["options_used"],
        "properties": {
          "options_used": {
            "required": ["answer"],
            "properties": {
              "answer": {
                "required": ["format"],
                "properties": {
                  "format": {"const": "text"}
                }
              }
            }
          }
        }
      },
      "then": {
        "properties": {
          "detail": {
            "properties": {
              "answer": {
                "properties": {
                  "format": {"const": "text"}
                }
              }
            }
          },
          "items": {
            "items": {
              "properties": {
                "detail": {
                  "properties": {
                    "answer": {
                      "properties": {
                        "format": {"const": "text"}
                      }
                    }
                  }
                }
              }
            }
          }
        }
      }
    },
    {
      "if": {
        "required": ["options_used"],
        "properties": {
          "options_used": {
            "required": ["answer"],
            "properties": {
              "answer": {
                "required": ["format"],
                "properties": {
                  "format": {"const": "number"}
                }
              }
            }
          }
        }
      },
      "then": {
        "properties": {
          "detail": {
            "properties": {
              "answer": {
                "properties": {
                  "format": {"const": "number"}
                }
              }
            }
          },
          "items": {
            "items": {
              "properties": {
                "detail": {
                  "properties": {
                    "answer": {
                      "properties": {
                        "format": {"const": "number"}
                      }
                    }
                  }
                }
              }
            }
          }
        }
      }
    },
    {
      "if": {
        "required": ["options_used"],
        "properties": {
          "options_used": {
            "required": ["answer"],
            "properties": {
              "answer": {
                "required": ["format"],
                "properties": {
                  "format": {"const": "date"}
                }
              }
            }
          }
        }
      },
      "then": {
        "properties": {
          "detail": {
            "properties": {
              "answer": {
                "properties": {
                  "format": {"const": "date"}
                }
              }
            }
          },
          "items": {
            "items": {
              "properties": {
                "detail": {
                  "properties": {
                    "answer": {
                      "properties": {
                        "format": {"const": "date"}
                      }
                    }
                  }
                }
              }
            }
          }
        }
      }
    },
    {
      "description": "a value takes any / worst / all only: never mean, never sum",
      "if": {
        "required": ["options_used"],
        "properties": {
          "options_used": {
            "required": ["answer"],
            "properties": {
              "answer": {
                "required": ["type"],
                "properties": {
                  "type": {"const": "value"}
                }
              }
            }
          }
        }
      },
      "then": {
        "properties": {
          "aggregate_used": {
            "properties": {
              "pages": {
                "not": {"enum": ["mean", "sum"]}
              },
              "documents": {
                "not": {"enum": ["mean", "sum"]}
              }
            }
          },
          "detail": {
            "anyOf": [
              {"type": "null"},
              {
                "properties": {
                  "aggregate": {
                    "properties": {
                      "rule": {
                        "not": {"enum": ["mean", "sum"]}
                      }
                    }
                  }
                }
              }
            ]
          }
        }
      }
    },
    {
      "if": {
        "required": ["options_used"],
        "properties": {
          "options_used": {
            "required": ["answer"],
            "properties": {
              "answer": {
                "required": ["type"],
                "properties": {
                  "type": {"const": "hits"}
                }
              }
            }
          }
        }
      },
      "else": {"$ref": "#/$defs/no_sum_entry"}
    }
  ]
}
```

### <a id="def-llm_detail"></a>`llm_detail`

```json
{
  "$comment": "generated from analysis.result_specs.specs()['llm'] — do not edit",
  "description": "The `detail` of a criterion answered by `llm`, or null, in the shape its own keys show: with an `aggregate` block and without `text_sent` (which only a whole detail carries), the stable-keys shape (`detail_llm_mean`); otherwise the full shape (`llm_whole_detail`, null included)",
  "if": {
    "required": ["aggregate"],
    "not": {
      "anyOf": [
        {"required": ["text_sent"]}
      ]
    }
  },
  "then": {
    "$ref": "#/$defs/detail_llm_mean",
    "properties": {
      "aggregate": {"$ref": "#/$defs/llm_mean_detail_aggregate"}
    }
  },
  "else": {"$ref": "#/$defs/llm_whole_detail"}
}
```

### <a id="def-llm_mean_detail_aggregate"></a>`llm_mean_detail_aggregate`

```json
{
  "description": "`detail.aggregate` of an llm detail in the stable-keys shape: `mean_detail_aggregate`, or an llm hits answer's `sum` (`from` null)",
  "anyOf": [
    {"$ref": "#/$defs/mean_detail_aggregate"},
    {
      "$ref": "#/$defs/aggregate_block",
      "properties": {
        "rule": {"const": "sum"},
        "from": {"type": "null"}
      }
    }
  ]
}
```

### <a id="def-llm_whole_detail"></a>`llm_whole_detail`

```json
{
  "$comment": "generated from analysis.result_specs.specs()['llm'] — do not edit",
  "description": "The `detail` of a criterion answered by `llm`, in the full shape (`detail_llm`) -- a unit's own, a member's kept whole by an aggregate (any / worst / all; `mean` too for a label without a verdict) -- or null (skipped, errored)",
  "anyOf": [
    {"type": "null"},
    {
      "$ref": "#/$defs/detail_llm",
      "properties": {
        "aggregate": {"$ref": "#/$defs/whole_detail_aggregate"}
      }
    }
  ]
}
```

### <a id="def-localization"></a>`localization`

```json
{
  "description": "The llm enforcement loop's record; `{attempts: [], accepted_attempt: null, calls: 0}` when it did not run (§ The LLM enforcement loop). With one item it is that item's record verbatim; with several (pages of a document, or documents) it is merged",
  "oneOf": [
    {
      "type": "object",
      "description": "One unit's record (a single item): attempts untagged, `accepted_attempt` the accepted attempt's number or null, no `accepted`",
      "additionalProperties": false,
      "required": ["attempts", "accepted_attempt", "calls"],
      "properties": {
        "attempts": {
          "type": "array",
          "items": {
            "allOf": [
              {"$ref": "#/$defs/box_attempt"},
              {
                "not": {"required": ["item"]}
              }
            ]
          }
        },
        "accepted_attempt": {"type": ["integer", "null"]},
        "calls": {"type": "integer", "minimum": 0},
        "references": {
          "type": "array",
          "items": {
            "type": "object",
            "additionalProperties": false,
            "required": ["item", "applied", "examples", "ask", "refine", "verify", "note"],
            "properties": {
              "item": {"type": "integer"},
              "applied": {"type": "boolean"},
              "examples": {
                "type": "array",
                "items": {
                  "type": "object",
                  "additionalProperties": true,
                  "description": "{reference_id, criterion, polarity, composite}"
                }
              },
              "ask": {"type": "boolean"},
              "refine": {"type": "boolean"},
              "verify": {"type": "boolean"},
              "note": {"type": ["string", "null"]}
            }
          },
          "description": "What the loop was shown, one entry per unit whose loop ran (only with references and a guide)"
        }
      }
    },
    {
      "type": "object",
      "description": "Merged across several items (a document's pages) or documents: every attempt tagged with its `item`, `accepted_attempt` null, `accepted` listing each accepted box",
      "additionalProperties": false,
      "required": ["attempts", "accepted_attempt", "accepted", "calls"],
      "properties": {
        "attempts": {
          "type": "array",
          "items": {
            "allOf": [
              {"$ref": "#/$defs/box_attempt"},
              {"required": ["item"]}
            ]
          }
        },
        "accepted_attempt": {"type": "null"},
        "accepted": {
          "type": "array",
          "items": {
            "type": "object",
            "additionalProperties": false,
            "required": ["item", "attempt"],
            "properties": {
              "item": {"type": "integer"},
              "attempt": {"type": "integer"}
            }
          },
          "description": "Each accepted box, by item and that item's attempt number"
        },
        "calls": {"type": "integer", "minimum": 0},
        "references": {
          "type": "array",
          "items": {
            "type": "object",
            "additionalProperties": false,
            "required": ["item", "applied", "examples", "ask", "refine", "verify", "note"],
            "properties": {
              "item": {"type": "integer"},
              "applied": {"type": "boolean"},
              "examples": {
                "type": "array",
                "items": {
                  "type": "object",
                  "additionalProperties": true,
                  "description": "{reference_id, criterion, polarity, composite}"
                }
              },
              "ask": {"type": "boolean"},
              "refine": {"type": "boolean"},
              "verify": {"type": "boolean"},
              "note": {"type": ["string", "null"]}
            }
          },
          "description": "What the loop was shown, one entry per unit whose loop ran (only with references and a guide)"
        }
      }
    }
  ]
}
```

### <a id="def-mean_detail_aggregate"></a>`mean_detail_aggregate`

```json
{
  "$ref": "#/$defs/aggregate_block",
  "description": "`detail.aggregate` of a detail in the stable-keys shape: a judged `mean`'s (rule `mean`, `from` null), or a documents-level any / worst / all that kept whole the chosen document's own answer, a pages-level `mean`, and names it in `from` (analysis.aggregate.aggregate_level)",
  "anyOf": [
    {
      "properties": {
        "rule": {"const": "mean"},
        "from": {"type": "null"}
      }
    },
    {
      "properties": {
        "rule": {"enum": ["any", "worst", "all"]},
        "level": {"const": "documents"},
        "from": {"type": "string"}
      }
    }
  ]
}
```

### <a id="def-measurements_check_blur"></a>`measurements_check_blur`

```json
{
  "$comment": "generated from opencv._blur.check_blur — do not edit",
  "type": "object",
  "description": "`measurements` of the detector (Laplacian variance)",
  "additionalProperties": false,
  "properties": {
    "laplacian_variance": {
      "type": "number",
      "description": "Variance of the Laplacian of the greyscale page — higher is sharper (unit: variance)"
    }
  }
}
```

### <a id="def-measurements_check_exposure"></a>`measurements_check_exposure`

```json
{
  "$comment": "generated from opencv._exposure.check_exposure — do not edit",
  "type": "object",
  "description": "`measurements` of the detector (Mean pixel intensity)",
  "additionalProperties": false,
  "properties": {
    "mean_intensity": {
      "type": "number",
      "description": "Mean greyscale value of the page, 0 (black) to 255 (white) (unit: intensity)"
    }
  }
}
```

### <a id="def-measurements_detect_faces"></a>`measurements_detect_faces`

```json
{
  "$comment": "generated from opencv._faces.detect_faces — do not edit",
  "type": "object",
  "description": "`measurements` of the detector (OpenCV Haar cascade)",
  "additionalProperties": false,
  "properties": {
    "faces_count": {
      "type": "number",
      "description": "Faces the score is based on: the strict pass's, else the loose pass's (unit: count)"
    },
    "faces_high_count": {
      "type": "number",
      "description": "Faces found by the strict pass (min_neighbors_high); null when unavailable (unit: count)"
    },
    "faces_low_count": {
      "type": "number",
      "description": "Faces found by the loose pass (min_neighbors_low); null when it did not run (unit: count)"
    }
  }
}
```

### <a id="def-measurements_detect_sky"></a>`measurements_detect_sky`

```json
{
  "$comment": "generated from opencv._sky.detect_sky — do not edit",
  "type": "object",
  "description": "`measurements` of the detector (Upper-region blue/grey analysis)",
  "additionalProperties": false,
  "properties": {
    "sky_ratio": {
      "type": "number",
      "description": "Share of the analysed top band that is sky-coloured (unit: ratio)"
    },
    "sky_px": {
      "type": "number",
      "description": "Sky-coloured pixels in the band (blue or grey) (unit: px)"
    },
    "blue_px": {"type": "number", "description": "Pixels matching the clear-blue range (unit: px)"},
    "grey_px": {
      "type": "number",
      "description": "Pixels matching the overcast-grey range (unit: px)"
    },
    "analysed_px": {
      "type": "number",
      "description": "Pixels in the top band (top_fraction of the page) (unit: px)"
    }
  }
}
```

### <a id="def-measurements_detect_text"></a>`measurements_detect_text`

```json
{
  "$comment": "generated from opencv._lettering.detect_text — do not edit",
  "type": "object",
  "description": "`measurements` of the detector (Sobel edge density per block)",
  "additionalProperties": false,
  "properties": {
    "dense_block_ratio": {
      "type": "number",
      "description": "Share of blocks whose edge density is above block_density (unit: ratio)"
    },
    "dense_blocks_count": {
      "type": "number",
      "description": "Blocks above block_density (unit: count)"
    },
    "total_blocks_count": {
      "type": "number",
      "description": "Blocks the page was divided into (unit: count)"
    },
    "text_regions_count": {
      "type": "number",
      "description": "Merged text regions returned as boxes (unit: count)"
    }
  }
}
```

### <a id="def-measurements_detect_vegetation"></a>`measurements_detect_vegetation`

```json
{
  "$comment": "generated from opencv._vegetation.detect_vegetation — do not edit",
  "type": "object",
  "description": "`measurements` of the detector (HSV green masking)",
  "additionalProperties": false,
  "properties": {
    "green_ratio": {
      "type": "number",
      "description": "Share of the page's pixels inside the green mask (unit: ratio)"
    },
    "green_px": {"type": "number", "description": "Pixels inside the green mask (unit: px)"},
    "total_px": {"type": "number", "description": "Pixels in the page (unit: px)"}
  }
}
```

### <a id="def-measurements_detect_water"></a>`measurements_detect_water`

```json
{
  "$comment": "generated from opencv._water.detect_water — do not edit",
  "type": "object",
  "description": "`measurements` of the detector (Blue/teal hue + flat-texture)",
  "additionalProperties": false,
  "properties": {
    "water_ratio": {
      "type": "number",
      "description": "Share of the page in blue blobs that passed the flat-texture test (unit: ratio)"
    },
    "water_px": {"type": "number", "description": "Area of those qualifying blobs (unit: px)"},
    "total_px": {"type": "number", "description": "Pixels in the page (unit: px)"},
    "blue_blobs_count": {
      "type": "number",
      "description": "Blue/teal blobs found, of any size (unit: count)"
    },
    "candidates_count": {
      "type": "number",
      "description": "Blobs large enough to test (min_contour_area_px) (unit: count)"
    },
    "flat_count": {
      "type": "number",
      "description": "Candidates flat enough to be water (unit: count)"
    },
    "rejected_textured_count": {
      "type": "number",
      "description": "Candidates rejected as too textured — a blue car, a shirt (unit: count)"
    }
  }
}
```

### <a id="def-no_sum_entry"></a>`no_sum_entry`

```json
{
  "description": "A rating or a label never adds: no `sum` at either level (cv, detector, an llm rating / label, a text rating)",
  "properties": {
    "aggregate_used": {
      "properties": {
        "pages": {
          "not": {"const": "sum"}
        },
        "documents": {
          "not": {"const": "sum"}
        }
      }
    },
    "detail": {
      "anyOf": [
        {"type": "null"},
        {
          "properties": {
            "aggregate": {
              "properties": {
                "rule": {
                  "not": {"const": "sum"}
                }
              }
            }
          }
        }
      ]
    }
  }
}
```

### <a id="def-no_verdict_entry"></a>`no_verdict_entry`

```json
{
  "description": "Holds for a criterion entry whose answer has no verdict of its own: a label choice / levels without pass.labels (`options_used.answer.pass` null), accepted only with `score: false` — its score and verdict are null (api.schemas.CriterionInput.has_verdict)",
  "required": ["options_used"],
  "properties": {
    "options_used": {
      "required": ["answer"],
      "properties": {
        "answer": {
          "required": ["type", "pass"],
          "properties": {
            "type": {"const": "label"},
            "pass": {"type": "null"}
          }
        }
      }
    }
  }
}
```

### <a id="def-ocr_layer"></a>`ocr_layer`

```json
{
  "type": "object",
  "description": "One text layer one item's criteria asked for (`text.p{item}.<key>.json`)",
  "additionalProperties": false,
  "required": ["item", "key", "mode", "ran", "source", "chars", "confidence", "note"],
  "properties": {
    "item": {"type": "integer"},
    "key": {"type": "string", "description": "The text-layer key (the OCR settings)"},
    "mode": {"enum": ["auto", "always", "never"]},
    "ran": {"type": "boolean", "description": "Whether OCR ran for this layer"},
    "source": {"type": "string", "description": "native | ocr | none"},
    "chars": {"type": "integer", "minimum": 0},
    "confidence": {"type": ["number", "null"]},
    "note": {"type": ["string", "null"]}
  }
}
```

### <a id="def-options_used"></a>`options_used`

```json
{
  "type": "object",
  "additionalProperties": true,
  "description": "Options after defaults and caps, `aggregate` resolved — the keys of the type's options (GET /criterion-types `types.<type>.defaults`); on llm and text always with the resolved `answer`, its pass block filled in"
}
```

### <a id="def-progress"></a>`progress`

```json
{
  "type": "object",
  "description": "How far along the job is (`common.jobs.progress`): the snapshot, flushed about once a second (§ Progress)",
  "additionalProperties": false,
  "required": [
    "state",
    "percent",
    "stage",
    "stage_title",
    "label",
    "index",
    "length",
    "attempt",
    "seq",
    "updated_at",
    "stages"
  ],
  "properties": {
    "state": {"enum": ["queued", "running", "done", "failed", "cancelled"]},
    "percent": {
      "type": "number",
      "minimum": 0,
      "maximum": 100,
      "description": "0-100, held just under 100 while the job runs"
    },
    "stage": {"type": ["string", "null"], "description": "The current stage's name"},
    "stage_title": {"type": ["string", "null"]},
    "label": {"type": ["string", "null"], "description": "What is happening now"},
    "index": {"type": "integer", "minimum": 0, "description": "Units done in the current stage"},
    "length": {"type": "integer", "minimum": 0, "description": "Units in the current stage"},
    "attempt": {
      "type": "integer",
      "minimum": 0,
      "description": "Which run of the job (a requeue is the next)"
    },
    "seq": {
      "type": "integer",
      "minimum": 0,
      "description": "The snapshot's sequence number in the job's history"
    },
    "updated_at": {"type": "string", "format": "date-time"},
    "stages": {
      "type": "array",
      "items": {"$ref": "#/$defs/progress_stage"}
    }
  }
}
```

### <a id="def-progress_stage"></a>`progress_stage`

```json
{
  "type": "object",
  "additionalProperties": false,
  "required": ["name", "title", "weight", "index", "length"],
  "properties": {
    "name": {"type": "string"},
    "title": {"type": "string"},
    "weight": {"type": "number", "minimum": 0},
    "index": {"type": "integer", "minimum": 0},
    "length": {"type": "integer", "minimum": 0}
  }
}
```

### <a id="def-rating_llm_detail_keys"></a>`rating_llm_detail_keys`

```json
{
  "description": "An llm detail (or null) of the 1-10 rating (options.answer unset or rating, and a cv criterion's llm fallback): never `answer`; always `hint` (stable, so a `mean` keeps it); `confidence` wherever the detail is whole (`text_sent` present) (analysis.llm_eval.evaluate_with)",
  "if": {"type": "null"},
  "else": {
    "required": ["hint"],
    "not": {"required": ["answer"]},
    "if": {"required": ["text_sent"]},
    "then": {"required": ["confidence"]}
  }
}
```

### <a id="def-rating_unit_detail"></a>`rating_unit_detail`

```json
{
  "$comment": "generated from units.detail.UNIT_DETAIL['rating'] — do not edit",
  "type": "object",
  "description": "`detail.unit` of a rating unit or level",
  "additionalProperties": false,
  "required": ["type", "point"],
  "properties": {
    "type": {"type": "string", "description": "rating."},
    "point": {
      "type": "number",
      "description": "The score the verdict was judged from, unrounded (stored on its verdict's side of each line of the criterion's pass block): a unit's own, the kept member's, or a mean's."
    },
    "distribution": {
      "type": "array",
      "description": "P(score): the bucket list [{lo, hi, p}], lo ascending — lo == hi a point, hi null 'lo or more', else an interval holding the mass somewhere inside — the unit's own, every bucket kept; one point when nothing was measured (a stated answer, a cv / detector score). (present only when a unit (an aggregate level reports its rule's result only))"
    },
    "bands": {
      "type": "object",
      "description": "P(each verdict) under the criterion's pass block, read from the unit's own distribution; 'unsettled' is the mass of buckets that straddle a line, never guessed. PASS, MARGINAL (absent when the block has no MARGINAL band), FAIL, unsettled. (present only when a unit (an aggregate level reports its rule's result only))",
      "additionalProperties": true
    },
    "rule": {
      "type": "string",
      "description": "The level's rule (any, worst — all is its alias —, mean, sum): any / worst kept a member, whose unit is in detail.aggregate.units; mean averaged the members' points, sum added them. (present only when an aggregate level)"
    },
    "units": {
      "type": "object",
      "description": "This level's members' units, by member label, each as its level handed it up (nested the same way) — every member's own data, for a formula to be computed again. (present only when a level handed up to the next one (an entry of detail.aggregate.units))",
      "additionalProperties": true
    }
  }
}
```

### <a id="def-reference_criterion"></a>`reference_criterion`

```json
{
  "type": "object",
  "description": "One criterion of a reference record (API.md § The record)",
  "additionalProperties": false,
  "required": [
    "input",
    "slug",
    "guides",
    "composite",
    "regions",
    "region_source",
    "expected",
    "observed",
    "usable"
  ],
  "properties": {
    "input": {
      "$ref": "#/$defs/criterion_input",
      "description": "The criterion as validated and stored — as sent (its mode, answer, box loop, key)"
    },
    "slug": {"type": "string"},
    "guides": {
      "type": "boolean",
      "description": "The model answers it (llm; a cv name answered by its llm fallback)"
    },
    "composite": {"type": ["string", "null"], "description": "c.<slug>.jpg — when it guides"},
    "regions": {
      "type": "array",
      "items": {"$ref": "#/$defs/reference_region"}
    },
    "region_source": {"enum": ["caller", "pipeline", "whole_page"]},
    "expected": {
      "anyOf": [
        {"type": "null"},
        {"$ref": "#/$defs/reference_expected"}
      ]
    },
    "observed": {
      "anyOf": [
        {"type": "null"},
        {"$ref": "#/$defs/reference_observed"}
      ]
    },
    "usable": {"type": "boolean", "description": "guides and an expected answer: it is an example"}
  }
}
```

### <a id="def-reference_expected"></a>`reference_expected`

```json
{
  "type": "object",
  "description": "A reference criterion's expected answer — the ANSWER KEY an example teaches (API.md § The record)",
  "additionalProperties": false,
  "required": ["answer", "verdict", "score", "reason", "reason_source", "source"],
  "properties": {
    "answer": {"$ref": "#/$defs/reference_expected_answer"},
    "verdict": {
      "anyOf": [
        {"type": "null"},
        {"$ref": "#/$defs/verdict"}
      ],
      "description": "Under the reference criterion's own pass block; null for a choice / levels without pass.labels"
    },
    "score": {"type": ["number", "null"], "minimum": 1, "maximum": 10},
    "reason": {
      "type": ["string", "null"],
      "minLength": 1,
      "description": "The caption's why — the model's or the caller's; null for a readout's service sentence, a text / cv / detector reason, or none"
    },
    "reason_source": {"enum": ["model", "caller", null]},
    "source": {
      "enum": ["pipeline", "caller"],
      "description": "pipeline: written from the observed answer; caller: PATCH answers"
    }
  }
}
```

### <a id="def-reference_expected_answer"></a>`reference_expected_answer`

```json
{
  "description": "The expected answer in its type's own fields — `detail.answer`'s vocabulary (API.md § The record)",
  "anyOf": [
    {
      "type": "object",
      "additionalProperties": false,
      "required": ["type", "score"],
      "properties": {
        "type": {"const": "rating"},
        "score": {
          "type": "number",
          "minimum": 1,
          "maximum": 10,
          "description": "The 1-10 score, as stored (a decimal on its verdict's side of each line)"
        }
      }
    },
    {
      "type": "object",
      "additionalProperties": false,
      "required": ["type", "count", "censored"],
      "properties": {
        "type": {"const": "hits"},
        "count": {
          "type": "number",
          "minimum": 0,
          "description": "The count as observed: a whole count, or a decimal when a guided hits `combine: mean` of reasoned calls answered it — its winning side's mean count (rule C; may be fractional, e.g. 2.5); a caller's (PATCH `answers`) is a whole count"
        },
        "censored": {
          "type": "boolean",
          "description": "The count is a lower bound ('9 or more'); a caller's (PATCH) never"
        }
      }
    },
    {
      "type": "object",
      "additionalProperties": false,
      "required": ["type", "kind", "label"],
      "properties": {
        "type": {"const": "label"},
        "kind": {"enum": ["yesno", "choice", "levels"]},
        "label": {
          "type": "string",
          "description": "One of the criterion's labels, in its own spelling"
        }
      }
    },
    {
      "type": "object",
      "additionalProperties": false,
      "required": ["type", "format", "value", "found"],
      "properties": {
        "type": {"const": "value"},
        "format": {"enum": ["text", "number", "date"]},
        "value": {
          "type": ["string", "number", "null"],
          "description": "As its format stores it (text: a string; number: a JSON number; date: YYYY-MM-DD); null when not on the page"
        },
        "found": {"type": "boolean"}
      }
    }
  ]
}
```

### <a id="def-reference_full"></a>`reference_full`

```json
{
  "type": "object",
  "description": "One reference: its summary, the frozen record and its file URLs",
  "allOf": [
    {"$ref": "#/$defs/reference_summary_fields"}
  ],
  "properties": {
    "record": {
      "anyOf": [
        {"type": "null"},
        {"$ref": "#/$defs/reference_record"}
      ],
      "description": "The record (record.json), null until the reference is ready — API.md § The record"
    },
    "files": {
      "type": "array",
      "items": {
        "type": "object",
        "additionalProperties": false,
        "required": ["name", "bytes", "content_type", "url"],
        "properties": {
          "name": {"type": "string"},
          "bytes": {"type": "integer", "minimum": 0},
          "content_type": {"type": "string"},
          "url": {"type": "string"}
        }
      },
      "description": "The reference's files (record.json, the page, the composites)"
    }
  },
  "required": [
    "reference_id",
    "status",
    "title",
    "description",
    "description_source",
    "tags",
    "job_id",
    "source",
    "error",
    "created_at",
    "updated_at",
    "criteria",
    "record",
    "files"
  ],
  "unevaluatedProperties": false
}
```

### <a id="def-reference_id"></a>`reference_id`

```json
{
  "type": "string",
  "pattern": "^r[0-9a-f]{12}$",
  "description": "A reference's id: `r` and 12 hex characters"
}
```

### <a id="def-reference_observed"></a>`reference_observed`

```json
{
  "type": "object",
  "description": "The creation run's (or the from_job job's) WHOLE result for the page — the result's unit entry for the item (`unit_entry`), after the job that answered and the answering method; never edited",
  "additionalProperties": false,
  "required": [
    "job_id",
    "method",
    "item",
    "document",
    "page",
    "status",
    "score",
    "verdict",
    "confidence",
    "reason",
    "detail",
    "error",
    "regions",
    "text_layer"
  ],
  "properties": {
    "job_id": {
      "anyOf": [
        {"type": "null"},
        {"$ref": "#/$defs/job_id"}
      ]
    },
    "method": {
      "anyOf": [
        {"type": "null"},
        {"enum": ["llm", "text", "detector", "cv"]}
      ],
      "description": "The path that answered (a cv fallback's) — the criterion entry's"
    },
    "item": {
      "type": ["integer", "null"],
      "description": "The global item; null for a document-scope unit"
    },
    "document": {"type": "integer", "minimum": 0},
    "page": {
      "type": ["integer", "null"],
      "description": "Within its document; null for a document-scope unit"
    },
    "items": {
      "type": "array",
      "items": {"type": "integer"},
      "description": "Document scope: the items it searched"
    },
    "status": {"enum": ["ok", "error", "skipped"]},
    "score": {
      "type": ["number", "null"],
      "minimum": 1,
      "maximum": 10,
      "description": "1-10; a mean's is unrounded"
    },
    "verdict": {
      "anyOf": [
        {"type": "null"},
        {"enum": ["PASS", "MARGINAL", "FAIL"]}
      ]
    },
    "confidence": {"type": ["integer", "null"], "minimum": 0, "maximum": 100},
    "reason": {"type": "string"},
    "detail": {"description": "The criterion's method's detail (see the criterion)"},
    "error": {"type": ["string", "null"]},
    "regions": {
      "type": "integer",
      "minimum": 0,
      "description": "A COUNT of the unit's regions (the geometry is the criterion's `regions`)"
    },
    "text_layer": {
      "anyOf": [
        {"type": "null"},
        {"$ref": "#/$defs/text_link"}
      ]
    },
    "localization": {"$ref": "#/$defs/localization"}
  },
  "allOf": [
    {
      "if": {
        "properties": {
          "method": {"const": "llm"}
        },
        "required": ["method"]
      },
      "then": {
        "properties": {
          "detail": {
            "$ref": "#/$defs/llm_whole_detail",
            "properties": {"aggregate": false}
          }
        }
      }
    },
    {
      "if": {
        "properties": {
          "method": {"const": "text"}
        },
        "required": ["method"]
      },
      "then": {
        "properties": {
          "detail": {
            "$ref": "#/$defs/text_whole_detail",
            "properties": {"aggregate": false}
          }
        }
      }
    },
    {
      "if": {
        "properties": {
          "method": {"const": "detector"}
        },
        "required": ["method"]
      },
      "then": {
        "properties": {
          "detail": {
            "$ref": "#/$defs/detector_whole_detail",
            "properties": {"aggregate": false}
          }
        }
      }
    },
    {
      "if": {
        "properties": {
          "method": {"const": "cv"}
        },
        "required": ["method"]
      },
      "then": {
        "properties": {
          "detail": {
            "$ref": "#/$defs/cv_whole_detail",
            "properties": {"aggregate": false}
          }
        }
      }
    }
  ]
}
```

### <a id="def-reference_plan_criteria"></a>`reference_plan_criteria`

```json
{
  "type": "object",
  "description": "Per criterion that uses references (it has options.reference), by name: how it found its examples, the rule its guided calls combine by, the examples planned at submit (under `auto` none — each page's selection picks them) and the matched ones that do not fit it",
  "additionalProperties": {
    "type": "object",
    "additionalProperties": false,
    "required": ["matched", "matched_by", "combine", "examples", "skipped"],
    "properties": {
      "matched": {"type": ["string", "null"]},
      "matched_by": {"enum": ["criterion", "key", "name"]},
      "combine": {
        "enum": ["any", "all", "mean"],
        "description": "The rule the criterion's guided calls combine by (options.reference.combine resolved: null = the answer type's default)"
      },
      "examples": {
        "type": "array",
        "items": {
          "type": "object",
          "additionalProperties": false,
          "required": ["reference_id", "criterion", "polarity", "expected"],
          "properties": {
            "reference_id": {"$ref": "#/$defs/reference_id"},
            "criterion": {"type": "string"},
            "polarity": {
              "enum": ["pass", "marginal", "fail", "unjudged"],
              "description": "The example's side, re-judged under the guided criterion's pass block (unjudged: a label when the criterion has no verdict, or a censored hits count below its pass.min)"
            },
            "expected": {
              "$ref": "#/$defs/reference_expected",
              "description": "The example's stored expected answer as the criterion is shown it, re-judged at submit under the guided criterion's pass block: its verdict, and a hits, label or value answer's score with it (10 PASS, 1 FAIL, null without a verdict; a rating keeps its stored score)"
            }
          }
        }
      },
      "skipped": {
        "type": "array",
        "description": "The matched examples that do not fit the criterion (another answer type or kind, another label set, another value format), each with why",
        "items": {
          "type": "object",
          "additionalProperties": false,
          "required": ["reference_id", "criterion", "why"],
          "properties": {
            "reference_id": {"$ref": "#/$defs/reference_id"},
            "criterion": {"type": "string"},
            "why": {"type": "string"}
          }
        }
      }
    }
  }
}
```

### <a id="def-reference_record"></a>`reference_record`

```json
{
  "type": "object",
  "description": "A reference's record (`record.json`), schema 2 — API.md § The record",
  "additionalProperties": false,
  "required": ["schema", "page", "criteria", "source", "job_id", "warnings"],
  "properties": {
    "schema": {"const": 2},
    "page": {
      "type": "object",
      "additionalProperties": false,
      "required": ["kind", "filename", "page", "geometry", "working"],
      "properties": {
        "kind": {"enum": ["image", "pdf", "svg"]},
        "filename": {"type": ["string", "null"]},
        "page": {"type": "integer", "minimum": 0},
        "geometry": {
          "type": "object",
          "additionalProperties": false,
          "required": ["page", "width", "height", "working_scale", "pdf_points"],
          "properties": {
            "page": {"const": 0},
            "width": {"type": "integer", "minimum": 1},
            "height": {"type": "integer", "minimum": 1},
            "working_scale": {"type": "number", "exclusiveMinimum": 0},
            "pdf_points": {
              "anyOf": [
                {"type": "null"},
                {
                  "type": "array",
                  "items": {"type": "number"},
                  "minItems": 2,
                  "maxItems": 2
                }
              ]
            }
          },
          "description": "The page's frame: ORIGINAL pixels (every region is in them) and the working copy's scale"
        },
        "working": {
          "type": "object",
          "additionalProperties": false,
          "required": ["width", "height"],
          "properties": {
            "width": {"type": "integer", "minimum": 1},
            "height": {"type": "integer", "minimum": 1}
          }
        }
      }
    },
    "criteria": {
      "type": "object",
      "additionalProperties": {"$ref": "#/$defs/reference_criterion"},
      "description": "By criterion name, in the order the reference was built with"
    },
    "source": {
      "type": "object",
      "additionalProperties": false,
      "required": ["kind", "job_id", "item", "page"],
      "properties": {
        "kind": {"enum": ["document", "from_job"]},
        "job_id": {"type": ["string", "null"]},
        "item": {"type": ["integer", "null"]},
        "page": {"type": ["integer", "null"]}
      }
    },
    "job_id": {
      "anyOf": [
        {"type": "null"},
        {"$ref": "#/$defs/job_id"}
      ],
      "description": "The creation job"
    },
    "warnings": {
      "type": "array",
      "items": {"type": "string"}
    }
  }
}
```

### <a id="def-reference_region"></a>`reference_region`

```json
{
  "type": "object",
  "additionalProperties": false,
  "required": ["page", "kind", "points", "label", "score", "source", "attrs"],
  "properties": {
    "page": {"const": 0},
    "kind": {"enum": ["box", "polygon"]},
    "points": {
      "type": "array",
      "items": {
        "type": "array",
        "items": {"type": "number"},
        "minItems": 2,
        "maxItems": 2
      },
      "description": "[[x, y], …] in original page pixels"
    },
    "label": {"type": "string"},
    "score": {"type": ["number", "null"], "description": "The producer's confidence"},
    "source": {"enum": ["cv", "ocr", "pdf-text", "llm", "detector", "diff", "manual"]},
    "attrs": {
      "type": "object",
      "additionalProperties": true,
      "description": "Free-form extras per source (`common.vision.Region.attrs`): a `text` snippet, `pdf_rect`, the llm loop's `attempt` / `accepted` / `verify_score`, …"
    }
  },
  "description": "A reference criterion's region, page 0, in ORIGINAL page pixels (a caller's drawn `manual`)"
}
```

### <a id="def-reference_result"></a>`reference_result`

```json
{
  "type": "object",
  "description": "A reference job's result: where the reference is, and the pipeline run (null when the caller supplied everything)",
  "additionalProperties": false,
  "required": [
    "reference_id",
    "status",
    "reference_url",
    "record_url",
    "description",
    "criteria",
    "warnings",
    "artifacts",
    "pipeline"
  ],
  "properties": {
    "reference_id": {"$ref": "#/$defs/reference_id"},
    "status": {"const": "ready"},
    "reference_url": {"type": "string"},
    "record_url": {"type": "string"},
    "description": {"type": ["string", "null"]},
    "criteria": {
      "type": "object",
      "additionalProperties": {
        "type": "object",
        "additionalProperties": false,
        "required": ["expected", "region_source", "usable"],
        "properties": {
          "expected": {
            "anyOf": [
              {"type": "null"},
              {"$ref": "#/$defs/reference_expected"}
            ]
          },
          "region_source": {"type": ["string", "null"]},
          "usable": {"type": ["boolean", "null"]}
        }
      }
    },
    "warnings": {
      "type": "array",
      "items": {"type": "string"}
    },
    "artifacts": {
      "anyOf": [
        {"type": "null"},
        {"$ref": "#/$defs/job_artifacts"}
      ]
    },
    "pipeline": {
      "anyOf": [
        {"type": "null"},
        {"$ref": "#/$defs/assess_result"}
      ]
    },
    "usage": {"$ref": "#/$defs/job_usage_block"}
  }
}
```

### <a id="def-reference_summary_fields"></a>`reference_summary_fields`

```json
{
  "properties": {
    "reference_id": {"$ref": "#/$defs/reference_id"},
    "status": {"enum": ["pending", "ready", "failed"]},
    "title": {"type": ["string", "null"]},
    "description": {"type": ["string", "null"]},
    "description_source": {"type": ["string", "null"]},
    "tags": {
      "type": "array",
      "items": {"type": "string"}
    },
    "job_id": {
      "anyOf": [
        {"type": "null"},
        {"$ref": "#/$defs/job_id"}
      ]
    },
    "source": {
      "type": "object",
      "additionalProperties": false,
      "required": ["kind", "job_id", "item"],
      "properties": {
        "kind": {"type": "string", "description": "document | job"},
        "job_id": {"type": ["string", "null"]},
        "item": {"type": ["integer", "null"]}
      }
    },
    "error": {"type": ["string", "null"]},
    "created_at": {"type": "string"},
    "updated_at": {"type": "string"},
    "criteria": {
      "type": "array",
      "items": {
        "type": "object",
        "additionalProperties": false,
        "required": [
          "name",
          "key",
          "type",
          "guides",
          "usable",
          "answer",
          "verdict",
          "score",
          "region_source"
        ],
        "properties": {
          "name": {"type": "string"},
          "key": {"type": ["string", "null"]},
          "type": {"type": ["string", "null"]},
          "guides": {
            "type": "boolean",
            "description": "The model answers it (it can be an example)"
          },
          "usable": {"type": "boolean"},
          "answer": {
            "anyOf": [
              {"type": "null"},
              {"$ref": "#/$defs/reference_expected_answer"}
            ],
            "description": "The expected answer in its type's own fields; null without one"
          },
          "verdict": {
            "anyOf": [
              {"type": "null"},
              {"enum": ["PASS", "MARGINAL", "FAIL"]}
            ]
          },
          "score": {
            "type": ["number", "null"],
            "description": "The expected score as stored (a decimal for a guided mean of reasoned calls or a text rating)"
          },
          "region_source": {"type": ["string", "null"]}
        }
      }
    }
  }
}
```

### <a id="def-references_summary"></a>`references_summary`

```json
{
  "type": "object",
  "description": "What the request's references did (§ Result shape, `references`)",
  "additionalProperties": false,
  "required": [
    "mode",
    "requested",
    "pool",
    "pool_truncated",
    "resolved",
    "inherited",
    "criteria",
    "selection",
    "calls",
    "selection_calls"
  ],
  "properties": {
    "mode": {"enum": ["explicit", "auto"]},
    "requested": {"description": "The ids (or the auto request) as sent"},
    "pool": {
      "anyOf": [
        {"type": "null"},
        {
          "type": "array",
          "items": {"type": "string"}
        }
      ]
    },
    "pool_truncated": {"type": "boolean"},
    "resolved": {
      "type": "array",
      "items": {"type": "string"},
      "description": "The ids used"
    },
    "inherited": {
      "type": "boolean",
      "description": "The criteria were inherited from the references"
    },
    "criteria": {"$ref": "#/$defs/reference_plan_criteria"},
    "selection": {
      "type": "array",
      "items": {
        "type": "object",
        "additionalProperties": true,
        "description": "One item's auto selection: {item, status: ok | failed | skipped, matches: [{id, confidence, reason}], dropped, error, reason}"
      }
    },
    "calls": {
      "type": "integer",
      "minimum": 0,
      "description": "Guided calls, one per example group's call: every scoring call (a reasoned call, or a fast criterion's readout — a debiased label's two orders and a hits number path's continuations count once; every model call is in GET /jobs/{id}/usage) and every guided adaptive escalation call"
    },
    "selection_calls": {"type": "integer", "minimum": 0}
  }
}
```

### <a id="def-region"></a>`region`

```json
{
  "type": "object",
  "additionalProperties": false,
  "required": ["page", "kind", "points", "label", "score", "source", "attrs"],
  "properties": {
    "page": {"type": "integer", "minimum": 0, "description": "Its item"},
    "kind": {"enum": ["box", "polygon"]},
    "points": {
      "type": "array",
      "items": {
        "type": "array",
        "items": {"type": "number"},
        "minItems": 2,
        "maxItems": 2
      },
      "description": "[[x, y], …] in original page pixels"
    },
    "label": {"type": "string"},
    "score": {"type": ["number", "null"], "description": "The producer's confidence"},
    "source": {"enum": ["cv", "ocr", "pdf-text", "detector", "llm"]},
    "attrs": {
      "type": "object",
      "additionalProperties": true,
      "description": "Free-form extras per source (`common.vision.Region.attrs`): a `text` snippet, `pdf_rect`, the llm loop's `attempt` / `accepted` / `verify_score`, …"
    }
  }
}
```

### <a id="def-text_detail"></a>`text_detail`

```json
{
  "$comment": "generated from analysis.result_specs.specs()['text'] — do not edit",
  "description": "The `detail` of a criterion answered by `text`, or null, in the shape its own keys show: with an `aggregate` block and without `found` or `count` or `best_ratio` or `snippets` or `searched_chars` or `text_source` (which only a whole detail carries), the stable-keys shape (`detail_text_mean`); otherwise the full shape (`text_whole_detail`, null included)",
  "if": {
    "required": ["aggregate"],
    "not": {
      "anyOf": [
        {"required": ["found"]},
        {"required": ["count"]},
        {"required": ["best_ratio"]},
        {"required": ["snippets"]},
        {"required": ["searched_chars"]},
        {"required": ["text_source"]}
      ]
    }
  },
  "then": {
    "$ref": "#/$defs/detail_text_mean",
    "properties": {
      "aggregate": {"$ref": "#/$defs/mean_detail_aggregate"}
    }
  },
  "else": {"$ref": "#/$defs/text_whole_detail"}
}
```

### <a id="def-text_link"></a>`text_link`

```json
{
  "type": "object",
  "description": "A text layer a unit read (`text.p{n}.<key>.json` / `text.d{i}.<key>.json`)",
  "additionalProperties": false,
  "required": ["key", "url", "source", "chars"],
  "properties": {
    "item": {"type": "integer"},
    "document": {"type": "integer"},
    "key": {"type": "string"},
    "url": {"type": "string"},
    "source": {"type": "string"},
    "chars": {"type": "integer", "minimum": 0}
  }
}
```

### <a id="def-text_unit_entry"></a>`text_unit_entry`

```json
{
  "description": "Holds for a text criterion entry: a rating answer (options_used.answer.type rating) never sums (`no_sum_entry`) and its full-shape detail keeps the rating's aggregate block (`whole_detail_aggregate`); a hits record (the default) is always the whole match record (`text_whole_detail`: `count`, `pass_min` and the rest) — a mean / sum builds one, any / worst / all keep a member's — and its aggregate block is `hits_detail_aggregate` (analysis.aggregate._hits_level)",
  "if": {
    "required": ["options_used"],
    "properties": {
      "options_used": {
        "required": ["answer"],
        "properties": {
          "answer": {
            "required": ["type"],
            "properties": {
              "type": {"const": "rating"}
            }
          }
        }
      }
    }
  },
  "then": {
    "allOf": [
      {"$ref": "#/$defs/no_sum_entry"},
      {
        "properties": {
          "detail": {
            "if": {
              "anyOf": [
                {"required": ["found"]},
                {"required": ["count"]},
                {"required": ["best_ratio"]},
                {"required": ["snippets"]},
                {"required": ["searched_chars"]},
                {"required": ["text_source"]}
              ]
            },
            "then": {
              "properties": {
                "aggregate": {"$ref": "#/$defs/whole_detail_aggregate"}
              }
            }
          }
        }
      }
    ]
  },
  "else": {
    "properties": {
      "detail": {
        "$ref": "#/$defs/text_whole_detail",
        "properties": {
          "aggregate": {"$ref": "#/$defs/hits_detail_aggregate"}
        }
      }
    }
  }
}
```

### <a id="def-text_whole_detail"></a>`text_whole_detail`

```json
{
  "$comment": "generated from analysis.result_specs.specs()['text'] — do not edit",
  "description": "The `detail` of a criterion answered by `text`, in the full shape (`detail_text`) -- a unit's own, a member's kept whole by an aggregate (any / worst / all; `mean` too for a label without a verdict) or a hits `mean` / `sum`'s whole match record -- or null (skipped, errored)",
  "anyOf": [
    {"type": "null"},
    {
      "$ref": "#/$defs/detail_text",
      "properties": {
        "aggregate": {"$ref": "#/$defs/text_whole_detail_aggregate"}
      }
    }
  ]
}
```

### <a id="def-text_whole_detail_aggregate"></a>`text_whole_detail_aggregate`

```json
{
  "description": "`detail.aggregate` of a text detail in the full shape: a rating's (`whole_detail_aggregate`) or a hits record's (`hits_detail_aggregate` — a mean / sum builds a whole record with `from` null)",
  "anyOf": [
    {"$ref": "#/$defs/whole_detail_aggregate"},
    {"$ref": "#/$defs/hits_detail_aggregate"}
  ]
}
```

### <a id="def-unit_detail"></a>`unit_detail`

```json
{
  "$comment": "generated from units.detail.UNIT_DETAIL — do not edit",
  "description": "`detail.unit` — the unit the verdict was judged from: a unit's point, its own distribution and bands; an aggregate level's rule and its result (handed up, its members' units under `units`) — its shape picked by its `type` (rating / hits / label / value)",
  "type": "object",
  "additionalProperties": true,
  "required": ["type"],
  "properties": {
    "type": {"enum": ["rating", "hits", "label", "value"]}
  },
  "allOf": [
    {
      "if": {
        "properties": {
          "type": {"const": "rating"}
        },
        "required": ["type"]
      },
      "then": {"$ref": "#/$defs/rating_unit_detail"}
    },
    {
      "if": {
        "properties": {
          "type": {"const": "hits"}
        },
        "required": ["type"]
      },
      "then": {"$ref": "#/$defs/hits_unit_detail"}
    },
    {
      "if": {
        "properties": {
          "type": {"const": "label"}
        },
        "required": ["type"]
      },
      "then": {"$ref": "#/$defs/label_unit_detail"}
    },
    {
      "if": {
        "properties": {
          "type": {"const": "value"}
        },
        "required": ["type"]
      },
      "then": {"$ref": "#/$defs/value_unit_detail"}
    }
  ]
}
```

### <a id="def-unit_detail_values"></a>`unit_detail_values`

```json
{
  "description": "The values `detail.unit` (`unit_detail`, generated from units.detail.UNIT_DETAIL) may take beyond their JSON kinds. A unit (no `rule`) carries its own `distribution` (every bucket {lo, hi, p}, closed) and `bands` — rating PASS / MARGINAL (absent with no MARGINAL band) / FAIL / unsettled, hits PASS and FAIL (llm: + unsettled; text: + MARGINAL, one-hot), label PASS / FAIL (null for a choice / levels without pass.labels, which has no verdict) — and never `units`. An aggregate level — and a guided hits, label or value answer combined by options.reference.combine any / all (a guided `mean` pools its calls into one answer: a unit, no rule) — carries its `rule` and that rule's point (rating 1-10, hits >= 0 with `censored`, a text hits one its `best_ratio` 0-1 too); a rating / hits level no distribution or bands, a label level the distribution and P(pass) its rule read; handed up to the next level, its members' units under `units`, each of the same type and kind (units.detail.report / units.detail.handed_up). A value unit or level (no distribution, no bands, no point): its `format` text | number | date, its `value` (null iff not `found`; a number a JSON number, a date YYYY-MM-DD) and `found`; a level's `rule` any | worst, its members' units of the same type and format",
  "allOf": [
    {
      "if": {
        "properties": {
          "type": {"const": "rating"}
        },
        "required": ["type"]
      },
      "then": {
        "properties": {
          "point": {"type": "number", "minimum": 1, "maximum": 10},
          "distribution": {
            "type": "array",
            "items": {
              "type": "object",
              "additionalProperties": false,
              "required": ["lo", "hi", "p"],
              "properties": {
                "lo": {"type": "number"},
                "hi": {"type": ["number", "null"]},
                "p": {"type": "number", "minimum": 0, "maximum": 1}
              }
            }
          },
          "bands": {
            "type": "object",
            "additionalProperties": false,
            "required": ["PASS", "FAIL", "unsettled"],
            "properties": {
              "PASS": {"type": "number", "minimum": 0, "maximum": 1},
              "MARGINAL": {"type": "number", "minimum": 0, "maximum": 1},
              "FAIL": {"type": "number", "minimum": 0, "maximum": 1},
              "unsettled": {"type": "number", "minimum": 0, "maximum": 1}
            }
          },
          "rule": {"enum": ["any", "worst", "mean"]},
          "units": {
            "type": "object",
            "additionalProperties": {
              "allOf": [
                {"$ref": "#/$defs/unit_detail"},
                {"$ref": "#/$defs/unit_detail_values"},
                {
                  "properties": {
                    "type": {"const": "rating"}
                  }
                }
              ]
            }
          }
        }
      }
    },
    {
      "if": {
        "properties": {
          "type": {"const": "hits"}
        },
        "required": ["type"]
      },
      "then": {
        "required": ["censored"],
        "properties": {
          "point": {"type": "number", "minimum": 0},
          "best_ratio": {"type": "number", "minimum": 0, "maximum": 1},
          "distribution": {
            "type": "array",
            "items": {
              "type": "object",
              "additionalProperties": false,
              "required": ["lo", "hi", "p"],
              "properties": {
                "lo": {"type": "number"},
                "hi": {"type": ["number", "null"]},
                "p": {"type": "number", "minimum": 0, "maximum": 1}
              }
            }
          },
          "bands": {
            "type": "object",
            "additionalProperties": false,
            "required": ["PASS", "FAIL"],
            "properties": {
              "PASS": {"type": "number", "minimum": 0, "maximum": 1},
              "MARGINAL": {"type": "number", "minimum": 0, "maximum": 1},
              "FAIL": {"type": "number", "minimum": 0, "maximum": 1},
              "unsettled": {"type": "number", "minimum": 0, "maximum": 1}
            }
          },
          "rule": {"enum": ["any", "worst", "mean", "sum"]},
          "units": {
            "type": "object",
            "additionalProperties": {
              "allOf": [
                {"$ref": "#/$defs/unit_detail"},
                {"$ref": "#/$defs/unit_detail_values"},
                {
                  "properties": {
                    "type": {"const": "hits"}
                  }
                }
              ]
            }
          }
        }
      }
    },
    {
      "if": {
        "properties": {
          "type": {"const": "label"}
        },
        "required": ["type"]
      },
      "then": {
        "required": ["kind"],
        "properties": {
          "kind": {"enum": ["yesno", "choice", "levels"]},
          "distribution": {
            "type": "object",
            "additionalProperties": {"type": "number", "minimum": 0, "maximum": 1}
          },
          "bands": {
            "anyOf": [
              {"type": "null"},
              {
                "type": "object",
                "additionalProperties": false,
                "required": ["PASS", "FAIL"],
                "properties": {
                  "PASS": {"type": "number", "minimum": 0, "maximum": 1},
                  "FAIL": {"type": "number", "minimum": 0, "maximum": 1}
                }
              }
            ]
          },
          "rule": {"enum": ["any", "worst", "mean"]}
        },
        "allOf": [
          {
            "if": {
              "properties": {
                "kind": {"const": "yesno"}
              },
              "required": ["kind"]
            },
            "then": {
              "properties": {
                "units": {
                  "type": "object",
                  "additionalProperties": {
                    "allOf": [
                      {"$ref": "#/$defs/unit_detail"},
                      {"$ref": "#/$defs/unit_detail_values"},
                      {
                        "properties": {
                          "type": {"const": "label"},
                          "kind": {"const": "yesno"}
                        }
                      }
                    ]
                  }
                }
              }
            }
          },
          {
            "if": {
              "properties": {
                "kind": {"const": "choice"}
              },
              "required": ["kind"]
            },
            "then": {
              "properties": {
                "units": {
                  "type": "object",
                  "additionalProperties": {
                    "allOf": [
                      {"$ref": "#/$defs/unit_detail"},
                      {"$ref": "#/$defs/unit_detail_values"},
                      {
                        "properties": {
                          "type": {"const": "label"},
                          "kind": {"const": "choice"}
                        }
                      }
                    ]
                  }
                }
              }
            }
          },
          {
            "if": {
              "properties": {
                "kind": {"const": "levels"}
              },
              "required": ["kind"]
            },
            "then": {
              "properties": {
                "units": {
                  "type": "object",
                  "additionalProperties": {
                    "allOf": [
                      {"$ref": "#/$defs/unit_detail"},
                      {"$ref": "#/$defs/unit_detail_values"},
                      {
                        "properties": {
                          "type": {"const": "label"},
                          "kind": {"const": "levels"}
                        }
                      }
                    ]
                  }
                }
              }
            }
          }
        ]
      }
    },
    {
      "if": {
        "properties": {
          "type": {"const": "value"}
        },
        "required": ["type"]
      },
      "then": {
        "not": {
          "anyOf": [
            {"required": ["distribution"]},
            {"required": ["bands"]},
            {"required": ["point"]}
          ]
        },
        "properties": {
          "format": {"enum": ["text", "number", "date"]},
          "rule": {"enum": ["any", "worst"]},
          "units": {
            "type": "object",
            "additionalProperties": {
              "allOf": [
                {"$ref": "#/$defs/unit_detail"},
                {"$ref": "#/$defs/unit_detail_values"},
                {
                  "properties": {
                    "type": {"const": "value"}
                  }
                }
              ]
            }
          }
        },
        "allOf": [
          {
            "description": "found ⇔ a value: null when it is not on the page",
            "if": {
              "properties": {
                "found": {"const": true}
              },
              "required": ["found"]
            },
            "then": {
              "properties": {
                "value": {"type": ["string", "number"]}
              }
            },
            "else": {
              "properties": {
                "value": {"type": "null"}
              }
            }
          },
          {
            "if": {
              "properties": {
                "format": {"const": "number"}
              },
              "required": ["format"]
            },
            "then": {
              "properties": {
                "value": {"type": ["number", "null"]}
              }
            },
            "else": {
              "properties": {
                "value": {"type": ["string", "null"]}
              }
            }
          },
          {
            "if": {
              "properties": {
                "format": {"const": "date"}
              },
              "required": ["format"]
            },
            "then": {
              "properties": {
                "value": {
                  "anyOf": [
                    {"type": "null"},
                    {"type": "string", "pattern": "^[0-9]{4}-[0-9]{2}-[0-9]{2}$"}
                  ]
                }
              }
            }
          },
          {
            "if": {
              "properties": {
                "format": {"const": "text"}
              },
              "required": ["format"]
            },
            "then": {
              "properties": {
                "units": {
                  "type": "object",
                  "additionalProperties": {
                    "properties": {
                      "format": {"const": "text"}
                    }
                  }
                }
              }
            }
          },
          {
            "if": {
              "properties": {
                "format": {"const": "number"}
              },
              "required": ["format"]
            },
            "then": {
              "properties": {
                "units": {
                  "type": "object",
                  "additionalProperties": {
                    "properties": {
                      "format": {"const": "number"}
                    }
                  }
                }
              }
            }
          },
          {
            "if": {
              "properties": {
                "format": {"const": "date"}
              },
              "required": ["format"]
            },
            "then": {
              "properties": {
                "units": {
                  "type": "object",
                  "additionalProperties": {
                    "properties": {
                      "format": {"const": "date"}
                    }
                  }
                }
              }
            }
          }
        ]
      }
    },
    {
      "if": {
        "allOf": [
          {
            "not": {"required": ["rule"]}
          },
          {
            "not": {
              "properties": {
                "type": {"const": "value"}
              },
              "required": ["type"]
            }
          }
        ]
      },
      "then": {
        "required": ["distribution", "bands"],
        "not": {"required": ["units"]}
      }
    },
    {
      "if": {
        "required": ["rule", "type"],
        "properties": {
          "type": {"enum": ["rating", "hits"]}
        }
      },
      "then": {
        "not": {
          "anyOf": [
            {"required": ["distribution"]},
            {"required": ["bands"]}
          ]
        }
      }
    }
  ]
}
```

### <a id="def-unit_entry"></a>`unit_entry`

```json
{
  "type": "object",
  "description": "One unit: one item (or, document scope, one document)",
  "additionalProperties": false,
  "required": [
    "item",
    "document",
    "page",
    "status",
    "score",
    "verdict",
    "confidence",
    "reason",
    "detail",
    "error",
    "regions",
    "text_layer"
  ],
  "properties": {
    "item": {
      "type": ["integer", "null"],
      "description": "The global item; null for a document-scope unit"
    },
    "document": {"type": "integer", "minimum": 0},
    "page": {
      "type": ["integer", "null"],
      "description": "Within its document; null for a document-scope unit"
    },
    "items": {
      "type": "array",
      "items": {"type": "integer"},
      "description": "Document scope: the items it searched"
    },
    "status": {"enum": ["ok", "error", "skipped"]},
    "score": {
      "type": ["number", "null"],
      "minimum": 1,
      "maximum": 10,
      "description": "1-10; a mean's is unrounded"
    },
    "verdict": {
      "anyOf": [
        {"type": "null"},
        {"enum": ["PASS", "MARGINAL", "FAIL"]}
      ]
    },
    "confidence": {"type": ["integer", "null"], "minimum": 0, "maximum": 100},
    "reason": {"type": "string"},
    "detail": {"description": "The criterion's method's detail (see the criterion)"},
    "error": {"type": ["string", "null"]},
    "regions": {
      "type": "integer",
      "minimum": 0,
      "description": "A COUNT of the unit's regions (the geometry is the criterion's `regions`)"
    },
    "text_layer": {
      "anyOf": [
        {"type": "null"},
        {"$ref": "#/$defs/text_link"}
      ]
    },
    "localization": {"$ref": "#/$defs/localization"}
  }
}
```

### <a id="def-unit_type_entry"></a>`unit_type_entry`

```json
{
  "description": "Holds for every criterion entry: every `detail.unit` in it — the entry's, each member's in `detail.aggregate.units` (nested), every item's — is a unit (`unit_detail`, its values `unit_detail_values`), its `type` is `options_used.answer.type` (llm, text) or `rating` (cv, detector; a cv criterion's llm fallback) a label's `kind` the option's kind and a value's `format` the option's format; the entry's own detail.unit carries no `units` (its members' are the aggregate block's) and an item's is the unit's own (no `units`; no `rule` either, unless the item is a guided hits, label or value answer — `detail.reference.applied` — combined by options.reference.combine any / all, whose unit is the kept call's tagged with that rule (all reads as worst) as a level's unit is; a guided `mean` POOLS its calls into one answer judged as one is — the user's rule C, units.pooling.pool_readouts / pool_stated — so its unit is one answer's, untagged; the calls' units in `detail.reference.calls[].unit` / `escalation_calls[].unit`) — units.detail.report / units.detail.handed_up",
  "allOf": [
    {
      "properties": {
        "detail": {
          "properties": {
            "unit": {
              "allOf": [
                {
                  "allOf": [
                    {"$ref": "#/$defs/unit_detail"},
                    {"$ref": "#/$defs/unit_detail_values"}
                  ]
                },
                {
                  "not": {"required": ["units"]}
                }
              ]
            },
            "aggregate": {
              "properties": {
                "units": {
                  "additionalProperties": {
                    "allOf": [
                      {"$ref": "#/$defs/unit_detail"},
                      {"$ref": "#/$defs/unit_detail_values"}
                    ]
                  }
                }
              }
            }
          }
        },
        "items": {
          "items": {
            "properties": {
              "detail": {
                "properties": {
                  "unit": {
                    "allOf": [
                      {
                        "allOf": [
                          {"$ref": "#/$defs/unit_detail"},
                          {"$ref": "#/$defs/unit_detail_values"}
                        ]
                      },
                      {
                        "not": {"required": ["units"]}
                      }
                    ]
                  }
                }
              }
            },
            "if": {
              "required": ["detail"],
              "properties": {
                "detail": {
                  "required": ["reference"],
                  "properties": {
                    "reference": {
                      "required": ["applied"],
                      "properties": {
                        "applied": {"const": true}
                      }
                    }
                  }
                }
              }
            },
            "else": {
              "properties": {
                "detail": {
                  "properties": {
                    "unit": {
                      "not": {"required": ["rule"]}
                    }
                  }
                }
              }
            }
          }
        }
      }
    },
    {
      "if": {
        "required": ["options_used"],
        "properties": {
          "options_used": {"required": ["answer"]}
        }
      },
      "then": {
        "allOf": [
          {
            "if": {
              "required": ["options_used"],
              "properties": {
                "options_used": {
                  "required": ["answer"],
                  "properties": {
                    "answer": {
                      "required": ["type"],
                      "properties": {
                        "type": {"const": "rating"}
                      }
                    }
                  }
                }
              }
            },
            "then": {
              "properties": {
                "detail": {
                  "properties": {
                    "unit": {
                      "anyOf": [
                        {"type": "null"},
                        {
                          "properties": {
                            "type": {"const": "rating"}
                          }
                        }
                      ]
                    },
                    "aggregate": {
                      "properties": {
                        "units": {
                          "additionalProperties": {
                            "anyOf": [
                              {"type": "null"},
                              {
                                "properties": {
                                  "type": {"const": "rating"}
                                }
                              }
                            ]
                          }
                        }
                      }
                    }
                  }
                },
                "items": {
                  "items": {
                    "properties": {
                      "detail": {
                        "properties": {
                          "unit": {
                            "anyOf": [
                              {"type": "null"},
                              {
                                "properties": {
                                  "type": {"const": "rating"}
                                }
                              }
                            ]
                          }
                        }
                      }
                    }
                  }
                }
              }
            }
          },
          {
            "if": {
              "required": ["options_used"],
              "properties": {
                "options_used": {
                  "required": ["answer"],
                  "properties": {
                    "answer": {
                      "required": ["type"],
                      "properties": {
                        "type": {"const": "hits"}
                      }
                    }
                  }
                }
              }
            },
            "then": {
              "properties": {
                "detail": {
                  "properties": {
                    "unit": {
                      "anyOf": [
                        {"type": "null"},
                        {
                          "properties": {
                            "type": {"const": "hits"}
                          }
                        }
                      ]
                    },
                    "aggregate": {
                      "properties": {
                        "units": {
                          "additionalProperties": {
                            "anyOf": [
                              {"type": "null"},
                              {
                                "properties": {
                                  "type": {"const": "hits"}
                                }
                              }
                            ]
                          }
                        }
                      }
                    }
                  }
                },
                "items": {
                  "items": {
                    "properties": {
                      "detail": {
                        "properties": {
                          "unit": {
                            "anyOf": [
                              {"type": "null"},
                              {
                                "properties": {
                                  "type": {"const": "hits"}
                                }
                              }
                            ]
                          }
                        }
                      }
                    }
                  }
                }
              }
            }
          },
          {
            "if": {
              "required": ["options_used"],
              "properties": {
                "options_used": {
                  "required": ["answer"],
                  "properties": {
                    "answer": {
                      "required": ["type"],
                      "properties": {
                        "type": {"const": "label"}
                      }
                    }
                  }
                }
              }
            },
            "then": {
              "properties": {
                "detail": {
                  "properties": {
                    "unit": {
                      "anyOf": [
                        {"type": "null"},
                        {
                          "properties": {
                            "type": {"const": "label"}
                          }
                        }
                      ]
                    },
                    "aggregate": {
                      "properties": {
                        "units": {
                          "additionalProperties": {
                            "anyOf": [
                              {"type": "null"},
                              {
                                "properties": {
                                  "type": {"const": "label"}
                                }
                              }
                            ]
                          }
                        }
                      }
                    }
                  }
                },
                "items": {
                  "items": {
                    "properties": {
                      "detail": {
                        "properties": {
                          "unit": {
                            "anyOf": [
                              {"type": "null"},
                              {
                                "properties": {
                                  "type": {"const": "label"}
                                }
                              }
                            ]
                          }
                        }
                      }
                    }
                  }
                }
              }
            }
          },
          {
            "if": {
              "required": ["options_used"],
              "properties": {
                "options_used": {
                  "required": ["answer"],
                  "properties": {
                    "answer": {
                      "required": ["kind"],
                      "properties": {
                        "kind": {"const": "yesno"}
                      }
                    }
                  }
                }
              }
            },
            "then": {
              "properties": {
                "detail": {
                  "properties": {
                    "unit": {
                      "anyOf": [
                        {"type": "null"},
                        {
                          "properties": {
                            "kind": {"const": "yesno"}
                          }
                        }
                      ]
                    },
                    "aggregate": {
                      "properties": {
                        "units": {
                          "additionalProperties": {
                            "anyOf": [
                              {"type": "null"},
                              {
                                "properties": {
                                  "kind": {"const": "yesno"}
                                }
                              }
                            ]
                          }
                        }
                      }
                    }
                  }
                },
                "items": {
                  "items": {
                    "properties": {
                      "detail": {
                        "properties": {
                          "unit": {
                            "anyOf": [
                              {"type": "null"},
                              {
                                "properties": {
                                  "kind": {"const": "yesno"}
                                }
                              }
                            ]
                          }
                        }
                      }
                    }
                  }
                }
              }
            }
          },
          {
            "if": {
              "required": ["options_used"],
              "properties": {
                "options_used": {
                  "required": ["answer"],
                  "properties": {
                    "answer": {
                      "required": ["kind"],
                      "properties": {
                        "kind": {"const": "choice"}
                      }
                    }
                  }
                }
              }
            },
            "then": {
              "properties": {
                "detail": {
                  "properties": {
                    "unit": {
                      "anyOf": [
                        {"type": "null"},
                        {
                          "properties": {
                            "kind": {"const": "choice"}
                          }
                        }
                      ]
                    },
                    "aggregate": {
                      "properties": {
                        "units": {
                          "additionalProperties": {
                            "anyOf": [
                              {"type": "null"},
                              {
                                "properties": {
                                  "kind": {"const": "choice"}
                                }
                              }
                            ]
                          }
                        }
                      }
                    }
                  }
                },
                "items": {
                  "items": {
                    "properties": {
                      "detail": {
                        "properties": {
                          "unit": {
                            "anyOf": [
                              {"type": "null"},
                              {
                                "properties": {
                                  "kind": {"const": "choice"}
                                }
                              }
                            ]
                          }
                        }
                      }
                    }
                  }
                }
              }
            }
          },
          {
            "if": {
              "required": ["options_used"],
              "properties": {
                "options_used": {
                  "required": ["answer"],
                  "properties": {
                    "answer": {
                      "required": ["kind"],
                      "properties": {
                        "kind": {"const": "levels"}
                      }
                    }
                  }
                }
              }
            },
            "then": {
              "properties": {
                "detail": {
                  "properties": {
                    "unit": {
                      "anyOf": [
                        {"type": "null"},
                        {
                          "properties": {
                            "kind": {"const": "levels"}
                          }
                        }
                      ]
                    },
                    "aggregate": {
                      "properties": {
                        "units": {
                          "additionalProperties": {
                            "anyOf": [
                              {"type": "null"},
                              {
                                "properties": {
                                  "kind": {"const": "levels"}
                                }
                              }
                            ]
                          }
                        }
                      }
                    }
                  }
                },
                "items": {
                  "items": {
                    "properties": {
                      "detail": {
                        "properties": {
                          "unit": {
                            "anyOf": [
                              {"type": "null"},
                              {
                                "properties": {
                                  "kind": {"const": "levels"}
                                }
                              }
                            ]
                          }
                        }
                      }
                    }
                  }
                }
              }
            }
          },
          {
            "if": {
              "required": ["options_used"],
              "properties": {
                "options_used": {
                  "required": ["answer"],
                  "properties": {
                    "answer": {
                      "required": ["type"],
                      "properties": {
                        "type": {"const": "value"}
                      }
                    }
                  }
                }
              }
            },
            "then": {
              "properties": {
                "detail": {
                  "properties": {
                    "unit": {
                      "anyOf": [
                        {"type": "null"},
                        {
                          "properties": {
                            "type": {"const": "value"}
                          }
                        }
                      ]
                    },
                    "aggregate": {
                      "properties": {
                        "units": {
                          "additionalProperties": {
                            "anyOf": [
                              {"type": "null"},
                              {
                                "properties": {
                                  "type": {"const": "value"}
                                }
                              }
                            ]
                          }
                        }
                      }
                    }
                  }
                },
                "items": {
                  "items": {
                    "properties": {
                      "detail": {
                        "properties": {
                          "unit": {
                            "anyOf": [
                              {"type": "null"},
                              {
                                "properties": {
                                  "type": {"const": "value"}
                                }
                              }
                            ]
                          }
                        }
                      }
                    }
                  }
                }
              }
            }
          },
          {
            "if": {
              "required": ["options_used"],
              "properties": {
                "options_used": {
                  "required": ["answer"],
                  "properties": {
                    "answer": {
                      "required": ["format"],
                      "properties": {
                        "format": {"const": "text"}
                      }
                    }
                  }
                }
              }
            },
            "then": {
              "properties": {
                "detail": {
                  "properties": {
                    "unit": {
                      "anyOf": [
                        {"type": "null"},
                        {
                          "properties": {
                            "format": {"const": "text"}
                          }
                        }
                      ]
                    },
                    "aggregate": {
                      "properties": {
                        "units": {
                          "additionalProperties": {
                            "anyOf": [
                              {"type": "null"},
                              {
                                "properties": {
                                  "format": {"const": "text"}
                                }
                              }
                            ]
                          }
                        }
                      }
                    }
                  }
                },
                "items": {
                  "items": {
                    "properties": {
                      "detail": {
                        "properties": {
                          "unit": {
                            "anyOf": [
                              {"type": "null"},
                              {
                                "properties": {
                                  "format": {"const": "text"}
                                }
                              }
                            ]
                          }
                        }
                      }
                    }
                  }
                }
              }
            }
          },
          {
            "if": {
              "required": ["options_used"],
              "properties": {
                "options_used": {
                  "required": ["answer"],
                  "properties": {
                    "answer": {
                      "required": ["format"],
                      "properties": {
                        "format": {"const": "number"}
                      }
                    }
                  }
                }
              }
            },
            "then": {
              "properties": {
                "detail": {
                  "properties": {
                    "unit": {
                      "anyOf": [
                        {"type": "null"},
                        {
                          "properties": {
                            "format": {"const": "number"}
                          }
                        }
                      ]
                    },
                    "aggregate": {
                      "properties": {
                        "units": {
                          "additionalProperties": {
                            "anyOf": [
                              {"type": "null"},
                              {
                                "properties": {
                                  "format": {"const": "number"}
                                }
                              }
                            ]
                          }
                        }
                      }
                    }
                  }
                },
                "items": {
                  "items": {
                    "properties": {
                      "detail": {
                        "properties": {
                          "unit": {
                            "anyOf": [
                              {"type": "null"},
                              {
                                "properties": {
                                  "format": {"const": "number"}
                                }
                              }
                            ]
                          }
                        }
                      }
                    }
                  }
                }
              }
            }
          },
          {
            "if": {
              "required": ["options_used"],
              "properties": {
                "options_used": {
                  "required": ["answer"],
                  "properties": {
                    "answer": {
                      "required": ["format"],
                      "properties": {
                        "format": {"const": "date"}
                      }
                    }
                  }
                }
              }
            },
            "then": {
              "properties": {
                "detail": {
                  "properties": {
                    "unit": {
                      "anyOf": [
                        {"type": "null"},
                        {
                          "properties": {
                            "format": {"const": "date"}
                          }
                        }
                      ]
                    },
                    "aggregate": {
                      "properties": {
                        "units": {
                          "additionalProperties": {
                            "anyOf": [
                              {"type": "null"},
                              {
                                "properties": {
                                  "format": {"const": "date"}
                                }
                              }
                            ]
                          }
                        }
                      }
                    }
                  }
                },
                "items": {
                  "items": {
                    "properties": {
                      "detail": {
                        "properties": {
                          "unit": {
                            "anyOf": [
                              {"type": "null"},
                              {
                                "properties": {
                                  "format": {"const": "date"}
                                }
                              }
                            ]
                          }
                        }
                      }
                    }
                  }
                }
              }
            }
          }
        ]
      },
      "else": {
        "properties": {
          "detail": {
            "properties": {
              "unit": {
                "anyOf": [
                  {"type": "null"},
                  {
                    "properties": {
                      "type": {"const": "rating"}
                    }
                  }
                ]
              },
              "aggregate": {
                "properties": {
                  "units": {
                    "additionalProperties": {
                      "anyOf": [
                        {"type": "null"},
                        {
                          "properties": {
                            "type": {"const": "rating"}
                          }
                        }
                      ]
                    }
                  }
                }
              }
            }
          },
          "items": {
            "items": {
              "properties": {
                "detail": {
                  "properties": {
                    "unit": {
                      "anyOf": [
                        {"type": "null"},
                        {
                          "properties": {
                            "type": {"const": "rating"}
                          }
                        }
                      ]
                    }
                  }
                }
              }
            }
          }
        }
      }
    }
  ]
}
```

### <a id="def-usage_totals_fields"></a>`usage_totals_fields`

```json
{
  "properties": {
    "calls": {"type": "integer", "minimum": 0},
    "errors": {"type": "integer", "minimum": 0},
    "seconds": {"type": "number", "minimum": 0},
    "prompt_tokens": {"type": ["integer", "null"]},
    "cached_tokens": {"type": ["integer", "null"]},
    "completion_tokens": {"type": ["integer", "null"]},
    "reasoning_tokens": {"type": ["integer", "null"]},
    "total_tokens": {"type": ["integer", "null"]}
  }
}
```

### <a id="def-value_answer_detail"></a>`value_answer_detail`

```json
{
  "$comment": "generated from analysis.llm_eval.VALUE_DETAIL_FIELDS — do not edit",
  "type": "object",
  "description": "`detail.answer` of an llm value answer (options.answer {type: value, format}): the value read off the page — text, a JSON number or an ISO date, null when not found — what the model wrote and how (a written readout's tokens, or stated); an aggregate's is the kept member's (any / worst / all)",
  "additionalProperties": false,
  "required": [
    "type",
    "format",
    "value",
    "written",
    "found",
    "confidence",
    "source",
    "written_tokens",
    "stated_defaulted"
  ],
  "properties": {
    "type": {"type": "string", "description": "value."},
    "format": {
      "type": "string",
      "description": "text | number | date — options.answer.format as resolved."
    },
    "value": {
      "type": ["string", "number", "null"],
      "description": "The value read: text — the string exactly as the model wrote it, only trimmed at both ends (symbols, composition and line breaks kept); number — a JSON number in plain notation, never an exponent (an int when whole, else a decimal equal to what was written); date — YYYY-MM-DD. Null when it is not on the page. At an aggregate level, the kept member's."
    },
    "written": {
      "type": ["string", "null"],
      "description": "The answer exactly as the model wrote it, untrimmed: a readout's whole written text ('' for the empty answer that is not found), a stated answer's `value` (a JSON number as its plain decimal text). For a number it keeps what the JSON number cannot ('7.60'). Null when a stated answer wrote null."
    },
    "found": {
      "type": "boolean",
      "description": "The value is on the page — the verdict: PASS (score 10) when found, FAIL (score 1) when not."
    },
    "confidence": {
      "type": "integer",
      "description": "0-100. A readout: 100 × the probability of the whole written answer — the product of its written tokens' probabilities (`written_tokens`; the empty answer's too: its end token's), uncalibrated (no fast.calibration.value leaf yet); a stated answer: the stated number. At an aggregate level, the kept member's own."
    },
    "source": {"type": "string", "description": "readout | stated."},
    "written_tokens": {
      "type": ["array", "null"],
      "description": "A readout's written tokens in order — [{token, p}], each token's text and probability (rounded), the end token included where the server lists it (common.logprobs.written_tokens): the data `confidence` is the product of. Null for a stated answer."
    },
    "stated_defaulted": {
      "type": ["boolean", "null"],
      "description": "A stated answer's confidence was missing and made up (50); null for a readout."
    }
  }
}
```

### <a id="def-value_unit_detail"></a>`value_unit_detail`

```json
{
  "$comment": "generated from units.detail.UNIT_DETAIL['value'] — do not edit",
  "type": "object",
  "description": "`detail.unit` of a value unit or level",
  "additionalProperties": false,
  "required": ["type", "format", "value", "found"],
  "properties": {
    "type": {"type": "string", "description": "value."},
    "format": {"type": "string", "description": "text, number or date (options.answer.format)."},
    "value": {
      "type": ["string", "number", "null"],
      "description": "The value read, as detail.answer.value stores it (text: a string; number: a JSON number in plain notation; date: YYYY-MM-DD); null when it is not on the page: a unit's own, or the kept member's."
    },
    "found": {
      "type": "boolean",
      "description": "Whether the value was on the page — the verdict (PASS when found, FAIL when not): a unit's own, or the kept member's (any: the first member that found it; worst / all: the first that did not)."
    },
    "rule": {
      "type": "string",
      "description": "The level's rule (any, worst — all is its alias): it kept a member, whose unit is in detail.aggregate.units. A guided answer's rule is options.reference.combine's any / worst (all reads as worst): its calls' own units are in detail.reference.calls[].unit (an adaptive escalation's in detail.reference.escalation_calls[].unit). A guided mean pools its calls into ONE answer judged as one is (units.pooling.pool_readouts / pool_stated): its unit carries no rule. (present only when an aggregate level, or a guided hits / label / value answer (detail.reference applied) combined by options.reference.combine any / all, an item's unit included)"
    },
    "units": {
      "type": "object",
      "description": "This level's members' units, by member label, each as its level handed it up (nested the same way) — every member's own data, for a formula to be computed again. (present only when a level handed up to the next one (an entry of detail.aggregate.units))",
      "additionalProperties": true
    }
  }
}
```

### <a id="def-verdict"></a>`verdict`

```json
{
  "enum": ["PASS", "MARGINAL", "FAIL"],
  "description": "From the score: PASS, MARGINAL or FAIL (§ Verdict thresholds)"
}
```

### <a id="def-whole_detail_aggregate"></a>`whole_detail_aggregate`

```json
{
  "$ref": "#/$defs/aggregate_block",
  "description": "`detail.aggregate` of a detail in the full shape: any rule, but not a judged `mean`'s (rule `mean` with `from` null) -- a label without a verdict (a choice / levels without pass.labels) keeps its first member's whole detail under `mean`, and `from` names it; any / worst / all always name the member kept (analysis.aggregate.aggregate_level)",
  "if": {
    "required": ["rule"],
    "properties": {
      "rule": {"enum": ["any", "worst", "all"]}
    }
  },
  "then": {
    "properties": {
      "from": {"type": "string"}
    }
  },
  "not": {
    "required": ["rule", "from"],
    "properties": {
      "rule": {"const": "mean"},
      "from": {"type": "null"}
    }
  }
}
```

### <a id="def-whole_detail_entry"></a>`whole_detail_entry`

```json
{
  "description": "Holds for a criterion entry whose `detail` can only be in the full shape (or null), whatever its keys: a label without a verdict (`no_verdict_entry`: its `mean` keeps a member's whole detail), or a documents-level any / worst / all when the `pages` rule is neither `mean` nor `sum` (null under `scope: \"document\"`) -- only a judged pages `mean` hands the documents level a stable-keys answer to keep whole (a document of one page passes its page's full detail through) (analysis.aggregate.aggregate_level)",
  "anyOf": [
    {"$ref": "#/$defs/no_verdict_entry"},
    {
      "properties": {
        "detail": {
          "required": ["aggregate"],
          "properties": {
            "aggregate": {
              "properties": {
                "rule": {"enum": ["any", "worst", "all"]},
                "level": {"const": "documents"}
              }
            }
          }
        },
        "aggregate_used": {
          "properties": {
            "pages": {
              "not": {"enum": ["mean", "sum"]}
            }
          }
        }
      }
    }
  ]
}
```
