"""Tests for the chart-rendering tool."""

from __future__ import annotations

from app.tools.charts import render_sales_chart


def test_render_sales_chart_line_for_product(mock_notion_in_tools):
    result = render_sales_chart.invoke({"product_name": "croissant", "since_days": 14})
    assert result["type"] == "chart"
    assert result["figure"] is not None, "expected a Plotly figure spec"
    # Line chart contract: a single Scatter trace with matching x / y lengths.
    data = result["figure"]["data"]
    assert len(data) == 1
    assert data[0]["type"] == "scatter"
    assert len(data[0]["x"]) == len(data[0]["y"]) > 0
    assert "Croissant" in result["title"]
    assert result["summary"]


def test_render_sales_chart_bar_top_n(mock_notion_in_tools):
    result = render_sales_chart.invoke({"since_days": 14})  # no product → top-N bar
    assert result["type"] == "chart"
    data = result["figure"]["data"]
    assert len(data) == 1
    assert data[0]["type"] == "bar"
    # Bakery theme applied — terracotta primary appears in colorway.
    assert "#c47a4a" in str(result["figure"]["layout"]).lower()


def test_render_sales_chart_empty_window_is_graceful(fake_sales, fake_catalog):
    """Empty result → structured response, no exception."""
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
            {"product_name": "brioche au chocolat", "since_days": 1, "reference_date": "2030-01-01"}
        )
    assert result["type"] == "chart"
    assert result["figure"] is None
    assert "Aucune vente" in result["summary"]
