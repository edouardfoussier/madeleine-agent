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


def test_get_catalog_category_filter(mock_notion_in_tools):
    result = get_product_catalog.invoke({"category": "Viennoiserie"})
    assert result["count"] == 1
    assert result["items"][0]["product"] == "Croissant pur beurre"
