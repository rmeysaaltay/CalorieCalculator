"""Türk Yemek Kalori Asistanı için Gradio web arayüzü."""

from __future__ import annotations

from base64 import b64encode
from calendar import monthrange
from pathlib import Path
from zoneinfo import ZoneInfo
import logging
import math
import sqlite3
import uuid
from time import monotonic
from datetime import date, datetime, timedelta
from html import escape
from contextlib import contextmanager

import gradio as gr

from src.calorie_calculator import (
    calculate_total_calories,
    format_calories,
    get_food_record,
    get_kcal_value,
)
from src.class_names import load_class_names
from src.portion_suggestions import portion_suggestions, size_choices
from src.meal_components import MealComponent
from src.meal_history import (
    HISTORY_CSS, HISTORY_EDITOR_JS, HISTORY_LIST_JS, HISTORY_UNDO_JS, delete_with_undo,
    find_meal, make_draft, render_editor, render_undo, restore_deleted, save_edit, save_repeat,
)
from src.yolo_predictor import (
    PredictionError,
    inference_diagnostics,
    is_inference_available,
    is_model_available,
    predict_food,
)
from src.data_paths import PROJECT_ROOT
from src.nutrition_insights import (
    INSIGHTS_CSS, MONTH_JS, month_bounds, read_period, read_weeks,
    render_habits, render_monthly, select_month,
)
from src.daily_motivation import daily_quote
from src.tracking_views import (
    TRACKING_VIEWS_CSS, meal_dates, render_streak, water_chart_svg, water_details, water_history, water_summary,
)
from src.nutrition_features import (
    GLASS_ML, MAX_WATER_GOAL, adjust_water, create_feature_tables,
    read_water, save_water_goal, weekly_summary,
)

from src.achievements import ACHIEVEMENT_CSS, render_achievements, sync_achievements, take_new_badges
from src.weight_tracking import (
    WEIGHT_CSS, WEIGHT_JS, WEIGHT_RANGES, create_weight_table, delete_weight, measurement_day,
    render_weight_panel, save_weight, weight_entries, weight_grams,
)

TRACKING_DB = (PROJECT_ROOT / "data" / "nutrition_tracking.sqlite3").resolve()
LOGGER = logging.getLogger(__name__)
LOCAL_TRACKING_OWNER = "local-nutrition-tracker"
ISTANBUL = ZoneInfo("Europe/Istanbul")
MONTH_NAMES = (
    "Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran",
    "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık",
)
WEEKDAYS = ("Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar")


def _today():
    return datetime.now(ISTANBUL).date()


def _istanbul_day(timestamp):
    try:
        value = datetime.fromisoformat(timestamp)
        # Legacy dates and timestamps without an offset were entered as local dates.
        return (value.astimezone(ISTANBUL) if value.tzinfo else value).date().isoformat()
    except (TypeError, ValueError, OverflowError):
        return None


