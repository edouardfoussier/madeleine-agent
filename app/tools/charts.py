"""Chart-rendering tools — inspired by [nao](https://github.com/getnao/nao).

These tools don't just return numbers — they return a small JSON payload with
a Plotly figure spec (``{"type": "chart", "figure": {...}, "summary": "..."}``)
that the Chainlit layer recognises and renders inline with ``cl.Plotly``.

Keeping the Plotly spec in the tool output (rather than having the tool call
``cl.Plotly`` directly) means:

- The tool stays pure and testable offline (no Chainlit context required).
- Evals see a regular dict — ``must_mention`` / trajectory checks work.
- The Chainlit renderer stays the single place that knows about UI.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from typing import Annotated

import plotly.graph_objects as go
from langchain_core.tools import tool
from pydantic import Field

from app.integrations.notion_client import list_sales

logger = logging.getLogger(__name__)

# Warm palette matching the boulangerie theme (kept in sync with public/style.css).
_CHART_COLOURS = {
    "primary": "#c47a4a",   # crust terracotta
    "accent":  "#d9a679",   # wheat
    "ink":     "#5a3320",   # oven-brown text
    "bg":      "#fdf9f1",   # paper
    "grid":    "#e8c9a0",   # soft-crust
}


def _apply_bakery_theme(fig: go.Figure, title: str) -> None:
    """Align Plotly figure with the custom Chainlit palette."""
    fig.update_layout(
        title={"text": title, "font": {"color": _CHART_COLOURS["ink"], "size": 16}},
        plot_bgcolor=_CHART_COLOURS["bg"],
        paper_bgcolor=_CHART_COLOURS["bg"],
        font={"color": _CHART_COLOURS["ink"], "family": "Quicksand, system-ui, sans-serif"},
        colorway=[_CHART_COLOURS["primary"], _CHART_COLOURS["accent"]],
        xaxis={"gridcolor": _CHART_COLOURS["grid"], "linecolor": _CHART_COLOURS["grid"]},
        yaxis={"gridcolor": _CHART_COLOURS["grid"], "linecolor": _CHART_COLOURS["grid"]},
        margin={"l": 40, "r": 20, "t": 50, "b": 40},
    )


@tool
def render_sales_chart(
    product_name: Annotated[
        str | None,
        Field(
            description=(
                "Produit à tracer, match partiel insensible à la casse "
                "('croissant' → 'Croissant pur beurre'). Laisse vide pour "
                "tracer le top 5 produits sur la période."
            )
        ),
    ] = None,
    since_days: Annotated[
        int,
        Field(
            description=(
                "Fenêtre en jours avant la date de référence. Par défaut 30. "
                "Si la fenêtre ne contient aucune donnée, l'outil élargit "
                "automatiquement à tout l'historique disponible."
            ),
            ge=1,
            le=365,
        ),
    ] = 30,
    reference_date: Annotated[
        str | None,
        Field(description="Date de fin de fenêtre au format YYYY-MM-DD (défaut : aujourd'hui)."),
    ] = None,
) -> dict:
    """Trace un graphique interactif des ventes et l'affiche directement dans le chat.

    Quand l'utiliser :
    - Madeleine demande *« montre-moi l'évolution des ventes de baguettes »*
    - *« Fais-moi un graphe des croissants sur 30 jours »*
    - *« Comparer mes produits sur le mois »*

    Si un `product_name` est donné, le graphique est une **courbe quotidienne**
    (date × quantité vendue). Sinon, c'est un **barchart top-5 produits**
    (produit × quantité totale).

    Retourne un dict qui contient la spec Plotly JSON (``figure``) + un résumé
    textuel (``summary``) — Chainlit rend la figure inline via ``cl.Plotly``.
    """
    try:
        anchor = (
            datetime.strptime(reference_date, "%Y-%m-%d").date()
            if reference_date else date.today()
        )
    except ValueError:
        return {"error": f"reference_date '{reference_date}' invalide, attendu YYYY-MM-DD."}
    since = anchor - timedelta(days=since_days - 1)

    try:
        rows = list_sales(since=since, until=anchor)
    except Exception:
        logger.exception("list_sales() failed")
        raise

    fallback_applied = False
    if not rows:
        try:
            rows = list_sales()
        except Exception:
            logger.exception("list_sales() full history failed")
            raise
        fallback_applied = True

    if product_name:
        q = product_name.lower()
        rows = [r for r in rows if q in (r.get("product") or "").lower()]

    if not rows:
        return {
            "type": "chart",
            "figure": None,
            "summary": (
                f"Aucune vente pour '{product_name}' sur la période — "
                "rien à tracer. Essaie une autre requête."
                if product_name else
                "Aucune vente trouvée sur la période."
            ),
        }

    if product_name:
        # ── Line chart : quantité quotidienne d'un produit ───────────────
        buckets: dict[str, float] = {}
        for r in rows:
            d = r.get("date") or "?"
            buckets[d] = buckets.get(d, 0.0) + (r.get("quantity") or 0)
        dates = sorted(buckets.keys())
        quantities = [round(buckets[d], 1) for d in dates]

        fig = go.Figure(
            data=[go.Scatter(
                x=dates, y=quantities, mode="lines+markers",
                line={"width": 3}, marker={"size": 8},
                hovertemplate="%{x} : %{y:.0f} vendus<extra></extra>",
            )],
        )
        resolved_name = rows[0].get("product") or product_name
        title = f"Ventes quotidiennes — {resolved_name}"
        summary = (
            f"{int(sum(quantities))} {resolved_name.lower()} vendu(s) "
            f"sur {len(dates)} jour(s), du {dates[0]} au {dates[-1]}."
        )
    else:
        # ── Bar chart : top 5 produits sur la période ────────────────────
        totals: dict[str, float] = {}
        for r in rows:
            p = r.get("product") or "Inconnu"
            totals[p] = totals.get(p, 0.0) + (r.get("quantity") or 0)
        ranked = sorted(totals.items(), key=lambda kv: -kv[1])[:5]
        products = [p for p, _ in ranked]
        values = [round(v, 1) for _, v in ranked]

        fig = go.Figure(
            data=[go.Bar(
                x=products, y=values,
                text=[f"{v:.0f}" for v in values], textposition="outside",
                hovertemplate="%{x} : %{y:.0f} vendus<extra></extra>",
            )],
        )
        title = f"Top {len(products)} produits — {since_days} derniers jours"
        summary = " · ".join(f"{p} : {int(v)}" for p, v in ranked[:3])

    _apply_bakery_theme(fig, title)

    return {
        "type": "chart",
        "figure": fig.to_dict(),   # serialisable, rendu côté Chainlit via cl.Plotly
        "title": title,
        "summary": summary,
        "fallback_to_full_history": fallback_applied,
        "window": {"since": since.isoformat(), "until": anchor.isoformat()},
    }
