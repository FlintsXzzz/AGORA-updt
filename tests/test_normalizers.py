"""Unit tests for the pure numeric normalizers in Engine.py."""

import pytest

from Engine import (
    fallback_parse_items,
    normalize_integer_token,
    normalize_numeric_token,
)


class TestNormalizeNumericToken:
    @pytest.mark.parametrize(
        "token,expected",
        [
            ("15000", 15000.0),
            # Indonesian thousand separator: dot as thousands sep
            ("15.000", 15000.0),
            ("Rp 1.234.567", 1234567.0),
            # Decimal comma (last comma group != 3 digits)
            ("15,5", 15.5),
            # European format: dot thousands, comma decimal
            ("1.234,56", 1234.56),
            # US format: comma thousands, dot decimal
            ("1,234.56", 1234.56),
            # Multiple commas as thousands separators
            ("1,234,567", 1234567.0),
            ("500", 500.0),
            ("-500", -500.0),
        ],
    )
    def test_valid_tokens(self, token, expected):
        assert normalize_numeric_token(token) == expected

    @pytest.mark.parametrize(
        "token",
        [None, "", "   ", "abc", "Rp", "--"],
    )
    def test_invalid_tokens(self, token):
        assert normalize_numeric_token(token) is None


class TestNormalizeIntegerToken:
    @pytest.mark.parametrize(
        "token,expected",
        [("3", 3), ("03", 3), ("12.000", 12000)],
    )
    def test_valid_integers(self, token, expected):
        assert normalize_integer_token(token) == expected

    @pytest.mark.parametrize("token", ["3.5", "abc", None])
    def test_invalid_integers(self, token):
        assert normalize_integer_token(token) is None


class TestFallbackParseItemsGroupedPrices:
    """Grouped IDR prices (15.000) must parse in every layout.

    Regression: the old price subpattern could not match thousand
    groups at all and this parser has no token fallback, so every
    grouped-price line was silently dropped ([]).
    """

    def test_qty_x_grouped_price(self):
        items = fallback_parse_items({"raw_text": "Kopi Susu 2x15.000"})
        assert items == [{"item": "Kopi Susu", "quantity": 2, "price": 15000.0}]

    def test_qty_space_grouped_price(self):
        items = fallback_parse_items({"raw_text": "Nasi Goreng 2 15.000"})
        assert items == [{"item": "Nasi Goreng", "quantity": 2, "price": 15000.0}]

    def test_single_grouped_price(self):
        items = fallback_parse_items({"raw_text": "Es Teh 12.000"})
        assert items == [{"item": "Es Teh", "quantity": 1, "price": 12000.0}]

    def test_price_first_grouped(self):
        items = fallback_parse_items({"raw_text": "Item 15.000x2"})
        assert items == [{"item": "Item", "quantity": 2, "price": 15000.0}]

    def test_spaced_at_separator_grouped(self):
        items = fallback_parse_items({"raw_text": "Teh Manis 2 @ 5.000"})
        assert items == [{"item": "Teh Manis", "quantity": 2, "price": 5000.0}]

    def test_multi_group_and_decimal_prices(self):
        items = fallback_parse_items({"raw_text": "Ayam Geprek 1.250.000"})
        assert items == [{"item": "Ayam Geprek", "quantity": 1, "price": 1250000.0}]
        items = fallback_parse_items({"raw_text": "Gula 1.234,56"})
        assert items == [{"item": "Gula", "quantity": 1, "price": 1234.56}]

    def test_plain_prices_still_work(self):
        items = fallback_parse_items({"raw_text": "Nasi Goreng 2 15000"})
        assert items == [{"item": "Nasi Goreng", "quantity": 2, "price": 15000.0}]
