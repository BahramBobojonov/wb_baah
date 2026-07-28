from __future__ import annotations

from typing import Any

import bootstrap_metabase as mb


def query_card(card_id: int, dashboard_id: int) -> dict[str, Any]:
    result = mb.api(
        "POST",
        f"/api/card/{card_id}/query",
        {"parameters": [], "dashboard_id": dashboard_id},
        timeout=240,
    )
    if result.get("status") != "completed":
        raise RuntimeError(
            f"card {card_id} failed: {result.get('error') or result.get('status')}"
        )
    rows = result.get("data", {}).get("rows", [])
    if not rows:
        raise RuntimeError(f"card {card_id} returned no rows")
    return result


def main() -> None:
    mb.wait_for_health()
    mb.setup_or_login()
    dashboards = {
        item["name"]: item
        for item in mb.api("GET", "/api/dashboard")
        if not item.get("archived")
    }
    if mb.FINANCE_DASHBOARD_NAME not in dashboards:
        raise RuntimeError("finance dashboard was not found")
    dashboard_id = int(dashboards[mb.FINANCE_DASHBOARD_NAME]["id"])
    dashboard = mb.api("GET", f"/api/dashboard/{dashboard_id}")
    definitions = mb.finance_card_definitions()
    if len(dashboard.get("dashcards", [])) != len(definitions):
        raise RuntimeError("finance dashboard card count does not match definitions")
    if [item.get("name") for item in dashboard.get("parameters", [])] != [
        "Период", "Кабинет", "Тип отчёта"
    ]:
        raise RuntimeError("finance dashboard filters are incorrect")
    if dashboard.get("tabs"):
        raise RuntimeError("finance dashboard must not have tabs")
    if dashboard.get("width") != "full":
        raise RuntimeError("finance dashboard must use full width")

    for dashcard in dashboard.get("dashcards", []):
        card = dashcard.get("card")
        if not card:
            raise RuntimeError("finance dashboard contains an empty dashcard")
        query_card(int(card["id"]), dashboard_id)
    print(
        f"Finance Metabase validation completed: dashboard={dashboard_id}, "
        f"cards={len(definitions)}, filters=3"
    )


if __name__ == "__main__":
    main()
