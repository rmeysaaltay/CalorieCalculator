from datetime import date, timedelta
from xml.etree import ElementTree

import main
from src.daily_motivation import MOTIVATION_QUOTES, daily_quote
from src.nutrition_features import adjust_water
from src.tracking_views import meal_dates, render_streak, streak_lengths, water_chart_svg, water_history, water_summary


OWNER = main.LOCAL_TRACKING_OWNER
TODAY = date(2026, 1, 3)


def svg_elements(root, class_name):
    return [element for element in root.iter() if element.attrib.get("class") == class_name]


def test_water_chart_empty_and_single_record_distinguishes_missing_days(tmp_path, monkeypatch):
    path = tmp_path / "tracking.sqlite3"
    monkeypatch.setattr(main, "TRACKING_DB", path)
    monkeypatch.setattr(main, "_today", lambda: TODAY)
    message, plot = main.load_water_chart(OWNER, 7)
    assert "Bu dönemde su kaydı yok" in message and plot["visible"] is False
    assert not path.exists()
    with main._tracking_connection() as connection:
        connection.execute("INSERT INTO water_intake VALUES (?, ?, ?)", (OWNER, "2026-01-01", 3))
    before = path.read_bytes()
    html, update = main.load_water_chart(OWNER, 7)
    assert "<dd>0,75 L</dd><small>1 kayıtlı gün</small>" in html
    assert "3 bardak · 750 ml" in html
    assert html.count("Kayıt yok") == 6
    wide = ElementTree.fromstring(update["value"])[0]
    assert wide.attrib["viewBox"].startswith("0 0 ")
    points = svg_elements(wide, "water-chart-point")
    assert [(point.attrib["data-day"], point.attrib["data-litres"]) for point in points] == [("2026-01-01", "0.75")]
    assert [label.text for label in svg_elements(wide, "water-chart-value")] == ["0,75 L"]
    assert not svg_elements(wide, "water-chart-line")
    assert not svg_elements(wide, "water-chart-area")
    assert path.read_bytes() == before


def test_water_chart_windows_and_recorded_zero(tmp_path, monkeypatch):
    path = tmp_path / "tracking.sqlite3"
    monkeypatch.setattr(main, "TRACKING_DB", path)
    with main._tracking_connection() as connection:
        connection.executemany("INSERT INTO water_intake VALUES (?, ?, ?)", [
            (OWNER, "2025-12-04", 5), (OWNER, "2025-12-05", 4), (OWNER, "2025-12-27", 2),
            (OWNER, "2025-12-28", 0), (OWNER, "2026-01-03", 2), (OWNER, "2026-01-04", 8),
            ("other", "2026-01-03", 5),
        ])
    week = water_history(path, OWNER, TODAY, 7)
    month = water_history(path, OWNER, TODAY, 30)
    assert (week[0], week[-1]) == ((date(2025, 12, 28), 0), (TODAY, 2))
    assert (month[0], month[-1]) == ((date(2025, 12, 5), 4), (TODAY, 2))
    assert sum(glasses or 0 for _, glasses in month) == 8
    assert "0 bardak · 0 ml" in water_summary(week)
    assert "<dd>0,25 L</dd><small>2 kayıtlı gün</small>" in water_summary(week)
    wide = ElementTree.fromstring(water_chart_svg(week))[0]
    assert [point.attrib["data-litres"] for point in svg_elements(wide, "water-chart-point")] == ["0", "0.5"]
    assert not svg_elements(wide, "water-chart-line")
    assert not svg_elements(wide, "water-chart-area")
    # Two separated pairs each get their own curve and fill. Control-point heights
    # must match their endpoints, which rules out overshoot and vertical tangents.
    mixed = [(day, value) for (day, _), value in zip(week, (4, 8, None, 10, 6, None, 6))]
    wide = ElementTree.fromstring(water_chart_svg(mixed))[0]
    curves = svg_elements(wide, "water-chart-line")
    assert len(curves) == len(svg_elements(wide, "water-chart-area")) == 2
    for curve in curves:
        start, x1, y1, cubic, c1x, c1y, c2x, c2y, x2, y2 = curve.attrib["d"].split()
        assert (start, cubic) == ("M", "C")
        assert (y1, y2) == (c1y, c2y)
        assert float(x1) < float(c1x) < float(c2x) < float(x2)


