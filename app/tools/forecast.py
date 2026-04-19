"""Production-forecast tool.

Answers the opening quote of the brief: *"Combien de baguettes pétrir demain
matin à 4h ?"* by combining:
  - historical sales for the same weekday (last 4 weeks if available)
  - tomorrow's weather forecast (rain, temperature)
  - current stock of key ingredients

The tool returns per-product recommended batch sizes with a short rationale.
It does NOT auto-adjust — it proposes, Madeleine decides.
"""

from __future__ import annotations

import logging
import statistics
from datetime import date, datetime, timedelta
from typing import Annotated, Any

from langchain_core.tools import tool
from pydantic import Field

from app.integrations.notion_client import list_catalog, list_sales, list_stock
from app.integrations.weather import get_forecast_for_date
from app.prompts.system_prompt import FRENCH_WEEKDAYS

logger = logging.getLogger(__name__)

# Weather multipliers (rough heuristics — documented so reviewers can iterate)
WEATHER_MULTIPLIERS = {
    "clear_warm": 1.10,     # sunny > 18°C: +10% (people go out)
    "clear_cold": 0.95,     # sunny but < 5°C: -5%
    "rainy": 0.85,          # rain: -15%
    "stormy": 0.70,         # thunderstorm: -30%
    "neutral": 1.00,
}


def _weather_bucket(forecast: dict[str, Any]) -> str:
    if forecast.get("stormy"):
        return "stormy"
    if forecast.get("rainy"):
        return "rainy"
    avg = forecast.get("avg_temp_c") or 15
    if forecast["dominant_weather"] == "Clear":
        if avg >= 18:
            return "clear_warm"
        if avg < 5:
            return "clear_cold"
    return "neutral"


def _same_weekday_dates(target: date, weeks_back: int) -> list[date]:
    return [target - timedelta(days=7 * (i + 1)) for i in range(weeks_back)]


