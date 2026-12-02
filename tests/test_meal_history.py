import sqlite3
from types import SimpleNamespace

import pytest

import main
from src.meal_history import (
    delete_with_undo, find_meal, make_draft, restore_deleted, save_edit, save_repeat,
)
from src.portion_suggestions import portion_suggestions


DAY = "2026-11-20"
WHEN = DAY + "T12:00:00+03:00"
TODAY = "2026-12-02"
NOW = TODAY + "T09:30:00+03:00"
OWNER = "a" * 32
FOODS = {"pilav", "baklava", "anne-koftesi"}
KIND = "Öğle yemeği"


@pytest.fixture
def history(tmp_path, monkeypatch):
    path = tmp_path / "tracking.sqlite3"
    monkeypatch.setattr(main, "TRACKING_DB", path)
    with main._tracking_connection() as db:
        db.executemany("INSERT INTO meals VALUES(?,?,?,?,?,?,?,?,?,?)", [
            (1, OWNER, WHEN, KIND, "pilav", 100, 130, "group", "Kase", 1),
            (2, OWNER, WHEN, KIND, "anne-koftesi", 150, 322.5, "group", "Gram", None),
            (3, OWNER, WHEN, KIND, "baklava", 90, 387, None, "Gram", None),
            (4, "other", WHEN, KIND, "pilav", 100, 130, "group", "Kase", 1),
        ])
    return path


def draft(db, action, meal_id=1):
    return make_draft(action, OWNER, DAY, find_meal(db, OWNER, DAY, meal_id))


def test_edits_every_component_in_place_and_persists(history):
    with main._tracking_connection() as db:
        edit = draft(db, "edit")
        save_edit(db, edit, [{"food": "baklava", "grams": "50"}, {"food": "anne-koftesi", "grams": "200"}], "Akşam yemeği", FOODS)
    with sqlite3.connect(history) as db:
        assert db.execute("SELECT id, logged_at,meal_type,food_name,grams,calories,batch_id FROM meals WHERE id<3 ORDER BY id").fetchall() == [
            (1, WHEN, "Akşam yemeği", "baklava", 50, 215, "group"),
            (2, WHEN, "Akşam yemeği", "anne-koftesi", 200, 500, "group"),
        ]
        assert db.execute("SELECT count(*) FROM meals").fetchone() == (4,)


def test_single_edit_cancel_and_invalid_input_leave_original(history):
    app = main.create_demo()
    start = next(binding.fn for binding in app.fns.values() if getattr(binding.fn, "__name__", None) == "open_history_editor")
    finish = next(binding.fn for binding in app.fns.values() if getattr(binding.fn, "__name__", None) == "finish_history_editor")
    request = SimpleNamespace(session_hash="test")
    html, state = start(DAY, OWNER, request, SimpleNamespace(_data={"action": "edit", "id": 3}))
    assert "Vazgeç" in html
    invalid = {"action": "save", "token": state["token"], "meal_type": KIND, "items": [{"food": "pilav", "grams": 0}]}
    assert "kaydedilemedi" in finish(state, DAY, OWNER, None, request, SimpleNamespace(_data=invalid))[0]
    assert finish(state, DAY, OWNER, None, request, SimpleNamespace(_data={"action": "cancel", "token": state["token"]}))[:2] == ("", None)
    with main._tracking_connection() as db:
        assert find_meal(db, OWNER, DAY, 3)[0][4:7] == ("baklava", 90, 387)
        save_edit(db, state, [{"food": "pilav", "grams": 120}], "Kahvaltı", FOODS)
    with main._tracking_connection() as db:
        assert find_meal(db, OWNER, DAY, 3)[0][3:7] == ("Kahvaltı", "pilav", 120, 156)


