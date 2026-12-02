"""SQLite operations and weekly report data for the nutrition tracker."""

from collections import Counter, defaultdict
from datetime import timedelta

GLASS_ML = 250
DEFAULT_WATER_GOAL = 8
MAX_WATER_GOAL = 99


def create_feature_tables(connection):
    connection.execute("""CREATE TABLE IF NOT EXISTS water_intake (
        user_key TEXT NOT NULL, day TEXT NOT NULL, glasses INTEGER NOT NULL CHECK(glasses >= 0),
        PRIMARY KEY(user_key, day))""")
    connection.execute("""CREATE TABLE IF NOT EXISTS water_goals (
        user_key TEXT PRIMARY KEY, glasses INTEGER NOT NULL CHECK(glasses BETWEEN 1 AND 99))""")


def read_water(connection, owner, day):
    intake = connection.execute(
        "SELECT glasses FROM water_intake WHERE user_key=? AND day=?", (owner, day)
    ).fetchone()
    goal = connection.execute("SELECT glasses FROM water_goals WHERE user_key=?", (owner,)).fetchone()
    return (intake[0] if intake else 0), (goal[0] if goal else DEFAULT_WATER_GOAL)


def adjust_water(connection, owner, day, delta):
    if delta not in (-1, 1):
        raise ValueError("Su miktarı bir bardak değiştirilebilir.")
    connection.execute(
        """INSERT INTO water_intake (user_key, day, glasses)
           SELECT ?, ?, max(0, ?) WHERE ? > 0 OR EXISTS (
               SELECT 1 FROM water_intake WHERE user_key=? AND day=?
           )
           ON CONFLICT(user_key, day) DO UPDATE SET glasses=max(0, water_intake.glasses + ?)""",
        (owner, day, delta, delta, owner, day, delta),
    )


def save_water_goal(connection, owner, value):
    try:
        goal = int(value)
    except (TypeError, ValueError, OverflowError):
        return
    if 1 <= goal <= MAX_WATER_GOAL:
        connection.execute(
            """INSERT INTO water_goals (user_key, glasses) VALUES (?, ?)
               ON CONFLICT(user_key) DO UPDATE SET glasses=excluded.glasses""",
            (owner, goal),
        )


def weekly_summary(connection, owner, end):
    days = [(end - timedelta(days=offset)).isoformat() for offset in range(6, -1, -1)]
    connection.execute("BEGIN")
    meals = connection.execute(
        """SELECT istanbul_day(logged_at), meal_type, food_name, calories FROM meals
           WHERE user_key=? AND istanbul_day(logged_at) BETWEEN ? AND ?""",
        (owner, days[0], days[-1]),
    ).fetchall()
    water = dict(connection.execute(
        "SELECT day, glasses FROM water_intake WHERE user_key=? AND day BETWEEN ? AND ?",
        (owner, days[0], days[-1]),
    ))
    daily = defaultdict(float)
    by_meal = defaultdict(float)
    foods = Counter()
    for day, meal, food, kcal in meals:
        daily[day] += kcal
        by_meal[meal] += kcal
        foods[food] += 1
    return days, dict(daily), water, dict(by_meal), foods
