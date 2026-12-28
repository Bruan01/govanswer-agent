"""Compatibility entry points for the original interpretation module."""

from .interpretation import interpret_pending_matter, interpret_turn_for_workflow, interpret_turn_v1


__all__ = ["interpret_pending_matter", "interpret_turn_for_workflow", "interpret_turn_v1"]
