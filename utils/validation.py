"""
Strict Server-Side Input Validation Utilities for WarrantyVault
Rejects negative numbers, NaN, positive/negative infinity, invalid numeric strings,
and invalid or out-of-boundary calendar dates.
"""

import math
from datetime import date


def parse_finite_float(val, min_val=None, max_val=None, allow_none=True, field_name="Value") -> tuple[bool, float | None, str | None]:
    """
    Parses a string or number into a finite float.
    Rejects NaN, +inf, -inf, non-numeric strings, and out-of-range values.
    Preserves valid zero (0.0).

    Returns:
    - (True, float_val, None) on success.
    - (False, None, error_message) on failure.
    """
    if val is None or (isinstance(val, str) and not val.strip()):
        if allow_none:
            return True, None, None
        return False, None, f"{field_name} is required."

    if isinstance(val, (int, float)):
        num = float(val)
    elif isinstance(val, str):
        val_str = val.strip()
        # Strictly reject textual representations of NaN and Infinity
        if val_str.lower() in ('nan', '+nan', '-nan', 'inf', '+inf', '-inf', 'infinity', '+infinity', '-infinity'):
            return False, None, f"{field_name} must be a valid finite number."
        try:
            num = float(val_str)
        except (ValueError, TypeError):
            return False, None, f"{field_name} must be a valid numeric amount."
    else:
        return False, None, f"Invalid data type for {field_name}."

    if not math.isfinite(num) or math.isnan(num):
        return False, None, f"{field_name} must be a finite real number."

    if min_val is not None and num < min_val:
        if min_val in (0, 0.0):
            return False, None, f"{field_name} cannot be negative."
        return False, None, f"{field_name} cannot be less than {min_val}."

    if max_val is not None and num > max_val:
        return False, None, f"{field_name} cannot exceed {max_val}."

    return True, num, None


def parse_finite_int(val, min_val=None, max_val=None, allow_none=False, field_name="Value") -> tuple[bool, int | None, str | None]:
    """
    Parses a string or number into a finite integer.
    Rejects NaN, inf, floating point fractions, non-numeric strings, and out-of-range values.
    Preserves valid zero (0).

    Returns:
    - (True, int_val, None) on success.
    - (False, None, error_message) on failure.
    """
    if val is None or (isinstance(val, str) and not val.strip()):
        if allow_none:
            return True, None, None
        return False, None, f"{field_name} is required."

    val_str = str(val).strip()
    if val_str.lower() in ('nan', '+nan', '-nan', 'inf', '+inf', '-inf', 'infinity', '+infinity', '-infinity'):
        return False, None, f"{field_name} must be a valid integer."

    try:
        # Require pure integer syntax to prevent silent truncation of decimals (e.g. '12.8')
        num = int(val_str)
    except (ValueError, TypeError):
        return False, None, f"{field_name} must be a valid whole number (integer)."

    if min_val is not None and num < min_val:
        if min_val in (0, 0.0):
            return False, None, f"{field_name} cannot be negative."
        return False, None, f"{field_name} cannot be less than {min_val}."

    if max_val is not None and num > max_val:
        return False, None, f"{field_name} cannot exceed {max_val}."

    return True, num, None


def parse_iso_date(val, allow_future=False, min_year=1900, max_year=2100, field_name="Date") -> tuple[bool, date | None, str | None]:
    """
    Parses an ISO 8601 date string (YYYY-MM-DD).
    Validates calendar boundaries, leap year validity, and sensible historical/future limits.

    Returns:
    - (True, date_obj, None) on success.
    - (False, None, error_message) on failure.
    """
    if val is None or (isinstance(val, str) and not val.strip()):
        return False, None, f"{field_name} is required."

    if isinstance(val, date):
        parsed = val
    elif isinstance(val, str):
        val_str = val.strip()
        try:
            parsed = date.fromisoformat(val_str)
        except (ValueError, TypeError):
            return False, None, f"{field_name} must be in valid YYYY-MM-DD format."
    else:
        return False, None, f"Invalid data type for {field_name}."

    if parsed.year < min_year or parsed.year > max_year:
        return False, None, f"{field_name} year must be between {min_year} and {max_year}."

    if not allow_future and parsed > date.today():
        return False, None, f"{field_name} cannot be in the future."

    return True, parsed, None
