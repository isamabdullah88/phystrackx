"""
units.py

Reads a length typed for the scale ruler, such as "50 cm" or "2.5m". The number sets the
ruler's real-world length, and the unit (if any) is shown on the ruler, in the plots, and in
the labels.

Author: Isam Balghari
"""

import re

# A number, then an optional unit: letters and symbols such as µ, ^, / (no spaces, no digits first)
_LENGTH = re.compile(r"\s*([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)\s*([^\s\d.+\-][^\s]*)?\s*")


def parse_length(text: str) -> tuple[float, str]:
    """
    Splits a typed length into its value and unit.

    Returns:
        (value, unit): "50 cm" -> (50.0, "cm"), "50" -> (50.0, "").

    Raises:
        ValueError: If there is no number, or the value is not above zero.
    """
    match = _LENGTH.fullmatch(text)
    if not match:
        raise ValueError(f"Not a length: {text!r}")
    value = float(match.group(1))
    if not value > 0:
        raise ValueError("The length must be above zero")
    return value, (match.group(2) or "")


# The same, with "± error" (also +/-, + / -, +-) between the number and the unit. A unit may follow the
# first number too ("58.42 cm ± 0.25 cm"), if it is the same one
_PM = re.compile(r"\s*(?:±|\+\s*/\s*[-−]|\+\s*[-−])\s*")


def parse_length_uncertainty(text: str) -> tuple[float, float, str]:
    """
    Splits a typed length that may carry its uncertainty.

    Returns:
        (value, error, unit): "58.42 ± 0.25 cm" -> (58.42, 0.25, "cm"), "50 cm" -> (50.0, 0.0, "cm").

    Raises:
        ValueError: If there is no number, the value is not above zero, the error is negative, or
            the two parts have different units.
    """
    parts = _PM.split(text)
    if len(parts) == 1:
        value, unit = parse_length(text)
        return value, 0.0, unit
    if len(parts) != 2:
        raise ValueError(f"Not a length: {text!r}")
    value, unit = parse_length(parts[0])
    match = _LENGTH.fullmatch(parts[1])
    if not match:
        raise ValueError(f"Not an uncertainty: {parts[1]!r}")
    error, error_unit = float(match.group(1)), match.group(2) or ""
    if error < 0:
        raise ValueError("The uncertainty must not be negative")
    if unit and error_unit and unit != error_unit:
        raise ValueError("The length and its uncertainty must have the same unit")
    return value, error, unit or error_unit


def unit_suffix(unit: str) -> str:
    """' cm' for a unit, or '' when there is none, for labels that end with the unit."""
    return f" {unit}" if unit else ""
