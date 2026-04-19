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
from typing import Annotated, Literal

import plotly.graph_objects as go
from langchain_core.tools import tool
from pydantic import Field

from app.integrations.notion_client import list_catalog, list_sales

logger = logging.getLogger(__name__)

# Warm palette matching the boulangerie theme (kept in sync with public/style.css).
_CHART_COLOURS = {
    "primary": "#c47a4a",   # crust terracotta
    "accent":  "#d9a679",   # wheat
    "ink":     "#5a3320",   # oven-brown text
    "bg":      "#fdf9f1",   # paper
    "grid":    "#e8c9a0",   # soft-crust
    # Multi-line palette — warm tones that stay legible side-by-side.
    "palette": [
        "#c47a4a",  # crust terracotta
        "#d9a679",  # wheat
        "#8b6240",  # roasted brown
        "#e8a572",  # warm peach
        "#5a3320",  # oven-brown
        "#a8623a",  # crust dark
    ],
}


def _apply_bakery_theme(fig: go.Figure, title: str) -> None:
    """Align Plotly figure with the custom Chainlit palette."""
    fig.update_layout(
        title={"text": title, "font": {"color": _CHART_COLOURS["ink"], "size": 16}},
        plot_bgcolor=_CHART_COLOURS["bg"],
        paper_bgcolor=_CHART_COLOURS["bg"],
        font={"color": _CHART_COLOURS["ink"], "family": "Quicksand, system-ui, sans-serif"},
        colorway=_CHART_COLOURS["palette"],
        xaxis={"gridcolor": _CHART_COLOURS["grid"], "linecolor": _CHART_COLOURS["grid"]},
        yaxis={"gridcolor": _CHART_COLOURS["grid"], "linecolor": _CHART_COLOURS["grid"]},
        margin={"l": 40, "r": 20, "t": 50, "b": 40},
        legend={"bgcolor": "rgba(0,0,0,0)", "borderwidth": 0},
    )


def _resolve_product_matches(term: str, rows: list[dict]) -> list[str]:
    """Return the distinct catalog names matching ``term`` (partial, lowercase)."""
    q = term.lower().strip()
    if not q:
        return []
    return sorted({
        r.get("product") or ""
        for r in rows
        if q in (r.get("product") or "").lower() and r.get("product")
    })


