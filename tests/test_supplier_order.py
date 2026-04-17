"""Tests for the supplier-order tool.

We stub the SMTP and Notion writes so nothing leaves the test process.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from app.tools.supplier_order import envoyer_commande_fournisseur


@pytest.fixture
def mock_side_effects(mock_notion_in_tools):
    with (
        patch("app.tools.supplier_order.send_email") as smtp,
        patch("app.tools.supplier_order.create_supplier_order") as notion_write,
    ):
        smtp.return_value = {"mode": "sandbox", "host": "sandbox.smtp.mailtrap.io",
                             "to": "x", "subject": "y", "message_id": "<id>"}
        notion_write.return_value = {"id": "page-id"}
        yield {"smtp": smtp, "notion": notion_write}


def test_supplier_order_happy_path(mock_side_effects):
    result = envoyer_commande_fournisseur.invoke(
        {
            "supplier": "Minoterie Dupont",
            "products_description": "50kg de farine T65",
            "amount_eur": 47.50,
            "delivery_date": "2026-04-20",
        }
    )
    assert result["status"] == "ok"
    assert result["email_to"] == "contact@minoterie-dupont.fr"
    assert result["supplier"] == "Minoterie Dupont"
    assert "farine T65" in result["email_preview"]

    smtp: MagicMock = mock_side_effects["smtp"]
    notion: MagicMock = mock_side_effects["notion"]
    smtp.assert_called_once()
    notion.assert_called_once()


def test_supplier_order_tolerant_match(mock_side_effects):
    # Passing just "Dupont" should resolve to "Minoterie Dupont"
    result = envoyer_commande_fournisseur.invoke(
        {
            "supplier": "Dupont",
            "products_description": "20kg farine",
            "amount_eur": 19.00,
        }
    )
    assert result["supplier"] == "Minoterie Dupont"


def test_supplier_order_unknown_supplier(mock_side_effects):
    with pytest.raises(Exception) as exc_info:
        envoyer_commande_fournisseur.invoke(
            {
                "supplier": "Fournisseur Inconnu",
                "products_description": "test",
                "amount_eur": 10,
            }
        )
    assert "introuvable" in str(exc_info.value).lower()
