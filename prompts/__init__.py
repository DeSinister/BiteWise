"""Prompt templates and schemas for BiteWise LLM analysis."""

from .dietary_analysis import (
    SCORE_CATEGORIES,
    SYSTEM_PROMPT,
    build_user_message,
    validate_analysis_payload,
)
from .intake import (
    PROFILE_EXTRACT_SYSTEM,
    SEARCH_REWRITE_SYSTEM,
    SUGGEST_PRODUCTS_SYSTEM,
    build_profile_extract_message,
    build_search_rewrite_message,
    build_suggest_products_message,
    validate_extracted_profile,
    validate_search_alternatives,
    validate_suggestion_queries,
    infer_suggestion_mode,
    filter_queries_for_mode,
    normalize_suggestion_mode,
)

__all__ = [
    "SCORE_CATEGORIES",
    "SYSTEM_PROMPT",
    "build_user_message",
    "validate_analysis_payload",
    "PROFILE_EXTRACT_SYSTEM",
    "SUGGEST_PRODUCTS_SYSTEM",
    "SEARCH_REWRITE_SYSTEM",
    "build_profile_extract_message",
    "build_search_rewrite_message",
    "build_suggest_products_message",
    "validate_extracted_profile",
    "validate_search_alternatives",
    "validate_suggestion_queries",
    "infer_suggestion_mode",
    "filter_queries_for_mode",
    "normalize_suggestion_mode",
]
