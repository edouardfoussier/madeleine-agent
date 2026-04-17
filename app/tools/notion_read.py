"""Read-only tools backed by the Notion databases.

We deliberately split the read operations into 3 narrow tools instead of one
fat "query_notion" tool. Narrow tools give the LLM better tool selection and
make the traces more readable. Each tool returns a compact, token-efficient
summary — not the raw Notion payload.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Annotated

from langchain_core.tools import tool
from pydantic import Field

from app.integrations.notion_client import list_catalog, list_sales, list_stock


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
    items = list_stock()
    if ingredient_name:
        q = ingredient_name.lower()
        items = [i for i in items if q in (i["ingredient"] or "").lower()]
    if only_below_threshold:
        items = [i for i in items if i.get("needs_restock")]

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
    items = list_catalog()
    if category:
        items = [i for i in items if (i["category"] or "").lower() == category.lower()]
    if product_name:
        q = product_name.lower()
        items = [i for i in items if q in (i["product"] or "").lower()]
    return {"count": len(items), "items": items}


@tool
def get_sales_history(
    since_days: Annotated[
        int,
        Field(
            description=(
                "Nombre de jours à remonter depuis aujourd'hui (inclus). "
                "Par défaut 7 (« la semaine dernière »)."
            ),
            ge=1,
            le=60,
        ),
    ] = 7,
    product_name: Annotated[
        str | None,
        Field(description="Filtre optionnel par nom de produit (match exact sur le nom du catalogue)."),
    ] = None,
) -> dict:
    """Consulte l'historique des ventes sur N jours.

    Retourne :
    - `daily`: ventes quantité/CA agrégées par date
    - `by_product`: total quantité et CA par produit
    - `totals`: total général (quantité, CA)

    À utiliser quand Madeleine demande :
    - « Combien de croissants j'ai vendu la semaine dernière ? »
    - « Mes ventes sur les 14 derniers jours ? »
    - « Quel jour je vends le plus de baguettes ? »
    """
    today = date.today()
    since = today - timedelta(days=since_days - 1)

    rows = list_sales(since=since, until=today)
    if product_name:
        rows = [r for r in rows if r["product"] == product_name]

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

    # Round for readability
    for d in daily.values():
        d["quantity"] = round(d["quantity"], 1)
        d["revenue_eur"] = round(d["revenue_eur"], 2)
    for p in by_product.values():
        p["quantity"] = round(p["quantity"], 1)
        p["revenue_eur"] = round(p["revenue_eur"], 2)

    return {
        "window": {
            "since": since.isoformat(),
            "until": today.isoformat(),
            "days": since_days,
        },
        "totals": {
            "quantity": round(total_qty, 1),
            "revenue_eur": round(total_revenue, 2),
        },
        "daily": sorted(daily.values(), key=lambda d: d["date"]),
        "by_product": sorted(by_product.values(), key=lambda p: -p["revenue_eur"]),
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    }
