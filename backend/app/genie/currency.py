"""Normalize monetary amounts to Indian rupees in Genie replies."""

from __future__ import annotations

import re

_DOLLAR_AMOUNT = re.compile(r"\$\s*(\d+(?:,\d{3})*(?:\.\d+)?)")


def normalize_inr_amounts(text: str) -> str:
    """Replace dollar-formatted amounts with rupees. Leave unrelated text unchanged."""
    return _DOLLAR_AMOUNT.sub(lambda match: f"₹{match.group(1)}", text)
