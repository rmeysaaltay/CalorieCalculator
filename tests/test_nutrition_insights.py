from datetime import date
import sqlite3

import gradio as gr

import main
from src.nutrition_insights import read_period, read_weeks, render_habits, render_monthly, select_month


OWNER = main.LOCAL_TRACKING_OWNER
TODAY = date(2026, 1, 8)


def insert_meals(connection, rows):
    connection.executemany(
        "INSERT INTO meals (user_key, logged_at, meal_type, food_name, grams, calories) VALUES (?, ?, ?, ?, 100, ?)",
        rows,
    )


def test_missing_database_and_empty_month_are_read_only(tmp_path, monkeypatch):
    path = tmp_path / "tracking.sqlite3"
    monkeypatch.setattr(main, "TRACKING_DB", path)
    monkeypatch.setattr(main, "_today", lambda: TODAY)
    assert "iki dönemde de kayıt gerekli" in main.load_habit_insight(OWNER)
    assert "Bu ay için henüz kayıt yok" in main.load_monthly_insight(OWNER, None)
    assert not path.exists()

    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE unrelated (value INTEGER)")
    before = path.read_bytes()
    assert "henüz tamamlanmadı" in main.load_monthly_insight(OWNER, None)
    assert "Ortalama kayıtlı kalori</dt><dd>Kayıt yok" in main.load_habit_insight(OWNER)
    assert path.read_bytes() == before


def test_week_windows_use_istanbul_dates_and_recorded_day_denominators(tmp_path, monkeypatch):
    path = tmp_path / "tracking.sqlite3"
    monkeypatch.setattr(main, "TRACKING_DB", path)
    with main._tracking_connection() as db:
        insert_meals(db, [
            (OWNER, "2025-12-25", "Kahvaltı", "baklava", 900),
            (OWNER, "2025-12-26", "Kahvaltı", "baklava", 430),
            (OWNER, "2026-01-01", "Öğle yemeği", "ayran", 35),
            (OWNER, "2026-01-01T21:05:00+00:00", "Kahvaltı", "baklava", 430),
            (OWNER, "2026-01-03", "Öğle yemeği", "ayran", 35),
            (OWNER, "2026-01-09", "Kahvaltı", "baklava", 999),
            ("other-owner", "2026-01-05", "Kahvaltı", "baklava", 999),
        ])
        db.executemany("INSERT INTO water_intake VALUES (?, ?, ?)", [
            (OWNER, "2026-01-01", 1), (OWNER, "2026-01-02", 3), (OWNER, "2026-01-04", 1),
        ])
    before = path.read_bytes()
    current, previous = read_weeks(path, OWNER, TODAY, main._istanbul_day)
    assert current.meal_days == {"2026-01-02", "2026-01-03"}
    assert previous.meal_days == {"2025-12-26", "2026-01-01"}
    assert current.water_ml == 1000
    html = render_habits(current, previous, TODAY, main.get_food_label)
    assert "Son 7 günün 3 gününde" in html
    assert "232,5 kcal · 2 kayıtlı gün" in html
    assert "500 ml · 2 kayıtlı gün" in html
    assert "Ayran / Baklava" in html
    assert "Kahvaltı / Öğle yemeği" in html
    assert "1 gün daha fazla su kaydı" in html
    assert path.read_bytes() == before


def test_month_filters_dates_weights_and_only_active_badges(tmp_path, monkeypatch):
    path = tmp_path / "tracking.sqlite3"
    monkeypatch.setattr(main, "TRACKING_DB", path)
    monkeypatch.setattr(main, "_today", lambda: TODAY)
    with main._tracking_connection() as db:
        insert_meals(db, [
            (OWNER, "2025-12-31T20:59:00+00:00", "Kahvaltı", "baklava", 430),
            (OWNER, "2025-12-31T21:00:00+00:00", "Kahvaltı", "ayran", 35),
            (OWNER, "2026-01-08", "Ara öğün", "baklava", 430),
            (OWNER, "2026-01-09", "Kahvaltı", "baklava", 900),
        ])
        db.execute("INSERT INTO water_intake VALUES (?, ?, ?)", (OWNER, "2026-01-02", 2))
        main.create_weight_table(db)
        db.executemany("INSERT INTO weight_entries VALUES (?, ?, ?)", [
            (OWNER, "2025-12-31", 74625), (OWNER, "2026-01-02", 74625), (OWNER, "2026-01-08", 74200),
        ])
        main.sync_achievements(db, OWNER, date(2026, 1, 8))
        db.executemany("INSERT INTO achievements (user_key,badge_key,earned_on) VALUES (?,?,?)", [
            (OWNER, "five_favorites", "2026-01-02"), (OWNER, "ten_foods", "2025-12-31"),
        ])
    before = path.read_bytes()
    html = main.load_monthly_insight(OWNER, None)
    assert 'value="2026-01"' in html
    assert "465 kcal" in html and "232,5 kcal · 2 kayıtlı gün" in html
    assert "500 ml · 1 kayıtlı gün" in html
    assert "74,625 kg" in html and "Değişim · −0,425 kg" in html
    assert "İlk Ölçüm · 08.01.2026" in html
    assert "Favori Lezzetler" not in html and "Lezzet Kaşifi" not in html
    html, selected = main.handle_monthly_insight(OWNER, None, gr.EventData(None, {"action": "previous"}))
    assert selected == date(2025, 12, 1)
    assert "Lezzet Kaşifi · 31.12.2025" in html
    assert "tek ölçüm" in html and "Değişim ·" not in html
    assert "henüz tamamlanmadı" not in html
    assert select_month(selected, TODAY, "next") == date(2026, 1, 1)
    assert select_month(None, TODAY, "input", "2026-02") == date(2026, 1, 1)
    assert select_month(None, TODAY, "input", "2024-02") == date(2024, 2, 1)
    assert path.read_bytes() == before


def test_one_record_and_missing_prior_domain_do_not_invent_averages(tmp_path, monkeypatch):
    path = tmp_path / "tracking.sqlite3"
    monkeypatch.setattr(main, "TRACKING_DB", path)
    with main._tracking_connection() as db:
        insert_meals(db, [(OWNER, "2026-01-08", "Ara öğün", "ayran", 35)])
    current, previous = read_weeks(path, OWNER, TODAY, main._istanbul_day)
    weekly = render_habits(current, previous, TODAY, main.get_food_label)
    assert "35 kcal · 1 kayıtlı gün" in weekly
    assert "Yemek kayıtlarını karşılaştırmak için iki dönemde de kayıt gerekli." in weekly
    assert "Kayıtlı gün başına kalori" not in weekly
    period = read_period(path, OWNER, TODAY.replace(day=1), TODAY, main._istanbul_day, monthly=True)
    monthly = render_monthly(period, TODAY.replace(day=1), TODAY, main.get_food_label)
    assert "35 kcal · 1 kayıtlı gün" in monthly
    assert "Ortalama kayıtlı su</dt><dd>Kayıt yok" in monthly
    assert "Değişim ·" not in monthly
