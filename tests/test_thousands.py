"""'4,096 bits' is one number (the UI showed '96 bit' and a '96 bits' answer could have passed the check)."""
from decimal import Decimal

from core.verify import facts


def vals(text):
    return [(v, u) for _s, v, u in facts(text)]


def test_comma_thousands_are_one_number():
    assert vals("The maximum operation length for RSA is 4,096 bits.") == [(Decimal("4096"), "bit")]
    assert vals("up to 1,200,000 cycles") == [(Decimal("1200000"), None)]
    assert vals("1,234.5 mV") == [(Decimal("1234.5"), "mV")]


def test_space_thousands_and_short_groups_unchanged():
    assert vals("1 200 000 cycles") == [(Decimal("1200000"), None)]
    assert vals("pins 1,2,3") == [(Decimal(1), None), (Decimal(2), None), (Decimal(3), None)]
