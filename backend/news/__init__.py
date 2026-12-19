"""Collect editorial candidates locally. No publication or delivery side effects."""


class NewsError(Exception):
    """A safe diagnostic for the operator. Never include personal text or credentials."""
