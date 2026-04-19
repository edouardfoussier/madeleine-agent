"""Notion API wrapper.

Thin layer around the official `notion-client` Python SDK that:
- exposes simple, typed helpers for the 4 bakery databases
- flattens Notion's verbose `properties` payload into plain dicts
- retries transient errors (network, rate-limits) via tenacity

The 4 databases:
  📦 Stock Ingrédients     — ingredients inventory
  🥖 Catalogue Produits    — product catalog (price, cost, margin)
  📊 Historique Ventes     — daily sales history
  📋 Commandes Fournisseurs — supplier orders (written by the agent)
"""

from __future__ import annotations

import logging
from datetime import date
from functools import lru_cache
from typing import Any

from notion_client import Client
from tenacity import retry, stop_after_attempt, wait_exponential_jitter

from app.config import Settings, get_settings

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# Low-level property extractors
# ─────────────────────────────────────────────────────────────────────────────

def _prop_title(prop: dict[str, Any]) -> str:
    return "".join(t.get("plain_text", "") for t in prop.get("title", []))


def _prop_rich_text(prop: dict[str, Any]) -> str:
    return "".join(t.get("plain_text", "") for t in prop.get("rich_text", []))


def _prop_number(prop: dict[str, Any]) -> float | None:
    return prop.get("number")


def _prop_select(prop: dict[str, Any]) -> str | None:
    s = prop.get("select")
    return s.get("name") if s else None


def _prop_checkbox(prop: dict[str, Any]) -> bool:
    return bool(prop.get("checkbox", False))


def _prop_email(prop: dict[str, Any]) -> str | None:
    return prop.get("email")


def _prop_date(prop: dict[str, Any]) -> str | None:
    d = prop.get("date")
    return d.get("start") if d else None


def _prop_formula_number(prop: dict[str, Any]) -> float | None:
    f = prop.get("formula") or {}
    return f.get("number")


# ─────────────────────────────────────────────────────────────────────────────
# Client
# ─────────────────────────────────────────────────────────────────────────────

@lru_cache(maxsize=1)
def get_notion_client(settings: Settings | None = None) -> Client:
    settings = settings or get_settings()
    if not settings.notion_token:
        raise RuntimeError(
            "NOTION_TOKEN is not set. Copy .env.example to .env and fill in the Notion integration token."
        )
    return Client(auth=settings.notion_token)


@lru_cache(maxsize=16)
def _resolve_data_source_id(database_id: str) -> str:
    """Look up the primary data-source id for a database.

    Since Notion API 2025-09-03, databases are containers referencing one or
    more data sources. Queries go through ``data_sources.query`` using the
    data-source id, not the legacy database id. For our 4 bakery databases,
    each has exactly one data source; we pick the first.
    """
    client = get_notion_client()
    db = client.databases.retrieve(database_id=database_id)
    sources = db.get("data_sources") or []
    if not sources:
        raise RuntimeError(
            f"Notion database {database_id} exposes no data_sources. "
            "Share the database with your integration and try again."
        )
    return sources[0]["id"]


@retry(stop=stop_after_attempt(3), wait=wait_exponential_jitter(initial=1, max=8))
def _query_all(database_id: str, **query_kwargs: Any) -> list[dict[str, Any]]:
    """Page through a Notion data-source query until all results are collected."""
    client = get_notion_client()
    data_source_id = _resolve_data_source_id(database_id)
    results: list[dict[str, Any]] = []
    start_cursor: str | None = None
    while True:
        payload: dict[str, Any] = {"data_source_id": data_source_id, **query_kwargs}
        if start_cursor:
            payload["start_cursor"] = start_cursor
        resp = client.data_sources.query(**payload)
        results.extend(resp.get("results", []))
        if not resp.get("has_more"):
            break
        start_cursor = resp.get("next_cursor")
    return results


# ─────────────────────────────────────────────────────────────────────────────
# Domain extractors
# ─────────────────────────────────────────────────────────────────────────────