def test_water_chart_reads_added_and_decreased_glasses(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "TRACKING_DB", tmp_path / "tracking.sqlite3")
    monkeypatch.setattr(main, "_today", lambda: TODAY)
    for delta, expected in ((1, "1 bardak · 250 ml"), (1, "2 bardak · 500 ml"), (-1, "1 bardak · 250 ml")):
        with main._tracking_connection() as connection:
            adjust_water(connection, OWNER, TODAY.isoformat(), delta)
        html, chart = main.refresh_open_water_chart(OWNER, 30, True)
        assert expected in html and chart["visible"]


def test_streak_consecutive_dates_rollover_and_completed_gap():
    days = {date(2025, 12, 30), date(2025, 12, 31), date(2026, 1, 1), date(2026, 1, 4)}
    assert streak_lengths(days, date(2026, 1, 1)) == (3, 3)
    assert streak_lengths(days, date(2026, 1, 2)) == (3, 3)
    assert streak_lengths(days, date(2026, 1, 3)) == (0, 3)
    assert streak_lengths(days, date(2026, 1, 4)) == (1, 3)
    assert streak_lengths(set(), TODAY) == (0, 0)


def test_streak_counts_istanbul_days_once_and_reloads_after_delete(monkeypatch, tmp_path):
    path = tmp_path / "tracking.sqlite3"
    monkeypatch.setattr(main, "TRACKING_DB", path)
    monkeypatch.setattr(main, "_today", lambda: TODAY)
    with main._tracking_connection() as connection:
        connection.executemany(
            "INSERT INTO meals(user_key,logged_at,meal_type,food_name,grams,calories) VALUES (?,?,'Kahvaltı','baklava',100,430)",
            [(OWNER, "2025-12-31T20:59:00+00:00"), (OWNER, "2025-12-31T21:00:00+00:00"),
             (OWNER, "2026-01-01"), (OWNER, "2026-01-02"), ("other", "2026-01-03")],
        )
    before = path.read_bytes()
    days = meal_dates(path, OWNER, TODAY, main._istanbul_day)
    assert days == {date(2025, 12, 31), date(2026, 1, 1), date(2026, 1, 2)}
    assert render_streak(days, TODAY).count('class="streak-recorded"') == 3
    assert "Mevcut seri <strong>3 gün" in main.load_streak(OWNER)
    assert path.read_bytes() == before
    with main._tracking_connection() as connection:
        connection.execute("DELETE FROM meals WHERE user_key=? AND logged_at='2026-01-02'", (OWNER,))
    html = main.load_streak(OWNER)
    assert "Mevcut seri <strong>0 gün" in html and "En uzun seri <strong>2 gün" in html


def test_daily_quote_remains_stable_changes_each_day_and_reuses_card(monkeypatch):
    assert len(set(MOTIVATION_QUOTES)) == len(MOTIVATION_QUOTES) >= 40
    monkeypatch.setattr(main, "_today", lambda: TODAY)
    card = main.choose_motivation_quote()
    assert daily_quote(TODAY) in card and card == main.choose_motivation_quote()
    monkeypatch.setattr(main, "_today", lambda: TODAY + timedelta(days=1))
    assert daily_quote(TODAY + timedelta(days=1)) in main.choose_motivation_quote()
    assert card != main.choose_motivation_quote()
    assert card.count('class="daily-note-card"') == 1
    assert daily_quote(TODAY - timedelta(days=1)) != daily_quote(TODAY)