@tool
def render_sales_chart(
    products: Annotated[
        list[str] | None,
        Field(
            description=(
                "Liste de produits à tracer (match partiel insensible à la casse, "
                "un produit par ligne). Exemples : ['croissant'], "
                "['croissant', 'baguette'], ['pain'] — chaque terme peut matcher "
                "plusieurs entrées du catalogue. Laisse vide pour tracer le top 5 "
                "produits de la période."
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

    Trois comportements selon le paramètre ``products`` :

    - **Un seul produit** (`['croissant']`) → **courbe quotidienne**
      (date × quantité vendue).
    - **Plusieurs produits** (`['croissant', 'baguette']`) → **plusieurs
      courbes superposées** avec légende, un line par produit matché.
    - **Aucun produit** (`None`) → **bar chart top-5** des meilleures
      ventes sur la période.

    Quand l'utiliser :
    - *« Montre-moi l'évolution des ventes de baguettes »* → `['baguette']`
    - *« Compare croissants et pains au chocolat »* → `['croissant', 'pain au chocolat']`
    - *« Graphique de mes 5 meilleures ventes »* → `None`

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

    # ── Multi-product line chart ─────────────────────────────────────────
    if products:
        resolved: dict[str, list[str]] = {}   # search term → matched products
        for term in products:
            matches = _resolve_product_matches(term, rows)
            if matches:
                resolved[term] = matches

        if not resolved:
            return {
                "type": "chart",
                "figure": None,
                "summary": (
                    f"Aucune vente pour {products} sur la période — "
                    "vérifie les noms ou élargis la fenêtre."
                ),
            }

        fig = go.Figure()
        all_dates_sets: list[set[str]] = []
        summary_bits: list[str] = []
        for term, matched in resolved.items():
            buckets: dict[str, float] = {}
            for r in rows:
                if (r.get("product") or "") in matched:
                    d = r.get("date") or "?"
                    buckets[d] = buckets.get(d, 0.0) + (r.get("quantity") or 0)
            if not buckets:
                continue
            dates = sorted(buckets.keys())
            qties = [round(buckets[d], 1) for d in dates]
            all_dates_sets.append(set(dates))
            label = matched[0] if len(matched) == 1 else f"{term} ({len(matched)} produits)"
            fig.add_trace(go.Scatter(
                x=dates, y=qties, mode="lines+markers", name=label,
                line={"width": 3}, marker={"size": 7},
                hovertemplate=f"<b>{label}</b><br>%{{x}} : %{{y:.0f}}<extra></extra>",
            ))
            summary_bits.append(f"{label} : {int(sum(qties))}")

        if not fig.data:
            return {"type": "chart", "figure": None, "summary": "Aucune donnée à tracer."}

        all_dates = sorted(set().union(*all_dates_sets)) if all_dates_sets else []
        title = (
            f"Ventes quotidiennes — {', '.join(resolved.keys())}"
            if len(resolved) > 1 else
            f"Ventes quotidiennes — {next(iter(resolved.values()))[0]}"
        )
        date_range = (
            f" du {all_dates[0]} au {all_dates[-1]}"
            if all_dates else ""
        )
        summary = f"{' · '.join(summary_bits)}{date_range}."

    # ── No product specified → top-5 bar chart ──────────────────────────
    else:
        totals: dict[str, float] = {}
        for r in rows:
            p = r.get("product") or "Inconnu"
            totals[p] = totals.get(p, 0.0) + (r.get("quantity") or 0)
        ranked = sorted(totals.items(), key=lambda kv: -kv[1])[:5]
        if not ranked:
            return {"type": "chart", "figure": None, "summary": "Aucune vente trouvée."}
        names = [p for p, _ in ranked]
        values = [round(v, 1) for _, v in ranked]

        fig = go.Figure(
            data=[go.Bar(
                x=names, y=values,
                text=[f"{v:.0f}" for v in values], textposition="outside",
                hovertemplate="%{x} : %{y:.0f} vendus<extra></extra>",
            )],
        )
        title = f"Top {len(names)} produits — {since_days} derniers jours"
        summary = " · ".join(f"{p} : {int(v)}" for p, v in ranked[:3])

    _apply_bakery_theme(fig, title)

    return {
        "type": "chart",
        "figure": fig.to_dict(),
        "title": title,
        "summary": summary,
        "fallback_to_full_history": fallback_applied,
        "window": {"since": since.isoformat(), "until": anchor.isoformat()},
    }


@tool
def render_product_ranking_chart(
    metric: Annotated[
        Literal["margin_pct", "price_eur", "cost_eur"],
        Field(
            description=(
                "Métrique du catalogue à classer. 'margin_pct' (marge brute en %) "
                "est la plus parlante pour Madeleine. 'price_eur' = prix de vente, "
                "'cost_eur' = coût de revient."
            )
        ),
    ] = "margin_pct",
    top_n: Annotated[
        int,
        Field(description="Nombre de produits à afficher (ordre décroissant).", ge=1, le=50),
    ] = 10,
    category: Annotated[
        str | None,
        Field(
            description=(
                "Filtre optionnel par catégorie : 'Pain', 'Viennoiserie', "
                "'Pâtisserie', 'Snacking'."
            )
        ),
    ] = None,
) -> dict:
    """Classement des produits du catalogue selon une métrique (marge, prix, coût).

    Affiche un **bar chart horizontal** des N meilleurs produits triés par la
    métrique choisie — Madeleine voit d'un coup d'œil ce qui rapporte le plus
    au kilo.

    Quand l'utiliser :
    - *« Quels sont mes produits avec la meilleure marge ? »* → `metric="margin_pct"`
    - *« Classe mes pâtisseries par prix »* → `category="Pâtisserie"`, `metric="price_eur"`
    - *« Top 5 des marges »* → `top_n=5`
    """
    try:
        items = list_catalog()
    except Exception:
        logger.exception("list_catalog() failed")
        raise

    if category:
        items = [i for i in items if (i.get("category") or "").lower() == category.lower()]

    items = [i for i in items if i.get(metric) is not None]
    if not items:
        return {
            "type": "chart",
            "figure": None,
            "summary": (
                f"Aucun produit avec `{metric}` trouvé"
                + (f" dans la catégorie {category}" if category else "")
                + "."
            ),
        }

    items.sort(key=lambda i: (i.get(metric) or 0), reverse=True)
    items = items[:top_n]

    # Horizontal bar: labels on Y-axis → easier to read long French product names.
    names = [i.get("product") or "?" for i in reversed(items)]
    values = [round(i.get(metric) or 0, 1) for i in reversed(items)]
    unit = {"margin_pct": "%", "price_eur": " €", "cost_eur": " €"}[metric]
    metric_label = {
        "margin_pct": "Marge",
        "price_eur":  "Prix de vente",
        "cost_eur":   "Coût de revient",
    }[metric]

    fig = go.Figure(
        data=[go.Bar(
            x=values, y=names, orientation="h",
            text=[f"{v}{unit}" for v in values], textposition="outside",
            hovertemplate=f"<b>%{{y}}</b><br>{metric_label} : %{{x}}{unit}<extra></extra>",
        )],
    )
    title = (
        f"Top {len(items)} — {metric_label}"
        + (f" ({category})" if category else "")
    )
    top_three = sorted(items, key=lambda i: -(i.get(metric) or 0))[:3]
    summary = " · ".join(
        f"{i.get('product')} : {round(i.get(metric) or 0, 1)}{unit}"
        for i in top_three
    )

    _apply_bakery_theme(fig, title)

    return {
        "type": "chart",
        "figure": fig.to_dict(),
        "title": title,
        "summary": summary,
        "metric": metric,
        "category": category,
    }