@contextmanager
def _tracking_connection():
    db_path = Path(TRACKING_DB).expanduser().resolve()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(db_path))
    try:
        connection.create_function("istanbul_day", 1, _istanbul_day, deterministic=True)
        connection.execute("""CREATE TABLE IF NOT EXISTS meals (
            id INTEGER PRIMARY KEY, user_key TEXT NOT NULL, logged_at TEXT NOT NULL,
            meal_type TEXT NOT NULL, food_name TEXT NOT NULL, grams REAL NOT NULL,
            calories REAL NOT NULL)""")
        connection.execute("""CREATE TABLE IF NOT EXISTS calorie_goals (
            user_key TEXT PRIMARY KEY, daily_goal INTEGER NOT NULL,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        connection.execute("""CREATE TABLE IF NOT EXISTS meal_save_batches (
            user_key TEXT NOT NULL, batch_id TEXT NOT NULL, saved_at TEXT NOT NULL,
            PRIMARY KEY(user_key, batch_id))""")
        connection.execute("""CREATE TABLE IF NOT EXISTS app_migrations (
            migration_key TEXT PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        if not connection.execute(
            "SELECT 1 FROM app_migrations WHERE migration_key='meal_portions_and_batches'"
        ).fetchone():
            connection.execute("BEGIN IMMEDIATE")
            columns = {row[1] for row in connection.execute("PRAGMA table_info(meals)")}
            for column in ("batch_id", "portion_mode", "portion_count"):
                if column not in columns:
                    column_type = "REAL" if column == "portion_count" else "TEXT"
                    connection.execute(f"ALTER TABLE meals ADD COLUMN {column} {column_type}")
            connection.execute(
                "INSERT OR IGNORE INTO app_migrations(migration_key) VALUES('meal_portions_and_batches')"
            )
            connection.commit()
        create_feature_tables(connection)
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def _user_key(request, browser_id=None) -> str:
    if browser_id == LOCAL_TRACKING_OWNER or (isinstance(browser_id, str) and len(browser_id) == 32):
        return browser_id
    return str(getattr(request, "session_hash", "local-session") or "local-session")


def _safe_number(value) -> float:
    try:
        numeric = float(value)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    return numeric if math.isfinite(numeric) and numeric >= 0 else 0.0


def _meal_rows(user_key: str, since: str | None = None):
    with _tracking_connection() as connection:
        if since:
            rows = connection.execute(
                "SELECT istanbul_day(logged_at), meal_type, food_name, grams, calories FROM meals WHERE user_key=? AND istanbul_day(logged_at)>=? ORDER BY logged_at DESC",
                (user_key, since),
            ).fetchall()
        else:
            rows = connection.execute(
                "SELECT logged_at, meal_type, food_name, grams, calories FROM meals WHERE user_key=? ORDER BY logged_at DESC LIMIT 30",
                (user_key,),
            ).fetchall()
    return [
        (str(row[0] or ""), str(row[1] or ""), str(row[2] or ""), _safe_number(row[3]), _safe_number(row[4]))
        for row in rows
    ]


def _meal_entries(user_key: str, logged_at: str | None = None):
    with _tracking_connection() as connection:
        if logged_at:
            rows = connection.execute(
                "SELECT id, meal_type, food_name, grams, calories, batch_id, portion_mode, portion_count FROM meals WHERE user_key=? AND istanbul_day(logged_at)=? ORDER BY id DESC",
                (user_key, logged_at),
            ).fetchall()
        else:
            rows = connection.execute(
                "SELECT id, meal_type, food_name, grams, calories, batch_id, portion_mode, portion_count FROM meals WHERE user_key=? ORDER BY logged_at DESC, id DESC LIMIT 100",
                (user_key,),
            ).fetchall()
    return [
        (int(row[0]), str(row[1] or ""), str(row[2] or ""), _safe_number(row[3]), _safe_number(row[4]), *row[5:])
        for row in rows
    ]


MEAL_TYPES = ("Kahvaltı", "Öğle yemeği", "Akşam yemeği", "Ara öğün")
DAILY_CALORIE_GOAL = 2000


def get_daily_calorie_goal(user_key: str) -> int:
    with _tracking_connection() as connection:
        row = connection.execute(
            "SELECT daily_goal FROM calorie_goals WHERE user_key=?", (user_key,)
        ).fetchone()
    if not row:
        return DAILY_CALORIE_GOAL
    try:
        goal = int(row[0])
    except (TypeError, ValueError, OverflowError):
        return DAILY_CALORIE_GOAL
    return goal if 500 <= goal <= 10000 else DAILY_CALORIE_GOAL


def ensure_goal_browser_id(browser_id):
    if browser_id == LOCAL_TRACKING_OWNER or (isinstance(browser_id, str) and len(browser_id) == 32):
        return browser_id
    return uuid.uuid4().hex


def _claim_legacy_meals_for_browser(browser_id: str) -> None:
    """One-time recovery for rows saved under pre-refresh session hashes.

    This app runs as a local, single-user tracker. Older saves could use an
    ephemeral Gradio session hash. A prior migration could run before later
    fallback-key saves, so claim remaining legacy rows and batch keys in v2.
    """
    with _tracking_connection() as connection:
        migrated = connection.execute(
            "SELECT 1 FROM app_migrations WHERE migration_key='stable_browser_meal_owner_v2'"
        ).fetchone()
        if migrated:
            return
        connection.execute(
            "INSERT INTO meals(user_key, logged_at, meal_type, food_name, grams, calories) "
            "SELECT ?, logged_at, meal_type, food_name, grams, calories FROM meals "
            "WHERE user_key NOT IN (?, ?) AND (length(user_key)<>32 OR user_key GLOB '*[^0-9a-f]*')",
            (browser_id, browser_id, LOCAL_TRACKING_OWNER),
        )
        connection.execute(
            "DELETE FROM meals WHERE user_key NOT IN (?, ?) AND (length(user_key)<>32 OR user_key GLOB '*[^0-9a-f]*')",
            (browser_id, LOCAL_TRACKING_OWNER),
        )
        connection.execute(
            "INSERT OR IGNORE INTO meal_save_batches(user_key,batch_id,saved_at) "
            "SELECT ?,batch_id,saved_at FROM meal_save_batches "
            "WHERE user_key NOT IN (?, ?) AND (length(user_key)<>32 OR user_key GLOB '*[^0-9a-f]*')",
            (browser_id, browser_id, LOCAL_TRACKING_OWNER),
        )
        connection.execute(
            "DELETE FROM meal_save_batches WHERE user_key NOT IN (?, ?) AND (length(user_key)<>32 OR user_key GLOB '*[^0-9a-f]*')",
            (browser_id, LOCAL_TRACKING_OWNER),
        )
        connection.execute(
            "INSERT INTO app_migrations(migration_key) VALUES('stable_browser_meal_owner_v2')"
        )


def _migrate_local_tracking():
    """Recover records from earlier browser and session keys on the local tracker."""
    migration = "local_tracking_owner"
    with _tracking_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        if connection.execute(
            "SELECT 1 FROM app_migrations WHERE migration_key=?", (migration,)
        ).fetchone():
            return
        connection.execute(
            "UPDATE meals SET user_key=? WHERE user_key<>?",
            (LOCAL_TRACKING_OWNER, LOCAL_TRACKING_OWNER),
        )
        connection.execute(
            "INSERT OR IGNORE INTO meal_save_batches(user_key,batch_id,saved_at) "
            "SELECT ?,batch_id,saved_at FROM meal_save_batches WHERE user_key<>?",
            (LOCAL_TRACKING_OWNER, LOCAL_TRACKING_OWNER),
        )
        connection.execute(
            "INSERT OR IGNORE INTO calorie_goals(user_key,daily_goal,updated_at) "
            "SELECT ?,daily_goal,updated_at FROM calorie_goals WHERE user_key<>? "
            "ORDER BY updated_at DESC, rowid DESC LIMIT 1",
            (LOCAL_TRACKING_OWNER, LOCAL_TRACKING_OWNER),
        )
        connection.execute("INSERT INTO app_migrations(migration_key) VALUES(?)", (migration,))


def save_daily_calorie_goal(value, browser_id, request: gr.Request):
    goal_user_key = ensure_goal_browser_id(browser_id)
    try:
        numeric_value = float(value)
        if not numeric_value.is_integer() or not 500 <= numeric_value <= 10000:
            raise ValueError("goal outside supported range")
        goal = int(numeric_value)
        with _tracking_connection() as connection:
            connection.execute(
                "INSERT INTO calorie_goals(user_key, daily_goal) VALUES(?, ?) "
                "ON CONFLICT(user_key) DO UPDATE SET daily_goal=excluded.daily_goal, updated_at=CURRENT_TIMESTAMP",
                (goal_user_key, goal),
            )
        return "Günlük kalori hedefin kaydedildi.", render_dashboard(request, goal_user_key), render_statistics(request, goal_user_key)
    except (TypeError, ValueError, OverflowError):
        return "Hedefini 500 ile 10.000 kcal arasında tam sayı olarak gir.", render_dashboard(request, goal_user_key), render_statistics(request, goal_user_key)


def load_daily_calorie_goal(browser_id):
    return get_daily_calorie_goal(ensure_goal_browser_id(browser_id))


def render_dashboard_for_browser(browser_id, request: gr.Request, calendar_state=None):
    user_key = ensure_goal_browser_id(browser_id)
    return render_dashboard(request, user_key, user_key=user_key, calendar_state=calendar_state)


def render_statistics_for_browser(browser_id, request: gr.Request):
    user_key = ensure_goal_browser_id(browser_id)
    return render_statistics(request, user_key, user_key=user_key)


def initialize_user_tracking(browser_id, request: gr.Request):
    """Reload the saved tracking views after a page load or refresh."""
    user_key = ensure_goal_browser_id(browser_id)
    if user_key == LOCAL_TRACKING_OWNER:
        _migrate_local_tracking()
    else:
        _claim_legacy_meals_for_browser(user_key)
    selected_date = _today().isoformat()
    return (
        get_daily_calorie_goal(user_key),
        render_dashboard(request, user_key, user_key=user_key),
        render_statistics(request, user_key, user_key=user_key),
        render_meals(request, selected_date, user_key=user_key),
        gr.update(choices=meal_delete_choices(request, selected_date, user_key=user_key), value=None),
    )


def save_daily_calorie_goal_for_browser(value, browser_id, request: gr.Request, calendar_state=None):
    user_key = ensure_goal_browser_id(browser_id)
    try:
        numeric_value = float(value)
        if not numeric_value.is_integer() or not 500 <= numeric_value <= 10000:
            raise ValueError("goal outside supported range")
        goal = int(numeric_value)
        with _tracking_connection() as connection:
            connection.execute(
                "INSERT INTO calorie_goals(user_key, daily_goal) VALUES(?, ?) "
                "ON CONFLICT(user_key) DO UPDATE SET daily_goal=excluded.daily_goal, updated_at=CURRENT_TIMESTAMP",
                (user_key, goal),
            )
        status = "Günlük kalori hedefin kaydedildi."
    except (TypeError, ValueError, OverflowError):
        status = "Hedefini 500 ile 10.000 kcal arasında tam sayı olarak gir."
    return status, render_dashboard_for_browser(user_key, request, calendar_state), render_statistics(request, user_key, user_key=user_key)


def _calendar_dates(calendar_state):
    today = _today()
    if calendar_state:
        selected, month = map(date.fromisoformat, calendar_state)
        return selected, month
    return today, today.replace(day=1)


def _render_calendar(owner, selected, month, today):
    weekday, last_day = monthrange(month.year, month.month)
    end = month.replace(day=last_day)
    with _tracking_connection() as connection:
        logged_days = {row[0] for row in connection.execute(
            "SELECT DISTINCT istanbul_day(logged_at) AS meal_day FROM meals "
            "WHERE user_key=? AND istanbul_day(logged_at) BETWEEN ? AND ?",
            (owner, month.isoformat(), end.isoformat()),
        )}
    previous = "" if month == date.min else (month - timedelta(days=1)).replace(day=1).isoformat()
    following = "" if end == date.max else (end + timedelta(days=1)).isoformat()
    navigation = "".join(
        f'<button type="button" data-calendar-month="{target}" aria-label="{label}"'
        f'{"" if target else " disabled"}>{symbol}</button>'
        for target, label, symbol in ((previous, "Önceki ay", "‹"), (following, "Sonraki ay", "›"))
    )
    headings = "".join(f'<abbr title="{name}">{name[:3]}</abbr>' for name in WEEKDAYS)
    days = ['<span aria-hidden="true"></span>'] * weekday
    for day in range(1, last_day + 1):
        current = month.replace(day=day)
        iso = current.isoformat()
        has_record = iso in logged_days
        label = f"{day} {MONTH_NAMES[month.month - 1]} {month.year}"
        if has_record:
            label += ", yemek kaydı var"
        pressed = str(current == selected).lower()
        today_attr = ' aria-current="date"' if current == today else ""
        days.append(
            f'<button type="button" data-calendar-day="{iso}" aria-label="{label}" '
            f'aria-pressed="{pressed}"{today_attr}>{day}'
            f'{"<span class=calendar-dot aria-hidden=true></span>" if has_record else ""}</button>'
        )
    return (
        '<section class="tracking-calendar" aria-label="Yemek takvimi">'
        f'<div class="tracking-calendar-heading"><h3>{MONTH_NAMES[month.month - 1]} {month.year}</h3>'
        f'<div class="tracking-calendar-nav">{navigation}</div></div>'
        f'<div class="tracking-calendar-grid">{headings}{"".join(days)}</div></section>'
    )


def select_tracking_calendar(browser_id, calendar_state, request: gr.Request, event: gr.EventData):
    selected, month = _calendar_dates(calendar_state)
    payload = event._data
    if isinstance(payload, dict):
        try:
            target = date.fromisoformat(payload.get("date", ""))
        except (TypeError, ValueError):
            target = None
        if target and payload.get("action") == "day":
            selected, month = target, target.replace(day=1)
        elif target and payload.get("action") == "month":
            month = target.replace(day=1)
    calendar_state = (selected.isoformat(), month.isoformat())
    return render_dashboard_for_browser(browser_id, request, calendar_state), calendar_state


def _render_water_card(owner, selected):
    with _tracking_connection() as connection:
        glasses, goal = read_water(connection, owner, selected.isoformat())
    visible_glasses = min(goal, 8)
    filled = min(visible_glasses, glasses * visible_glasses // goal)
    icons = "".join(
        f'<span class="water-glass{" filled" if index < filled else ""}"></span>'
        for index in range(visible_glasses)
    )
    return (
        f'<section class="water-card" data-water-day="{selected.isoformat()}" aria-label="Su takibi">'
        '<div class="water-row"><h4>Su takibi</h4>'
        f'<strong>{glasses} / {goal} bardak · {glasses * GLASS_ML} ml</strong></div>'
        '<div class="water-row"><div class="water-glasses" aria-hidden="true">' + icons + '</div>'
        '<div class="water-actions">'
        f'<button type="button" data-water-action="minus" aria-label="Bir bardak su azalt"'
        f'{" disabled" if not glasses else ""}>−</button>'
        '<button type="button" data-water-action="plus" aria-label="Bir bardak su ekle">+</button>'
        '</div></div>'
        f'<progress max="{goal}" value="{min(glasses, goal)}" aria-label="Su hedefi ilerlemesi"></progress>'
        '<form class="water-goal"><label>Hedef (bardak) '
        f'<input type="number" required min="1" max="{MAX_WATER_GOAL}" value="{goal}"></label>'
        '<button type="submit">Kaydet</button></form></section>'
    )


def handle_tracking_control(browser_id, calendar_state, request: gr.Request, event: gr.EventData):
    payload = event._data
    if isinstance(payload, dict) and payload.get("action") in ("plus", "minus", "goal"):
        owner = ensure_goal_browser_id(browser_id)
        action = payload["action"]
        with _tracking_connection() as connection:
            if action == "goal":
                save_water_goal(connection, owner, payload.get("value"))
            else:
                try:
                    card_day = date.fromisoformat(payload.get("date", ""))
                except (TypeError, ValueError):
                    card_day = None
                if card_day is not None:
                    adjust_water(connection, owner, card_day.isoformat(), 1 if action == "plus" else -1)
                    if action == "plus":
                        _award_after_tracking_change(connection, owner)
                    if calendar_state is None and card_day != _today():
                        calendar_state = (card_day.isoformat(), card_day.replace(day=1).isoformat())
        return render_dashboard(request, owner, user_key=owner, calendar_state=calendar_state,
                                animate_counts=False), calendar_state
    return select_tracking_calendar(browser_id, calendar_state, request, event)


def _award_after_tracking_change(connection, owner):
    """Keep an achievement error from rolling back the original record."""
    connection.execute("SAVEPOINT achievement_update")
    try:
        sync_achievements(connection, owner, _today())
    except sqlite3.Error:
        connection.execute("ROLLBACK TO achievement_update")
        LOGGER.exception("Could not update achievements")
    finally:
        connection.execute("RELEASE achievement_update")


def _achievement_panel(browser_id, announce):
    owner = ensure_goal_browser_id(browser_id)
    try:
        with _tracking_connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            progress, earned = sync_achievements(connection, owner, _today())
            new_badges = take_new_badges(connection, owner) if announce else []
    except sqlite3.Error:
        LOGGER.exception("Could not load achievements")
        return '<p class="tracking-empty">Başarılar şu anda gösterilemiyor.</p>'
    if new_badges:
        message = (f"{new_badges[0]} rozetini kazandın." if len(new_badges) == 1
                   else f"{len(new_badges)} yeni rozet kazandın.")
        gr.Info(message, duration=4, title="Tebrikler!")
    return render_achievements(progress, earned)


def load_achievement_panel(browser_id):
    return _achievement_panel(browser_id, announce=False)


def refresh_achievement_panel(browser_id):
    return _achievement_panel(browser_id, announce=True)


def load_weight_panel(browser_id):
    with _tracking_connection() as connection:
        create_weight_table(connection)
        entries = weight_entries(connection, ensure_goal_browser_id(browser_id))
    return render_weight_panel(entries, _today())


def handle_weight_control(browser_id, event: gr.EventData):
    owner, today = ensure_goal_browser_id(browser_id), _today()
    payload = event._data if isinstance(event._data, dict) else {}
    group = payload.get("period")
    period = group if isinstance(group, str) and group in WEIGHT_RANGES else "all"
    message, selected = "", None
    with _tracking_connection() as connection:
        create_weight_table(connection)
        try:
            selected = measurement_day(payload.get("day"), today)
            if payload.get("action") == "save":
                save_weight(connection, owner, selected, weight_grams(payload.get("kg")))
                _award_after_tracking_change(connection, owner)
                message = "Kilo kaydın kaydedildi."
            elif payload.get("action") == "delete":
                if delete_weight(connection, owner, selected):
                    message = "Kilo kaydı silindi."
        except ValueError as error:
            if payload.get("action") in ("save", "delete"):
                message = str(error)
        entries = weight_entries(connection, owner)
    return render_weight_panel(entries, today, period, selected, message)


def load_habit_insight(browser_id):
    today = _today()
    owner = ensure_goal_browser_id(browser_id)
    try:
        current, previous = read_weeks(TRACKING_DB, owner, today, _istanbul_day)
    except sqlite3.Error:
        LOGGER.exception("Could not read nutrition habits")
        return '<p class="tracking-empty">Beslenme alışkanlıkları şu anda gösterilemiyor.</p>'
    return render_habits(current, previous, today, get_food_label)


def _monthly_insight(browser_id, selected, today):
    start, end = month_bounds(selected, today)
    owner = ensure_goal_browser_id(browser_id)
    try:
        period = read_period(TRACKING_DB, owner, start, end, _istanbul_day, monthly=True)
    except sqlite3.Error:
        LOGGER.exception("Could not read monthly nutrition summary")
        return '<p class="tracking-empty">Aylık özet şu anda gösterilemiyor.</p>'
    return render_monthly(period, selected, today, get_food_label)


def load_monthly_insight(browser_id, selection):
    today = _today()
    return _monthly_insight(browser_id, select_month(selection, today), today)


def handle_monthly_insight(browser_id, selection, event: gr.EventData):
    payload = event._data if isinstance(event._data, dict) else {}
    today = _today()
    selected = select_month(selection, today, payload.get("action"), payload.get("value"))
    return _monthly_insight(browser_id, selected, today), selected


def refresh_nutrition_insights(browser_id, selection):
    return load_habit_insight(browser_id), load_monthly_insight(browser_id, selection)


def load_streak(browser_id):
    today = _today()
    owner = ensure_goal_browser_id(browser_id)
    try:
        return render_streak(meal_dates(TRACKING_DB, owner, today, _istanbul_day), today)
    except sqlite3.Error:
        LOGGER.exception("Could not read meal streak")
        return '<p class="tracking-empty">Kayıt serisi şu anda gösterilemiyor.</p>'


def load_water_chart(browser_id, days, *, separate_details=False):
    days = 30 if days == 30 else 7
    owner = ensure_goal_browser_id(browser_id)
    try:
        series = water_history(TRACKING_DB, owner, _today(), days)
    except sqlite3.Error:
        LOGGER.exception("Could not read water history")
        outputs = ('<p class="tracking-empty">Su grafiği şu anda gösterilemiyor.</p>', gr.update(value=None, visible=False))
        return (*outputs, "") if separate_details else outputs
    chart = water_chart_svg(series) if any(glasses is not None for _, glasses in series) else None
    outputs = (water_summary(series, include_details=not separate_details),
               gr.update(value=chart, visible=chart is not None))
    return (*outputs, water_details(series)) if separate_details else outputs


def refresh_open_water_chart(browser_id, days, opened, *, separate_details=False):
    if opened:
        return load_water_chart(browser_id, days, separate_details=separate_details)
    return (gr.skip(),) * (3 if separate_details else 2)


def download_weekly_report(browser_id):
    from src.weekly_report import weekly_pdf

    with _tracking_connection() as connection:
        summary = weekly_summary(connection, ensure_goal_browser_id(browser_id), _today())
    return b64encode(weekly_pdf(summary, get_food_label, MEAL_TYPES)).decode("ascii")


def render_dashboard(request: gr.Request, goal_user_key: str | None = None, *,
                     user_key: str | None = None, calendar_state=None, animate_counts=True):
    owner = user_key or _user_key(request)
    today = _today()
    selected, month = _calendar_dates(calendar_state)
    rows = _meal_entries(owner, selected.isoformat())
    total = sum(row[4] for row in rows)
    goal = get_daily_calorie_goal(goal_user_key or owner)
    progress = min(100, total / goal * 100)
    difference = abs(goal - total)
    difference_label = "Aşılan kalori" if total > goal else "Kalan kalori"
    goal_label = "Günlük kalori hedefi" if selected == today else "Güncel kalori hedefi"
    date_label = f"{selected.day} {MONTH_NAMES[selected.month - 1]} {selected.year}, {WEEKDAYS[selected.weekday()]}"
    empty = '<p class="tracking-empty">Bu tarihte yemek kaydı bulunmuyor.</p>' if not rows else ""

    def number_markup(value):
        if animate_counts:
            return f'<strong data-count="{value:.0f}">{value:.0f}</strong>'
        displayed = f"{value:,.0f}".replace(",", ".")
        return f'<strong data-count="{value:.0f}" data-count-seen="true">{displayed}</strong>'

    return (
        '<div class="tracking-calendar-layout">'
        f'{_render_calendar(owner, selected, month, today)}'
        '<section class="tracking-selected-day">'
        f'<article class="tracking-summary-card"><h3>{date_label}</h3>'
        '<div class="tracking-number-grid">'
        f'<div><small>{goal_label}</small>{number_markup(goal)}<span>kcal</span></div>'
        f'<div><small>Toplam alınan</small>{number_markup(total)}<span>kcal</span></div>'
        f'<div><small>{difference_label}</small>{number_markup(difference)}<span>kcal</span></div>'
        '</div><div class="tracking-progress-copy">'
        f'<span>Kalori hedefi ilerlemesi · %{progress:.0f}</span>'
        f'<div class="meter" role="progressbar" aria-label="Kalori hedefi ilerlemesi" '
        f'aria-valuemin="0" aria-valuemax="100" aria-valuenow="{progress:.0f}"><span style="width:{progress:.2f}%"></span></div>'
        f'</div>{empty}</article>'
        f'{_render_water_card(owner, selected)}'
        f'<div class="meal-list-grid">{_render_meal_sections(rows)}</div></section></div>'
    )


def render_statistics(request: gr.Request, goal_user_key: str | None = None, *, user_key: str | None = None):
    today = _today()
    days_30 = [today - timedelta(days=offset) for offset in reversed(range(30))]
    start_30 = days_30[0].isoformat()
    rows = _meal_rows(user_key or _user_key(request), start_30)
    goal = get_daily_calorie_goal(goal_user_key or user_key or _user_key(request))
    totals = {day.isoformat(): 0.0 for day in days_30}
    meal_totals = {name: 0.0 for name in MEAL_TYPES}
    today_meal_totals = meal_totals.copy()
    today_key = today.isoformat()
    food_stats = {}
    for logged, meal_type, food_name, grams, kcal in rows:
        log_day = logged[:10]
        if log_day not in totals:
            continue
        totals[log_day] += float(kcal)
        if meal_type in meal_totals:
            meal_totals[meal_type] += float(kcal)
            if log_day == today_key:
                today_meal_totals[meal_type] += float(kcal)
        food_stat = food_stats.setdefault(food_name, {"count": 0, "grams": 0.0, "calories": 0.0})
        food_stat["count"] += 1
        food_stat["grams"] += float(grams)
        food_stat["calories"] += float(kcal)

    days_7 = days_30[-7:]
    week_total = sum(totals[day.isoformat()] for day in days_7)
    month_total = sum(totals.values())
    daily_average = month_total / len(days_30)
    today_total = totals[today_key]
    days_at_or_above_goal = sum(value >= goal for value in totals.values())
    days_below_goal = sum(value < goal for value in totals.values())
    days_above_goal = sum(value > goal for value in totals.values())
    adherence = days_at_or_above_goal / len(days_30) * 100
    goal_label = f"{goal:,}".replace(",", ".")
    today_percent = min(100, today_total / goal * 100)

    daily_bars = "".join(
        f'<div class="simple-bar-column" title="{escape(name)}: {value:.0f} kcal">'
        f'<div class="simple-bar-track"><span style="height:{max(3, min(100, value / goal * 100)):.1f}%"></span></div>'
        f'<b>{value:.0f}</b><small>{escape(name)}</small></div>'
        for name, value in today_meal_totals.items()
    )
    weekly_max = max((totals[day.isoformat()] for day in days_7), default=0) or 1
    week_bars = "".join(
        f'<div class="simple-bar-column" title="{day.strftime("%d.%m.%Y")}: {totals[day.isoformat()]:.0f} kcal">'
        f'<div class="simple-bar-track"><span style="height:{max(3, totals[day.isoformat()] / weekly_max * 100):.1f}%"></span></div>'
        f'<b>{totals[day.isoformat()]:.0f}</b><small>{day.strftime("%d.%m")}</small></div>'
        for day in days_7
    )
    monthly_max = max(totals.values(), default=0) or 1
    month_bars = "".join(
        f'<div class="simple-bar-column" title="{day.strftime("%d.%m.%Y")}: {totals[day.isoformat()]:.0f} kcal">'
        f'<div class="simple-bar-track"><span style="height:{max(3, totals[day.isoformat()] / monthly_max * 100):.1f}%"></span></div>'
        f'<b>{totals[day.isoformat()]:.0f}</b><small>{day.strftime("%d") if day.day in (1, 5, 10, 15, 20, 25, 30) else "·"}</small></div>'
        for day in days_30
    )
    distribution = "".join(
        f'<div class="meal-distribution-row"><div><span>{escape(name)}</span><b>{value:.0f} kcal</b></div>'
        f'<div class="distribution-track"><span style="width:{(value / month_total * 100 if month_total else 0):.1f}%"></span></div></div>'
        for name, value in meal_totals.items()
    )
    top_foods = sorted(food_stats.items(), key=lambda item: (-item[1]["count"], -item[1]["grams"], item[0]))[:5]
    top_food_rows = "".join(
        f'<li><span><b>{escape(get_food_label(food))}</b><small>{stats["count"]} kez · {stats["grams"]:.0f} g</small></span>'
        f'<strong>{stats["calories"]:.0f} kcal</strong></li>'
        for food, stats in top_foods
    ) or '<li class="meal-empty">Henüz kayıt yok</li>'
    goal_text = "Bugün hedefine ulaştın." if today_total >= goal else f"Bugünkü hedefinden {goal - today_total:.0f} kcal kaldı."
    goal_status = (
        f"Son 30 günde {days_at_or_above_goal}/30 gün hedefe ulaşıldı · %{adherence:.0f}. "
        f"Hedef altı: {days_below_goal} gün · Hedef üstü: {days_above_goal} gün."
    )
    return (
        '<div class="statistics-layout">'
        f'<article class="stat-card stat-goal reveal-on-scroll"><div><span class="eyebrow">BUGÜNÜN HEDEFİ</span>'
        f'<h3><span data-count="{today_total:.0f}">0</span> <small>/ {goal_label} kcal</small></h3><p>{goal_text}</p>'
        f'<p class="goal-period-copy">{goal_status}</p></div><div class="stat-goal-track"><span style="width:{today_percent:.1f}%"></span></div></article>'
        '<div class="stat-metric-grid">'
        f'<article class="stat-card stat-metric"><span class="eyebrow">GÜNLÜK ORTALAMA</span><strong>{daily_average:.0f}</strong><small>kcal · son 30 takvim günü</small></article>'
        f'<article class="stat-card stat-metric"><span class="eyebrow">HAFTALIK TOPLAM</span><strong>{week_total:.0f}</strong><small>kcal · son 7 gün</small></article>'
        f'<article class="stat-card stat-metric"><span class="eyebrow">AYLIK TOPLAM</span><strong>{month_total:.0f}</strong><small>kcal · son 30 gün</small></article>'
        f'<article class="stat-card stat-metric"><span class="eyebrow">HEDEF UYUMU</span><strong>%{adherence:.0f}</strong><small>{days_at_or_above_goal} / 30 gün hedefte veya üzerinde</small></article>'
        '</div>'
        f'<article class="stat-card reveal-on-scroll"><div class="stat-card-heading"><div><span class="eyebrow">BUGÜN</span><h3>Öğünlere göre kalori</h3></div><small>kcal</small></div>'
        f'<div class="simple-chart daily-chart">{daily_bars}</div></article>'
        f'<article class="stat-card reveal-on-scroll"><div class="stat-card-heading"><div><span class="eyebrow">SON 7 GÜN</span><h3>Günlük kalori</h3></div><small>kcal / gün</small></div>'
        f'<div class="simple-chart weekly-chart">{week_bars}</div></article>'
        f'<article class="stat-card reveal-on-scroll"><div class="stat-card-heading"><div><span class="eyebrow">SON 30 GÜN</span><h3>Kalori değişimi</h3></div><small>kcal / gün · her sütun bir gün</small></div>'
        f'<div class="monthly-chart-scroll"><div class="simple-chart monthly-chart">{month_bars}</div></div></article>'
        f'<article class="stat-card reveal-on-scroll"><div class="stat-card-heading"><div><span class="eyebrow">SON 30 GÜN</span><h3>Öğün dağılımı</h3></div></div>'
        f'<div class="meal-distribution">{distribution}</div></article>'
        f'<article class="stat-card reveal-on-scroll"><div class="stat-card-heading"><div><span class="eyebrow">SON 30 GÜN</span><h3>En sık tüketilen yemekler</h3></div></div>'
        f'<ul class="top-food-list">{top_food_rows}</ul></article></div>'
    )


def _normalize_meal_date(value) -> str:
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, str):
        try:
            return date.fromisoformat(value[:10]).isoformat()
        except ValueError:
            pass
    return _today().isoformat()


def render_meals(request: gr.Request, selected_date=None, *, user_key: str | None = None):
    log_date = _normalize_meal_date(selected_date)
    rows = _meal_entries(user_key or _user_key(request), log_date)
    sections = _render_meal_sections(rows, reveal=True)
    total = sum(row[4] for row in rows)
    return (
        f'<div class="meal-selected-date"><span class="eyebrow">{date.fromisoformat(log_date).strftime("%d.%m.%Y")}</span>'
        f'<strong>Gün toplamı · {total:.0f} kcal</strong></div>'
        f'<div class="meal-list-grid">{sections}</div>'
    )


def _render_meal_sections(rows, *, reveal=False):
    sections = []
    animation_class = " reveal-on-scroll" if reveal else ""
    for meal_type in MEAL_TYPES:
        items = [row for row in rows if row[1] == meal_type]
        batches = {}
        for row in items:
            batches.setdefault(row[5] or row[0], []).append(row)
        food_lines = []
        for batch in batches.values():
            actions = (
                '<span class="history-actions">'
                f'<button type="button" data-meal-action="edit" data-meal-id="{batch[0][0]}" '
                'title="Öğünü düzenle" aria-label="Öğünü düzenle">✎</button>'
                f'<button type="button" data-meal-action="repeat" data-meal-id="{batch[0][0]}" '
                'title="Öğünü tekrar tüket" aria-label="Öğünü tekrar tüket">↻</button></span>'
            ) if reveal else ""
            for row in batch:
                portion = f"{row[3]:g} g"
                if row[7]:
                    portion += f" · {row[7]:g} {row[6].lower()}"
                food_lines.append(
                    f'<li><span class="logged-food-name">{escape(get_food_label(row[2]))}</span>'
                    f'<span class="logged-food-portion">{escape(portion)}</span><b>{row[4]:.0f} kcal</b>'
                    f'{actions if len(batch) == 1 else ""}</li>'
                )
            if len(batch) > 1:
                total_calories = sum(row[4] for row in batch)
                food_lines.append(f'<li class="logged-batch-total">Kombinasyon toplamı <b>{total_calories:.0f} kcal</b>{actions}</li>')
        item_html = "".join(food_lines) or '<li class="meal-empty">Bu öğünde henüz kayıt yok.</li>'
        sections.append(
            f'<article class="meal-list-card{animation_class}"><div class="meal-list-heading"><h3>{meal_type}</h3>'
            f'<b>{sum(row[4] for row in items):.0f} <small>kcal</small></b></div><ul>{item_html}</ul></article>'
        )
    return "".join(sections)


def meal_delete_choices(request: gr.Request, selected_date=None, *, user_key: str | None = None):
    rows = _meal_entries(user_key or _user_key(request), _normalize_meal_date(selected_date))
    return [
        (f'{get_food_label(row[2])} · {row[1]} · {row[3]:g} g · {row[4]:.0f} kcal · {row[0]}', row[0])
        for row in rows
    ]


def delete_meal_entry(meal_id, request: gr.Request, selected_date=None, *, user_key: str | None = None):
    owner = user_key or _user_key(request)
    log_date = _normalize_meal_date(selected_date)
    if meal_id is None:
        return "Silmek için önce bir öğün kaydı seçin.", gr.update(), render_meals(request, log_date, user_key=owner), render_dashboard(request, user_key=owner), render_statistics(request, user_key=owner)
    with _tracking_connection() as connection:
        cursor = connection.execute(
            "DELETE FROM meals WHERE id=? AND user_key=? AND istanbul_day(logged_at)=?",
            (int(meal_id), owner, log_date),
        )
    status = "Öğün kaydı silindi." if cursor.rowcount else "Bu öğün kaydı bulunamadı."
    return status, gr.update(choices=meal_delete_choices(request, log_date, user_key=owner), value=None), render_meals(request, log_date, user_key=owner), render_dashboard(request, user_key=owner), render_statistics(request, user_key=owner)


def refresh_meal_log(selected_date, request: gr.Request, browser_id=None):
    owner = _user_key(request, browser_id)
    log_date = _normalize_meal_date(selected_date)
    return render_meals(request, log_date, user_key=owner), gr.update(choices=meal_delete_choices(request, log_date, user_key=owner), value=None)


def load_meal_for_edit(meal_id, selected_date, request: gr.Request, browser_id=None):
    if meal_id is None:
        return gr.update(value=None), gr.update(value=None)
    with _tracking_connection() as connection:
        row = connection.execute(
            "SELECT food_name, grams FROM meals WHERE id=? AND user_key=? AND istanbul_day(logged_at)=?",
            (int(meal_id), _user_key(request, browser_id), _normalize_meal_date(selected_date)),
        ).fetchone()
    if not row:
        return gr.update(value=None), gr.update(value=None)
    return gr.update(value=row[0]), gr.update(value=row[1])


def update_meal_entry(meal_id, food_name, grams, selected_date, request: gr.Request, *, user_key: str | None = None):
    owner = user_key or _user_key(request)
    log_date = _normalize_meal_date(selected_date)
    if meal_id is None or not food_name:
        status = "Önce düzenlemek istediğin kaydı ve yemeği seç."
    else:
        try:
            normalized_grams = float(grams)
            if not 1 <= normalized_grams <= 5000:
                raise ValueError("grams outside supported range")
            calories = calculate_total_calories(food_name, normalized_grams)
            with _tracking_connection() as connection:
                cursor = connection.execute(
                    "UPDATE meals SET food_name=?, grams=?, calories=?, portion_mode='Gram', portion_count=NULL "
                    "WHERE id=? AND user_key=? AND istanbul_day(logged_at)=?",
                    (food_name, normalized_grams, calories, int(meal_id), owner, log_date),
                )
                if cursor.rowcount:
                    _award_after_tracking_change(connection, owner)
            status = "Öğün kaydı güncellendi." if cursor.rowcount else "Bu öğün kaydı bulunamadı."
        except (ValueError, KeyError, TypeError, OSError, sqlite3.Error):
            LOGGER.exception("Could not update meal entry %s for user %s", meal_id, owner)
            status = "Kayıt güncellenemedi. Yemek ve gramaj bilgilerini kontrol edip yeniden dene."
    return (
        status,
        render_meals(request, log_date, user_key=owner),
        gr.update(choices=meal_delete_choices(request, log_date, user_key=owner), value=meal_id if status == "Öğün kaydı güncellendi." else None),
        render_dashboard(request, user_key=owner),
        render_statistics(request, user_key=owner),
    )


def add_meal_to_log(food_name, grams, portion_mode, tablespoons, bowl_grams, meal_type, request: gr.Request):
    if not food_name or meal_type not in MEAL_TYPES:
        return "Yemek ve öğün seçimini kontrol edip yeniden dene.", render_dashboard(request), render_statistics(request)
    try:
        if portion_mode == "Yemek kaşığı":
            grams = int(tablespoons) * 15
        elif portion_mode == "Kase":
            grams = float(bowl_grams)
        grams = float(grams)
        calories = calculate_total_calories(food_name, grams)
        with _tracking_connection() as connection:
            connection.execute("INSERT INTO meals(user_key, logged_at, meal_type, food_name, grams, calories) VALUES(?,?,?,?,?,?)",
                               (_user_key(request), datetime.now(ISTANBUL).isoformat(timespec="seconds"), meal_type, food_name, grams, calories))
            _award_after_tracking_change(connection, _user_key(request))
        return "Öğün günlük takibe eklendi.", render_dashboard(request), render_statistics(request)
    except (ValueError, KeyError, TypeError, OSError, sqlite3.Error) as exc:
        LOGGER.exception("Could not add meal for user %s", _user_key(request), exc_info=exc)
        return "Öğün kaydedilemedi. Bilgileri kontrol edip yeniden deneyebilirsin.", render_dashboard(request), render_statistics(request)


def add_meal_to_log_for_ui(food_name, grams, portion_mode, tablespoons, bowl_grams, meal_type, request: gr.Request):
    status, dashboard, statistics = add_meal_to_log(
        food_name, grams, portion_mode, tablespoons, bowl_grams, meal_type, request
    )
    return (
        status,
        render_meals(request),
        gr.update(choices=meal_delete_choices(request), value=None),
        dashboard,
        statistics,
    )


def _portion_grams(grams, portion_mode="Gram", tablespoons=1, bowl_grams=200):
    """Convert the existing portion controls into grams for one meal component."""
    if portion_mode == "Yemek kaşığı":
        grams = int(tablespoons) * 15
    elif portion_mode == "Kase":
        grams = bowl_grams
    grams = float(grams)
    if not 0 < grams < float("inf"):
        raise ValueError("Gramaj sıfırdan büyük ve geçerli bir sayı olmalıdır.")
    return grams


def _normalized_components(components):
    """Return calculated, serializable meal components and merge duplicate foods."""
    merged = {}
    for item in components or []:
        component = MealComponent.from_value(item)
        food = component.food_name
        existing = merged.get(food)
        if existing is None:
            merged[food] = component
        else:
            merged[food] = MealComponent.create(
                food,
                existing.grams + component.grams,
                existing.confidence if existing.confidence is not None else component.confidence,
                existing.bbox if existing.bbox is not None else component.bbox,
            )
    return [component.to_dict() for component in merged.values()]


def render_component_summary(components):
    """Render each editable meal component with its existing database calories."""
    items = _normalized_components(components)
    if not items:
        return (
            '<div class="component-summary"><span class="eyebrow">ÖĞÜN ÖZETİ</span>'
            '<div class="component-empty">Yemek seç veya yeni bir yemek ekle.</div>'
            '<div class="component-total"><span>Toplam kalori</span><strong>0.0 kcal</strong></div></div>'
        )
    rows = []
    total = 0.0
    for item in items:
        food, grams = item["food_name"], item["grams"]
        kcal = item["calories"]
        total += kcal
        rows.append(
            '<li><span><b>' + escape(get_food_label(food)) + '</b>'
            + f'<small>{grams:g} g</small></span><strong>{kcal:.1f} kcal</strong></li>'
        )
    return (
        '<div class="component-summary"><span class="eyebrow">ÖĞÜN BİLEŞENLERİ</span>'
        f'<ul>{"".join(rows)}</ul><div class="component-total"><span>Toplam kalori</span>'
        f'<strong>{total:.1f} kcal</strong></div></div>'
    )


def render_component_total(components):
    items = _normalized_components(components)
    if not items:
        return (
            '<div class="component-total-card"><span>Toplam kalori</span>'
            '<strong>0.0 kcal</strong><small>Yemek eklediğinde toplam burada görünür.</small></div>'
        )
    total = sum(item["calories"] for item in items)
    return (
        '<div class="component-total-card"><span>Toplam kalori</span>'
        f'<strong>{total:.1f} kcal</strong><small>{len(items)} yemek · gramaj değiştikçe güncellenir</small></div>'
    )


def render_component_preview(food_name, grams):
    if not food_name:
        return '<div class="component-preview is-empty is-placeholder">Bir yemek seç; gramajını ve kalorisini kaydetmeden önce burada gör.</div>'
    try:
        component = MealComponent.create(food_name, grams)
    except (ValueError, KeyError, TypeError, OSError):
        return '<div class="component-preview is-empty">Bu yemek için seçim ve gramaj bilgilerini kontrol et.</div>'
    return (
        '<div class="component-preview"><span>Kaydedilecek yemek</span>'
        f'<b>{escape(get_food_label(component.food_name))}</b>'
        f'<span>{component.grams:g} g</span><strong>{component.calories:.1f} kcal</strong></div>'
    )


def _add_component_from_ui_and_reset(components, food_name, grams):
    result = _add_component_from_ui(components, food_name, grams)
    added = result[-1] == "Yemek eklendi."
    return (
        *result,
        gr.update(value=None) if added else gr.update(),
        100 if added else gr.update(),
        render_component_preview(None if added else food_name, 100 if added else grams),
    )


def add_food_component(components, food_name, grams, confidence=None, bbox=None):
    if not food_name:
        raise ValueError("Eklemek için yemek seçin.")
    grams = _portion_grams(grams)
    items = _normalized_components(components)
    new_component = MealComponent.create(food_name, grams, confidence, bbox).to_dict()
    for item in items:
        if item["food_name"] == food_name:
            item["grams"] += grams
            if item.get("confidence") is None:
                item["confidence"] = confidence
            if item.get("bbox") is None:
                item["bbox"] = bbox
            break
    else:
        items.append(new_component)
    return _normalized_components(items)


def update_food_component(components, food_name, grams, new_food_name=None):
    if not food_name:
        raise ValueError("Düzenlemek için bileşen seçin.")
    grams = _portion_grams(grams)
    new_food_name = new_food_name or food_name
    items = _normalized_components(components)
    if not any(item["food_name"] == food_name for item in items):
        raise ValueError("Seçilen yemek öğün bileşenlerinde bulunamadı.")
    MealComponent.create(new_food_name, grams)
    return _normalized_components([
        {
            **item,
            "food_name": new_food_name if item["food_name"] == food_name else item["food_name"],
            "grams": grams if item["food_name"] == food_name else item["grams"],
            "confidence": None if item["food_name"] == food_name and new_food_name != food_name else item.get("confidence"),
        }
        for item in items
    ])


def remove_food_component(components, food_name):
    if not food_name:
        return _normalized_components(components)
    return [item for item in _normalized_components(components) if item["food_name"] != food_name]


def _component_editor_update(components, message=""):
    items = _normalized_components(components)
    choices = [
        (f'{get_food_label(item["food_name"])} · {item["grams"]:g} g · {item["calories"]:.0f} kcal', item["food_name"])
        for item in items
    ]
    first = items[0] if items else None
    return (
        items,
        render_component_summary(items),
        gr.update(choices=choices, value=first["food_name"] if first else None),
        first["grams"] if first else 100,
        message,
    )


def _component_editor_view(components, selected_food=None, message=""):
    """Refresh the compact food rows and inline editor after each user action."""
    items = _normalized_components(components)
    selected = next((item for item in items if item["food_name"] == selected_food), None)
    if selected is None:
        selected = items[0] if items else None
    choices = [
        (f'{get_food_label(item["food_name"])} · {item["grams"]:g} g · {item["calories"]:.0f} kcal', item["food_name"])
        for item in items
    ]
    selected_name = selected["food_name"] if selected else None
    return (
        items,
        render_component_total(items),
        gr.update(choices=choices, value=selected_name),
        gr.update(value=selected_name),
        selected["grams"] if selected else 100,
        gr.update(visible=bool(selected)),
        message,
    )


def _add_component_from_ui(components, food_name, grams):
    try:
        items = add_food_component(components, food_name, grams)
        return _component_editor_view(items, food_name, "Yemek eklendi.")
    except (ValueError, KeyError, TypeError, OSError) as exc:
        LOGGER.exception("Could not add food component", exc_info=exc)
        return _component_editor_view(components, message="Yemek eklenemedi. Seçimini ve gramajı kontrol et.")


def _edit_component_from_ui(components, current_food, new_food, grams, primary_food=None,
                            portion_mode="Gram", tablespoons=1, bowl_grams=200):
    try:
        items = update_food_component(components, current_food, grams, new_food)
        selected_food = new_food or current_food
        editor = _component_editor_view(items, selected_food)
        if current_food == primary_food:
            primary_result = calculate_selected_food_calories(
                selected_food, grams, portion_mode, tablespoons, bowl_grams,
            )
            return (*editor, primary_result, gr.update(value=selected_food), selected_food, grams)
        return (*editor, gr.update(), gr.update(), primary_food, gr.update())
    except (ValueError, KeyError, TypeError, OSError) as exc:
        LOGGER.exception("Could not edit food component", exc_info=exc)
        return (*_component_editor_view(components, current_food, "Değişiklik uygulanamadı. Yemek ve gramajı kontrol et."),
                gr.update(), gr.update(), primary_food, gr.update())


def _adjust_component_grams(components, food_name, grams, amount):
    if not food_name:
        return _component_editor_view(components, message="Önce düzenlemek istediğin yemeğe dokun.")
    try:
        updated_grams = max(1, min(5000, float(grams or 100) + amount))
        items = update_food_component(components, food_name, updated_grams)
        return _component_editor_view(items, food_name)
    except (ValueError, KeyError, TypeError, OSError) as exc:
        LOGGER.exception("Could not adjust food portion", exc_info=exc)
        return _component_editor_view(components, food_name, "Gramaj değiştirilemedi. Yeniden dene.")


def _adjust_component_from_ui(components, food_name, grams, amount, primary_food=None,
                              portion_mode="Gram", tablespoons=1, bowl_grams=200):
    if not food_name:
        return (*_component_editor_view(components, message="Önce düzenlemek istediğin yemeğe dokun."),
                gr.update(), gr.update(), primary_food, gr.update())
    updated_grams = max(1, min(5000, float(grams or 100) + amount))
    return _edit_component_from_ui(
        components, food_name, food_name, updated_grams, primary_food,
        portion_mode, tablespoons, bowl_grams,
    )


def _select_component_for_edit(food_name, components):
    selected = next((item for item in _normalized_components(components) if item["food_name"] == food_name), None)
    return (
        gr.update(value=food_name),
        selected["grams"] if selected else 100,
        gr.update(visible=selected is not None),
        "",
    )


def _remove_component_from_ui(components, food_name, primary_food=None,
                              portion_mode="Gram", tablespoons=1, bowl_grams=200):
    remaining = remove_food_component(components, food_name)
    editor = _component_editor_view(remaining, message="Yemek çıkarıldı.")
    if food_name == primary_food:
        next_item = remaining[0] if remaining else None
        next_food = next_item["food_name"] if next_item else None
        result = (
            calculate_selected_food_calories(next_food, next_item["grams"], portion_mode, tablespoons, bowl_grams)
            if next_item else "Yemeğini seç veya fotoğrafını analiz et."
        )
        return (*editor, result, gr.update(value=next_food), next_food,
                next_item["grams"] if next_item else gr.update(value=100))
    return (*editor, gr.update(), gr.update(), primary_food, gr.update())


def _recognize_meal_flow(image_path, grams, portion_mode, tablespoons, bowl_grams, class_names, progress=None):
    """Keep the classifier honest: seed one component; let the user add others."""
    if progress is not None:
        progress(0, desc="Yemeğin analiz ediliyor...")
    result = recognize_food_flow(
        image_path, grams, portion_mode, tablespoons, bowl_grams, class_names,
        include_prediction=True,
    )
    if progress is not None:
        progress(1, desc="Analiz tamamlandı")
    selection = result[0].get("value") if isinstance(result[0], dict) else None
    prediction = result[6]
    if selection:
        try:
            component_grams = _portion_grams(grams, portion_mode, tablespoons, bowl_grams)
            items = components_from_predictions(prediction or {"food_name": selection}, component_grams)
        except (ValueError, KeyError, TypeError):
            items = []
    else:
        items = []
    editor = _component_editor_view(items, selection)
    return (*result[:6], items, render_component_total(items), selection, *editor[2:])


def _reset_analysis_outputs(status, result_message):
    empty_editor = _component_editor_view([], None, status)
    return (
        gr.update(value=None),
        status,
        gr.update(visible=False),
        gr.update(visible=True),
        gr.update(visible=True),
        result_message,
        [],
        render_component_total([]),
        None,
        *empty_editor[2:],
    )


def reset_analysis_for_upload():
    """Remove stale results immediately before analyzing a new or repeated photo."""
    return _reset_analysis_outputs(
        '<span class="analysis-pending" role="status" aria-label="Fotoğraf analizi"></span>', ""
    )


def clear_photo_analysis():
    """Clear the uploaded photo and every result tied to the previous image."""
    return (
        gr.update(value=None),
        *_reset_analysis_outputs(
            "Fotoğraf temizlendi. Yeni bir fotoğraf yükleyebilir veya yemeğini listeden seçebilirsin.",
            "Yeni bir fotoğraf yükle veya yemeğini listeden seç.",
        ),
    )


def _manual_food_component_flow(food_name, grams, portion_mode, tablespoons, bowl_grams, components, primary_food):
    result, selector, change = select_manual_food(food_name, grams, portion_mode, tablespoons, bowl_grams)
    items = _normalized_components(components)
    if food_name:
        try:
            selected_grams = _portion_grams(grams, portion_mode, tablespoons, bowl_grams)
            items = _normalized_components([
                item for item in items if item["food_name"] != primary_food
            ] + [{"food_name": food_name, "grams": selected_grams}])
        except (ValueError, KeyError, TypeError):
            pass
    editor = _component_editor_view(items, food_name or primary_food)
    return result, selector, change, items, render_component_total(items), food_name or primary_food, *editor[2:]


def components_from_predictions(predictions, default_grams=100):
    """Adapt one or many future model predictions to the editable component state."""
    if predictions is None:
        return []
    candidates = predictions if isinstance(predictions, (list, tuple)) else [predictions]
    components = []
    for prediction in candidates:
        if isinstance(prediction, dict):
            food_name = prediction.get("food_name")
            confidence = prediction.get("confidence")
            grams = prediction.get("grams", default_grams)
            bbox = prediction.get("bbox", prediction.get("coordinates"))
        else:
            food_name = getattr(prediction, "food_name", None)
            confidence = getattr(prediction, "confidence", None)
            grams = getattr(prediction, "grams", default_grams)
            bbox = getattr(prediction, "bbox", getattr(prediction, "coordinates", None))
        if not food_name:
            continue
        components.append(MealComponent.create(food_name, grams, confidence, bbox).to_dict())
    return _normalized_components(components)


def add_components_to_log_for_ui(
    components, meal_type, request: gr.Request, batch_id=None, *,
    user_key: str | None = None, selected_date=None, primary_portion=None, calendar_state=None,
):
    owner = user_key or _user_key(request)
    try:
        items = _normalized_components(components)
        if not items:
            status = "Önce bir yemek seçip ‘Yemek ekle’ düğmesine dokun."
            return status, render_meals(request, selected_date, user_key=owner), gr.update(choices=meal_delete_choices(request, selected_date, user_key=owner), value=None), render_dashboard(request, user_key=owner, calendar_state=calendar_state), render_statistics(request, user_key=owner)
        if meal_type not in MEAL_TYPES:
            status = "Kaydetmeden önce kahvaltı, öğle, akşam veya ara öğün seç."
            return status, render_meals(request, selected_date, user_key=owner), gr.update(choices=meal_delete_choices(request, selected_date, user_key=owner), value=None), render_dashboard(request, user_key=owner, calendar_state=calendar_state), render_statistics(request, user_key=owner)
        logged_at = datetime.now(ISTANBUL).isoformat(timespec="seconds")
        duplicate = False
        with _tracking_connection() as connection:
            if batch_id:
                cursor = connection.execute(
                    "INSERT OR IGNORE INTO meal_save_batches(user_key,batch_id,saved_at) VALUES(?,?,?)",
                    (owner, str(batch_id), logged_at),
                )
                duplicate = cursor.rowcount == 0
            if not duplicate:
                for item in items:
                    kcal = calculate_total_calories(item["food_name"], item["grams"])
                    mode, count = "Gram", None
                    if primary_portion:
                        food, expected_grams, selected_mode, selected_count = primary_portion
                        if food == item["food_name"] and expected_grams == item["grams"]:
                            mode, count = selected_mode, selected_count
                    connection.execute(
                        "INSERT INTO meals(user_key, logged_at, meal_type, food_name, grams, calories, "
                        "batch_id, portion_mode, portion_count) VALUES(?,?,?,?,?,?,?,?,?)",
                        (owner, logged_at, meal_type, item["food_name"], item["grams"], kcal, batch_id, mode, count),
                    )
                _award_after_tracking_change(connection, owner)
        if duplicate:
            status = "Bu yemek kaydı az önce kaydedildi; yeniden eklemedim."
        else:
            status = f"Seçtiğin {len(items)} yemek günlük öğünlerine kaydedildi · {meal_type}."
    except (ValueError, KeyError, TypeError, OSError, sqlite3.Error) as exc:
        LOGGER.exception("Could not add meal components for user %s", owner, exc_info=exc)
        status = "Yemek kaydedilemedi. Yemek, gramaj ve öğün seçimini kontrol edip yeniden dene."
    return status, render_meals(request, selected_date, user_key=owner), gr.update(choices=meal_delete_choices(request, selected_date, user_key=owner), value=None), render_dashboard(request, user_key=owner, calendar_state=calendar_state), render_statistics(request, user_key=owner)


def save_analyzed_meal_for_browser(
    components, meal_type, browser_id, batch_id, request: gr.Request,
    selected_date=None, primary_food=None, grams=None, portion_mode="Gram", spoons=1, bowl=200, calendar_state=None,
):
    stable_user_key = ensure_goal_browser_id(browser_id)
    primary_portion = None
    if primary_food and portion_mode in ("Yemek kaşığı", "Kase", "Tabak"):
        try:
            expected_grams = _portion_grams(grams, portion_mode, spoons, bowl)
            count = int(spoons) if portion_mode == "Yemek kaşığı" else 1
            primary_portion = (primary_food, expected_grams, portion_mode, count)
        except (TypeError, ValueError, OverflowError):
            pass
    if batch_id and stable_user_key == LOCAL_TRACKING_OWNER:
        batch_id = f"{request.session_hash}:{batch_id}"
    status, meals, choices, dashboard, statistics = add_components_to_log_for_ui(
        components, meal_type, request, batch_id, user_key=stable_user_key,
        selected_date=selected_date, primary_portion=primary_portion, calendar_state=calendar_state,
    )
    saved = status.startswith("Seçtiğin ")
    view = _component_editor_view([] if saved else components, message="" if saved else status)
    return (
        status, status, meals, choices, dashboard, statistics, *view, uuid.uuid4().hex,
        stable_user_key,
    )


def delete_meal_entry_for_browser(meal_id, selected_date, browser_id, request: gr.Request, calendar_state=None):
    goal_user_key = ensure_goal_browser_id(browser_id)
    status, choices, meals, _dashboard, _statistics = delete_meal_entry(meal_id, request, selected_date, user_key=goal_user_key)
    return status, choices, meals, render_dashboard_for_browser(goal_user_key, request, calendar_state), render_statistics(request, goal_user_key, user_key=goal_user_key)


def update_meal_entry_for_browser(meal_id, food_name, grams, selected_date, browser_id, request: gr.Request, calendar_state=None):
    goal_user_key = ensure_goal_browser_id(browser_id)
    status, meals, choices, _dashboard, _statistics = update_meal_entry(
        meal_id, food_name, grams, selected_date, request, user_key=goal_user_key,
    )
    return status, meals, choices, render_dashboard_for_browser(goal_user_key, request, calendar_state), render_statistics(request, goal_user_key, user_key=goal_user_key)


def refresh_meal_log_for_browser(selected_date, browser_id, request: gr.Request):
    return refresh_meal_log(selected_date, request, browser_id)


def load_meal_for_edit_for_browser(meal_id, selected_date, browser_id, request: gr.Request):
    return load_meal_for_edit(meal_id, selected_date, request, browser_id)


def delete_latest_meal(request: gr.Request):
    """Geçerli oturumun en son öğün kaydını siler."""
    user_key = _user_key(request)
    with _tracking_connection() as connection:
        latest = connection.execute(
            "SELECT id FROM meals WHERE user_key=? ORDER BY logged_at DESC, id DESC LIMIT 1",
            (user_key,),
        ).fetchone()
        if latest:
            connection.execute("DELETE FROM meals WHERE id=? AND user_key=?", (latest[0], user_key))
    message = "Son öğün kaydı silindi." if latest else "Silinecek öğün kaydı bulunamadı."
    return message, render_dashboard(request), render_statistics(request)


def choose_motivation_quote() -> str:
    """Türkiye tarihine göre günün motivasyon sözünü gösterir."""
    quote = daily_quote(_today())
    return (
        '<div class="daily-note-card">'
        '<div class="daily-note-heading"><span class="note-heading-star blue">✦</span>'
        'Günün güzel hatırlatması'
        '<span class="note-heading-star pink">✧</span></div>'
        '<div class="daily-note-body">'
        '<span class="note-stars left" aria-hidden="true"><i>✧</i><b>✦</b><small>✦</small></span>'
        f'<p class="daily-note-quote">{quote}</p>'
        '<span class="note-stars right" aria-hidden="true"><i>✦</i><b>✧</b><small>✦</small></span>'
        '</div>'
        '<div class="daily-note-footer" aria-hidden="true">'
        '<svg viewBox="0 0 32 24" xmlns="http://www.w3.org/2000/svg">'
        '<path d="M15 21C8 18 5 12 7 5c6 1 10 5 9 11 1-7 5-11 11-11 1 7-2 13-10 16" '
        'fill="#B8D4B5" stroke="#9BBE9A" stroke-width="1.2" stroke-linejoin="round"/>'
        '<path d="M16 21c0-6 2-10 6-14" fill="none" stroke="#8EAD8C" stroke-width="1.2" stroke-linecap="round"/>'
        '</svg></div></div>'
    )


APP_CSS = """
/* Premium editorial refresh */
@import url('https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;500;600;700&family=Playfair+Display:wght@500;600&display=swap');
:root {
  --cream:#FFF9F1; --cream-2:#FFFFFF; --beige:#EEE7FA; --caramel:#76559E;
  --pink:#EDB9D0; --olive:#76559E; --brown:#40364B; --ink:#40364B;
  --lavender:#C8B3ED; --lavender-dark:#76559E;
}
html { scroll-behavior:smooth; }
body, .gradio-container, .gradio-container main, .gradio-container .main,
.gradio-container .contain, .gradio-container > .wrap { background:var(--cream) !important; }
.gradio-container { max-width:1500px !important; padding:0 clamp(12px,3vw,48px) 48px !important; }
.gradio-container * { font-family:'DM Sans',Inter,system-ui,sans-serif; }
/* Gradio 6 can render progress text for a hidden callback, including on page load. */
.gradio-container [data-testid="status-tracker"] :is(.progress-text, .progress-level, .eta-bar, .loading) {
  display:none !important;
}
.gradio-container [data-testid="status-tracker"]:has(.progress-text):not(:has(.error, .validation-error)) {
  background:transparent !important;
  pointer-events:none;
}

#hero {
  position:relative; display:flex; align-items:center; overflow:hidden;
  min-height:min(520px,72vh) !important; margin-bottom:52px !important; padding:clamp(44px,7vw,110px) clamp(24px,7vw,96px) !important;
  border:0 !important; border-radius:0 0 42px 42px !important;
  background:
    linear-gradient(90deg,rgba(48,39,32,.82) 0%,rgba(48,39,32,.46) 48%,rgba(48,39,32,.05) 82%),
    radial-gradient(circle at 78% 25%,#e9c7a4 0 12%,transparent 13%),
    linear-gradient(135deg,#d7b28d,#f2e2ca 58%,#d9a0a8) !important;
  box-shadow:0 18px 50px rgba(64,54,47,.12);
}
#hero .hero-copy { max-width:760px; }
#hero .eyebrow { margin-bottom:18px; background:rgba(255,251,245,.14); color:#fffaf3 !important; border:1px solid rgba(255,255,255,.28); }
#hero h1 { max-width:700px; color:#fffaf3 !important; font-family:'Playfair Display',Georgia,serif; font-size:clamp(3.2rem,7vw,7.2rem) !important; font-weight:500 !important; line-height:.92 !important; letter-spacing:-.045em !important; text-wrap:balance; }
#hero p { color:#f6eadc !important; font-size:clamp(1.05rem,1.6vw,1.35rem) !important; }
#hero .hero-corner-illustration { display:none; }
#hero .hero-food-visual { position:absolute; right:4%; bottom:-28px; width:min(32vw,430px); height:min(30vw,300px); margin:0; border:8px solid rgba(255,251,245,.7); border-radius:220px 220px 32px 32px; background:transparent; box-shadow:0 24px 54px rgba(64,54,47,.18); }
#hero .hero-food-visual img { width:100%; height:100%; object-fit:cover; border-radius:inherit; }
#hero .hero-food-visual .fruit-art { display:none; }
#workspace-row { max-width:1320px; margin:0 auto 74px; gap:22px; }
#main-card, #result-card { border:1px solid rgba(64,54,47,.09) !important; border-radius:28px !important; background:rgba(255,251,245,.92) !important; box-shadow:0 18px 50px rgba(64,54,47,.07); }
#main-card { background:linear-gradient(145deg,#fffaf3,#f3eadc) !important; }
#result-card { background:linear-gradient(145deg,#fdf8ef,#efe8d8) !important; }
.card-heading, #main-card .card-heading, #result-card .card-heading { color:var(--brown) !important; font-family:Georgia,'Times New Roman',serif; font-size:clamp(1.65rem,2.4vw,2.25rem) !important; }
.card-description, #main-card .card-description, #result-card .card-description { color:#75685e !important; }
.card-kicker, #main-card .card-kicker, #result-card .card-kicker { color:var(--caramel) !important; }
#main-card .image-container, #main-card [data-testid="image"] { min-height:390px; border:1.5px dashed #d7c5ae !important; border-radius:22px !important; background:rgba(247,241,231,.72) !important; transition:.35s ease; }
#main-card .image-container:hover { border-color:var(--caramel) !important; background:#fffaf3 !important; transform:translateY(-2px); }
button.primary, #main-card button.primary { background:var(--brown) !important; border-radius:999px !important; box-shadow:0 12px 26px rgba(64,54,47,.16); }
button.primary:hover, #main-card button.primary:hover { background:#5b493d !important; transform:translateY(-3px); }
#analysis-result { min-height:330px; border:1px solid rgba(64,54,47,.08) !important; border-radius:22px; background:rgba(255,251,245,.82) !important; box-shadow:inset 0 1px rgba(255,255,255,.7); }
#analysis-result h2 { color:var(--brown) !important; font-family:Georgia,'Times New Roman',serif; }
#portion-mode { border:0 !important; background:transparent !important; }
#tracking-section { max-width:1320px; margin:78px auto 0 !important; padding:clamp(24px,4vw,52px) !important; border:1px solid rgba(64,54,47,.08) !important; border-radius:32px !important; background:rgba(255,251,245,.88) !important; box-shadow:0 18px 50px rgba(64,54,47,.06); }
.section-heading { display:flex; align-items:flex-end; justify-content:space-between; margin-bottom:28px; }
.section-heading span { color:var(--caramel) !important; }
.section-heading h2 { color:var(--brown) !important; font-family:Georgia,'Times New Roman',serif; font-size:clamp(2.2rem,4vw,4.2rem) !important; font-weight:500; }
.site-nav { position:sticky; z-index:20; top:12px; display:flex; justify-content:center; gap:8px; width:max-content; max-width:100%; margin:12px auto 28px; padding:8px; border:1px solid rgba(64,54,47,.08); border-radius:999px; background:rgba(255,251,245,.86); backdrop-filter:blur(18px); box-shadow:0 10px 30px rgba(64,54,47,.10); }
.site-nav a { padding:10px 16px; border-radius:999px; color:var(--brown) !important; text-decoration:none; font-size:.84rem; font-weight:600; transition:background .25s ease, color .25s ease; }
.site-nav a:hover { background:var(--brown); color:#fffaf3 !important; }
#main-tabs { max-width:1320px; margin:0 auto 48px; }
#main-tabs [role="tablist"] { position:sticky; z-index:15; top:12px; display:flex; width:max-content; max-width:100%; margin:0 auto 30px; padding:7px; gap:4px; overflow-x:auto; border:1px solid rgba(64,54,47,.08); border-radius:999px; background:rgba(255,251,245,.9); box-shadow:0 10px 30px rgba(64,54,47,.08); backdrop-filter:blur(16px); }
#main-tabs [role="tab"] { flex:none; padding:11px 17px; border:0; border-radius:999px; color:#6d5b4e; background:transparent; font-size:.86rem; transition:background .2s ease,color .2s ease,transform .2s ease; }
#main-tabs [role="tab"][aria-selected="true"] { color:#fffaf3; background:var(--brown); }
#main-tabs [role="tab"]:hover { transform:translateY(-1px); }
.page-intro { margin:20px 0 28px; }
.page-intro h2 { margin:8px 0; color:var(--brown); font-family:'Playfair Display',Georgia,serif; font-size:clamp(2.2rem,4vw,3.7rem); font-weight:500; letter-spacing:-.04em; }
.page-intro p { max-width:620px; color:#75685e; }
.eyebrow { color:var(--caramel) !important; font-size:.75rem; font-weight:700; letter-spacing:.15em; }
.reveal { animation:softReveal .75s cubic-bezier(.2,.8,.2,1) both; }
.scanner { position:relative; overflow:hidden; }
.scanner::after { position:absolute; inset:0 auto auto 0; width:100%; height:3px; background:linear-gradient(90deg,transparent,var(--caramel),transparent); content:""; animation:scan 2.2s ease-in-out infinite; }
@keyframes scan { from { transform:translateY(0); opacity:0; } 20% { opacity:1; } to { transform:translateY(360px); opacity:0; } }
.food-photo { min-height:170px; border-radius:18px; background:linear-gradient(145deg,#d8b28e,#f3e1ce); }
.section-heading p { max-width:480px; }
.dashboard-grid { grid-template-columns:minmax(280px,.85fr) 1.15fr; }
.dash-card, .stats-card { border:1px solid rgba(64,54,47,.08); border-radius:24px; background:#fffaf3; }
.meter span { background:linear-gradient(90deg,var(--olive),#b3a76d,var(--caramel)); }
.tracking-overview { display:grid; gap:26px; }
.tracking-summary-card, .stat-card, .meal-list-card, .today-meal-card { border:1px solid rgba(64,54,47,.08); border-radius:22px; background:#fffaf3; box-shadow:0 12px 34px rgba(64,54,47,.045); }
.tracking-summary-card { padding:clamp(20px,3vw,34px); }
.tracking-number-grid { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:18px; }
.tracking-number-grid > div { display:grid; grid-template-columns:auto 1fr; align-items:baseline; column-gap:8px; padding:16px 20px; border-radius:16px; background:#f6eee3; }
.tracking-number-grid small { grid-column:1/-1; margin-bottom:8px; color:#817265; font-size:.69rem; font-weight:700; letter-spacing:.1em; }
.tracking-number-grid strong { color:var(--brown); font-family:'Playfair Display',Georgia,serif; font-size:clamp(1.7rem,3vw,2.5rem); font-weight:500; }
.tracking-number-grid span { color:#817265; font-size:.8rem; }
.tracking-ring-layout { display:flex; align-items:center; justify-content:center; gap:clamp(28px,6vw,90px); padding:28px 10px 6px; }
.calorie-ring { position:relative; display:grid; flex:none; width:190px; aspect-ratio:1; place-items:center; }
.calorie-ring svg { width:100%; height:100%; overflow:visible; transform:rotate(-90deg); }
.ring-track, .ring-progress { fill:none; stroke-width:7; }
.ring-track { stroke:#e9dfd2; }
.ring-progress { stroke:var(--olive); stroke-linecap:round; stroke-dasharray:283; stroke-dashoffset:283; animation:ring-fill 1.2s cubic-bezier(.2,.8,.2,1) .12s forwards; }
@keyframes ring-fill { to { stroke-dashoffset:var(--ring-offset); } }
.calorie-ring-inner { position:absolute; display:grid; place-items:center; text-align:center; }
.calorie-ring-inner strong { color:var(--brown); font-family:'Playfair Display',Georgia,serif; font-size:2.5rem; font-weight:500; }
.calorie-ring-inner small { color:#806f62; font-size:.77rem; }
.tracking-progress-copy { width:min(420px,55%); }
.tracking-progress-copy > span { color:#75685e; font-size:.9rem; }
.tracking-progress-copy .meter, .stat-goal-track, .distribution-track { height:8px; margin:14px 0 9px; overflow:hidden; border-radius:999px; background:#e9dfd2; }
.tracking-progress-copy .meter span, .stat-goal-track span, .distribution-track span { display:block; height:100%; border-radius:inherit; background:linear-gradient(90deg,var(--olive),#b3a76d,var(--caramel)); }
.tracking-progress-copy p { color:#817265; font-size:.8rem; }
.today-meals { margin-top:10px; }
.subsection-heading { margin-bottom:16px; }
.subsection-heading h2 { margin:5px 0; color:var(--brown); font-family:'Playfair Display',Georgia,serif; font-size:1.8rem; font-weight:500; }
.today-meal-grid, .meal-list-grid { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:15px; }
.today-meal-card, .meal-list-card { min-width:0; padding:18px 20px; }
.today-meal-heading, .meal-list-heading { display:flex; align-items:center; justify-content:space-between; gap:12px; margin-bottom:10px; }
.today-meal-heading h3, .meal-list-heading h3 { margin:0; color:var(--brown); font-size:1rem; }
.today-meal-heading > b, .meal-list-heading > b { color:#856444; font-size:.82rem; white-space:nowrap; }
.today-meal-card ul, .meal-list-card ul { display:grid; gap:8px; margin:0; padding:0; list-style:none; }
.today-meal-card li, .meal-list-card li { display:flex; align-items:center; justify-content:space-between; gap:10px; color:#5f5147; font-size:.83rem; }
.today-meal-card li > span:first-child { display:grid; gap:2px; }
.today-meal-card li small { color:#938577; font-size:.72rem; }
.today-meal-card li b, .meal-list-card li b { flex:none; color:#715744; font-size:.78rem; }
.today-meal-card .meal-empty, .meal-list-card .meal-empty { color:#9b8e81; font-size:.78rem; }
.meal-entry-form, .meal-delete-form { align-items:end; gap:12px; margin-bottom:20px; padding:18px; border:1px solid rgba(64,54,47,.08); border-radius:18px; background:#fffaf3; }
.meal-list-heading > b small { color:#938577; font-weight:500; }
.logged-food-name { flex:1; }
.logged-food-portion { flex:none; color:#817265; font-size:.78rem; }
.delete-meal-heading { margin:34px 0 12px; }
.delete-meal-heading h3 { margin:0; color:var(--brown); font-size:1.1rem; }
.delete-meal-heading p { margin:4px 0 0; color:#817265; font-size:.84rem; }
.statistics-layout { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:18px; }
.stat-card { min-width:0; padding:22px; }
.stat-goal { display:flex; grid-column:1/-1; align-items:center; justify-content:space-between; gap:22px; }
.stat-card h3 { margin:5px 0; color:var(--brown); font-family:'Playfair Display',Georgia,serif; font-size:1.45rem; font-weight:500; }
.stat-metric-grid { display:grid; grid-column:1/-1; grid-template-columns:repeat(4,minmax(0,1fr)); gap:14px; }
.stat-metric { display:grid; gap:7px; padding:18px 20px; }
.stat-metric strong { color:var(--brown); font-family:'Playfair Display',Georgia,serif; font-size:clamp(1.8rem,3vw,2.5rem); font-weight:500; }
.stat-metric small, .goal-period-copy { color:#817265; font-size:.78rem; }
.stat-goal h3 { font-size:2rem; }
.stat-goal h3 small { color:#817265; font-family:'DM Sans',sans-serif; font-size:.82rem; font-weight:500; }
.stat-goal p { margin:6px 0 0; color:#75685e; font-size:.88rem; }
.stat-goal-track { width:min(300px,38%); height:12px; }
.stat-card-heading { display:flex; align-items:center; justify-content:space-between; gap:10px; }
.stat-card-heading > small { color:#938577; font-size:.75rem; }
.simple-chart { display:flex; align-items:stretch; justify-content:space-around; gap:10px; height:205px; padding:18px 4px 0; }
.simple-bar-column { display:flex; min-width:0; flex:1; flex-direction:column; align-items:center; justify-content:flex-end; gap:7px; color:#806f62; }
.simple-bar-track { display:flex; width:min(42px,75%); height:128px; align-items:flex-end; overflow:hidden; border-radius:999px 999px 5px 5px; background:#f0e8dd; }
.simple-bar-track span { display:block; width:100%; min-height:4px; border-radius:inherit; background:linear-gradient(180deg,#c99768,#7d8461); animation:bar-grow .8s cubic-bezier(.2,.8,.2,1) both; transform-origin:bottom; }
@keyframes bar-grow { from { height:0 !important; } }
.simple-bar-column b { color:#6e5b4d; font-size:.7rem; font-weight:600; }
.simple-bar-column small { color:#938577; font-size:.68rem; white-space:nowrap; }
.monthly-chart-scroll { overflow-x:auto; scrollbar-color:#d8c6b1 transparent; }
.monthly-chart { display:grid; grid-template-columns:repeat(30,minmax(14px,1fr)); min-width:620px; gap:4px; height:185px; }
.monthly-chart .simple-bar-column { min-width:0; }
.monthly-chart .simple-bar-track { width:72%; }
.monthly-chart .simple-bar-column b { display:none; }
.monthly-chart .simple-bar-column small { font-size:.58rem; }
.top-food-list { display:grid; gap:8px; margin:18px 0 0; padding:0; list-style:none; }
.top-food-list li { display:flex; align-items:center; justify-content:space-between; gap:12px; padding:12px 14px; border-radius:13px; background:#f6eee3; }
.top-food-list li span { display:grid; gap:4px; color:var(--brown); }
.top-food-list li small { color:#817265; font-size:.75rem; }
.top-food-list li strong { color:#715744; font-size:.82rem; white-space:nowrap; }
.meal-distribution { display:grid; gap:14px; margin-top:20px; }
.meal-distribution-row > div:first-child { display:flex; justify-content:space-between; gap:12px; color:#66574c; font-size:.82rem; }
.meal-distribution-row b { color:#715744; font-size:.78rem; }
.hero-cta { display:inline-block; margin-top:16px; padding:14px 21px; border-radius:999px; background:#fffaf3; color:var(--brown) !important; text-decoration:none; font-size:.9rem; font-weight:700; transition:transform .25s ease,box-shadow .25s ease; }
.hero-cta:hover { transform:translateY(-3px); box-shadow:0 12px 28px rgba(25,20,15,.2); }
#food-upload:has(.generating), #food-upload:has([aria-busy="true"]) { outline:2px solid var(--caramel); }
.bar-column span { width:31px; background:linear-gradient(180deg,var(--caramel),#d9b59a); animation:riseBar .8s cubic-bezier(.2,.8,.2,1) both; }
@keyframes riseBar { from { height:4px !important; } }
@keyframes softReveal { from { opacity:0; transform:translateY(18px); } to { opacity:1; transform:none; } }
#hero .hero-copy, #workspace-row, .section-heading, .dash-card { animation:softReveal .75s cubic-bezier(.2,.8,.2,1) both; }
#workspace-row { animation-delay:.12s; }
#side-nav { top:18px; left:50%; width:min(680px,calc(100% - 24px)); height:54px; flex-direction:row; align-items:center; justify-content:center; transform:translateX(-50%); border-radius:999px; background:rgba(255,251,245,.82); backdrop-filter:blur(18px); box-shadow:0 10px 30px rgba(64,54,47,.10); }
#side-nav a { flex:1; text-align:center; }
footer, #api-info, .built-with { display:none !important; }
@media (prefers-reduced-motion:reduce) { * { animation:none !important; transition:none !important; scroll-behavior:auto !important; } }
@media (max-width:760px) {
  #hero { min-height:520px !important; align-items:flex-start; border-radius:0 0 28px 28px !important; background:linear-gradient(180deg,rgba(48,39,32,.72),rgba(48,39,32,.12)),linear-gradient(135deg,#d7b28d,#f2e2ca) !important; }
  #hero h1 { font-size:clamp(3rem,15vw,4.5rem) !important; }
  #hero .hero-food-visual { right:4%; bottom:-18px; width:72vw; height:62vw; }
  .hero-phone { right:7%; bottom:12px; width:clamp(138px,39vw,190px); }
  #side-nav { position:fixed; top:auto; bottom:10px; width:calc(100% - 20px); }
  .site-nav { position:sticky; top:8px; width:100%; gap:0; padding:5px; overflow:auto; }
  .site-nav a { padding:9px 10px; white-space:nowrap; font-size:.7rem; }
  #side-nav a { font-size:.68rem; padding:8px 4px; }
  .section-heading { display:block; }
  .dashboard-grid { grid-template-columns:1fr; }
  #tracking-section { border-radius:24px !important; margin-top:38px !important; }
  #main-card .image-container { min-height:280px; }
  #main-tabs [role="tablist"] { position:sticky; top:6px; width:100%; justify-content:flex-start; margin-bottom:18px; border-radius:18px; }
  #main-tabs [role="tab"] { padding:10px 12px; font-size:.75rem; }
  .tracking-number-grid { gap:8px; }
  .tracking-number-grid > div { grid-template-columns:1fr; padding:13px 11px; }
  .tracking-number-grid small { font-size:.58rem; }
  .tracking-ring-layout { gap:20px; }
  .calorie-ring { width:145px; }
  .tracking-progress-copy { width:calc(100% - 165px); }
  .today-meal-grid, .meal-list-grid, .statistics-layout { grid-template-columns:1fr; }
  .stat-goal { grid-column:auto; align-items:flex-start; flex-direction:column; }
  .stat-goal-track { width:100%; }
  .simple-chart { gap:5px; }
  .stat-metric-grid { grid-template-columns:repeat(2,minmax(0,1fr)); }
  .simple-bar-column small { font-size:.61rem; }
  .meal-entry-form, .meal-delete-form { flex-wrap:wrap; }
}
@media (prefers-reduced-motion:reduce) {
  .motion-enabled .reveal-on-scroll { opacity:1; transform:none; }
}
.cinematic-hero .hero-copy { animation:hero-copy-in .9s cubic-bezier(.2,.8,.2,1) both; }
.cinematic-hero .hero-food-visual { animation:hero-image-in 1.05s cubic-bezier(.2,.8,.2,1) .14s both; }
.hero-signature { display:block; margin-top:24px; color:rgba(255,250,243,.76); font-size:.75rem; letter-spacing:.12em; text-transform:uppercase; }
.cinematic-hero .hero-food-visual { overflow:visible; transform-origin:center; }
.cinematic-hero .hero-food-visual img { animation:hero-photo-drift 9s ease-in-out 1.3s infinite alternate; }
.hero-phone { position:absolute; z-index:2; right:clamp(22px,5vw,74px); bottom:24px; width:clamp(170px,19vw,238px); padding:10px; border:1px solid rgba(255,255,255,.55); border-radius:27px; background:rgba(255,251,245,.86); box-shadow:0 24px 60px rgba(35,25,18,.24); transform:rotate(5deg); animation:phone-float 5s ease-in-out 1s infinite; }
.phone-camera { position:relative; aspect-ratio:4/4.7; overflow:hidden; border-radius:19px; background:linear-gradient(145deg,#ead7cb,#f5e8dd 55%,#d9c7b5); }
.phone-demo-photo { position:absolute; inset:0; z-index:0; width:100%; height:100%; border-radius:inherit; object-fit:cover; transition:opacity .32s ease,transform .65s cubic-bezier(.2,.8,.2,1); }
.phone-demo-photo.is-switching { opacity:0; transform:scale(1.045); }
.phone-demo-photo.image-failed { opacity:0; }
.phone-camera::before { position:absolute; inset:24% 18%; border:1px solid rgba(255,255,255,.85); border-radius:40%; content:""; animation:camera-focus 3.4s ease-in-out infinite; }
.phone-camera.is-capturing::after { position:absolute; inset:0; content:""; background:#fff9f1; pointer-events:none; animation:camera-shutter .42s ease-out .42s both; }
@keyframes camera-shutter { 0%,100% { opacity:0; } 30% { opacity:.75; } }
.phone-camera span { position:absolute; top:10px; left:50%; width:36px; height:4px; border-radius:9px; background:rgba(255,255,255,.72); transform:translateX(-50%); }
.phone-scan-line { position:absolute; top:24px; left:10px; right:10px; height:2px; background:linear-gradient(90deg,transparent,#fff,transparent); box-shadow:0 0 12px #fff; animation:phone-scan 3.4s ease-in-out infinite; }
.phone-result { display:grid; gap:3px; margin:9px 1px 0; padding:9px 11px; border-radius:13px; background:#fff; animation:result-pop .65s cubic-bezier(.2,.8,.2,1) 1s both; }
.phone-result.is-switching { opacity:0; transform:translateY(5px); transition:opacity .28s ease,transform .28s ease; }
.phone-result.is-entering { animation:result-pop .55s cubic-bezier(.2,.8,.2,1) .65s both; }
.phone-result b { color:var(--brown); font-family:'Playfair Display',Georgia,serif; font-size:.95rem; }
.phone-result strong { color:#7d8461; font-size:.84rem; }
.component-summary { margin:18px 0; padding:18px; border:1px solid rgba(64,54,47,.09); border-radius:18px; background:rgba(255,251,245,.85); }
.component-summary ul { display:grid; gap:8px; margin:13px 0; padding:0; list-style:none; }
.component-summary li { display:flex; align-items:center; justify-content:space-between; gap:12px; padding:10px 12px; border-radius:12px; background:#f6eee3; }
.component-summary li span { display:grid; gap:3px; color:var(--brown); }
.component-summary li small { color:#817265; font-size:.75rem; }
.component-summary li strong { color:#715744; font-size:.82rem; white-space:nowrap; }
.component-total { display:flex; justify-content:space-between; padding-top:12px; border-top:1px solid #e8dccd; color:var(--brown); }
.component-total strong { color:#7d8461; }
.component-empty { padding:16px; border:1px dashed #d9c8b3; border-radius:15px; color:#817265; font-size:.86rem; }
.component-editor { align-items:end; }
@keyframes phone-float { 0%,100% { transform:rotate(5deg) translateY(0); } 50% { transform:rotate(2deg) translateY(-9px); } }
@keyframes camera-focus { 0%,100% { transform:scale(.94); opacity:.6; } 50% { transform:scale(1.04); opacity:1; } }
@keyframes phone-scan { 0% { transform:translateY(5px); opacity:0; } 20%,80% { opacity:.9; } 100% { transform:translateY(225px); opacity:0; } }
@keyframes result-pop { from { opacity:0; transform:translateY(8px) scale(.98); } to { opacity:1; transform:translateY(0) scale(1); } }
@keyframes hero-photo-drift { from { transform:scale(1); } to { transform:scale(1.045); } }
@media (prefers-reduced-motion:reduce) { .hero-phone,.phone-camera::before,.phone-scan-line,.phone-result,.cinematic-hero .hero-food-visual img { animation:none !important; } }
@keyframes hero-copy-in { from { opacity:0; transform:translateY(28px); } to { opacity:1; transform:translateY(0); } }
@keyframes hero-image-in { from { opacity:0; transform:translate(20px,18px) scale(.97); } to { opacity:1; transform:translate(0) scale(1); } }
.motion-enabled .reveal-on-scroll { opacity:0; transform:translateY(18px); transition:opacity .55s ease,transform .55s cubic-bezier(.2,.8,.2,1); }
.motion-enabled .reveal-on-scroll.is-revealed { opacity:1; transform:translateY(0); }
#food-upload:has(.generating), #food-upload.generating { position:relative; overflow:hidden; }
#food-upload:has(.generating)::after, #food-upload.generating::after, #analysis-result.generating::after { position:absolute; z-index:5; top:0; left:0; width:100%; height:3px; background:linear-gradient(90deg,transparent,#e8bd8f,#fff8ec,#e8bd8f,transparent); box-shadow:0 0 16px rgba(201,138,84,.65); content:""; animation:analysis-scan 1.45s ease-in-out infinite; pointer-events:none; }
#food-upload:has(.generating)::before, #food-upload.generating::before { position:absolute; z-index:6; top:12px; left:50%; padding:8px 13px; border:1px solid rgba(255,255,255,.8); border-radius:999px; background:rgba(255,250,246,.94); box-shadow:0 5px 16px rgba(88,62,65,.1); color:#775965; content:"Yemeğin analiz ediliyor..."; font-size:.82rem; transform:translateX(-50%); animation:analysis-hint-in .25s ease-out both; pointer-events:none; }
@keyframes analysis-scan { from { transform:translateY(0); opacity:.35; } 50% { opacity:1; } to { transform:translateY(360px); opacity:.35; } }
@media (prefers-reduced-motion:reduce) {
  .cinematic-hero .hero-copy, .cinematic-hero .hero-food-visual { animation:none !important; }
  .motion-enabled .reveal-on-scroll { opacity:1; transform:none; }
  #food-upload:has(.generating)::after, #food-upload.generating::after, #analysis-result.generating::after { animation:none !important; }
  #food-upload:has(.generating)::before, #food-upload.generating::before { animation:none !important; }
}
/* Compact analysis workspace */
#hero { min-height:260px !important; margin-bottom:18px !important; padding:32px clamp(24px,5vw,72px) !important; }
#hero h1 { font-size:clamp(2.35rem,4.5vw,4.25rem) !important; line-height:1 !important; }
#hero .eyebrow { margin-bottom:10px; }
#hero p { margin:8px 0; font-size:1rem !important; }
#hero .hero-signature { margin-top:10px; }
#hero .hero-food-visual { right:4%; bottom:-10px; width:min(23vw,270px); height:min(20vw,205px); border-width:5px; }
#hero .hero-phone { right:clamp(20px,5vw,65px); bottom:7px; width:clamp(130px,14vw,175px); padding:7px; border-radius:22px; }
.phone-camera { aspect-ratio:4/3.6; }
.phone-result { margin-top:6px; padding:7px 9px; }
#main-tabs { margin-bottom:24px; }
#main-tabs [role="tablist"] { margin-bottom:16px; }
#workspace-row { align-items:start; margin-bottom:20px; gap:18px; }
#main-card, #result-card { min-width:0; padding:clamp(16px,2vw,24px); border-radius:22px !important; }
.card-heading, #main-card .card-heading, #result-card .card-heading { margin:4px 0 6px; font-size:clamp(1.35rem,1.9vw,1.8rem) !important; }
.card-description, #main-card .card-description, #result-card .card-description { margin:0 0 12px; font-size:.88rem; line-height:1.4; }
#main-card .image-container, #main-card [data-testid="image"] { height:250px !important; min-height:210px !important; border-radius:18px !important; }
#main-card #food-upload { min-height:0; }
#recognize-button { min-height:44px; margin-top:9px; }
#analysis-status .analysis-pending {
  display:inline-block; width:18px; height:18px; border:2px solid #edb9d0;
  border-top-color:#76559e; border-radius:50%; animation:analysis-spin .75s linear infinite;
}
@keyframes analysis-spin { to { transform:rotate(360deg); } }
@media (prefers-reduced-motion:reduce) { #analysis-status .analysis-pending { animation:none; } }
#analysis-status { margin:4px 0 8px; padding:9px 12px; border-radius:12px; background:#fffaf3; font-size:.85rem; }
#food-selection { margin:4px 0 8px; }
#result-card label { font-size:.84rem; }
#result-card input, #result-card [role="combobox"] { min-height:40px; }
#portion-mode { margin:0 0 7px; }
#gram-portion-controls { padding:0; }
#analysis-result { min-height:0; margin:10px 0; padding:13px 16px !important; border-radius:16px; }
#analysis-result h2 { margin:2px 0; font-size:1.2rem; }
#analysis-result h3 { margin:5px 0; font-size:1.05rem; }
#component-summary { position:static; margin:8px 0; padding:0; }
.component-total-card { display:grid; grid-template-columns:1fr auto; align-items:center; gap:2px 12px; padding:12px 15px; border:1px solid rgba(64,54,47,.08); border-radius:15px; background:linear-gradient(115deg,#fffaf4,#fff); box-shadow:0 5px 16px rgba(64,54,47,.06); }
.component-total-card span { color:#78695e; font-size:.85rem; }
.component-total-card strong { color:#bd7890; font-size:1.25rem; }
.component-total-card small { grid-column:1/-1; color:#96877b; font-size:.74rem; }
.component-list-heading { display:flex; align-items:baseline; justify-content:space-between; gap:8px; margin:8px 0 2px; color:var(--brown); }
.component-list-heading small { color:#817265; font-size:.73rem; }
#component-add-row { gap:8px; margin:5px 0 9px; align-items:end; }
#component-add-row > * { min-width:0; }
#component-add-food { min-width:220px; }
#component-add-row button, #component-editor button { min-height:42px; border-radius:12px; }
.component-preview { display:grid; grid-template-columns:1fr auto; align-items:center; gap:2px 10px; margin:3px 0 10px; padding:10px 13px; border:1px solid #f0e2e5; border-radius:13px; background:#fff9fa; }
.component-preview span:first-child { grid-column:1/-1; color:#927d81; font-size:.72rem; }
.component-preview b { color:#59443f; font-size:.9rem; }
.component-preview span:not(:first-child) { color:#817265; font-size:.82rem; }
.component-preview strong { grid-column:2; grid-row:2/4; color:#bd7890; font-size:1.05rem; }
.component-preview.is-empty { display:block; color:#96877b; font-size:.8rem; }
#analysis-save-row { align-items:end; gap:10px; margin-top:10px; padding:12px; border:1px solid rgba(210,160,175,.26); border-radius:16px; background:linear-gradient(110deg,#fff8f8,#fffdf9); }
#analysis-save-row button { min-height:44px; border-radius:12px; }
#clear-photo-button { min-height:42px; border-radius:12px; }
#analysis-save-status { margin:3px 0; color:#75685e; font-size:.85rem; }
#component-editor { gap:8px; align-items:end; margin-top:7px; padding:10px; border:1px solid rgba(207,158,174,.24); border-radius:15px; background:#fff9f7; }
#component-editor > * { min-width:0; }
#component-minus, #component-plus { min-width:42px; width:42px; padding:0; font-size:1.15rem; }
#component-remove { color:#a06472; }
#component-rows { margin:4px 0; }
#component-rows fieldset { display:grid; gap:6px; border:0; padding:0; }
#component-rows label { min-height:46px; margin:0; padding:9px 12px; border:1px solid #f0e5df; border-radius:13px; background:#fff; transition:transform .16s ease,border-color .16s ease,box-shadow .16s ease; }
#component-rows label:hover { transform:translateY(-1px); border-color:#e5c5d0; box-shadow:0 5px 13px rgba(98,67,72,.07); }
#component-rows label:has(input:checked) { border-color:#d99daf; background:#fff6f7; }
#component-status { margin:2px 0 0; font-size:.8rem; }
@media (max-width:760px) {
  #hero { min-height:280px !important; padding:24px 20px !important; }
  #hero h1 { font-size:clamp(2.25rem,10vw,3.2rem) !important; }
  #hero .hero-food-visual { width:43vw; height:37vw; bottom:-8px; }
  #hero .hero-phone { width:clamp(118px,35vw,150px); right:5%; bottom:2px; }
  #workspace-row { flex-direction:column; gap:12px; }
  #workspace-row > #main-card, #workspace-row > #result-card { width:100% !important; flex:1 1 auto !important; }
  #main-card .image-container, #main-card [data-testid="image"] { height:210px !important; min-height:180px !important; }
  #component-add-row { flex-wrap:wrap; }
  #component-add-row > * { flex:1 1 145px !important; }
  #component-add-food { min-width:0; }
  #component-editor { flex-wrap:wrap; }
  #component-editor > * { flex:1 1 105px !important; }
  #component-editor #component-minus, #component-editor #component-plus { flex:0 0 42px !important; }
  #component-editor #component-remove { flex:1 1 100% !important; }
  #analysis-save-row { flex-wrap:wrap; }
  #analysis-save-row > * { flex:1 1 190px !important; }
}
/* Unified lavender palette. Keep the existing camera, scan and reveal animations. */
:root { color-scheme:light; }
body, .gradio-container, .gradio-container main, .gradio-container .main,
.gradio-container .contain, .gradio-container > .wrap { background:#FFF9F1 !important; color:#40364B !important; }
#hero { background:
  linear-gradient(90deg,rgba(64,54,75,.76),rgba(64,54,75,.25) 58%,rgba(64,54,75,.03)),
  radial-gradient(circle at 78% 25%,#EDB9D0 0 12%,transparent 13%),
  linear-gradient(135deg,#76559E,#C8B3ED 58%,#EEE7FA) !important; }
#hero h1, #hero .eyebrow, #hero p { color:#FFFFFF !important; }
#main-card, #result-card, #tracking-section, .dash-card, .stats-card,
.tracking-summary-card, .stat-card, .meal-list-card, .today-meal-card { background:#FFFFFF !important; border-color:rgba(118,85,158,.18) !important; }
#main-card { background:linear-gradient(145deg,#FFFFFF,#EEE7FA) !important; }
#result-card { background:linear-gradient(145deg,#FFFFFF,#EEE7FA) !important; }
.card-heading, #main-card .card-heading, #result-card .card-heading,
.page-intro h2, .section-heading h2, .today-meal-heading h3 { color:#40364B !important; }
.card-description, .page-intro p, .tracking-progress-copy, .today-meal-card li { color:#5D5269 !important; }
.card-kicker, .eyebrow, .section-heading span { color:#76559E !important; }
button.primary, #main-card button.primary, #analysis-save-row button.primary,
#component-add-row button.primary { background:#76559E !important; color:#FFFFFF !important; }
button.primary:hover, #main-card button.primary:hover { background:#604382 !important; }
#main-card .image-container, #main-card [data-testid="image"] { border-color:#C8B3ED !important; background:#EEE7FA !important; }
#main-card .image-container:hover { border-color:#76559E !important; background:#FFFFFF !important; }
.site-nav a, #main-tabs [role="tab"] { color:#40364B !important; }
.site-nav a:hover { background:#76559E !important; color:#FFFFFF !important; }
#main-tabs [role="tablist"] { border-color:rgba(118,85,158,.2) !important; background:rgba(255,255,255,.94) !important; }
#main-tabs [role="tab"][aria-selected="true"] { color:#FFFFFF !important; background:#76559E !important; }
.meter span, .tracking-progress-copy .meter span, .stat-goal-track span, .distribution-track span { background:linear-gradient(90deg,#C8B3ED,#76559E) !important; }
.ring-track { stroke:#EEE7FA !important; }
.ring-progress { stroke:#76559E !important; }
.tracking-number-grid > div, .top-food-list li, .component-summary li { background:#EEE7FA !important; }
.tracking-number-grid small, .tracking-number-grid span, .tracking-progress-copy p,
.today-meal-card li small, .top-food-list li small { color:#675B73 !important; }
.today-meal-heading > b, .meal-list-heading > b, .today-meal-card li b,
.meal-list-card li b, .top-food-list li strong, .meal-distribution-row b { color:#76559E !important; }
.simple-bar-track { background:#EEE7FA !important; }
.simple-bar-track span, .bar-column span { background:linear-gradient(180deg,#C8B3ED,#76559E) !important; }
.meal-entry-form, .meal-delete-form, #analysis-status { background:#FFFFFF !important; border-color:rgba(118,85,158,.2) !important; }
.component-total-card, .component-preview, #analysis-save-row, #component-editor { background:linear-gradient(115deg,#FFFFFF,#EEE7FA) !important; border-color:rgba(118,85,158,.22) !important; }
.component-total-card strong, .component-total strong, .component-preview strong { color:#76559E !important; }
.component-preview b { color:#40364B !important; }
.component-empty { border-color:#C8B3ED !important; color:#675B73 !important; }
.phone-camera { background:linear-gradient(145deg,#EEE7FA,#FFF9F1 55%,#EDB9D0) !important; }
.phone-result { background:#FFFFFF !important; }
.phone-result strong { color:#76559E !important; }
#analysis-result { background:#FFFFFF !important; border-color:rgba(118,85,158,.18) !important; }
#food-upload:has(.generating)::after, #food-upload.generating::after, #analysis-result.generating::after { background:linear-gradient(90deg,transparent,#76559E,#C8B3ED,#76559E,transparent) !important; box-shadow:0 0 16px rgba(118,85,158,.45) !important; }
#food-upload:has(.generating)::before, #food-upload.generating::before { background:#FFFFFF !important; color:#76559E !important; }
@media (max-width:760px) {
  #workspace-row { flex-direction:column; }
  #workspace-row > #main-card, #workspace-row > #result-card { width:100% !important; }
}
/* Compact analysis workspace. */
#workspace-row { gap:14px; }
#workspace-row > :is(#main-card, #result-card) { gap:8px; padding:clamp(12px,1.5vw,20px); }
#workspace-row .card-heading { margin:0 0 4px; }
#workspace-row .card-description { margin:0; }
#workspace-row #food-upload :is(.image-container, [data-testid="image"]) {
  height:clamp(185px,19vw,230px) !important; min-height:0 !important; transform:none;
}
#workspace-row #food-upload { color:#453752; }
#workspace-row #food-upload [data-testid="upload-text"],
#workspace-row #food-upload [data-testid="upload-text"] :is(span,p,svg) { color:#514261 !important; }
#workspace-row :is(#food-upload, #result-card) [data-testid="block-info"] {
  color:#59476b !important; background:#f0e7f7 !important; border-color:#e3d6ed !important;
}
#workspace-row #analysis-photo-actions { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:8px; }
#workspace-row #analysis-photo-actions button { min-width:0; min-height:44px; margin:0; padding:6px 8px; border-radius:12px !important; }
#workspace-row button.secondary { color:#59476b; background:#f0e7f7; border-color:#d8c6e3; }
#workspace-row button.secondary:hover { background:#e8dcf1; }
#workspace-row #component-summary { margin:2px 0 0; }
#workspace-row .component-total-card { padding:10px 12px; background:linear-gradient(115deg,#fff8ee,#fff); }
#workspace-row .component-total-card small { display:none; }
#workspace-row :is(#analysis-status, #analysis-result) { margin:0; padding:6px 10px !important; color:#504260; }
#workspace-row #analysis-result :is(h2,h3,p) { margin:2px 0; line-height:1.35; }
#workspace-row :is(#analysis-status, #analysis-result, #component-status, #analysis-save-status):not(:has(p,h2,h3,.analysis-pending)),
#workspace-row #component-preview:has(.component-preview.is-placeholder),
#workspace-row #component-rows:not(:has(input[type="radio"])) { display:none; }
#workspace-row #result-card {
  --block-background-fill:#fff;
  --block-border-color:#e3d6ed;
  --block-info-text-color:#655575;
  --block-label-text-color:#655575;
  --block-title-text-color:#655575;
  --block-label-background-fill:#f5eefb;
  --input-background-fill:#fff;
  --input-border-color:#dfd1ea;
  --body-text-color:#40364b;
  --body-text-color-subdued:#675673;
}
#workspace-row #result-card :is(.block, .form) { min-width:0 !important; }
#workspace-row #result-card .form { background:#fcf9ff; border-color:#e3d6ed; }
#workspace-row #result-card .block.padded { padding:6px 8px; }
#workspace-row #result-card :is([data-testid="block-info"], .block-title) { color:#655575 !important; }
#workspace-row #result-card :is(input:not([type="radio"]), [role="combobox"]) { min-height:36px; }
#workspace-row #food-selection, #workspace-row #portion-mode { margin:0; }
#workspace-row #analysis-food-actions { gap:0; }
#workspace-row #analysis-food-actions:has(button:not(.hide)) #analysis-manual-hint { display:none; }
#workspace-row #analysis-food-actions p { margin:0; color:#655575; font-size:.84rem; }
#workspace-row #analysis-food-actions button { min-height:40px; }
#workspace-row #analysis-portion-row { display:grid; grid-template-columns:minmax(0,1fr) minmax(0,2fr); gap:6px; align-items:start; }
#workspace-row #gram-portion-controls > .form { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:6px; }
#workspace-row #analysis-portion-row > * { min-width:0 !important; }
#workspace-row #spoon-portion-controls { gap:2px; }
#workspace-row #spoon-portion-controls p { margin:0; }
#workspace-row #component-add-row { display:grid; grid-template-columns:minmax(0,1fr) auto; gap:6px; margin:0; }
#workspace-row #component-add-row > .form { display:grid; grid-template-columns:minmax(0,2fr) minmax(0,1fr); gap:6px; }
#workspace-row .component-preview { display:flex; flex-wrap:wrap; gap:4px 10px; margin:0; padding:6px 9px; }
#workspace-row #component-rows { margin:0; }
#workspace-row #component-rows fieldset { gap:4px; }
#workspace-row #component-rows label { min-height:36px; padding:5px 8px; border-radius:9px; }
#workspace-row #component-rows label:hover { transform:none; }
#workspace-row :is(#component-editor, #analysis-save-row) { gap:6px; margin:0; padding:6px; }
#workspace-row #analysis-save-row { display:grid; grid-template-columns:minmax(9.75rem,1fr) minmax(0,auto); }
#workspace-row #analysis-save-row button { min-width:0; margin-bottom:6px; white-space:normal; }
#workspace-row:has(#analysis-meal-type [aria-expanded="true"]) { position:relative; z-index:1; }
#analysis-save-row:has(#analysis-meal-type [aria-expanded="true"]) { position:relative; z-index:2; }
#analysis-save-row > .form:has(#analysis-meal-type),
#analysis-save-row #analysis-meal-type { overflow:visible !important; }
#analysis-meal-type .wrap:has(> .wrap-inner) { position:relative; overflow:visible; }
#analysis-meal-type .wrap-inner { padding:0; }
#analysis-meal-type .secondary-wrap { min-width:0; }
#workspace-row #analysis-save-row #analysis-meal-type input[role="combobox"] {
  box-sizing:border-box; width:100%; min-width:0; min-height:44px; margin:0;
  padding:0 16px 0 6px; cursor:pointer;
}
/* Keep the Gradio list attached to this field instead of using viewport coordinates. */
#analysis-meal-type .options {
  position:absolute; inset:100% 0 auto !important; width:100% !important; min-width:0;
  max-height:var(--meal-menu-space, none) !important; transform:none !important;
}
#analysis-meal-type .options[data-open-above] { inset:auto 0 100% !important; }
#analysis-meal-type [role="option"] {
  box-sizing:border-box; width:100% !important; white-space:nowrap; word-break:normal;
}
#analysis-meal-type [role="option"] .inner-item { pointer-events:none; }
@media (max-width:760px) {
  #workspace-row #analysis-portion-row { grid-template-columns:minmax(0,1fr); }
  #workspace-row #component-add-row { grid-template-columns:minmax(0,1fr); }
  #workspace-row #analysis-save-row button { padding:0 4px; line-height:1.05; font-size:.85rem; }
}
@media (max-width:360px) {
  #workspace-row #analysis-save-row { grid-template-columns:minmax(0,1fr); }
  #workspace-row #analysis-save-row button { margin-bottom:0; }
}
/* Calendar and selected-day summary */
.tracking-calendar-layout { display:grid; grid-template-columns:minmax(260px,.8fr) minmax(0,1.5fr); align-items:start; gap:18px; }
.tracking-calendar { padding:16px; border:1px solid #ead6df; border-radius:22px; background:#fffdf8; }
.tracking-calendar-heading { display:flex; align-items:center; justify-content:space-between; gap:8px; margin-bottom:10px; }
.tracking-calendar-heading h3, .tracking-selected-day .tracking-summary-card h3 { margin:0; color:var(--brown); }
.tracking-calendar-nav { display:flex; gap:5px; }
.tracking-calendar button { cursor:pointer; color:#453748; background:#fff8ee; border:1px solid #eee0e3; border-radius:10px; }
.tracking-calendar button:hover { background:#f7e6ee; }
.tracking-calendar button:focus-visible { outline:2px solid #76559e; outline-offset:2px; }
.tracking-calendar button:disabled { opacity:.4; cursor:default; }
.tracking-calendar-nav button { width:34px; height:34px; font-size:1.3rem; line-height:1; }
.tracking-calendar-grid { display:grid; grid-template-columns:repeat(7,minmax(0,1fr)); gap:4px; }
.tracking-calendar-grid abbr { color:#625367; font-size:.72rem; text-align:center; text-decoration:none; }
.tracking-calendar-grid button { position:relative; min-width:0; height:38px; padding:0 0 4px; }
.tracking-calendar-grid button[aria-current="date"] { border-color:#9f7490; }
.tracking-calendar-grid button[aria-pressed="true"] { background:#f6d5e4; border-color:#98617d; font-weight:700; }
.calendar-dot { position:absolute; bottom:4px; left:50%; width:6px; height:6px; transform:translateX(-50%); border-radius:50%; background:#e6b66f; }
.tracking-selected-day { display:grid; gap:12px; min-width:0; }
.tracking-selected-day .tracking-summary-card { display:grid; gap:12px; padding:clamp(12px,2vw,22px); }
.tracking-selected-day .tracking-number-grid { gap:6px; }
.tracking-selected-day .tracking-number-grid > div { grid-template-columns:1fr; padding:8px 10px; background:#fff3e3 !important; }
.tracking-selected-day .tracking-number-grid small { margin:0; letter-spacing:0; }
.tracking-selected-day .tracking-number-grid strong { font-size:clamp(1.15rem,2.5vw,1.85rem); }
.tracking-selected-day .tracking-progress-copy { width:100%; }
.tracking-selected-day .tracking-progress-copy .meter { margin:5px 0 0; }
.tracking-selected-day .meal-list-grid { gap:8px; }
.tracking-selected-day .meal-list-card { min-width:0; padding:12px; }
.tracking-selected-day .meal-list-card li { flex-wrap:wrap; gap:4px 8px; }
.tracking-empty { margin:0; color:#625367; }
@media (max-width:780px) {
  .tracking-calendar-layout { grid-template-columns:minmax(0,1fr); gap:12px; }
  .tracking-selected-day .meal-list-grid { grid-template-columns:repeat(2,minmax(0,1fr)); }
}
.water-card { padding:12px 14px; border:1px solid #ead5e0; border-radius:16px; background:#fff9f1; color:var(--brown); }
.water-row, .water-goal { display:flex; justify-content:space-between; align-items:center; gap:8px; flex-wrap:wrap; }
.water-row h4 { margin:0; }
.water-actions, .water-glasses { display:flex; align-items:center; gap:5px; }
.water-glass { width:13px; height:16px; border:1px solid #9d7193; border-radius:2px 2px 5px 5px; }
.water-glass.filled { background:linear-gradient(to top,#d9a9c1 75%,transparent 75%); }
.water-card button { min-width:32px; min-height:32px; padding:2px 8px; border:1px solid #e4c4d5; border-radius:8px; background:#fff; color:#704862; }
.water-card button:disabled { opacity:.5; }
.water-card progress { display:block; width:100%; height:8px; margin:6px 0; accent-color:#a26989; }
.water-goal { justify-content:flex-start; }
.water-goal input { width:5ch; border:1px solid #e4c4d5; border-radius:6px; background:#fff; color:var(--brown); }
#food-comparison { border-color:#ead5e0; }
.comparison-results { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:8px; }
.comparison-results > div { display:grid; gap:4px; border-radius:10px; padding:8px; background:#fff9f1; color:var(--brown); overflow-wrap:anywhere; }
#weekly-report-button { align-self:flex-start; width:fit-content; min-width:0; }

"""

APP_CSS += WEIGHT_CSS + ACHIEVEMENT_CSS + INSIGHTS_CSS + TRACKING_VIEWS_CSS + HISTORY_CSS

ANIMATION_HEAD = """
<script>
(() => {
  const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const revealObserver = 'IntersectionObserver' in window ? new IntersectionObserver((entries) => {
    entries.forEach((entry) => {
      if (!entry.isIntersecting) return;
      entry.target.classList.add('is-revealed');
      revealObserver.unobserve(entry.target);
    });
  }, {rootMargin: '0px 0px 45px 0px', threshold: 0.08}) : null;
  const scanReveal = () => {
    document.querySelectorAll('.reveal-on-scroll:not([data-reveal-seen])').forEach((node) => {
      node.dataset.revealSeen = 'true';
      if (reducedMotion || !revealObserver) node.classList.add('is-revealed');
      else revealObserver.observe(node);
    });
    document.querySelectorAll('[data-count]:not([data-count-seen])').forEach((node) => {
      node.dataset.countSeen = 'true';
      const target = Number(node.dataset.count);
      if (!Number.isFinite(target) || reducedMotion) { node.textContent = new Intl.NumberFormat('tr-TR').format(target || 0); return; }
      const start = performance.now();
      const tick = (now) => {
        const progress = Math.min((now - start) / 650, 1);
        node.textContent = new Intl.NumberFormat('tr-TR').format(Math.round(target * (1 - Math.pow(1 - progress, 3))));
        if (progress < 1) requestAnimationFrame(tick);
      };
      requestAnimationFrame(tick);
    });
  };
  const startHeroFoodCarousel = () => {
    const image = document.getElementById('phone-demo-food');
    const card = document.getElementById('phone-demo-result');
    const name = document.getElementById('phone-demo-food-name');
    const calories = document.getElementById('phone-demo-calories');
    if (!image || !card || !name || !calories || reducedMotion || image.dataset.carouselStarted) return;
    image.dataset.carouselStarted = 'true';
    image.parentElement.classList.add('is-capturing');
    const examples = [
      {name:'Baklava', portion:'1 porsiyon', kcal:430, alt:'baklava fotoğrafı', src:'https://b.zmtcdn.com/data/pictures/chains/6/21982756/17503359479be2c7b6-9905-4adb-bcd3-5ca50813e6d8.JPG'},
      {name:'Adana kebap', portion:'1 porsiyon', kcal:450, alt:'Adana kebap fotoğrafı', src:'https://www.agalokantasi.com.tr/site_document/urun_img/XDOINXLD0_resim_1_8_2023_19_b.jpg'},
      {name:'Mantı', portion:'1 porsiyon', kcal:320, alt:'mantı fotoğrafı', src:'https://dynamic-media-cdn.tripadvisor.com/media/photo-o/28/a4/d3/91/caption.jpg?h=1200&s=1&w=1200'},
      {name:'İskender', portion:'1 porsiyon', kcal:550, alt:'İskender fotoğrafı', src:'https://cdn.yemek.com/uploads/2015/05/iskender-yeni.jpg'},
      {name:'Yaprak sarma', portion:'1 porsiyon', kcal:280, alt:'yaprak sarma fotoğrafı', src:'https://essenrezept.de/wp-content/uploads/2020/12/Yaprak-Sarma-Tarifi-1.jpg'},
      {name:'Mercimek çorbası', portion:'1 kase', kcal:170, alt:'mercimek çorbası fotoğrafı', src:'https://imgrosetta.yemek.com/file/8728/8728-1250x833.jpg'}
    ];
    let index = 0;
    image.addEventListener('error', () => image.classList.add('image-failed'));
    window.setInterval(() => {
      index = (index + 1) % examples.length;
      const example = examples[index];
      image.parentElement.classList.remove('is-capturing');
      image.classList.add('is-switching');
      card.classList.add('is-switching');
      window.setTimeout(() => {
        image.alt = example.alt;
        image.classList.remove('image-failed');
        image.src = example.src;
        name.textContent = example.name;
        calories.textContent = example.portion + ' · ' + example.kcal + ' kcal';
        image.classList.remove('is-switching');
        card.classList.remove('is-switching', 'is-entering');
        void card.offsetWidth;
        image.parentElement.classList.add('is-capturing');
        card.classList.add('is-entering');
      }, 320);
    }, 5000);
  };
  const boot = () => {
    document.body.classList.add('motion-enabled');
    scanReveal();
    startHeroFoodCarousel();
    const placeMealMenu = () => {
      const field = document.querySelector('#analysis-meal-type');
      if (!field?.contains(document.activeElement)) return;
      const input = field.querySelector('input[role="combobox"]');
      const list = field.querySelector('[role="listbox"]');
      if (!list || input?.getAttribute('aria-expanded') !== 'true') return;
      const anchor = input.closest('.wrap').getBoundingClientRect();
      const viewportTop = window.visualViewport?.offsetTop ?? 0;
      const viewportHeight = window.visualViewport?.height ?? window.innerHeight;
      const below = viewportTop + viewportHeight - anchor.bottom;
      const above = anchor.top - viewportTop;
      const openAbove = below < list.scrollHeight && above > below;
      const menu = list.parentElement;
      menu.toggleAttribute('data-open-above', openAbove);
      menu.style.setProperty('--meal-menu-space', Math.max(0, openAbove ? above : below) + 'px');
    };
    document.addEventListener('focusin', (event) => {
      if (event.target.closest('#analysis-meal-type [role="combobox"]')) {
        requestAnimationFrame(placeMealMenu);
      }
    });
    const mealNavigationKeys = ['ArrowUp', 'ArrowDown', 'Home', 'End', 'Enter', 'Escape'];
    document.addEventListener('keydown', (event) => {
      if (!event.target.closest('#analysis-meal-type [role="combobox"]')) return;
      // Gradio runs its search handler for other keys even on a read-only combobox.
      if (!mealNavigationKeys.includes(event.key)) {
        event.stopPropagation();
        return;
      }
      requestAnimationFrame(placeMealMenu);
    }, {capture:true});
    window.addEventListener('scroll', placeMealMenu, {capture:true, passive:true});
    window.addEventListener('resize', placeMealMenu);
    new MutationObserver(() => {
      scanReveal();
      startHeroFoodCarousel();
    }).observe(document.body, {childList:true,subtree:true});
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot, {once:true});
  else boot();
})();
</script>
"""

APP_THEME = None
if hasattr(gr, "themes"):
    APP_THEME = gr.themes.Soft().set(
        body_background_fill="#FFF9F1",
        body_background_fill_dark="#FFF9F1",
        body_text_color="#40364B",
        body_text_color_dark="#40364B",
        background_fill_primary="#FFF9F1",
        background_fill_primary_dark="#FFF9F1",
        background_fill_secondary="#FFFFFF",
        background_fill_secondary_dark="#FFFFFF",
        block_background_fill="#FFFFFF",
        block_background_fill_dark="#FFFFFF",
        panel_background_fill="#FFFFFF",
        panel_background_fill_dark="#FFFFFF",
        input_background_fill="#FFFFFF",
        input_background_fill_dark="#FFFFFF",
    )


def get_model_status() -> str:
    """Arayüzde gösterilecek, gerçek model dosyası durumunu döndürür."""
    if is_model_available() and is_inference_available():
        return "Fotoğraf yüklendiğinde yemek otomatik olarak analiz edilir."
    return "Fotoğraf analizi şu anda tamamlanamıyor. Yemeğini aşağıdaki listeden seçebilirsin."


def get_food_label(food_name: str) -> str:
    """Yüklenen ayrıntılı yemek kaydındaki Türkçe görünen adı döndürür."""
    if not isinstance(food_name, str) or not food_name.strip():
        return "Yemek bilgisi eksik"
    try:
        record = get_food_record(food_name)
    except (ValueError, OSError, TypeError):
        LOGGER.exception("Could not read display data for food %r", food_name)
        record = {}
    return record.get("yemek_adi") or food_name.replace("-", " ").replace("_", " ").title()


def get_food_choices(class_names: list[str]) -> list[tuple[str, str]]:
    """Sınıf ve kalori verilerinde karşılığı olan yemekleri etiketleriyle döndürür."""
    choices = []
    for food_name in class_names:
        try:
            get_kcal_value(food_name)
        except (ValueError, KeyError, TypeError):
            continue
        choices.append((get_food_label(food_name), food_name))
    return choices


def recognize_uploaded_food(
    image_path: str | Path | None,
    class_names: list[str],
    *,
    include_food: bool = False,
    include_prediction: bool = False,
    include_candidates: bool = False,
):
    """Görseli tanır; isteğe bağlı olarak eşleşen yemek anahtarını da döndürür."""
    def result(food, message, prediction=None, candidates=None):
        if include_prediction:
            values = (food, message, prediction)
            return values + (candidates or [],) if include_candidates else values
        return (food, message) if include_food else message

    selected_food = None
    if not image_path:
        message = "⚠️ Lütfen önce JPG, JPEG veya PNG formatında bir yemek fotoğrafı yükleyin."
        return result(selected_food, message)
    if not is_model_available():
        LOGGER.error("Photo analysis unavailable because model file is missing: %s", PROJECT_ROOT / "models" / "best.pt")
        message = get_model_status()
        return result(selected_food, message)
    if not is_inference_available():
        LOGGER.error("Photo analysis runtime is unavailable: %s", inference_diagnostics())
        message = get_model_status()
        return result(selected_food, message)

    try:
        prediction = predict_food(
            image_path, class_names=class_names, include_all_detections=True,
            include_top_candidates=include_candidates,
        )
    except PredictionError as exc:
        LOGGER.exception("Food image analysis failed", exc_info=exc)
        message = "Yemek analizi şu anda tamamlanamadı. Fotoğrafı tekrar deneyebilir veya yemeği kendin seçebilirsin."
        return result(selected_food, message)

    predictions = prediction if isinstance(prediction, (list, tuple)) else [prediction]
    predictions = [item for item in predictions if getattr(item, "food_name", None)]
    if not predictions:
        return result(selected_food, "Fotoğrafta tanınabilir bir yemek bulunamadı. Yemeğini listeden seçebilirsin.")
    prediction = predictions[0]
    selected_food = prediction.food_name
    food_name = get_food_label(prediction.food_name)
    try:
        calories = calculate_total_calories(prediction.food_name, 100)
    except (ValueError, KeyError, TypeError):
        LOGGER.exception("Calories unavailable for predicted food %s", prediction.food_name)
        message = "Yemek tanındı ancak kalori bilgisi şu anda gösterilemiyor. Başka bir yemek seçebilirsin."
        return result(selected_food, message)
    message = (
        f"## {food_name}\n\n"
        f"### Yaklaşık {format_calories(calories)} / 100 g\n\n"
        "Kalori değeri tarif ve pişirme yöntemine göre değişebilir."
    )
    if len(predictions) > 1 and not include_candidates:
        message += f"\n\nFotoğrafta {len(predictions)} yemek tespit edildi; her birinin gramajını aşağıdan düzenleyebilirsin."
    if include_candidates:
        return result(selected_food, message, prediction, predictions[:5])
    return result(selected_food, message, predictions if len(predictions) > 1 else prediction)


def calculate_calories_for_selection(food_name: str, grams: float | None):
    """Manuel veya YOLO ile seçilmiş yemek için mevcut kalori modülünü kullanır."""
    try:
        if grams is None:
            raise ValueError("Gramaj girilmelidir.")
        kcal_per_100g = get_kcal_value(food_name)
        total = calculate_total_calories(food_name, grams)
        per_100g_text = f"100 g başına: {kcal_per_100g:.1f} kcal"
        notice = "Kalori değerleri yaklaşık olup tarif ve pişirme yöntemine göre değişebilir."
        return format_calories(total), per_100g_text, notice
    except (ValueError, KeyError, TypeError, OSError) as exc:
        LOGGER.exception("Could not calculate selected food calories", exc_info=exc)
        return "-", "100 g başına: -", "Kalori hesaplanamadı. Yemek ve gramaj bilgisini kontrol et."


def calculate_selected_food_calories(
    food_name: str | None,
    grams: float | None,
    portion_mode: str = "Gram",
    tablespoons: int | float | None = 1,
    bowl_grams: float | None = 200,
) -> str:
    """Seçilen porsiyon ölçüsünü mevcut kalori fonksiyonlarına gram olarak aktarır."""
    if not food_name:
        return "⚠️ Önce bir yemek fotoğrafını analiz edin."
    if portion_mode == "Yemek kaşığı":
        try:
            spoon_count = int(tablespoons)
        except (TypeError, ValueError):
            return "⚠️ Lütfen 1 ile 5 arasında yemek kaşığı seçin."
        if spoon_count not in range(1, 6):
            return "⚠️ Lütfen 1 ile 5 arasında yemek kaşığı seçin."
        grams = spoon_count * 15
        portion_label = f"Porsiyon: {spoon_count} yemek kaşığı (yaklaşık {grams} g)"
    elif portion_mode == "Kase":
        try:
            grams = float(bowl_grams)
        except (TypeError, ValueError):
            return "⚠️ Lütfen kase porsiyonunun gramajını girin."
        if not 0 < grams < float("inf"):
            return "⚠️ Kase gramajı sıfırdan büyük ve geçerli bir sayı olmalıdır."
        portion_label = f"Porsiyon: 1 kase (yaklaşık {grams:g} g)"
    else:
        portion_label = (f"Porsiyon: 1 tabak (yaklaşık {float(grams):g} g)" if portion_mode == "Tabak"
                         else f"Porsiyon: {float(grams):g} g") if grams is not None else "Porsiyon: -"
    total, per_100g, notice = calculate_calories_for_selection(food_name, grams)
    if total == "-":
        return notice
    return (
        f"## {get_food_label(food_name)}\n\n"
        f"### Yaklaşık {total}\n\n"
        f"{portion_label}\n\n"
        f"{per_100g}\n\n{notice}"
    )


def update_portion_mode(portion_mode: str):
    """Seçilen ölçüye ait girişleri gösterip diğer ölçüyü gizler."""
    use_spoons = portion_mode == "Yemek kaşığı"
    use_bowl = portion_mode == "Kase"
    return (
        gr.update(visible=portion_mode in ("Gram", "Tabak")),
        gr.update(visible=use_spoons),
        gr.update(visible=use_bowl),
    )


def describe_spoon_grams(tablespoons: int | float | None) -> str:
    """Seçili yemek kaşığı miktarının yaklaşık gram karşılığını gösterir."""
    try:
        spoon_count = int(tablespoons)
    except (TypeError, ValueError):
        return "Yaklaşık gram karşılığı gösterilemiyor."
    if spoon_count not in range(1, 6):
        return "1 yemek kaşığı yaklaşık 15 g kabul edilir."
    return f"Yaklaşık {spoon_count * 15} g · 1 yemek kaşığı yaklaşık 15 g kabul edilir."


def gram_choices(food=None):
    return [("100 g", 100), ("150 g", 150), ("200 g", 200), ("250 g", 250), *size_choices(food), ("Özel gramaj", -1)]


def sync_grams_from_preset(preset_grams: int | None, current_grams: float | None):
    """Hazır porsiyon seçimini gramaj alanına aktarır; özel seçimi olduğu gibi bırakır."""
    if preset_grams in (None, -1):
        return current_grams
    return preset_grams


def sync_preset_from_grams(grams: float | None):
    """Elle girilen gramaja uyan hazır porsiyonu, yoksa Özel seçeneğini işaretler."""
    if grams is None:
        return gr.update()
    try:
        grams_value = float(grams)
    except (TypeError, ValueError):
        return gr.update()
    if not grams_value.is_integer():
        return gr.update(value=-1)
    return gr.update(value=int(grams_value) if int(grams_value) in (100, 150, 200, 250) else -1)


def recognize_uploaded_food_for_ui(image_path: str | Path | None, class_names: list[str]):
    """Tahmin edilen yemeği hesaplama için saklar ve başarısız analizde eski seçimi temizler."""
    food_name, message = recognize_uploaded_food(image_path, class_names, include_food=True)
    food_update = gr.update(value=food_name)
    return food_update, message


def recognize_food_flow(
    image_path: str | Path | None,
    grams: float | None,
    portion_mode: str,
    tablespoons: int | float | None,
    bowl_grams: float | None,
    class_names: list[str],
    *,
    include_prediction: bool = False,
):
    """Fotoğrafı otomatik tanır; model yoksa manuel seçimi açık bırakır."""
    if not image_path:
        result = (
            gr.update(value=None, visible=True),
            "Fotoğraf seçildiğinde analiz otomatik başlar. Tanıma olmazsa yemeğini listeden seçebilirsin.",
            gr.update(visible=False),
            gr.update(visible=True),
            gr.update(visible=False),
            "Fotoğraf yükle veya yemeğini listeden seç.",
        )
        if include_prediction:
            result += (None,)
        return result
    recognition = recognize_uploaded_food(
        image_path, class_names, include_food=True, include_prediction=include_prediction,
        include_candidates=include_prediction,
    )
    food_name, message = recognition[:2]
    prediction = recognition[2] if include_prediction else None
    if food_name:
        calorie_result = calculate_selected_food_calories(
            food_name, grams, portion_mode, tablespoons, bowl_grams
        )
        result = (
            gr.update(value=food_name, visible=True),
            "Yemek tanındı. Gramajı değiştirdiğinde kalori otomatik güncellenir.",
            gr.update(visible=False),
            gr.update(visible=False),
            gr.update(visible=True),
            calorie_result,
        )
        if include_prediction:
            result += (prediction,)
        return result
    result = (
        gr.update(value=None, visible=True),
        message,
        gr.update(visible=False),
        gr.update(visible=True),
        gr.update(visible=True),
        "Yemeğini aşağıdaki listeden seçerek devam edebilirsin.",
    )
    if include_prediction:
        result += (None,)
    return result


def reveal_food_selector():
    return gr.update(visible=True), gr.update(visible=False)


def select_manual_food(food_name, grams, portion_mode, tablespoons, bowl_grams):
    if not food_name:
        return "Listeden bir yemek seç.", gr.update(visible=True), gr.update(visible=False)
    result = calculate_selected_food_calories(food_name, grams, portion_mode, tablespoons, bowl_grams)
    if result.startswith("❌") or result.startswith("⚠️"):
        return result, gr.update(visible=True), gr.update(visible=False)
    return result, gr.update(visible=False), gr.update(visible=True)


def refresh_analysis_calories(food_name, grams, portion_mode, tablespoons, bowl_grams):
    if not food_name:
        return "Fotoğrafı analiz et veya yemeğini listeden seç."
    return calculate_selected_food_calories(food_name, grams, portion_mode, tablespoons, bowl_grams)


def refresh_analysis_components(food_name, grams, portion_mode, tablespoons, bowl_grams, components, primary_food):
    """Keep the selected dish row and its calories in sync with portion controls."""
    result = refresh_analysis_calories(food_name, grams, portion_mode, tablespoons, bowl_grams)
    items = _normalized_components(components)
    selected_food = food_name or primary_food
    if selected_food and not result.startswith(("⚠️", "❌")):
        try:
            selected_grams = _portion_grams(grams, portion_mode, tablespoons, bowl_grams)
            items = [
                {**item, "grams": selected_grams} if item["food_name"] == selected_food else item
                for item in items
            ]
            items = _normalized_components(items)
        except (ValueError, KeyError, TypeError, OverflowError):
            pass
    return result, items, render_component_summary(items)


def refresh_analysis_editor(food_name, grams, portion_mode, tablespoons, bowl_grams, components, primary_food):
    result, items, _summary = refresh_analysis_components(
        food_name, grams, portion_mode, tablespoons, bowl_grams, components, primary_food,
    )
    editor = _component_editor_view(items, food_name or primary_food)
    return result, items, *editor[1:]


def sync_preset_and_calculate(preset_grams, current_grams, food_name, portion_mode, tablespoons, bowl_grams):
    grams = sync_grams_from_preset(preset_grams, current_grams)
    return grams, refresh_analysis_calories(food_name, grams, portion_mode, tablespoons, bowl_grams)


def create_demo() -> gr.Blocks:
    """Gradio içinde analiz, takip, öğün ve istatistik sayfalarını kurar."""
    class_names = load_class_names()
    food_choices = get_food_choices(class_names)
    component_choices = [(get_food_label(food), food) for _label, food in food_choices]

    food_labels = {food: label for label, food in food_choices}

    def open_history_editor(selected_date, browser_id, request: gr.Request, event: gr.EventData):
        payload = event._data or {}
        action = payload.get("action")
        if action not in ("edit", "repeat"):
            return gr.skip(), gr.skip()
        owner, day = _user_key(request, browser_id), _normalize_meal_date(selected_date)
        try:
            with _tracking_connection() as connection:
                rows = find_meal(connection, owner, day, int(payload["id"]))
            draft = make_draft(action, owner, day, rows)
            return render_editor(draft, food_choices, MEAL_TYPES), draft
        except (ValueError, KeyError, TypeError, OSError):
            return "", None

    def finish_history_editor(draft, selected_date, browser_id, calendar_state, request: gr.Request, event: gr.EventData):
        payload = event._data or {}
        owner, day = _user_key(request, browser_id), _normalize_meal_date(selected_date)
        if not draft or payload.get("token") != draft["token"] or draft["owner"] != owner:
            return (gr.skip(),) * 7
        if payload.get("action") == "cancel":
            return "", None, *((gr.skip(),) * 5)
        if payload.get("action") != "save":
            return (gr.skip(),) * 7
        items, kind = payload.get("items"), payload.get("meal_type")
        try:
            if day != draft["day"] or kind not in MEAL_TYPES:
                raise ValueError("Geçerli bir tarih ve öğün türü seç.")
            with _tracking_connection() as connection:
                if draft["action"] == "edit":
                    save_edit(connection, draft, items, kind, food_labels)
                    status = "Öğün kaydı güncellendi."
                else:
                    saved = save_repeat(connection, draft, items, kind, food_labels,
                                        datetime.now(ISTANBUL).isoformat(timespec="seconds"))
                    status = "Öğün bugüne kaydedildi." if saved else "Bu öğün zaten kaydedildi."
                _award_after_tracking_change(connection, owner)
        except (ValueError, KeyError, TypeError, OSError, sqlite3.Error):
            message = "Öğün kaydedilemedi. Yemek ve gramaj bilgilerini kontrol et veya düzenlemeyi yeniden aç."
            return render_editor(draft, food_choices, MEAL_TYPES, message, items, kind), draft, *((gr.skip(),) * 5)
        meals, choices = refresh_meal_log(day, request, owner)
        return (
            "", None, status, meals, choices,
            render_dashboard_for_browser(owner, request, calendar_state),
            render_statistics_for_browser(owner, request),
        )

    def delete_history_meal(meal_id, selected_date, browser_id, calendar_state, request: gr.Request):
        owner, day = _user_key(request, browser_id), _normalize_meal_date(selected_date)
        if meal_id is None:
            return "Silmek için önce bir öğün kaydı seçin.", *((gr.skip(),) * 6)
        try:
            with _tracking_connection() as connection:
                snapshot = delete_with_undo(connection, owner, day, int(meal_id), monotonic)
        except (ValueError, TypeError, sqlite3.Error):
            return "Bu öğün kaydı silinemedi.", *((gr.skip(),) * 6)
        meals, choices = refresh_meal_log(day, request, owner)
        return (
            "", render_undo(snapshot), snapshot, meals, choices,
            render_dashboard_for_browser(owner, request, calendar_state),
            render_statistics_for_browser(owner, request),
        )

    def undo_history_meal(snapshot, selected_date, browser_id, calendar_state, request: gr.Request, event: gr.EventData):
        owner = _user_key(request, browser_id)
        payload = event._data or {}
        if not snapshot or snapshot["owner"] != owner or payload.get("token") != snapshot["token"]:
            return (gr.skip(),) * 7
        try:
            with _tracking_connection() as connection:
                restored = restore_deleted(connection, snapshot, monotonic, datetime.now(ISTANBUL).isoformat())
        except sqlite3.Error:
            LOGGER.exception("Could not restore deleted meal")
            return "Öğün geri getirilemedi.", render_undo(snapshot), snapshot, *((gr.skip(),) * 4)
        if not restored:
            return "Geri alma süresi doldu veya öğün zaten geri getirildi.", "", None, *((gr.skip(),) * 4)
        meals, choices = refresh_meal_log(selected_date, request, owner)
        return (
            "Öğün geri getirildi.", "", None, meals, choices,
            render_dashboard_for_browser(owner, request, calendar_state),
            render_statistics_for_browser(owner, request),
        )

    def compare_foods(first, second, grams):
        if first not in food_labels or second not in food_labels or not 1 <= _safe_number(grams) <= 5000:
            return '<p class="tracking-empty">İki yemek ve 1–5000 g arasında bir gramaj seç.</p>'
        left, right = (calculate_total_calories(food, grams) for food in (first, second))
        results = "".join(
            f'<div><strong>{escape(food_labels[food])}</strong><span>{format_calories(kcal)}</span></div>'
            for food, kcal in ((first, left), (second, right))
        )
        return (f'<div class="comparison-results">{results}</div>'
                f'<p>Kalori farkı · <strong>{format_calories(abs(left - right))}</strong></p>')

    def recognize_uploaded_meal(image, grams, mode, spoons, bowl):
        # Decode inside the callback so an unreadable file clears the pending view.
        if isinstance(image, dict):
            try:
                image = image_input.preprocess(image_input.data_model.model_validate(image))
            except (OSError, ValueError):
                return _reset_analysis_outputs(
                    "Fotoğraf okunamadı. Geçerli bir JPG, JPEG veya PNG fotoğrafı yükle.",
                    "Yeni bir fotoğraf yükle veya yemeğini listeden seç.",
                )
        return _recognize_meal_flow(image, grams, mode, spoons, bowl, class_names)

    with gr.Blocks(title="İyi Hisset · Türk Mutfağında Dengeli Yaşam", fill_width=True) as demo:
        gr.HTML(
            '<header id="hero" class="cinematic-hero">'
            '<div class="hero-copy"><span class="eyebrow">SOFRADAN GELEN LEZZETLER</span>'
            '<h1>LEZZETİNİ TANI,<br>KALORİNİ KEŞFET</h1>'
            '<p>Türk mutfağının zenginliğini keşfet. Porsiyonunu takip et, dengeni bul.</p>'
            '<span class="hero-signature">İyi Hisset · Beslenme yolculuğun</span></div>'
            '<div class="hero-food-visual"><img loading="eager" fetchpriority="high" '
            'src="https://images.unsplash.com/photo-1547592180-85f173990554?auto=format&fit=crop&w=1000&q=80" '
            'alt="Taze ve renkli bir yemek tabağı" onerror="this.style.opacity=0">'
            '<div class="hero-phone" aria-label="Türk yemekleri">'
            '<div class="phone-camera"><img id="phone-demo-food" class="phone-demo-photo" '
            'src="https://b.zmtcdn.com/data/pictures/chains/6/21982756/17503359479be2c7b6-9905-4adb-bcd3-5ca50813e6d8.JPG" '
            'alt="baklava fotoğrafı" loading="eager"><span></span></div><div class="phone-scan-line"></div>'
            '<div class="phone-result" id="phone-demo-result" aria-live="off">'
            '<b id="phone-demo-food-name">Baklava</b>'
            '<strong id="phone-demo-calories">1 porsiyon · 430 kcal</strong></div>'
            '</div></div></header>'
        )

        with gr.Tabs(elem_id="main-tabs"):
            with gr.Tab("Yemek analizi", id="analysis-page"):
                with gr.Row(elem_id="workspace-row"):
                    with gr.Column(scale=4, elem_id="main-card"):
                        gr.HTML(
                            '<h2 class="card-heading">Sofrandan bir kare</h2>'
                            '<p class="card-description">Fotoğraf yüklediğinde yemek otomatik seçilir.</p>'
                        )
                        image_input = gr.Image(
                            label="Yemek fotoğrafı", type="filepath", sources=["upload"],
                            height=230, elem_id="food-upload",
                        )
                        with gr.Row(elem_id="analysis-photo-actions"):
                            recognize_button = gr.Button(
                                "Fotoğrafı analiz et", variant="primary", elem_id="recognize-button",
                                visible=True,
                            )
                            clear_photo_button = gr.Button(
                                "Fotoğrafı temizle", variant="secondary", elem_id="clear-photo-button",
                                visible=True,
                            )
                        component_summary = gr.HTML(
                            render_component_total([]), elem_id="component-summary",
                        )
                        analysis_status = gr.Markdown(elem_id="analysis-status")
                        analysis_result = gr.Markdown(elem_id="analysis-result")
                    with gr.Column(scale=6, elem_id="result-card"):
                        gr.HTML('<h2 class="card-heading">Yemek ve porsiyon</h2>')
                        food_selection = gr.Dropdown(
                            choices=food_choices, label="Yemek", value=None,
                            allow_custom_value=True, elem_id="food-selection",
                            visible=True,
                        )
                        with gr.Row(elem_id="analysis-food-actions"):
                            change_food_button = gr.Button("Yemeği değiştir", variant="secondary", visible=False)
                            manual_hint = gr.Markdown("Fotoğrafsız da yemek seçebilirsin.", visible=True, elem_id="analysis-manual-hint")
                        with gr.Row(elem_id="analysis-portion-row"):
                            portion_mode = gr.Dropdown(
                                ["Gram", "Tabak", "Yemek kaşığı", "Kase"],
                                value="Gram", label="Porsiyon ölçüsü", elem_id="portion-mode",
                            )
                            with gr.Row(elem_id="gram-portion-controls") as gram_controls:
                                portion_grams = gr.Number(
                                    value=100, label="Gramaj (g)", minimum=1, maximum=5000,
                                    elem_id="portion-grams",
                                )
                                portion_preset = gr.Dropdown(
                                    choices=gram_choices(), value=100, label="Hızlı gramaj",
                                    elem_id="analysis-quick-grams",
                                )
                            with gr.Column(elem_id="spoon-portion-controls", visible=False) as spoon_controls:
                                tablespoon_count = gr.Dropdown(choices=[1, 2, 3, 4, 5], value=1, label="Yemek kaşığı")
                                spoon_approximation = gr.Markdown("Yaklaşık 15 g · 1 yemek kaşığı")
                            with gr.Column(elem_id="bowl-portion-controls", visible=False) as bowl_controls:
                                bowl_grams = gr.Number(value=200, label="Kase gramajı (g)", minimum=1, maximum=5000)
                        with gr.Row(elem_classes=["component-editor"], elem_id="component-add-row"):
                            component_add_food = gr.Dropdown(
                                choices=component_choices, label="Eklenecek yemek", value=None,
                                allow_custom_value=False, filterable=True, num_choices_shown=None,
                                interactive=True, elem_id="component-add-food", scale=2,
                            )
                            component_add_grams = gr.Number(value=100, label="Gramaj (g)", minimum=1, maximum=5000, precision=0, scale=1)
                            add_component_button = gr.Button("Yemek ekle", variant="secondary", scale=1)
                        component_preview = gr.HTML(render_component_preview(None, 100), elem_id="component-preview")
                        component_food = gr.Radio(
                            choices=[], label="Yemek listesi", value=None, elem_id="component-rows",
                            interactive=True,
                        )
                        with gr.Row(elem_classes=["component-editor"], elem_id="component-editor", visible=False) as component_editor:
                            component_new_food = gr.Dropdown(
                                choices=component_choices, label="Yemek adı", value=None,
                                allow_custom_value=False, scale=3,
                            )
                            component_minus_button = gr.Button("−", variant="secondary", elem_id="component-minus", scale=0)
                            component_grams = gr.Number(value=100, label="Gramaj (g)", minimum=1, maximum=5000, precision=0, scale=2)
                            component_plus_button = gr.Button("+", variant="secondary", elem_id="component-plus", scale=0)
                            remove_component_button = gr.Button("🗑️ Sil", variant="secondary", elem_id="component-remove", scale=1)
                        component_status = gr.Markdown(elem_id="component-status")
                        with gr.Row(elem_id="analysis-save-row"):
                            analysis_meal_type = gr.Dropdown(
                                list(MEAL_TYPES), value="Öğle yemeği", label="Öğün",
                                filterable=False, elem_id="analysis-meal-type",
                            )
                            save_analyzed_meal_button = gr.Button("Günlük öğünlere kaydet", variant="primary", elem_id="save-analyzed-meal")
                        analysis_save_status = gr.Markdown(elem_id="analysis-save-status")

                with gr.Accordion("Yemek Karşılaştır", open=False, elem_id="food-comparison"):
                    with gr.Row():
                        comparison_first = gr.Dropdown(food_choices, label="Birinci yemek")
                        comparison_second = gr.Dropdown(food_choices, label="İkinci yemek")
                        comparison_grams = gr.Number(value=100, label="Gramaj (g)", minimum=1, maximum=5000)
                    comparison_result = gr.HTML(elem_id="comparison-result")

            with gr.Tab("Kalori takibim", id="tracking-page") as tracking_tab:
                gr.HTML(
                    '<div class="page-intro reveal-on-scroll"><span class="eyebrow">GÜNLÜK DENGE</span>'
                    '<h2>Kalori takibim</h2><p>Günlük hedefini, tüketimini ve kalan miktarı tek bakışta gör.</p></div>'
                )
                tracking_owner_state = gr.State(LOCAL_TRACKING_OWNER)
                with gr.Row(elem_classes=["goal-settings"]):
                    daily_goal_input = gr.Number(
                        value=DAILY_CALORIE_GOAL, label="Günlük kalori hedefin (kcal)",
                        minimum=500, maximum=10000, precision=0,
                    )
                    save_goal_button = gr.Button("Hedefi kaydet", variant="secondary")
                    goal_status = gr.Markdown()
                calendar_state = gr.State(None)
                dashboard = gr.HTML(
                    elem_id="dashboard-view",
                    js_on_load="""
                    element.addEventListener("click", (event) => {
                        const water = event.target.closest("[data-water-action]");
                        if (water && !water.disabled) {
                            trigger("click", {
                                action: water.dataset.waterAction,
                                date: water.closest("[data-water-day]").dataset.waterDay,
                            });
                            return;
                        }
                        const control = event.target.closest("[data-calendar-day], [data-calendar-month]");
                        if (!control || control.disabled) return;
                        const {calendarDay, calendarMonth} = control.dataset;
                        trigger("click", {
                            action: calendarDay ? "day" : "month",
                            date: calendarDay || calendarMonth,
                        });
                    });
                    element.addEventListener("submit", (event) => {
                        if (!event.target.matches(".water-goal")) return;
                        event.preventDefault();
                        trigger("click", {
                            action: "goal", value: event.target.querySelector("input").value,
                        });
                    });
                    """,
                )

                streak_panel = gr.HTML(elem_id="meal-streak")

                with gr.Accordion("Başarılarım", open=False, elem_id="achievements") as achievement_section:
                    achievement_panel = gr.HTML(elem_id="achievement-panel")

            with gr.Tab("Öğünlerim", id="meals-page") as meals_tab:
                gr.HTML(
                    '<div class="page-intro reveal-on-scroll"><span class="eyebrow">SOFRADAKİ SEÇİMLER</span>'
                    '<h2>Öğünlerim</h2><p>Yemeğini analiz et, öğününü kaydet; kayıtlarını buradan yönet.</p></div>'
                )
                with gr.Row(elem_classes=["meal-entry-form"]):
                    meal_type = gr.Dropdown(list(MEAL_TYPES), value="Öğle yemeği", label="Öğün")
                    add_meal_button = gr.Button("Öğünü kaydet", variant="primary")
                    meal_status = gr.Markdown()
                meal_date = gr.DateTime(
                    value=_today().isoformat(), include_time=False, type="string",
                    label="Öğün tarihi", elem_id="meal-date-picker",
                )
                meal_log = gr.HTML(elem_id="meal-log-view", js_on_load=HISTORY_LIST_JS)
                meal_editor_panel = gr.HTML(elem_id="meal-history-editor", js_on_load=HISTORY_EDITOR_JS)
                meal_editor_state = gr.State(None)
                meal_undo_notice = gr.HTML(elem_id="meal-history-undo", js_on_load=HISTORY_UNDO_JS)
                meal_undo_state = gr.State(None)
                with gr.Row(elem_classes=["meal-delete-form"]):
                    meal_to_delete = gr.Dropdown(choices=[], label="Öğün kaydı", scale=4)
                    delete_meal_button = gr.Button("Seçili kaydı sil", variant="secondary")

            with gr.Tab("İstatistikler", id="statistics-page") as statistics_tab:
                gr.HTML(
                    '<div class="page-intro reveal-on-scroll"><span class="eyebrow">BESLENME GEÇMİŞİ</span>'
                    '<h2>İstatistikler</h2><p>Bugünün ve son yedi günün kalori görünümü.</p></div>'
                )
                weekly_report_button = gr.Button("Haftalık Rapor İndir", size="sm", elem_id="weekly-report-button")
                weekly_report_data = gr.Textbox(visible=False)
                with gr.Accordion("Kilo Gelişimim", open=False, elem_id="weight-tracking") as weight_section:
                    weight_panel = gr.HTML(elem_id="weight-panel", js_on_load=WEIGHT_JS)
                statistics = gr.HTML(elem_id="statistics-view")
                with gr.Accordion("Beslenme Alışkanlıklarım", open=False, elem_id="habit-insight") as habit_section:
                    habit_panel = gr.HTML()
                with gr.Accordion("Aylık Gelişimim", open=False, elem_id="monthly-insight") as monthly_section:
                    month_selection = gr.State(None)
                    monthly_panel = gr.HTML(js_on_load=MONTH_JS)
                with gr.Accordion("Su Tüketim Grafiğim", open=False, elem_id="water-history") as water_chart_section:
                    water_chart_open = gr.State(False)
                    with gr.Column(elem_id="water-history-surface"):
                        gr.HTML(
                            '<h3 class="water-history-heading">'
                            '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="#83BBD8" '
                            'd="M12 2C10 5 5 10 5 15a7 7 0 0 0 14 0c0-5-5-10-7-13Z"/></svg>'
                            'Su Tüketimim</h3>'
                        )
                        water_chart_days = gr.Radio(
                            [("Son 7 gün", 7), ("Son 30 gün", 30)], value=7,
                            label="Tarih aralığı", show_label=False, elem_id="water-history-range",
                        )
                        water_chart_summary = gr.HTML(elem_id="water-history-summary")
                        water_chart_plot = gr.HTML(visible=False, elem_id="water-history-plot")
                        water_chart_details = gr.HTML(elem_id="water-history-details")

        motivation_quote = gr.HTML(elem_id="motivation-quote")
        motivation_clock = gr.Timer(60)

        analysis_inputs = [food_selection, portion_grams, portion_mode, tablespoon_count, bowl_grams]
        analysis_outputs = [analysis_result]
        meal_components = gr.State([])
        meal_save_token = gr.State(uuid.uuid4().hex)
        primary_food = gr.State(None)
        recognition_inputs = [image_input, portion_grams, portion_mode, tablespoon_count, bowl_grams]
        recognition_outputs = [food_selection, analysis_status, change_food_button, manual_hint, recognize_button, analysis_result]
        component_editor_outputs = [meal_components, component_summary, component_food, component_new_food, component_grams, component_editor, component_status]
        component_edit_outputs = component_editor_outputs + [analysis_result, food_selection, primary_food, portion_grams]
        recognition_component_outputs = recognition_outputs + [meal_components, component_summary, primary_food, component_food, component_new_food, component_grams, component_editor, component_status]
        photo_event_options = dict(show_progress="hidden", api_visibility="private", concurrency_id="photo-analysis")
        upload_reset = image_input.upload(
            reset_analysis_for_upload, None, recognition_component_outputs, **photo_event_options,
        )
        upload_analysis = upload_reset.success(
            recognize_uploaded_meal,
            recognition_inputs, recognition_component_outputs, preprocess=False, **photo_event_options,
        )
        manual_reset = recognize_button.click(
            reset_analysis_for_upload, None, recognition_component_outputs, **photo_event_options,
        )
        manual_analysis = manual_reset.success(
            recognize_uploaded_meal,
            recognition_inputs, recognition_component_outputs, preprocess=False, **photo_event_options,
        )
        change_food_button.click(
            reveal_food_selector, None, [food_selection, change_food_button],
            show_progress="hidden", api_visibility="private",
        )
        food_selection.input(
            lambda food, grams, mode, spoons, bowl, components, primary: _manual_food_component_flow(food, grams, mode, spoons, bowl, components, primary),
            analysis_inputs + [meal_components, primary_food], [analysis_result, food_selection, change_food_button, meal_components, component_summary, primary_food, component_food, component_new_food, component_grams, component_editor, component_status],
            show_progress="hidden", api_visibility="private",
        )
        portion_mode.change(
            update_portion_mode, portion_mode,
            [gram_controls, spoon_controls, bowl_controls],
            show_progress="hidden", api_visibility="private",
        )
        component_analysis_inputs = analysis_inputs + [meal_components, primary_food]
        component_analysis_outputs = [analysis_result, meal_components, component_summary, component_food, component_new_food, component_grams, component_editor, component_status]
        for portion_input in (portion_mode, tablespoon_count, bowl_grams):
            portion_input.change(
                refresh_analysis_editor, component_analysis_inputs, component_analysis_outputs,
                show_progress="hidden", api_visibility="private",
            )
        portion_grams.change(
            refresh_analysis_editor, component_analysis_inputs, component_analysis_outputs,
            show_progress="hidden", api_visibility="private",
        )
        def apply_portion_preset(preset, current, food, mode, spoons, bowl, components, primary):
            grams = portion_suggestions(food).get(preset) if isinstance(preset, str) else None
            if grams is None:
                grams = sync_grams_from_preset(preset, current)
            return grams, *refresh_analysis_editor(food, grams, mode, spoons, bowl, components, primary)

        portion_preset.input(
            apply_portion_preset,
            [portion_preset, portion_grams, food_selection, portion_mode, tablespoon_count, bowl_grams, meal_components, primary_food],
            [portion_grams, analysis_result, meal_components, component_summary, component_food, component_new_food, component_grams, component_editor, component_status],
            show_progress="hidden", api_visibility="private",
        )
        food_selection.change(
            lambda food: gr.update(choices=gram_choices(food)), food_selection, portion_preset,
            show_progress="hidden", api_visibility="private",
        )
        portion_grams.change(
            sync_preset_from_grams, portion_grams, portion_preset,
            show_progress="hidden", api_visibility="private",
        )
        tablespoon_count.change(
            describe_spoon_grams, tablespoon_count, spoon_approximation,
            show_progress="hidden", api_visibility="private",
        )

        add_component_button.click(
            _add_component_from_ui_and_reset, [meal_components, component_add_food, component_add_grams],
            component_editor_outputs + [component_add_food, component_add_grams, component_preview],
            show_progress="hidden", api_visibility="private",
        )
        component_add_food.change(
            render_component_preview, [component_add_food, component_add_grams], component_preview,
            show_progress="hidden", api_visibility="private",
        )
        component_add_grams.change(
            render_component_preview, [component_add_food, component_add_grams], component_preview,
            show_progress="hidden", api_visibility="private",
        )
        component_food.input(
            _select_component_for_edit, [component_food, meal_components],
            [component_new_food, component_grams, component_editor, component_status],
            show_progress="hidden", api_visibility="private",
        )
        for editor_input in (component_grams, component_new_food):
            editor_input.input(
                _edit_component_from_ui,
                [meal_components, component_food, component_new_food, component_grams, primary_food, portion_mode, tablespoon_count, bowl_grams],
                component_edit_outputs, show_progress="hidden", api_visibility="private",
            )
        component_minus_button.click(
            lambda components, food, grams, primary, mode, spoons, bowl: _adjust_component_from_ui(
                components, food, grams, -25, primary, mode, spoons, bowl,
            ),
            [meal_components, component_food, component_grams, primary_food, portion_mode, tablespoon_count, bowl_grams],
            component_edit_outputs, show_progress="hidden", api_visibility="private",
        )
        component_plus_button.click(
            lambda components, food, grams, primary, mode, spoons, bowl: _adjust_component_from_ui(
                components, food, grams, 25, primary, mode, spoons, bowl,
            ),
            [meal_components, component_food, component_grams, primary_food, portion_mode, tablespoon_count, bowl_grams],
            component_edit_outputs, show_progress="hidden", api_visibility="private",
        )
        remove_component_button.click(
            _remove_component_from_ui, [meal_components, component_food, primary_food, portion_mode, tablespoon_count, bowl_grams],
            component_edit_outputs, show_progress="hidden", api_visibility="private",
        )

        meal_save_outputs = [
            analysis_save_status, meal_status, meal_log, meal_to_delete, dashboard, statistics,
            meal_components, component_summary, component_food, component_new_food,
            component_grams, component_editor, component_status, meal_save_token, tracking_owner_state,
        ]
        meal_save_details = [tracking_owner_state, meal_save_token, meal_date, primary_food,
                             portion_grams, portion_mode, tablespoon_count, bowl_grams, calendar_state]
        meal_save_inputs = [meal_components, analysis_meal_type, *meal_save_details]
        save_analysis_event = save_analyzed_meal_button.click(
            save_analyzed_meal_for_browser, meal_save_inputs, meal_save_outputs,
            show_progress="hidden", api_visibility="private",
        )
        save_meal_event = add_meal_button.click(
            save_analyzed_meal_for_browser,
            [meal_components, meal_type, *meal_save_details], meal_save_outputs,
            show_progress="hidden", api_visibility="private",
        )
        history_outputs = [meal_status, meal_undo_notice, meal_undo_state, meal_log, meal_to_delete, dashboard, statistics]
        history_options = dict(show_progress="hidden", api_visibility="private", concurrency_id="meal-history")
        delete_meal_event = delete_meal_button.click(
            delete_history_meal, [meal_to_delete, meal_date, tracking_owner_state, calendar_state],
            history_outputs, **history_options,
        )
        undo_meal_event = meal_undo_notice.click(
            undo_history_meal, [meal_undo_state, meal_date, tracking_owner_state, calendar_state],
            history_outputs, **history_options,
        )
        gr.on(
            [meal_date.change, meals_tab.select],
            refresh_meal_log_for_browser, [meal_date, tracking_owner_state], [meal_log, meal_to_delete],
            show_progress="hidden", api_visibility="private",
        )
        meal_log.click(
            open_history_editor, [meal_date, tracking_owner_state], [meal_editor_panel, meal_editor_state],
            show_progress="hidden", api_visibility="private",
        )
        edit_meal_event = meal_editor_panel.click(
            finish_history_editor, [meal_editor_state, meal_date, tracking_owner_state, calendar_state],
            [meal_editor_panel, meal_editor_state, meal_status, meal_log, meal_to_delete, dashboard, statistics],
            **history_options,
        )

        save_goal_button.click(
            save_daily_calorie_goal_for_browser, [daily_goal_input, tracking_owner_state, calendar_state], [goal_status, dashboard, statistics],
            show_progress="hidden", api_visibility="private",
        )

        initialize_event = demo.load(
            initialize_user_tracking, [tracking_owner_state],
            [daily_goal_input, dashboard, statistics, meal_log, meal_to_delete],
            show_progress="hidden", api_visibility="private",
        )
        tracking_event = tracking_tab.select(
            render_dashboard_for_browser, [tracking_owner_state, calendar_state], dashboard,
            show_progress="hidden", api_visibility="private",
        )
        tracking_control_event = dashboard.click(
            handle_tracking_control, [tracking_owner_state, calendar_state], [dashboard, calendar_state],
            show_progress="hidden", api_visibility="private", trigger_mode="multiple",
        )
        statistics_event = statistics_tab.select(
            render_statistics_for_browser, tracking_owner_state, statistics,
            show_progress="hidden", api_visibility="private",
        )
        weight_section.expand(
            load_weight_panel, tracking_owner_state, weight_panel,
            show_progress="hidden", api_visibility="private", concurrency_id="weight",
        )
        weight_event = weight_panel.click(
            handle_weight_control, tracking_owner_state, weight_panel,
            show_progress="hidden", api_visibility="private", concurrency_id="weight", trigger_mode="multiple",
        )
        insight_options = dict(show_progress="hidden", api_visibility="private", concurrency_id="insights")
        monthly_inputs = [tracking_owner_state, month_selection]
        habit_section.expand(load_habit_insight, tracking_owner_state, habit_panel, **insight_options)
        monthly_section.expand(load_monthly_insight, monthly_inputs, monthly_panel, **insight_options)
        monthly_panel.click(
            handle_monthly_insight, monthly_inputs, [monthly_panel, month_selection],
            trigger_mode="multiple", **insight_options,
        )
        statistics_event.success(
            refresh_nutrition_insights, monthly_inputs, [habit_panel, monthly_panel], **insight_options,
        )
        for event in (edit_meal_event, delete_meal_event, undo_meal_event):
            event.success(refresh_nutrition_insights, monthly_inputs, [habit_panel, monthly_panel], **insight_options)
        weight_event.success(load_monthly_insight, monthly_inputs, monthly_panel, **insight_options)
        gr.on(
            [comparison_first.change, comparison_second.change, comparison_grams.change],
            compare_foods, [comparison_first, comparison_second, comparison_grams], comparison_result,
            show_progress="hidden", api_visibility="private",
        )
        weekly_report_button.click(
            download_weekly_report, tracking_owner_state, weekly_report_data,
            show_progress="hidden", api_visibility="private",
        ).success(
            None, weekly_report_data, None, show_progress="hidden", api_visibility="private",
            js="""(encoded) => {
                if (!encoded) return [];
                const bytes = Uint8Array.from(atob(encoded), char => char.charCodeAt(0));
                const url = URL.createObjectURL(new Blob([bytes], {type: "application/pdf"}));
                const link = document.createElement("a");
                link.href = url;
                link.download = "haftalik-beslenme-raporu.pdf";
                link.click();
                setTimeout(() => URL.revokeObjectURL(url), 10000);
                return [];
            }""",
        )
        achievement_event_options = dict(show_progress="hidden", api_visibility="private", concurrency_id="achievements")
        initialize_event.success(load_achievement_panel, tracking_owner_state, achievement_panel, **achievement_event_options)
        achievement_section.expand(
            refresh_achievement_panel, tracking_owner_state, achievement_panel, **achievement_event_options,
        )
        for event in (save_analysis_event, save_meal_event, edit_meal_event, delete_meal_event, undo_meal_event,
                      tracking_control_event, weight_event):
            event.success(refresh_achievement_panel, tracking_owner_state, achievement_panel, **achievement_event_options)
        streak_options = dict(show_progress="hidden", api_visibility="private", concurrency_id="streak")
        for event in (initialize_event, tracking_event, save_analysis_event, save_meal_event, edit_meal_event, delete_meal_event, undo_meal_event):
            event.success(load_streak, tracking_owner_state, streak_panel, **streak_options)

        water_chart_options = dict(show_progress="hidden", api_visibility="private", concurrency_id="water-chart")
        water_chart_inputs = [tracking_owner_state, water_chart_days]
        water_chart_outputs = [water_chart_summary, water_chart_plot, water_chart_details]
        water_chart_section.expand(
            lambda owner, days: (*load_water_chart(owner, days, separate_details=True), True),
            water_chart_inputs, [*water_chart_outputs, water_chart_open], **water_chart_options,
        )
        water_chart_section.collapse(lambda: False, None, water_chart_open, **water_chart_options)
        water_chart_days.change(
            lambda owner, days: load_water_chart(owner, days, separate_details=True),
            water_chart_inputs, water_chart_outputs, **water_chart_options,
        )
        statistics_event.success(
            lambda owner, days, opened: refresh_open_water_chart(owner, days, opened, separate_details=True),
            [*water_chart_inputs, water_chart_open], water_chart_outputs, **water_chart_options,
        )
        motivation_clock.tick(choose_motivation_quote, None, motivation_quote,
                              show_progress="hidden", api_visibility="private")
        demo.load(choose_motivation_quote, None, motivation_quote,
                  show_progress="hidden", api_visibility="private")
        gr.on(
            [clear_photo_button.click, image_input.clear],
            clear_photo_analysis, None, [image_input] + recognition_component_outputs,
            cancels=[upload_reset, manual_reset, upload_analysis, manual_analysis],
            **photo_event_options,
        )
        # Gradio registers a separate listener for cancellation with its default progress setting.
        for binding in demo.fns.values():
            if binding.is_cancel_function:
                binding.show_progress = "hidden"
    return demo


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    create_demo().launch(
        server_name="127.0.0.1",
        css=APP_CSS,
        head=ANIMATION_HEAD,
        footer_links=[],
        show_error=False,
        theme=APP_THEME,
        app_kwargs={"docs_url": None, "redoc_url": None, "openapi_url": None},
    )