def list_stock() -> list[dict[str, Any]]:
    """Return the full ingredient stock as a list of plain dicts."""
    settings = get_settings()
    rows = _query_all(settings.notion_db_stock)
    out: list[dict[str, Any]] = []
    for r in rows:
        p = r["properties"]
        quantity = _prop_number(p.get("Quantité en stock", {})) or 0
        threshold = _prop_number(p.get("Seuil alerte", {})) or 0
        out.append(
            {
                "ingredient": _prop_title(p.get("Ingrédient", {})),
                "quantity": quantity,
                "unit": _prop_select(p.get("Unité", {})),
                "threshold": threshold,
                "needs_restock": quantity <= threshold if threshold else False,
                "supplier": _prop_select(p.get("Fournisseur", {})),
                "supplier_email": _prop_email(p.get("Email fournisseur", {})),
                "unit_price_eur": _prop_number(p.get("Prix unitaire (€)", {})),
                "last_delivery": _prop_date(p.get("Dernière livraison", {})),
            }
        )
    return out


def list_catalog() -> list[dict[str, Any]]:
    """Return the product catalog with prices, costs, margin."""
    settings = get_settings()
    rows = _query_all(settings.notion_db_catalog)
    out: list[dict[str, Any]] = []
    for r in rows:
        p = r["properties"]
        price = _prop_number(p.get("Prix de vente TTC (€)", {})) or 0
        cost = _prop_number(p.get("Coût de revient (€)", {})) or 0
        margin_pct = _prop_formula_number(p.get("Marge (%)", {}))
        if margin_pct is None and price:
            margin_pct = round((price - cost) / price * 100, 1)
        out.append(
            {
                "product": _prop_title(p.get("Produit", {})),
                "category": _prop_select(p.get("Catégorie", {})),
                "price_eur": price,
                "cost_eur": cost,
                "margin_pct": margin_pct,
                "prep_time_min": _prop_number(p.get("Temps de préparation (min)", {})),
                "main_ingredients": _prop_rich_text(p.get("Ingrédients principaux", {})),
                "available": _prop_checkbox(p.get("Disponible", {})),
            }
        )
    return out


def list_sales(since: date | None = None, until: date | None = None) -> list[dict[str, Any]]:
    """Return sales rows, optionally filtered to a date window (inclusive)."""
    settings = get_settings()
    filters: list[dict[str, Any]] = []
    if since:
        filters.append({"property": "Date", "date": {"on_or_after": since.isoformat()}})
    if until:
        filters.append({"property": "Date", "date": {"on_or_before": until.isoformat()}})
    query_kwargs: dict[str, Any] = {}
    if len(filters) == 1:
        query_kwargs["filter"] = filters[0]
    elif len(filters) == 2:
        query_kwargs["filter"] = {"and": filters}

    rows = _query_all(settings.notion_db_sales, **query_kwargs)
    out: list[dict[str, Any]] = []
    for r in rows:
        p = r["properties"]
        out.append(
            {
                "date": _prop_date(p.get("Date", {})),
                "weekday": _prop_select(p.get("Jour", {})),
                "product": _prop_select(p.get("Produit", {})),
                "quantity": _prop_number(p.get("Quantité vendue", {})) or 0,
                "revenue_eur": _prop_number(p.get("CA (€)", {})) or 0,
            }
        )
    return out


def create_supplier_order(
    reference: str,
    supplier: str,
    products_description: str,
    amount_eur: float,
    email_sent_to: str,
    status: str = "Envoyée",
    notes: str = "",
    order_date: date | None = None,
) -> dict[str, Any]:
    """Create a new row in the `📋 Commandes Fournisseurs` database."""
    settings = get_settings()
    client = get_notion_client()
    order_date = order_date or date.today()

    properties: dict[str, Any] = {
        "Référence commande": {"title": [{"text": {"content": reference}}]},
        "Fournisseur": {"select": {"name": supplier}},
        "Produits commandés": {"rich_text": [{"text": {"content": products_description}}]},
        "Montant estimé (€)": {"number": round(float(amount_eur), 2)},
        "Email envoyé à": {"email": email_sent_to},
        "Statut": {"select": {"name": status}},
        "Date commande": {"date": {"start": order_date.isoformat()}},
    }
    if notes:
        properties["Notes"] = {"rich_text": [{"text": {"content": notes}}]}

    data_source_id = _resolve_data_source_id(settings.notion_db_orders)
    page = client.pages.create(
        parent={"type": "data_source_id", "data_source_id": data_source_id},
        properties=properties,
    )
    logger.info("Created supplier order %s for %s (€%s)", reference, supplier, amount_eur)
    return page
