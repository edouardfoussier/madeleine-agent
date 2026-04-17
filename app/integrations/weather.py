"""OpenWeatherMap integration (free 5-day / 3-hour forecast)."""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from typing import Any

import httpx
from tenacity import retry, stop_after_attempt, wait_exponential_jitter

from app.config import Settings, get_settings

logger = logging.getLogger(__name__)

OWM_FORECAST_URL = "https://api.openweathermap.org/data/2.5/forecast"
OWM_CURRENT_URL = "https://api.openweathermap.org/data/2.5/weather"


@retry(stop=stop_after_attempt(3), wait=wait_exponential_jitter(initial=1, max=6))
def _call_owm(url: str, params: dict[str, Any]) -> dict[str, Any]:
    with httpx.Client(timeout=10) as client:
        resp = client.get(url, params=params)
        resp.raise_for_status()
        return resp.json()


def get_forecast_for_date(target: date, settings: Settings | None = None) -> dict[str, Any]:
    """Return an aggregated daily forecast for the given date.

    The free OWM tier returns 3-hour buckets over 5 days. We aggregate them
    into a single human-friendly summary for the given day:
      - avg_temp_c, min_temp_c, max_temp_c
      - total_rain_mm, total_snow_mm
      - dominant_weather (e.g. "Rain", "Clear"), description_fr
      - rainy (bool) / stormy (bool)
    """
    s = settings or get_settings()
    if not s.openweather_api_key:
        raise RuntimeError("OPENWEATHER_API_KEY is not set")

    max_days_ahead = 5
    if target < date.today():
        raise ValueError("Historical weather is not available on the free OWM tier")
    if target > date.today() + timedelta(days=max_days_ahead):
        raise ValueError(f"Forecast horizon is {max_days_ahead} days on free OWM tier")

    data = _call_owm(
        OWM_FORECAST_URL,
        {
            "lat": s.bakery_lat,
            "lon": s.bakery_lon,
            "appid": s.openweather_api_key,
            "units": "metric",
            "lang": "fr",
        },
    )

    buckets = [b for b in data.get("list", []) if _bucket_date(b) == target]
    if not buckets:
        # Target may be the same day very late in the evening, fall back to current weather
        current = _call_owm(
            OWM_CURRENT_URL,
            {
                "lat": s.bakery_lat,
                "lon": s.bakery_lon,
                "appid": s.openweather_api_key,
                "units": "metric",
                "lang": "fr",
            },
        )
        temp = current["main"]["temp"]
        weather = current["weather"][0]
        return {
            "date": target.isoformat(),
            "source": "current_weather_fallback",
            "avg_temp_c": round(temp, 1),
            "min_temp_c": round(current["main"]["temp_min"], 1),
            "max_temp_c": round(current["main"]["temp_max"], 1),
            "total_rain_mm": (current.get("rain") or {}).get("1h", 0.0),
            "total_snow_mm": (current.get("snow") or {}).get("1h", 0.0),
            "dominant_weather": weather["main"],
            "description_fr": weather["description"],
            "rainy": weather["main"] in {"Rain", "Drizzle", "Thunderstorm"},
            "stormy": weather["main"] == "Thunderstorm",
        }

    temps = [b["main"]["temp"] for b in buckets]
    rains = [(b.get("rain") or {}).get("3h", 0.0) for b in buckets]
    snows = [(b.get("snow") or {}).get("3h", 0.0) for b in buckets]
    weather_counts: dict[str, int] = {}
    descriptions: dict[str, int] = {}
    for b in buckets:
        w = b["weather"][0]
        weather_counts[w["main"]] = weather_counts.get(w["main"], 0) + 1
        descriptions[w["description"]] = descriptions.get(w["description"], 0) + 1

    dominant_weather = max(weather_counts, key=weather_counts.get)  # type: ignore[arg-type]
    dominant_desc = max(descriptions, key=descriptions.get)  # type: ignore[arg-type]

    return {
        "date": target.isoformat(),
        "source": "owm_forecast_5d",
        "avg_temp_c": round(sum(temps) / len(temps), 1),
        "min_temp_c": round(min(temps), 1),
        "max_temp_c": round(max(temps), 1),
        "total_rain_mm": round(sum(rains), 1),
        "total_snow_mm": round(sum(snows), 1),
        "dominant_weather": dominant_weather,
        "description_fr": dominant_desc,
        "rainy": dominant_weather in {"Rain", "Drizzle", "Thunderstorm"},
        "stormy": dominant_weather == "Thunderstorm",
    }


def _bucket_date(bucket: dict[str, Any]) -> date:
    return datetime.fromtimestamp(bucket["dt"]).date()
