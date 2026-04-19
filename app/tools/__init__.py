"""Tools exposed to the LangGraph agent.

Each tool is a pure function decorated with @tool (LangChain) so LangGraph
can introspect its signature, docstring and argument schema automatically.

Naming convention: verbs in French when user-facing side effects
("envoyer_commande_fournisseur"), and English+snake_case for internal
read/query operations.
"""

from app.tools.charts import render_product_ranking_chart, render_sales_chart
from app.tools.forecast import forecast_production
from app.tools.helpers import calculate, get_notion_page_url
from app.tools.notion_read import (
    get_product_catalog,
    get_sales_history,
    get_stock_ingredients,
)
from app.tools.supplier_order import envoyer_commande_fournisseur

ALL_TOOLS = [
    get_stock_ingredients,
    get_product_catalog,
    get_sales_history,
    envoyer_commande_fournisseur,
    forecast_production,
    calculate,
    get_notion_page_url,
    render_sales_chart,
    render_product_ranking_chart,
]

__all__ = [
    "ALL_TOOLS",
    "calculate",
    "envoyer_commande_fournisseur",
    "forecast_production",
    "get_notion_page_url",
    "get_product_catalog",
    "get_sales_history",
    "get_stock_ingredients",
    "render_product_ranking_chart",
    "render_sales_chart",
]
