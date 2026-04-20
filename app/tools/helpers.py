"""Small cross-cutting helper tools.

- ``calculate`` : safe arithmetic evaluator. LLMs hallucinate basic sums
  (classic "82 + 33 + 26 = 141" looks right, but "28.70 + 13.86 + 12.48 = 54.04"
  when the correct answer is 55.04 is a 1€ silent rounding drift). Offloading
  every 3+-operand computation to Python eliminates that class of error.

- ``get_notion_page_url`` : returns the Notion URLs of the 4 bakery databases
  so Madeleine can click through to edit directly what the agent cannot write.
"""

from __future__ import annotations

import ast
import logging
import operator as op
from typing import Annotated

from langchain_core.tools import tool
from pydantic import Field

from app.config import get_settings

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# calculate — safe arithmetic eval (no ``eval()`` → no code injection)
# ─────────────────────────────────────────────────────────────────────────────

_ALLOWED_BINOPS = {
    ast.Add: op.add, ast.Sub: op.sub, ast.Mult: op.mul,
    ast.Div: op.truediv, ast.FloorDiv: op.floordiv,
    ast.Mod: op.mod, ast.Pow: op.pow,
}
_ALLOWED_UNOPS = {ast.UAdd: op.pos, ast.USub: op.neg}


def _eval_node(node: ast.AST) -> float:
    if isinstance(node, ast.Constant):
        if not isinstance(node.value, (int, float)):
            raise ValueError(f"Constante non numérique: {node.value!r}")
        return float(node.value)
    if isinstance(node, ast.BinOp) and type(node.op) in _ALLOWED_BINOPS:
        return _ALLOWED_BINOPS[type(node.op)](_eval_node(node.left), _eval_node(node.right))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _ALLOWED_UNOPS:
        return _ALLOWED_UNOPS[type(node.op)](_eval_node(node.operand))
    raise ValueError(f"Opération non autorisée: {ast.dump(node)}")


@tool
def calculate(
    expression: Annotated[
        str,
        Field(
            description=(
                "Expression arithmétique à évaluer. Exemples : "
                "'28.70 + 13.86 + 12.48', '(106.60 - 28.70) / 106.60 * 100', "
                "'82 * 0.35'. Seuls +, -, *, /, //, %, ** et parenthèses sont autorisés."
            ),
        ),
    ],
) -> dict:
    """Calculatrice déterministe — à utiliser DÈS que plus de 2 nombres sont impliqués.

    Les LLMs font des erreurs silencieuses sur les sommes de plus de 2 termes
    décimaux (cf. marges de boulangerie). Cet outil renvoie toujours le résultat
    exact de l'expression, plus sa version arrondie à 2 décimales.

    À utiliser quand Madeleine demande :
    - Un total (CA, marge, coûts cumulés…)
    - Un pourcentage ou un ratio
    - Une comparaison à plusieurs chiffres
    """
    logger.info("TOOL calculate(expression=%r)", expression)
    try:
        tree = ast.parse(expression, mode="eval")
        value = _eval_node(tree.body)
    except (SyntaxError, ValueError) as e:
        return {"error": f"Expression invalide: {e}", "expression": expression}
    rounded = round(value, 2)
    return {
        "expression": expression,
        "value": value,
        "value_rounded_2": rounded,
    }


# ─────────────────────────────────────────────────────────────────────────────
# get_notion_page_url — direct links so Madeleine can edit in Notion
# ─────────────────────────────────────────────────────────────────────────────

_LABEL_TO_DB = {
    "stock": ("notion_db_stock", "📦 Stock Ingrédients"),
    "catalog": ("notion_db_catalog", "🥖 Catalogue Produits"),
    "catalogue": ("notion_db_catalog", "🥖 Catalogue Produits"),
    "sales": ("notion_db_sales", "📊 Historique Ventes"),
    "ventes": ("notion_db_sales", "📊 Historique Ventes"),
    "orders": ("notion_db_orders", "📋 Commandes Fournisseurs"),
    "commandes": ("notion_db_orders", "📋 Commandes Fournisseurs"),
}


@tool
def get_notion_page_url(
    database: Annotated[
        str,
        Field(
            description=(
                "Quelle base Notion lier. Valeurs acceptées : "
                "'stock', 'catalogue', 'ventes', 'commandes' (ou 'all' pour tout)."
            ),
        ),
    ] = "all",
) -> dict:
    """Fournit les liens directs vers les bases Notion de la boulangerie.

    Utile quand Madeleine veut :
    - Aller modifier/saisir une info que l'agent ne peut pas écrire
      (seules les commandes fournisseurs sont écrites automatiquement)
    - Vérifier quelque chose à la main
    - Ouvrir la vue brute de ses ventes, son stock, son catalogue

    Retourne un dict de labels → URLs Notion cliquables.
    """
    logger.info("TOOL get_notion_page_url(database=%s)", database)
    s = get_settings()
    key = database.strip().lower()
    if key in {"all", "*", ""}:
        targets = list(_LABEL_TO_DB.values())
        # dedupe (fr/en aliases map to the same DB)
        seen = set()
        targets = [t for t in targets if not (t[0] in seen or seen.add(t[0]))]
    else:
        match = _LABEL_TO_DB.get(key)
        if not match:
            return {
                "error": f"Base inconnue: {database!r}",
                "allowed": ["stock", "catalogue", "ventes", "commandes", "all"],
            }
        targets = [match]

    links: dict[str, str] = {}
    for attr, label in targets:
        db_id = getattr(s, attr, None)
        if db_id:
            # Notion expects the UUID WITHOUT dashes in the URL path. Raw IDs
            # straight from the Notion API come with dashes (``abc123-def4-...``)
            # which *sometimes* redirect, sometimes 404. Strip them for
            # consistency.
            links[label] = f"https://www.notion.so/{db_id.replace('-', '')}"
    return {"links": links}
