from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import sqlite3

import gradio as gr

import main
from src.achievements import BADGES, render_achievements, sync_achievements, take_new_badges
from src.nutrition_features import adjust_water
from src.weight_tracking import create_weight_table, save_weight


TODAY = date(2026, 11, 27)
OWNER = main.LOCAL_TRACKING_OWNER


def insert_meal(connection, day, food, owner=OWNER):
    connection.execute(
        "INSERT INTO meals(user_key, logged_at, meal_type, food_name, grams, calories) VALUES(?,?,?,?,?,?)",
        (owner, day, "Öğle yemeği", food, 100, 100),
    )


def test_badges_use_exact_thresholds_and_persist_after_records_are_removed(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "TRACKING_DB", tmp_path / "tracking.sqlite3")
    with main._tracking_connection() as connection:
        create_weight_table(connection)
        for index in range(49):
            day = (TODAY - timedelta(days=index % 29)).isoformat()
            insert_meal(connection, day, f"dish-{index % 9}")
        insert_meal(connection, TODAY.isoformat(), "other-food", "other")
        progress, earned = sync_achievements(connection, OWNER, TODAY)
        assert progress == dict(meal_count=49, meal_days=29, distinct_foods=9,
                                water_days=0, measurements=0)
        assert set(earned) == {"first_meal", "seven_days"}
        assert sync_achievements(connection, "other", TODAY)[1] == {"first_meal": TODAY.isoformat()}

    with main._tracking_connection() as connection:
        insert_meal(connection, (TODAY - timedelta(days=29)).isoformat(), "dish-9")
        adjust_water(connection, OWNER, TODAY.isoformat(), 1)
        save_weight(connection, OWNER, TODAY.isoformat(), 72500)
        connection.execute(
            "INSERT INTO achievements (user_key, badge_key, earned_on) VALUES (?, ?, ?)",
            (OWNER, "five_favorites", "2026-11-26"),
        )
        progress, earned = sync_achievements(connection, OWNER, TODAY)
        active_keys = {badge.key for badge in BADGES}
        assert len(active_keys) == 7
        assert set(earned) == active_keys | {"five_favorites"}
        assert all(earned[key] == TODAY.isoformat() for key in active_keys)
        panel = render_achievements(progress, earned)
        assert "7 / 7 rozet kazanıldı" in panel
        assert "Favori Lezzetler" not in panel
        assert len(take_new_badges(connection, OWNER)) == 7
        assert connection.execute(
            "SELECT earned_on, announced FROM achievements WHERE user_key=? AND badge_key='five_favorites'",
            (OWNER,),
        ).fetchone() == ("2026-11-26", 0)
        assert take_new_badges(connection, OWNER) == []

    with main._tracking_connection() as connection:
        for table in ("meals", "water_intake", "weight_entries"):
            connection.execute(f"DELETE FROM {table} WHERE user_key=?", (OWNER,))
        later = TODAY + timedelta(days=1)
        _, retained = sync_achievements(connection, OWNER, later)
        assert retained == earned
        assert take_new_badges(connection, OWNER) == []
        assert connection.execute("SELECT COUNT(*) FROM achievements WHERE user_key=?", (OWNER,)).fetchone() == (8,)


def test_meal_days_respect_istanbul_and_food_aliases(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "TRACKING_DB", tmp_path / "tracking.sqlite3")
    with main._tracking_connection() as connection:
        insert_meal(connection, "2026-11-26T21:15:00+00:00", "Çoban Salatası")
        insert_meal(connection, "2026-11-27", "coban-salatasi")
        progress, earned = sync_achievements(connection, OWNER, TODAY)
    assert progress["meal_count"] == 2
    assert progress["meal_days"] == 1
    assert progress["distinct_foods"] == 1
    assert set(earned) == {"first_meal"}


def test_badges_race_and_announce_only_once(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "TRACKING_DB", tmp_path / "tracking.sqlite3")
    with main._tracking_connection() as connection:
        insert_meal(connection, TODAY.isoformat(), "baklava")

    def refresh(_):
        with main._tracking_connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            _, earned = sync_achievements(connection, OWNER, TODAY)
            return earned, take_new_badges(connection, OWNER)

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(refresh, range(4)))
    assert all(earned == {"first_meal": TODAY.isoformat()} for earned, _ in results)
    assert [name for _, notices in results for name in notices] == ["İlk Adım"]


def test_new_weight_and_water_award_before_any_panel_is_open(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "TRACKING_DB", tmp_path / "tracking.sqlite3")
    monkeypatch.setattr(main, "_today", lambda: TODAY)
    weight_payload = gr.EventData(None, {"action": "save", "day": TODAY.isoformat(), "kg": "70,5"})
    main.handle_weight_control(OWNER, weight_payload)
    state = (TODAY.isoformat(), TODAY.replace(day=1).isoformat())
    plus = gr.EventData(None, {"action": "plus", "date": TODAY.isoformat()})
    main.handle_tracking_control(OWNER, state, gr.Request(), plus)
    with sqlite3.connect(main.TRACKING_DB) as db:
        assert db.execute("SELECT badge_key FROM achievements ORDER BY badge_key").fetchall() == [
            ("first_measurement",), ("first_water",),
        ]


def test_achievement_error_leaves_the_original_water_record_intact(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "TRACKING_DB", tmp_path / "tracking.sqlite3")
    monkeypatch.setattr(main, "_today", lambda: TODAY)

    def broken(connection, *_):
        connection.execute("CREATE TABLE incomplete_badge_work (value INT)")
        raise sqlite3.OperationalError("test failure")

    monkeypatch.setattr(main, "sync_achievements", broken)
    event = gr.EventData(None, {"action": "plus", "date": TODAY.isoformat()})
    dashboard, _ = main.handle_tracking_control(OWNER, None, gr.Request(), event)
    assert "1 / 8 bardak" in dashboard
    with main._tracking_connection() as connection:
        assert connection.execute("SELECT glasses FROM water_intake").fetchone() == (1,)
        assert connection.execute("SELECT 1 FROM sqlite_master WHERE name='incomplete_badge_work'").fetchone() is None
