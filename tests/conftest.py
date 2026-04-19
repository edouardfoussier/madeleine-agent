"""Shared fixtures. We mock all external integrations so tests run offline."""

from __future__ import annotations

from datetime import date, timedelta
from unittest.mock import patch

import pytest

from app.config import Settings


@pytest.fixture(autouse=True)
def _fake_settings(monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.setenv("NOTION_TOKEN", "fake-token")
    monkeypatch.setenv("NOTION_DB_STOCK", "stock-db")
    monkeypatch.setenv("NOTION_DB_CATALOG", "catalog-db")
    monkeypatch.setenv("NOTION_DB_SALES", "sales-db")
    monkeypatch.setenv("NOTION_DB_ORDERS", "orders-db")
    monkeypatch.setenv("OPENWEATHER_API_KEY", "fake-weather-key")
    monkeypatch.setenv("LLM_PROVIDER", "anthropic")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-fake-anthropic")
    monkeypatch.setenv("SMTP_LIVE", "false")
    monkeypatch.setenv("LANGFUSE_ENABLED", "false")

    from app.config import get_settings

    get_settings.cache_clear()
    return get_settings()


@pytest.fixture
def fake_stock() -> list[dict]:
    return [
        {
            "ingredient": "Farine T65",
            "quantity": 40,
            "unit": "kg",
            "threshold": 50,
            "needs_restock": True,
            "supplier": "Minoterie Dupont",
            "supplier_email": "contact@minoterie-dupont.fr",
            "unit_price_eur": 0.95,
            "last_delivery": "2026-04-05",
        },
        {
            "ingredient": "Beurre doux",
            "quantity": 8,
            "unit": "kg",
            "threshold": 5,
            "needs_restock": False,
            "supplier": "Laiterie du Midi",
            "supplier_email": "commandes@laiterie-midi.fr",
            "unit_price_eur": 9.20,
            "last_delivery": "2026-04-10",
        },
        {
            "ingredient": "Sucre blanc",
            "quantity": 3,
            "unit": "kg",
            "threshold": 10,
            "needs_restock": True,
            "supplier": "Sucrerie Méridionale",
            "supplier_email": "orders@sucrerie-meridionale.fr",
            "unit_price_eur": 1.20,
            "last_delivery": "2026-04-01",
        },
    ]


@pytest.fixture
def fake_sales() -> list[dict]:
    """Two weeks of simple sales: 100 baguettes, 50 croissants per day."""
    today = date.today()
    rows = []
    for i in range(14):
        d = (today - timedelta(days=i + 1)).isoformat()
        rows.append(
            {"date": d, "weekday": "Mardi", "product": "Baguette tradition", "quantity": 100, "revenue_eur": 120}
        )
        rows.append(
            {"date": d, "weekday": "Mardi", "product": "Croissant pur beurre", "quantity": 50, "revenue_eur": 65}
        )
    return rows


@pytest.fixture
def fake_catalog() -> list[dict]:
    return [
        {"product": "Baguette tradition", "category": "Pain", "price_eur": 1.20,
         "cost_eur": 0.40, "margin_pct": 66.7, "prep_time_min": 180,
         "main_ingredients": "Farine T65, eau, sel, levure", "available": True},
        {"product": "Croissant pur beurre", "category": "Viennoiserie", "price_eur": 1.30,
         "cost_eur": 0.55, "margin_pct": 57.7, "prep_time_min": 90,
         "main_ingredients": "Farine T45, beurre AOP, sucre, levure", "available": True},
    ]


@pytest.fixture
def mock_notion(fake_stock, fake_sales, fake_catalog):
    with (
        patch("app.integrations.notion_client.list_stock", return_value=fake_stock),
        patch("app.integrations.notion_client.list_catalog", return_value=fake_catalog),
        patch("app.integrations.notion_client.list_sales", return_value=fake_sales),
    ):
        yield


@pytest.fixture
def mock_notion_in_tools(fake_stock, fake_sales, fake_catalog):
    """Same as mock_notion but also patches the symbols re-imported inside tools/."""
    with (
        patch("app.tools.notion_read.list_stock", return_value=fake_stock),
        patch("app.tools.notion_read.list_catalog", return_value=fake_catalog),
        patch("app.tools.notion_read.list_sales", return_value=fake_sales),
        patch("app.tools.supplier_order.list_stock", return_value=fake_stock),
        patch("app.tools.forecast.list_stock", return_value=fake_stock),
        patch("app.tools.forecast.list_catalog", return_value=fake_catalog),
        patch("app.tools.forecast.list_sales", return_value=fake_sales),
        patch("app.tools.charts.list_sales", return_value=fake_sales),
        patch("app.tools.charts.list_catalog", return_value=fake_catalog),
    ):
        yield
