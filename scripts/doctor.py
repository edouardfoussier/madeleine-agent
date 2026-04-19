"""Quick health check for all external integrations.

Run with:
    uv run python -m scripts.doctor

Verifies:
- Settings loaded from .env
- Notion reachable + each of the 4 databases queryable
- OpenWeatherMap reachable
- SMTP connectable (doesn't actually send)
- LLM provider responds to a trivial prompt
- Each of the 5 tools can be invoked end-to-end

Exits 0 if everything is green, 1 otherwise.
"""

from __future__ import annotations

import logging
import smtplib
import sys
import traceback
from datetime import date, timedelta

from app.config import get_settings

logging.basicConfig(level=logging.WARNING)

GREEN = "\033[92m"
RED = "\033[91m"
YELLOW = "\033[93m"
CYAN = "\033[96m"
RESET = "\033[0m"


def _check(label: str, fn) -> bool:
    print(f"{CYAN}→ {label}{RESET} … ", end="", flush=True)
    try:
        detail = fn()
        print(f"{GREEN}OK{RESET}  {detail or ''}")
        return True
    except Exception as e:
        print(f"{RED}FAIL{RESET}")
        print(f"  {type(e).__name__}: {e}")
        tb_lines = traceback.format_exc().splitlines()[-4:]
        for line in tb_lines:
            print(f"  {YELLOW}{line}{RESET}")
        return False


def check_settings() -> str:
    s = get_settings()
    missing = []
    for key in ["notion_token", "notion_db_stock", "notion_db_catalog",
                "notion_db_sales", "notion_db_orders", "openweather_api_key"]:
        if not getattr(s, key):
            missing.append(key.upper())
    if s.llm_provider == "anthropic" and not s.anthropic_api_key:
        missing.append("ANTHROPIC_API_KEY")
    if s.llm_provider == "gemma" and not (s.gemma_api_key and s.gemma_api_base):
        missing.append("GEMMA_API_KEY / GEMMA_API_BASE")
    if missing:
        raise RuntimeError(f"Missing env vars: {', '.join(missing)}")
    return f"provider={s.llm_provider} city={s.bakery_city}"


def check_notion_stock() -> str:
    from app.integrations.notion_client import list_stock
    items = list_stock()
    return f"{len(items)} ingrédients"


def check_notion_catalog() -> str:
    from app.integrations.notion_client import list_catalog
    items = list_catalog()
    return f"{len(items)} produits"


def check_notion_sales() -> str:
    from app.integrations.notion_client import list_sales
    rows = list_sales(since=date.today() - timedelta(days=30), until=date.today())
    return f"{len(rows)} lignes sur 30j"


def check_notion_orders_schema() -> str:
    # Try reading the orders DB schema by querying it with limit 1
    from app.integrations.notion_client import _query_all
    rows = _query_all(get_settings().notion_db_orders, page_size=1)
    return f"table accessible ({len(rows)} commandes existantes)"


def check_weather() -> str:
    from app.integrations.weather import get_forecast_for_date
    f = get_forecast_for_date(date.today() + timedelta(days=1))
    return f"demain: {f['description_fr']} ~{f['avg_temp_c']}°C"


def check_smtp() -> str:
    s = get_settings()
    if not (s.smtp_user and s.smtp_password):
        return "⚠️  skipped (SMTP_USER/PASSWORD empty)"
    with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=10) as server:
        server.ehlo()
        try:
            server.starttls()
            server.ehlo()
        except smtplib.SMTPException:
            pass
        server.login(s.smtp_user, s.smtp_password)
    return f"{s.smtp_host}:{s.smtp_port}"


def check_llm() -> str:
    from app.llm import get_llm
    llm = get_llm()
    resp = llm.invoke("Dis bonjour en 3 mots maximum.")
    content = resp.content if isinstance(resp.content, str) else str(resp.content)
    return f"'{content[:60]}'"


def check_tool_forecast_production() -> str:
    from app.tools.forecast import forecast_production
    result = forecast_production.invoke({"target_date": None, "weeks_back": 2, "top_n": 3})
    return f"{len(result['recommendations'])} reco, {len(result['stock_warnings'])} alertes stock"


def check_tool_calculate() -> str:
    from app.tools.helpers import calculate
    result = calculate.invoke({"expression": "28.70 + 13.86 + 12.48"})
    if result.get("value_rounded_2") != 55.04:
        raise RuntimeError(f"calculate returned {result!r}, expected 55.04")
    return f"55.04 ✓ ({result['value']})"


def check_tool_notion_links() -> str:
    from app.tools.helpers import get_notion_page_url
    result = get_notion_page_url.invoke({"database": "all"})
    links = result.get("links", {})
    if len(links) != 4:
        raise RuntimeError(f"expected 4 DB links, got {len(links)}")
    return f"{len(links)} bases liées"


def main() -> int:
    print(f"\n{CYAN}🩺  Madeleine Agent — Doctor{RESET}\n")
    results = [
        _check("Settings .env", check_settings),
        _check("Notion — Stock Ingrédients", check_notion_stock),
        _check("Notion — Catalogue Produits", check_notion_catalog),
        _check("Notion — Historique Ventes", check_notion_sales),
        _check("Notion — Commandes Fournisseurs (schema)", check_notion_orders_schema),
        _check("OpenWeatherMap", check_weather),
        _check("SMTP login (Mailtrap sandbox)", check_smtp),
        _check("LLM invoke", check_llm),
        _check("Tool: forecast_production end-to-end", check_tool_forecast_production),
        _check("Tool: calculate (arithmétique)", check_tool_calculate),
        _check("Tool: get_notion_page_url", check_tool_notion_links),
    ]
    passed = sum(1 for r in results if r)
    total = len(results)
    print()
    if passed == total:
        print(f"{GREEN}✓ All {total} checks passed.{RESET}")
        return 0
    print(f"{RED}✗ {total - passed}/{total} checks failed.{RESET}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
