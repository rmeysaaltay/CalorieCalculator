"""Track one-time achievements using the local tracker’s recorded activity."""

from datetime import date
from typing import NamedTuple

from src.food_matcher import normalize_name
from src.weight_tracking import create_weight_table


class Badge(NamedTuple):
    key: str
    name: str
    description: str
    icon: str
    metric: str
    target: int


BADGES = (
    Badge("first_meal", "İlk Adım", "İlk yemek kaydını oluştur.", "🌱", "meal_count", 1),
    Badge("seven_days", "Düzenli Takip", "7 farklı günde yemek kaydet.", "📅", "meal_days", 7),
    Badge("ten_foods", "Lezzet Kaşifi", "10 farklı yemek kaydet.", "🍽️", "distinct_foods", 10),
    Badge("first_water", "Su Takipçisi", "İlk su tüketimini kaydet.", "💧", "water_days", 1),
    Badge("thirty_days", "İstikrarlı Takip", "30 farklı günde yemek kaydet.", "🌟", "meal_days", 30),
    Badge("fifty_meals", "Beslenme Günlüğü", "Toplam 50 yemek kaydı oluştur.", "📖", "meal_count", 50),
    Badge("first_measurement", "İlk Ölçüm", "İlk kilo kaydını oluştur.", "📏", "measurements", 1),
)


def sync_achievements(connection, owner, today):
    create_weight_table(connection)
    connection.execute("""CREATE TABLE IF NOT EXISTS achievements (
        user_key TEXT NOT NULL, badge_key TEXT NOT NULL, earned_on TEXT NOT NULL,
        announced INTEGER NOT NULL DEFAULT 0 CHECK(announced IN (0, 1)),
        PRIMARY KEY(user_key, badge_key))""")
    meal_count, meal_days = connection.execute(
        "SELECT COUNT(*), COUNT(DISTINCT istanbul_day(logged_at)) FROM meals WHERE user_key=?", (owner,)
    ).fetchone()
    distinct_foods = {
        name for (food,) in connection.execute("SELECT DISTINCT food_name FROM meals WHERE user_key=?", (owner,))
        if (name := normalize_name(food))
    }
    # Intake rows are initially created by adding a glass and remain after a correction to zero.
    water_days, measurements = connection.execute(
        """SELECT (SELECT COUNT(*) FROM water_intake WHERE user_key=?),
                  (SELECT COUNT(*) FROM weight_entries WHERE user_key=?)""", (owner, owner)
    ).fetchone()
    progress = dict(meal_count=meal_count, meal_days=meal_days, distinct_foods=len(distinct_foods),
                    water_days=water_days, measurements=measurements)
    earned = dict(connection.execute(
        "SELECT badge_key, earned_on FROM achievements WHERE user_key=?", (owner,)
    ))
    pending = [
        (owner, badge.key, today.isoformat()) for badge in BADGES
        if badge.key not in earned and progress[badge.metric] >= badge.target
    ]
    if pending:
        connection.executemany(
            "INSERT OR IGNORE INTO achievements (user_key, badge_key, earned_on) VALUES (?, ?, ?)", pending
        )
        earned = dict(connection.execute(
            "SELECT badge_key, earned_on FROM achievements WHERE user_key=?", (owner,)
        ))
    return progress, earned


def take_new_badges(connection, owner):
    keys = {row[0] for row in connection.execute(
        "SELECT badge_key FROM achievements WHERE user_key=? AND announced=0", (owner,)
    )}
    new_badges = [badge for badge in BADGES if badge.key in keys]
    if new_badges:
        connection.executemany(
            "UPDATE achievements SET announced=1 WHERE user_key=? AND badge_key=?",
            [(owner, badge.key) for badge in new_badges],
        )
    return [badge.name for badge in new_badges]


def render_achievements(progress, earned):
    cards = []
    for badge in BADGES:
        day = earned.get(badge.key)
        amount = badge.target if day else min(progress[badge.metric], badge.target)
        status = (
            f'Kazanıldı · <time datetime="{day}">{date.fromisoformat(day).strftime("%d.%m.%Y")}</time>'
            if day else "Kilitli"
        )
        cards.append(
            f'<article class="achievement-card{" earned" if day else ""}">'
            f'<div class="achievement-title"><span aria-hidden="true">{badge.icon if day else "🔒"}</span>'
            f'<h4>{badge.name}</h4></div><p>{badge.description}</p>'
            f'<div class="achievement-progress"><span>{status}</span><strong>{amount} / {badge.target}</strong></div>'
            f'<progress aria-label="{badge.name} ilerlemesi" max="{badge.target}" value="{amount}"></progress></article>'
        )
    count = sum(badge.key in earned for badge in BADGES)
    return (
        f'<div class="achievement-panel"><p class="achievement-count">{count} / {len(BADGES)} rozet kazanıldı</p>'
        f'<div class="achievement-grid">{"".join(cards)}</div></div>'
    )


ACHIEVEMENT_CSS = """
.achievement-panel { display:grid; gap:8px; padding:8px; color:var(--brown); }
.achievement-count { margin:0; font-weight:700; }
.achievement-grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(min(100%,155px),1fr)); gap:7px; }
.achievement-card { display:grid; align-content:start; gap:4px; border:1px solid #e6dfe2; padding:8px; border-radius:10px; background:#f7f3f4; color:#675c62; }
.achievement-card.earned { border-color:#e9bfd3; background:#fae7ef; color:var(--brown); }
.achievement-card.earned:nth-child(even) { border-color:#ead9a4; background:#fff4cd; }
.achievement-title, .achievement-progress { display:flex; justify-content:space-between; align-items:baseline; gap:5px; }
.achievement-title { justify-content:flex-start; }
.achievement-title h4, .achievement-card p { margin:0; }
.achievement-title h4 { font-size:.9rem; }
.achievement-card p, .achievement-progress { font-size:.76rem; }
.achievement-progress { flex-wrap:wrap; }
.achievement-card progress { width:100%; height:7px; accent-color:#907d88; }
.achievement-card.earned progress { accent-color:#a3587c; }
"""
