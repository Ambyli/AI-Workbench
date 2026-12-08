"""common.chat — the pieces of an OpenAI-compatible chat-completions call any model client needs.

    completion    reading a response body: token usage counts (``count``,
                  ``usage_counts``), the JSON object in a choice's content
                  (``parse_content``), dropping the logprob payload once read
                  (``drop_logprobs``), recognising a server's ``top_logprobs``
                  refusal (``refused_top_logprobs``)

Stdlib only. A caller imports the module it means (``from common.chat import completion``);
the names are also exported here. Used by ``classifier`` (``llm/client.py``, ``llm/usage.py``).
"""

from .completion import count, drop_logprobs, parse_content, refused_top_logprobs, usage_counts

__all__ = ["count", "drop_logprobs", "parse_content", "refused_top_logprobs", "usage_counts"]
