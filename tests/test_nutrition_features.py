from base64 import b64decode
from datetime import date
from pathlib import Path

import gradio as gr

import main
from src.food_catalog import documented_categories
from src.nutrition_features import (
    adjust_water, read_water, save_water_goal, weekly_summary,
)


def test_water_uses_selected_day_and_preserves_calorie_records(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "TRACKING_DB", tmp_path / "tracking.sqlite3")
    owner = main.LOCAL_TRACKING_OWNER
    request = gr.Request()
    day = "2026-11-20"
    state = (day, "2026-11-01")

    def click(action, **kwargs):
        payload = dict(action=action, date=day, **kwargs)
        return main.handle_tracking_control(owner, state, request, gr.EventData(None, payload))[0]

    assert "0 / 8 bardak" in click("minus")
    assert "1 / 8 bardak · 250 ml" in click("plus")
    assert "1 / 10 bardak" in click("goal", value="10")
    assert "0 / 10 bardak" in click("minus")
    with main._tracking_connection() as connection:
        assert read_water(connection, owner, day) == (0, 10)
        assert read_water(connection, "other", day) == (0, 8)
        assert read_water(connection, owner, "2026-11-21") == (0, 10)
        assert connection.execute("SELECT count(*) FROM meals").fetchone()[0] == 0


def test_water_click_uses_the_card_date_after_midnight(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "TRACKING_DB", tmp_path / "tracking.sqlite3")
    monkeypatch.setattr(main, "_today", lambda: date(2026, 12, 1))
    owner = main.LOCAL_TRACKING_OWNER
    event = gr.EventData(None, {"action": "plus", "date": "2026-11-30"})
    html, state = main.handle_tracking_control(owner, None, gr.Request(), event)

    assert state == ("2026-11-30", "2026-11-01")
    assert 'data-water-day="2026-11-30"' in html
    assert "1 / 8 bardak · 250 ml" in html
    assert '<progress max="8" value="1"' in html
    with main._tracking_connection() as connection:
        assert read_water(connection, owner, "2026-11-30") == (1, 8)
        assert read_water(connection, owner, "2026-12-01") == (0, 8)


def test_catalog_ui_is_removed_and_comparison_is_independent():
    demo = main.create_demo()
    config = demo.get_config_file()
    components = config["components"]
    comparison = next(component for component in components if component["props"].get("elem_id") == "food-comparison")
    assert comparison["props"]["open"] is False
    analysis = next(component for component in components if component["props"].get("id") == "analysis-page")

    def find_layout(node, component_id):
        if node["id"] == component_id:
            return node
        for child in node.get("children", []):
            found = find_layout(child, component_id)
            if found:
                return found
        return None

    analysis_layout = find_layout(config["layout"], analysis["id"])
    assert comparison["id"] in {child["id"] for child in analysis_layout["children"]}
    assert len([component for component in components if component["type"] == "tabitem"]) == 4
    for removed in ("Yemek Kataloğu", "catalog-results", "Yemek ara", "Favorilerim", "catalog-heart"):
        assert removed not in str(config)
    callbacks = {block.fn.__name__ for block in demo.fns.values() if block.fn}
    assert "catalog_view" not in callbacks
    assert "change_favorite" not in callbacks


def test_all_102_catalog_categories_and_comparison_values():
    foods = main.get_food_choices(main.load_class_names())
    root = Path(main.PROJECT_ROOT)
    categories = documented_categories(root / "reports" / "catalog_102_yemek_listesi.md")
    assert len(foods) == len(categories) == 102
    assert {label for label, _ in foods} == set(categories)
    demo = main.create_demo()
    compare = next(block.fn for block in demo.fns.values() if block.fn and block.fn.__name__ == "compare_foods")
    first, second = "baklava", "ayran"
    for amount in (100, 125):
        html = compare(first, second, amount)
        values = [main.calculate_total_calories(food, amount) for food in (first, second)]
        for value in (*values, abs(values[0] - values[1])):
            assert main.format_calories(value) in html
    assert "gramaj seç" in compare(first, second, -1)


def test_week_uses_istanbul_dates_and_real_records(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "TRACKING_DB", tmp_path / "tracking.sqlite3")
    end = date(2026, 11, 27)
    monkeypatch.setattr(main, "_today", lambda: end)
    owner = main.LOCAL_TRACKING_OWNER
    with main._tracking_connection() as connection:
        connection.executemany(
            "INSERT INTO meals(user_key, logged_at, meal_type, food_name, grams, calories) VALUES(?,?,?,?,?,?)",
            [(owner, moment, "Öğle yemeği", "baklava", 100, 430) for moment in (
                "2026-11-20T21:00:00+00:00", "2026-11-27", "2026-11-28"
            )] + [("other", "2026-11-27", "Kahvaltı", "baklava", 100, 430)],
        )
        adjust_water(connection, owner, "2026-11-23", 1)
        save_water_goal(connection, owner, "12")
    with main._tracking_connection() as connection:
        days, daily, water, meals, foods = weekly_summary(connection, owner, end)
    assert len(days) == 7
    assert days[0] == "2026-11-21"
    assert daily == {"2026-11-21": 430, "2026-11-27": 430}
    assert water == {"2026-11-23": 1}
    assert meals == {"Öğle yemeği": 860}
    assert foods == {"baklava": 2}
    pdf = b64decode(main.download_weekly_report(owner))
    assert pdf.startswith(b"%PDF-")
    assert b"/ToUnicode" in pdf
