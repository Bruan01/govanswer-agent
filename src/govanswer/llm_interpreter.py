"""Compatibility entry points for the model-assisted interpreter."""

from .interpretation.llm_interpreter import (
    interpret_turn_hybrid_v1,
    interpret_turn_llm_for_workflow,
    interpret_turn_llm_v1,
)


__all__ = ["interpret_turn_hybrid_v1", "interpret_turn_llm_for_workflow", "interpret_turn_llm_v1"]
