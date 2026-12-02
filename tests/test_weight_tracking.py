from datetime import date

import gradio as gr
import pytest

import main
from src.weight_tracking import filtered_weights, weight_entries, weight_grams


def test_weight_create_edit_filters_delete_and_persistence(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "TRACKING_DB", tmp_path / "tracking.sqlite3")
    monkeypatch.setattr(main, "_today", lambda: date(2026, 11, 27))
    owner = main.LOCAL_TRACKING_OWNER

    def event(action, day, period="all", **kwargs):
        return main.handle_weight_control(owner, gr.EventData(None, dict(action=action, period=period, day=day, **kwargs)))

    assert "Henüz kilo kaydın yok" in main.load_weight_panel(owner)
    assert "Kilo kaydın kaydedildi" in event("save", "2026-10-09", kg="72,125")
    event("save", "2026-11-08", kg="71.5")
    event("save", "2026-11-23", kg="72")
    html = event("save", "2026-11-23", kg="71,25")
    assert "−0,875 kg" in html
    assert html.count('class="weight-point"') == 3
    assert event("filter", "2026-11-23", "30").count('class="weight-point"') == 2
    assert event("filter", "2026-11-23", "7").count('class="weight-point"') == 1
    assert "geçmiş" in event("save", "2026-11-28", kg="80")
    with main._tracking_connection() as connection:
        assert weight_entries(connection, owner) == [
            ("2026-10-09", 72125), ("2026-11-08", 71500), ("2026-11-23", 71250),
        ]
        assert weight_entries(connection, "other") == []
        assert connection.execute("SELECT COUNT(*) FROM meals").fetchone() == (0,)
        assert connection.execute("SELECT COUNT(*) FROM calorie_goals").fetchone() == (0,)
    assert "Kilo kaydı silindi" in event("delete", "2026-11-23")
    assert 'class="weight-point"' not in event("filter", "2026-11-23", "7")


def test_weight_validation_and_calendar_boundaries():
    for invalid in ("NaN", "0", "-1", "120.0001", "1e9999999"):
        with pytest.raises(ValueError):
            weight_grams(invalid)
    assert weight_grams("69,055") == 69055
    entries = [("2026-11-20", 69100), ("2026-11-21", 69055), ("2026-11-27", 70000)]
    assert filtered_weights(entries, date(2026, 11, 27), "7") == entries[1:]
