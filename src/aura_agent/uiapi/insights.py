"""Insights routes — re-exports from safety.py."""

from .safety import (  # noqa: F401 — re-exports
    insights_overview,
    models_list,
    options_list,
    options_set,
    safety_key,
    safety_overview,
    setup_state,
)