@tool
def forecast_production(
    target_date: Annotated[
        str | None,
        Field(
            description=(
                "Date pour laquelle prédire la production, au format YYYY-MM-DD. "
                "**Par défaut : DEMAIN** (aujourd'hui + 1 jour). "
                "Si Madeleine dit « demain matin » → laisse vide ou passe `today + 1`. "
                "Ne passe la date d'aujourd'hui QUE si Madeleine demande explicitement "
                "une prévision pour « aujourd'hui » / « ce jour »."
            )
        ),
    ] = None,
    weeks_back: Annotated[
        int,
        Field(
            description="Nombre de semaines d'historique à comparer (même jour). Par défaut 4.",
            ge=1,
            le=8,
        ),
    ] = 4,
    top_n: Annotated[
        int,
        Field(
            description="Nombre de produits à renvoyer (les plus vendus). Par défaut 8.",
            ge=1,
            le=20,
        ),
    ] = 8,
) -> dict:
    """Prévoit la production recommandée pour une journée donnée.

    Croise 3 sources :
    1. L'historique des ventes du **même jour de la semaine** sur les N dernières semaines
    2. La **météo prévue** pour la date cible (OpenWeatherMap, source de vérité)
    3. Le **stock actuel** des ingrédients clés (alerte si risque de rupture)

    Retourne pour chaque produit : moyenne historique, prévision ajustée, écart-type
    (volatilité), et un texte d'explication prêt à lire.
    """
    target = date.fromisoformat(target_date) if target_date else date.today() + timedelta(days=1)

    # ─── 1. Weather (OpenWeatherMap is the source of truth for a forecast) ───
    try:
        weather = get_forecast_for_date(target)
        weather_bucket = _weather_bucket(weather)
        weather_note = (
            f"{weather['description_fr']} (~{weather['avg_temp_c']}°C, "
            f"pluie {weather['total_rain_mm']} mm)"
        )
    except Exception as e:
        logger.warning("Weather forecast unavailable: %s", e)
        weather = {"description_fr": "météo indisponible"}
        weather_bucket = "neutral"
        weather_note = "météo indisponible"

    weather_mult = WEATHER_MULTIPLIERS[weather_bucket]

    # ─── 2. Historical sales, same weekday ───
    reference_dates = _same_weekday_dates(target, weeks_back)
    oldest = min(reference_dates)
    newest = max(reference_dates)
    all_sales = list_sales(since=oldest, until=newest)
    same_weekday_sales = [s for s in all_sales if s["date"] in {d.isoformat() for d in reference_dates}]

    # Fallback: if the requested weeks_back window doesn't intersect the dataset
    # (typical when the test dataset is a few weeks old), widen the search to
    # ALL available history and keep only the same weekday.
    history_fallback_note: str | None = None
    if not same_weekday_sales:
        full_history = list_sales()
        target_wd = target.weekday()
        same_weekday_sales = [
            s for s in full_history
            if s.get("date") and date.fromisoformat(s["date"]).weekday() == target_wd
        ]
        if same_weekday_sales:
            history_dates = sorted({s["date"] for s in same_weekday_sales})
            history_fallback_note = (
                f"Pas de données sur les {weeks_back} dernières semaines — "
                f"j'ai utilisé tout l'historique disponible pour les "
                f"{FRENCH_WEEKDAYS[target_wd]}s ({len(history_dates)} jour(s), "
                f"du {history_dates[0]} au {history_dates[-1]})."
            )

    # Group by product → list of daily quantities
    per_product: dict[str, list[float]] = {}
    for s in same_weekday_sales:
        per_product.setdefault(s["product"], []).append(s["quantity"])

    # ─── 3. Current stock for warnings ───
    stock_by_name = {s["ingredient"]: s for s in list_stock()}
    catalog = {c["product"]: c for c in list_catalog()}

    recommendations: list[dict[str, Any]] = []
    for product, quantities in per_product.items():
        if not quantities:
            continue
        avg = statistics.fmean(quantities)
        stdev = statistics.pstdev(quantities) if len(quantities) > 1 else 0
        recommended = round(avg * weather_mult)
        rationale_bits = [
            f"moyenne {round(avg, 1)}/semaine sur {len(quantities)} {FRENCH_WEEKDAYS[target.weekday()]}s"
        ]
        if weather_mult != 1.0:
            delta = round((weather_mult - 1) * 100)
            sign = "+" if delta > 0 else ""
            rationale_bits.append(f"ajustement météo {sign}{delta}% ({weather_note})")
        if stdev > 0.4 * avg:
            rationale_bits.append("volatilité élevée — marge prudente recommandée")

        product_info = catalog.get(product, {})
        recommendations.append(
            {
                "product": product,
                "category": product_info.get("category"),
                "historical_avg": round(avg, 1),
                "historical_stdev": round(stdev, 1),
                "recommended_batch": recommended,
                "weather_multiplier": weather_mult,
                "rationale": " ; ".join(rationale_bits),
            }
        )

    recommendations.sort(key=lambda r: -r["historical_avg"])
    recommendations = recommendations[:top_n]

    # Stock warnings
    warnings = [
        {
            "ingredient": s["ingredient"],
            "quantity": s["quantity"],
            "unit": s["unit"],
            "threshold": s["threshold"],
            "supplier": s["supplier"],
        }
        for s in stock_by_name.values()
        if s.get("needs_restock")
    ]

    return {
        "target_date": target.isoformat(),
        "weekday": FRENCH_WEEKDAYS[target.weekday()],
        "weather": {
            "description": weather.get("description_fr"),
            "bucket": weather_bucket,
            "multiplier_applied": weather_mult,
        },
        "method": (
            f"Moyenne des ventes sur les {weeks_back} {FRENCH_WEEKDAYS[target.weekday()]}s précédents, "
            f"ajustée par la météo."
        ),
        "recommendations": recommendations,
        "stock_warnings": warnings,
        "history_note": history_fallback_note,
        "caveat": (
            "Prévision indicative basée sur un historique court (brief : ~2 semaines). "
            "À affiner avec le feeling artisanal de Madeleine."
            if weeks_back >= 3 else None
        ),
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    }
