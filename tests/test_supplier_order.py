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
    """Without email_body, the tool falls back to the built-in template."""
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
    assert result["email_body_source"] == "template"
    assert "farine T65" in result["email_body_sent"]

    smtp: MagicMock = mock_side_effects["smtp"]
    notion: MagicMock = mock_side_effects["notion"]
    smtp.assert_called_once()
    notion.assert_called_once()


def test_supplier_order_preserves_custom_body(mock_side_effects):
    """When email_body is passed, it must be sent verbatim (the whole
    point of the new workflow: Madeleine validates a text in chat, that
    exact text is what goes out via SMTP)."""
    custom = (
        "Objet : Commande Beurre AOP — Chez Madeleine\n\n"
        "Bonjour,\n\n"
        "Je vous passe commande pour :\n"
        "- 30 kg de Beurre AOP\n\n"
        "Montant estimé : 225,00 €\n\n"
        "Cordialement,\nMadeleine Croûton"
    )
    custom_subject = "Commande Beurre AOP — Chez Madeleine"
    result = envoyer_commande_fournisseur.invoke(
        {
            "supplier": "Laiterie du Midi",
            "products_description": "30 kg de Beurre AOP",
            "amount_eur": 225.00,
            "email_body": custom,
            "email_subject": custom_subject,
        }
    )
    assert result["status"] == "ok"
    assert result["email_body_source"] == "custom"
    assert result["email_body_sent"] == custom
    assert result["email_subject_sent"] == custom_subject

    smtp: MagicMock = mock_side_effects["smtp"]
    # Verify the SMTP layer received the exact body + subject (no reformat).
    call_kwargs = smtp.call_args.kwargs
    assert call_kwargs["body"] == custom
    assert call_kwargs["subject"] == custom_subject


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
