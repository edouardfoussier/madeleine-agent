"""Read-only tools backed by the Notion databases.

We deliberately split the read operations into 3 narrow tools instead of one
fat "query_notion" tool. Narrow tools give the LLM better tool selection and
make the traces more readable. Each tool returns a compact, token-efficient
summary — not the raw Notion payload.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from typing import Annotated

from langchain_core.tools import tool
from pydantic import Field

from app.integrations.notion_client import list_catalog, list_sales, list_stock

logger = logging.getLogger(__name__)


@tool
def get_stock_ingredients(
    only_below_threshold: Annotated[
        bool, Field(description="Si True, ne retourne que les ingrédients sous le seuil d'alerte.")
    ] = False,
    ingredient_name: Annotated[
        str | None,
        Field(description="Filtre optionnel par nom d'ingrédient (contient, insensible à la casse)."),
    ] = None,
) -> dict:
    """Consulte le stock d'ingrédients de la boulangerie dans Notion.

    Retourne pour chaque ingrédient : quantité en stock, unité, seuil d'alerte,
    fournisseur, email du fournisseur, prix unitaire, et un booléen
    `needs_restock` True si le stock est au ou sous le seuil.

    À utiliser quand Madeleine demande :
    - « Il me reste combien de beurre ? »
    - « Qu'est-ce qui manque pour demain ? »
    - « Mon stock de farine ? »
    """
    logger.info(
        "TOOL get_stock_ingredients(only_below_threshold=%s, ingredient_name=%s)",
        only_below_threshold, ingredient_name,
    )
    try:
        items = list_stock()
    except Exception:
        logger.exception("list_stock() failed")
        raise
    if ingredient_name:
        q = ingredient_name.lower()
        items = [i for i in items if q in (i["ingredient"] or "").lower()]
    if only_below_threshold:
        items = [i for i in items if i.get("needs_restock")]

    logger.info("  -> returned %d items", len(items))
    return {
        "count": len(items),
        "items": items,
        "note": "Un ingrédient avec `needs_restock=true` doit être réapprovisionné.",
    }


@tool
def get_product_catalog(
    category: Annotated[
        str | None,
        Field(
            description=(
                "Filtre optionnel par catégorie. Valeurs possibles : "
                "'Pain', 'Viennoiserie', 'Pâtisserie', 'Snacking'."
            )
        ),
    ] = None,
    product_name: Annotated[
        str | None,
        Field(description="Filtre optionnel par nom de produit (contient, insensible à la casse)."),
    ] = None,
) -> dict:
    """Consulte le catalogue produits : prix de vente, coût de revient, marge.

    À utiliser quand Madeleine demande :
    - « C'est quoi ma marge sur les éclairs au chocolat ? »
    - « Combien je vends le pain de campagne ? »
    - « Mes produits les plus rentables ? »
    """
    logger.info(
        "TOOL get_product_catalog(category=%s, product_name=%s)", category, product_name,
    )
    try:
        items = list_catalog()
    except Exception:
        logger.exception("list_catalog() failed")
        raise
    if category:
        items = [i for i in items if (i["category"] or "").lower() == category.lower()]
    if product_name:
        q = product_name.lower()
        items = [i for i in items if q in (i["product"] or "").lower()]
    logger.info("  -> returned %d items", len(items))
    return {"count": len(items), "items": items}


@tool
def get_sales_history(
    since_days: Annotated[
        int,
        Field(
            description=(
                "Nombre de jours à remonter depuis la date de référence (inclus). "
                "Par défaut 7 (« la semaine dernière »)."
            ),
            ge=1,
            le=365,
        ),
    ] = 7,
    product_name: Annotated[
        str | None,
        Field(
            description=(
                "Filtre optionnel par nom de produit, **match partiel insensible à la casse** : "
                "'croissant' matche 'Croissant pur beurre', 'baguette' matche 'Baguette tradition'. "
                "Pas besoin d'écrire le nom exact du catalogue — écris ce que dit Madeleine."
            )
        ),
    ] = None,
    reference_date: Annotated[
        str | None,
        Field(
            description=(
                "Date de référence au format YYYY-MM-DD. Par défaut : aujourd'hui. "
                "Utilisé quand Madeleine dit « le mois dernier », « en février »…"
            ),
        ),
    ] = None,
) -> dict:
    """Consulte l'historique des ventes sur N jours.

    **Comportement intelligent** :
    - Le filtre `product_name` fait un **match partiel** ("croissant" → "Croissant pur beurre").
    - Si Madeleine demande « les dernières ventes de croissants » et que la fenêtre
      par défaut (7 jours) ne contient rien, le tool renvoie automatiquement
      les **10 dernières occurrences** du produit sur tout l'historique, dans
      le champ `latest_entries_for_product` — inutile de relancer l'outil.

    Retourne :
    - `window` : la fenêtre demandée (dates + nb jours)
    - `daily` : ventes quantité/CA agrégées par date sur la fenêtre
    - `by_product` : total quantité et CA par produit sur la fenêtre
    - `totals` : total général sur la fenêtre
    - `available_range` : plage de dates réellement disponible dans la base
    - `latest_entries_for_product` : (si `product_name` donné et fenêtre vide)
       les 10 dernières ventes du produit avec date+quantité+CA

    À utiliser quand Madeleine demande :
    - « Combien de croissants j'ai vendu la semaine dernière ? »
    - « Quand étaient mes dernières ventes de croissants ? »
    - « Mes ventes sur les 14 derniers jours ? »
    - « Quel jour je vends le plus de baguettes ? »
    """
    logger.info(
        "TOOL get_sales_history(since_days=%s, product_name=%s, reference_date=%s)",
        since_days, product_name, reference_date,
    )
    try:
        anchor = datetime.strptime(reference_date, "%Y-%m-%d").date() if reference_date else date.today()
    except ValueError:
        return {
            "error": f"reference_date '{reference_date}' invalide, attendu YYYY-MM-DD.",
        }
    since = anchor - timedelta(days=since_days - 1)

    try:
        rows_in_window = list_sales(since=since, until=anchor)
        full_history = list_sales() if not rows_in_window or product_name else rows_in_window
    except Exception:
        logger.exception("list_sales() failed")
        raise

    available_range = None
    if full_history:
        all_dates = sorted({r["date"] for r in full_history if r.get("date")})
        if all_dates:
            available_range = {"earliest": all_dates[0], "latest": all_dates[-1]}

    # Case-insensitive partial match on product name ("croissant" → "Croissant pur beurre").
    def _matches_product(row: dict) -> bool:
        if not product_name:
            return True
        return product_name.lower() in (row.get("product") or "").lower()

    rows = [r for r in rows_in_window if _matches_product(r)]

    # Auto-extend: if product was given but window is empty, surface the latest
    # occurrences on the full history so the LLM can answer "when did I last
    # sell croissants?" without a second tool call.
    latest_entries_for_product: list[dict] | None = None
    if product_name and not rows and full_history:
        matching_anywhere = sorted(
            (r for r in full_history if _matches_product(r)),
            key=lambda r: r.get("date") or "",
            reverse=True,
        )[:10]
        if matching_anywhere:
            latest_entries_for_product = [
                {
                    "date": r.get("date"),
                    "weekday": r.get("weekday"),
                    "product": r.get("product"),
                    "quantity": round(r.get("quantity") or 0, 1),
                    "revenue_eur": round(r.get("revenue_eur") or 0, 2),
                }
                for r in matching_anywhere
            ]

    by_product: dict[str, dict] = {}
    daily: dict[str, dict] = {}
    total_qty = 0.0
    total_revenue = 0.0

    for r in rows:
        qty = r["quantity"]
        rev = r["revenue_eur"]
        total_qty += qty
        total_revenue += rev

        p = r["product"] or "Inconnu"
        if p not in by_product:
            by_product[p] = {"product": p, "quantity": 0.0, "revenue_eur": 0.0}
        by_product[p]["quantity"] += qty
        by_product[p]["revenue_eur"] += rev

        d = r["date"] or "?"
        if d not in daily:
            daily[d] = {
                "date": d,
                "weekday": r["weekday"],
                "quantity": 0.0,
                "revenue_eur": 0.0,
            }
        daily[d]["quantity"] += qty
        daily[d]["revenue_eur"] += rev

    for d in daily.values():
        d["quantity"] = round(d["quantity"], 1)
        d["revenue_eur"] = round(d["revenue_eur"], 2)
    for p in by_product.values():
        p["quantity"] = round(p["quantity"], 1)
        p["revenue_eur"] = round(p["revenue_eur"], 2)

    logger.info(
        "  -> window=%s→%s, %d rows, %d distinct products (available %s, latest_entries=%s)",
        since.isoformat(), anchor.isoformat(), len(rows), len(by_product),
        available_range, len(latest_entries_for_product or []),
    )
    response: dict = {
        "window": {
            "since": since.isoformat(),
            "until": anchor.isoformat(),
            "days": since_days,
        },
        "totals": {
            "quantity": round(total_qty, 1),
            "revenue_eur": round(total_revenue, 2),
        },
        "daily": sorted(daily.values(), key=lambda d: d["date"]),
        "by_product": sorted(by_product.values(), key=lambda p: -p["revenue_eur"]),
        "available_range": available_range,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    }
    if latest_entries_for_product:
        response["latest_entries_for_product"] = latest_entries_for_product
        response["hint"] = (
            f"Aucune vente de '{product_name}' sur la fenêtre demandée. "
            f"J'ai inclus les {len(latest_entries_for_product)} dernières occurrences "
            f"sur l'historique dans `latest_entries_for_product`. Utilise-les pour "
            f"répondre directement à Madeleine — pas besoin de rappeler l'outil."
        )
    elif not rows and available_range:
        response["hint"] = (
            f"Aucune vente sur la fenêtre demandée. Les données disponibles vont "
            f"de {available_range['earliest']} à {available_range['latest']}. "
            f"Relance `get_sales_history` avec `reference_date=\"{available_range['latest']}\"` "
            f"pour voir les ventes les plus récentes."
        )
    return response