def test_delete_and_restore_group_once_with_exact_metadata(history):
    with main._tracking_connection() as db:
        snapshot = delete_with_undo(db, OWNER, DAY, 1, lambda: 10)
    with main._tracking_connection() as db:
        assert db.execute("SELECT count(*) FROM meals WHERE user_key=? AND batch_id='group'", (OWNER,)).fetchone() == (0,)
        assert restore_deleted(db, snapshot, lambda: 19.9, NOW)
    with main._tracking_connection() as db:
        assert not restore_deleted(db, snapshot, lambda: 19.9, NOW)
        assert db.execute("SELECT user_key, logged_at,meal_type,food_name,grams,calories,batch_id,portion_mode,portion_count FROM meals WHERE user_key=? AND batch_id='group' ORDER BY id", (OWNER,)).fetchall() == [
            row[1:] for row in snapshot["rows"]
        ]


def test_consecutive_deletions_only_show_latest_and_expire(history):
    app = main.create_demo()
    find = lambda name: next(binding.fn for binding in app.fns.values() if getattr(binding.fn, "__name__", None) == name)
    delete, undo = find("delete_history_meal"), find("undo_history_meal")
    request = SimpleNamespace(session_hash="test")
    first = delete(1, DAY, OWNER, None, request)[2]
    latest = delete(3, DAY, OWNER, None, request)[2]
    click = lambda state: SimpleNamespace(_data={"token": state["token"]})
    assert undo(latest, DAY, OWNER, None, request, click(first))[0] == main.gr.skip()
    assert "geri getirildi" in undo(latest, DAY, OWNER, None, request, click(latest))[0]
    with main._tracking_connection() as db:
        assert not restore_deleted(db, first, lambda: first["expires"], NOW)
        assert db.execute("SELECT food_name FROM meals WHERE user_key=?", (OWNER,)).fetchall() == [("baklava",)]


def test_repeat_copies_all_foods_only_once_and_uses_new_day(history, monkeypatch):
    monkeypatch.setattr(main, "_today", lambda: main.date.fromisoformat(TODAY))
    with main._tracking_connection() as db:
        repeat = draft(db, "repeat")
        assert save_repeat(db, repeat, [{"grams": 200}, {"grams": 150}], "Akşam yemeği", FOODS, NOW)
    with main._tracking_connection() as db:
        assert not save_repeat(db, repeat, [{"grams": 200}, {"grams": 150}], "Akşam yemeği", FOODS, NOW)
        assert find_meal(db, OWNER, DAY, 1) == repeat["rows"]
    request = SimpleNamespace(session_hash="test")
    assert "Gün toplamı · 635 kcal" in main.render_meals(request, TODAY, user_key=OWNER)
    assert "635" in main.render_statistics(request, user_key=OWNER)
    assert "635" in main.render_dashboard(request, user_key=OWNER)


def test_portion_references_and_fallback_are_explicit(monkeypatch):
    import src.portion_suggestions as portions
    monkeypatch.setattr(portions, "get_food_record", lambda food: {"porsiyon": "1 Kase (250 g)"} if food == "pilav" else {"porsiyon": "200 ml"})
    assert portion_suggestions("pilav") == {"small": 188, "medium": 250, "large": 375}
    assert portion_suggestions("ayran") == {"small": 100, "medium": 150, "large": 200}
    assert ("100 g", 100) in main.gram_choices("pilav")
    assert ("Büyük · yaklaşık 375 g", "large") in main.gram_choices("pilav")
    assert main.sync_grams_from_preset(-1, 123) == 123


def test_size_callbacks_keep_manual_entry_and_update_existing_component():
    app = main.create_demo()
    apply = next(binding.fn for binding in app.fns.values()
                 if getattr(binding.fn, "__name__", None) == "apply_portion_preset")
    food = "pilav"
    components = [main.MealComponent.create(food, 123).to_dict()]
    for size, grams in (("small", 112), ("medium", 150), ("large", 225), (-1, 123)):
        result = apply(size, 123, food, "Gram", 1, 200, components, food)
        assert result[0] == grams
        assert result[2][0]["grams"] == grams
        assert result[2][0]["calories"] == main.calculate_total_calories(food, grams)
    assert components[0]["grams"] == 123
