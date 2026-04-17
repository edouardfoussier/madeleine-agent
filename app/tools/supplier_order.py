"""Supplier-order tool.

Combines two side-effects:
1. Send an SMTP email to the supplier (Mailtrap sandbox by default)
2. Create a row in the ``📋 Commandes Fournisseurs`` Notion database

The LLM is instructed (via the system prompt) to always confirm with
Madeleine before triggering this tool.
"""

from __future__ import annotations

import logging
from datetime import date, datetime
from typing import Annotated

from langchain_core.tools import tool
from pydantic import Field

from app.config import get_settings
from app.integrations.notion_client import create_supplier_order, list_stock
from app.integrations.smtp import send_email

logger = logging.getLogger(__name__)


def _resolve_supplier(supplier_name: str) -> dict:
    """Find the canonical supplier email and the ingredients they provide."""
    all_stock = list_stock()
    matched = [i for i in all_stock if (i["supplier"] or "").lower() == supplier_name.lower()]
    if not matched:
        # tolerant match ("Dupont" → "Minoterie Dupont")
        q = supplier_name.lower()
        matched = [i for i in all_stock if q in (i["supplier"] or "").lower()]
    if not matched:
        raise ValueError(
            f"Fournisseur '{supplier_name}' introuvable dans le stock. "
            f"Fournisseurs connus : {sorted({i['supplier'] for i in all_stock if i['supplier']})}"
        )
    first = matched[0]
    return {
        "supplier": first["supplier"],
        "email": first["supplier_email"],
        "ingredients": sorted({i["ingredient"] for i in matched if i["ingredient"]}),
    }


def _generate_email_body(
    supplier: str,
    products_description: str,
    delivery_date: str | None,
    notes: str | None,
) -> str:
    s = get_settings()
    lines = [
        "Bonjour,",
        "",
        f"Je vous passe commande pour la boulangerie « {s.bakery_name} » à {s.bakery_location}.",
        "",
        "Détail de la commande :",
        f"  • {products_description}",
        "",
    ]
    if delivery_date:
        lines += [f"Date de livraison souhaitée : {delivery_date}.", ""]
    if notes:
        lines += ["Notes complémentaires :", f"  {notes}", ""]
    lines += [
        "Merci d'accuser réception de cette commande à votre convenance.",
        "",
        "Cordialement,",
        s.bakery_owner,
        s.bakery_name,
    ]
    return "\n".join(lines)


@tool
def envoyer_commande_fournisseur(
    supplier: Annotated[
        str,
        Field(
            description=(
                "Nom du fournisseur. Doit correspondre à un fournisseur présent dans la "
                "base Stock Ingrédients (ex: 'Minoterie Dupont', 'Laiterie du Midi')."
            )
        ),
    ],
    products_description: Annotated[
        str,
        Field(
            description=(
                "Description libre et précise de la commande. Exemples : "
                "'50kg de farine T65', '20kg de beurre doux AOP + 10kg de beurre demi-sel'."
            )
        ),
    ],
    amount_eur: Annotated[
        float,
        Field(
            description=(
                "Montant TOTAL estimé en euros (TTC) de la commande. "
                "À calculer à partir des prix unitaires du stock et des quantités commandées."
            ),
            ge=0,
        ),
    ],
    delivery_date: Annotated[
        str | None,
        Field(description="Date de livraison souhaitée au format YYYY-MM-DD, ou None."),
    ] = None,
    notes: Annotated[
        str | None,
        Field(description="Notes complémentaires pour le fournisseur (facultatif)."),
    ] = None,
) -> dict:
    """Envoie un email de commande au fournisseur ET enregistre la commande dans Notion.

    ⚠️ **Action irréversible** : un vrai email SMTP est envoyé (en mode sandbox
    par défaut, via Mailtrap). Toujours confirmer avec Madeleine avant d'appeler
    cet outil.

    Usage typique :
    - *« Prépare-moi un mail pour commander 50kg de farine T65 chez Minoterie Dupont »*
    → récupère l'email fournisseur via le stock, calcule le montant, envoie, log Notion.
    """
    info = _resolve_supplier(supplier)
    if not info["email"]:
        raise ValueError(
            f"Aucun email connu pour le fournisseur '{info['supplier']}'. Ajoutez-le dans Notion."
        )

    subject = f"Commande {datetime.now().strftime('%Y%m%d-%H%M')} — {info['supplier']}"
    body = _generate_email_body(info["supplier"], products_description, delivery_date, notes or "")

    # 1) Send email
    send_result = send_email(to=info["email"], subject=subject, body=body)

    # 2) Log into Notion
    reference = f"CMD-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    create_supplier_order(
        reference=reference,
        supplier=info["supplier"],
        products_description=products_description,
        amount_eur=amount_eur,
        email_sent_to=info["email"],
        status="Envoyée",
        notes=notes or "",
        order_date=date.today(),
    )

    return {
        "status": "ok",
        "reference": reference,
        "supplier": info["supplier"],
        "email_to": info["email"],
        "amount_eur": round(amount_eur, 2),
        "delivery_date": delivery_date,
        "mode": send_result["mode"],
        "email_preview": body,
        "message": (
            f"Commande {reference} envoyée à {info['supplier']} ({info['email']}) "
            f"pour {round(amount_eur, 2)} € — {'mode sandbox (Mailtrap)' if send_result['mode'] == 'sandbox' else 'envoi réel'}."
        ),
    }
