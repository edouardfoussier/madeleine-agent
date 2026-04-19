"""Tests for the notion-read tools (get_stock, get_catalog, get_sales)."""

from __future__ import annotations

from app.tools.notion_read import (
    get_product_catalog,
    get_sales_history,
    get_stock_ingredients,
)


def test_get_stock_filters_below_threshold(mock_notion_in_tools):
    result = get_stock_ingredients.invoke({"only_below_threshold": True})
    names = [i["ingredient"] for i in result["items"]]
    assert "Farine T65" in names
    assert "Sucre blanc" in names
    assert "Beurre doux" not in names


def test_get_stock_by_name(mock_notion_in_tools):
    result = get_stock_ingredients.invoke({"ingredient_name": "beurre"})
    assert result["count"] == 1
    assert result["items"][0]["ingredient"] == "Beurre doux"


def test_get_sales_aggregation(mock_notion_in_tools):
    result = get_sales_history.invoke({"since_days": 7})
    assert result["totals"]["quantity"] > 0
    products = {p["product"] for p in result["by_product"]}
    assert "Baguette tradition" in products
    assert "Croissant pur beurre" in products


def test_get_sales_filter_product(mock_notion_in_tools):
    result = get_sales_history.invoke({"since_days": 7, "product_name": "Croissant pur beurre"})
    assert {p["product"] for p in result["by_product"]} == {"Croissant pur beurre"}


def test_get_sales_partial_match(mock_notion_in_tools):
    """'croissant' in the question should match 'Croissant pur beurre' in Notion."""
    result = get_sales_history.invoke({"since_days": 14, "product_name": "croissant"})
    products = {p["product"] for p in result["by_product"]}
    # Either the window has data (by_product hit) or the fallback latest_entries fired
    if products:
        assert all("croissant" in p.lower() for p in products)
    else:
        assert result.get("latest_entries_for_product"), "expected fallback entries"
        for e in result["latest_entries_for_product"]:
            assert "croissant" in (e["product"] or "").lower()


def test_get_sales_latest_entries_fallback(fake_sales, fake_catalog):
    """If the requested window is empty for that product, the tool surfaces
    the last N occurrences anywhere in history — no second tool call needed.

    This test uses a *date-aware* mock of ``list_sales`` so we can simulate a
    window that returns nothing (e.g. a future date range with a short span).
    """
    from datetime import date as _date
    from unittest.mock import patch

    def list_sales_date_aware(since=None, until=None):
        out = fake_sales
        if since:
            out = [r for r in out if _date.fromisoformat(r["date"]) >= since]
        if until:
            out = [r for r in out if _date.fromisoformat(r["date"]) <= until]
        return out

    with patch("app.tools.notion_read.list_sales", side_effect=list_sales_date_aware):
        result = get_sales_history.invoke(
            {"since_days": 1, "product_name": "croissant", "reference_date": "2030-01-01"}
        )
    assert result["by_product"] == []
    assert result.get("latest_entries_for_product"), "expected fallback to fire"
    assert "hint" in result
    # Latest entries must be sorted newest-first
    dates = [e["date"] for e in result["latest_entries_for_product"]]
    assert dates == sorted(dates, reverse=True)
    # And they must all be croissant-something (partial match)
    for e in result["latest_entries_for_product"]:
        assert "croissant" in (e["product"] or "").lower()


def test_get_catalog_category_filter(mock_notion_in_tools):
    result = get_product_catalog.invoke({"category": "Viennoiserie"})
    assert result["count"] == 1
    assert result["items"][0]["product"] == "Croissant pur beurre"
