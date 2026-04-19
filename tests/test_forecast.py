"""Tests for the production-forecast tool."""

from __future__ import annotations

from datetime import date, timedelta
from unittest.mock import patch

from app.tools.forecast import WEATHER_MULTIPLIERS, forecast_production


def _fake_weather(kind: str) -> dict:
    return {
        "date": "2026-04-20",
        "source": "test",
        "avg_temp_c": 20 if "warm" in kind else 10,
        "min_temp_c": 15,
        "max_temp_c": 22,
        "total_rain_mm": 5 if "rain" in kind else 0,
        "total_snow_mm": 0,
        "dominant_weather": "Rain" if "rain" in kind else "Clear",
        "description_fr": "pluie modérée" if "rain" in kind else "ciel dégagé",
        "rainy": "rain" in kind,
        "stormy": False,
    }


def test_forecast_sunny_default_tomorrow(mock_notion_in_tools):
    """Sunny + warm → weather multiplier = clear_warm (1.10)."""
    with patch(
        "app.tools.forecast.get_forecast_for_date",
        return_value=_fake_weather("warm"),
    ):
        # The fake_sales fixture places all dates in the past — we need at least
        # one data point matching target_date's weekday in history, so we
        # target 7 days from now to ensure overlap.
        target = (date.today() + timedelta(days=7)).isoformat()
        result = forecast_production.invoke(
            {"target_date": target, "weeks_back": 2, "top_n": 5}
        )

    assert result["weather"]["multiplier_applied"] == WEATHER_MULTIPLIERS["clear_warm"]
    assert result["target_date"] == target
    assert len(result["recommendations"]) > 0


def test_forecast_rainy_reduces_output(mock_notion_in_tools):
    with patch(
        "app.tools.forecast.get_forecast_for_date",
        return_value=_fake_weather("rain"),
    ):
        target = (date.today() + timedelta(days=7)).isoformat()
        result = forecast_production.invoke(
            {"target_date": target, "weeks_back": 2, "top_n": 5}
        )
    assert result["weather"]["bucket"] == "rainy"
    assert result["weather"]["multiplier_applied"] == WEATHER_MULTIPLIERS["rainy"]


def test_forecast_weather_unavailable_falls_back(mock_notion_in_tools):
    with patch(
        "app.tools.forecast.get_forecast_for_date",
        side_effect=RuntimeError("OpenWeather down"),
    ):
        target = (date.today() + timedelta(days=7)).isoformat()
        result = forecast_production.invoke(
            {"target_date": target, "weeks_back": 2, "top_n": 5}
        )
    assert result["weather"]["multiplier_applied"] == 1.0
    assert "indisponible" in result["weather"]["description"]


def test_forecast_includes_stock_warnings(mock_notion_in_tools):
    with patch(
        "app.tools.forecast.get_forecast_for_date",
        return_value=_fake_weather("warm"),
    ):
        target = (date.today() + timedelta(days=7)).isoformat()
        result = forecast_production.invoke(
            {"target_date": target, "weeks_back": 2, "top_n": 5}
        )
    warned_ingredients = {w["ingredient"] for w in result["stock_warnings"]}
    assert "Farine T65" in warned_ingredients
    assert "Sucre blanc" in warned_ingredients
    assert "Beurre doux" not in warned_ingredients
