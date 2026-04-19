"""Tests for the chart-rendering tools."""

from __future__ import annotations

from app.tools.charts import render_product_ranking_chart, render_sales_chart


def test_sales_chart_single_product_line(mock_notion_in_tools):
    """One entry in ``products`` → one Scatter trace, line chart."""
    result = render_sales_chart.invoke({"products": ["croissant"], "since_days": 14})
    assert result["type"] == "chart"
    assert result["figure"] is not None
    data = result["figure"]["data"]
    assert len(data) == 1
    assert data[0]["type"] == "scatter"
    assert len(data[0]["x"]) == len(data[0]["y"]) > 0
    assert "Croissant" in result["title"]


def test_sales_chart_multi_product_line(mock_notion_in_tools):
    """Two entries → two lines overlaid with legend."""
    result = render_sales_chart.invoke(
        {"products": ["croissant", "baguette"], "since_days": 14}
    )
    assert result["figure"] is not None
    data = result["figure"]["data"]
    assert len(data) == 2, "expected one trace per product"
    names = {d.get("name") for d in data}
    assert any("Croissant" in n or "croissant" in n.lower() for n in names)
    assert any("Baguette" in n or "baguette" in n.lower() for n in names)


def test_sales_chart_bar_top_n(mock_notion_in_tools):
    """No ``products`` → top-5 bar chart."""
    result = render_sales_chart.invoke({"since_days": 14})
    assert result["type"] == "chart"
    data = result["figure"]["data"]
    assert len(data) == 1
    assert data[0]["type"] == "bar"
    # Bakery palette applied.
    assert "#c47a4a" in str(result["figure"]["layout"]).lower()


def test_sales_chart_empty_is_graceful(fake_sales, fake_catalog):
    """Empty window → structured "no data" response, no exception."""
    from datetime import date as _date
    from unittest.mock import patch

    def list_sales_date_aware(since=None, until=None):
        out = fake_sales
        if since:
            out = [r for r in out if _date.fromisoformat(r["date"]) >= since]
        if until:
            out = [r for r in out if _date.fromisoformat(r["date"]) <= until]
        return out

    with patch("app.tools.charts.list_sales", side_effect=list_sales_date_aware):
        result = render_sales_chart.invoke(
            {"products": ["brioche au chocolat"], "since_days": 1, "reference_date": "2030-01-01"}
        )
    assert result["type"] == "chart"
    assert result["figure"] is None
    assert "Aucune vente" in result["summary"]


def test_ranking_chart_by_margin(mock_notion_in_tools):
    """Classement horizontal par marge — Madeleine voit son best-seller en premier."""
    result = render_product_ranking_chart.invoke({"metric": "margin_pct", "top_n": 2})
    assert result["type"] == "chart"
    data = result["figure"]["data"]
    assert len(data) == 1
    assert data[0]["type"] == "bar"
    assert data[0]["orientation"] == "h"
    # Catalog fixture has 2 products (Baguette tradition, Croissant pur beurre).
    # Descending by margin_pct → Baguette (66.7) then Croissant (57.7).
    y = list(data[0]["y"])
    # Reversed in the figure so highest appears at the top visually.
    assert y[-1] == "Baguette tradition", f"got {y}"
    assert "Baguette tradition" in result["summary"]


def test_ranking_chart_filter_by_category(mock_notion_in_tools):
    result = render_product_ranking_chart.invoke({"category": "Viennoiserie"})
    data = result["figure"]["data"]
    assert len(data) == 1
    assert list(data[0]["y"]) == ["Croissant pur beurre"]
