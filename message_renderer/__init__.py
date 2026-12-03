"""Approved-template customer message renderer for the Silent Analyst simulation."""

from .render import (REGISTRY_VERSION, TOOL_SCHEMA, RenderError, allowed_template_ids, call,
                     compute_registry_version, render, scan_slots, scan_text,
                     template_fingerprint, token_lists, validate_registry)

__all__ = ["REGISTRY_VERSION", "TOOL_SCHEMA", "RenderError", "allowed_template_ids", "call",
           "compute_registry_version", "render", "scan_slots", "scan_text",
           "template_fingerprint", "token_lists", "validate_registry"]
