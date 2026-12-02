"""Read-only nutrition insights over Istanbul calendar dates."""

from calendar import monthrange
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass
from datetime import date, timedelta
from html import escape
from math import isfinite
from pathlib import Path
import sqlite3

from src.achievements import BADGES
from src.food_matcher import normalize_name
from src.nutrition_features import GLASS_ML


@dataclass
class Period:
    meals: list
    water: list
    weights: list
    badges: list

    @property
    def meal_days(self):
        return {day for day, *_ in self.meals}

    @property
    def water_days(self):
        return {day for day, _ in self.water}

    @property
    def food_counts(self):
        return Counter(normalize_name(food) for _, _, food, _ in self.meals)

    @property
    def calories(self):
        return sum(kcal for _, _, _, kcal in self.meals)

    @property
    def water_ml(self):
        return sum(glasses for _, glasses in self.water) * GLASS_ML


def read_period(path, owner, start, end, istanbul_day, *, monthly=False):
    path = Path(path).expanduser().resolve()
    if not path.is_file():
        return Period([], [], [], [])
    params = (owner, start.isoformat(), end.isoformat())
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as connection:
        connection.create_function("istanbul_day", 1, istanbul_day, deterministic=True)
        connection.execute("BEGIN")
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        meals = connection.execute(
            """SELECT istanbul_day(logged_at), meal_type, food_name, calories FROM meals
               WHERE user_key=? AND istanbul_day(logged_at) BETWEEN ? AND ?
               ORDER BY istanbul_day(logged_at), id""", params
        ).fetchall() if "meals" in tables else []
        water = connection.execute(
            "SELECT day, glasses FROM water_intake WHERE user_key=? AND day BETWEEN ? AND ? ORDER BY day", params
        ).fetchall() if "water_intake" in tables else []
        weights = connection.execute(
            "SELECT day, grams FROM weight_entries WHERE user_key=? AND day BETWEEN ? AND ? ORDER BY day", params
        ).fetchall() if monthly and "weight_entries" in tables else []
        badges = connection.execute(
            """SELECT earned_on, badge_key FROM achievements WHERE user_key=? AND earned_on BETWEEN ? AND ?
               ORDER BY earned_on, badge_key""", params
        ).fetchall() if monthly and "achievements" in tables else []
    active_badges = {badge.key: badge.name for badge in BADGES}
    return Period(
        [(day, meal, food, safe_amount(kcal)) for day, meal, food, kcal in meals],
        water, weights, [(day, active_badges[key]) for day, key in badges if key in active_badges],
    )


def read_weeks(path, owner, today, istanbul_day):
    recent = read_period(path, owner, today - timedelta(days=13), today, istanbul_day)
    boundary = (today - timedelta(days=6)).isoformat()
    current = Period([row for row in recent.meals if row[0] >= boundary],
                     [row for row in recent.water if row[0] >= boundary], [], [])
    previous = Period([row for row in recent.meals if row[0] < boundary],
                      [row for row in recent.water if row[0] < boundary], [], [])
    return current, previous


def safe_amount(value):
    try:
        number = float(value)
    except (ValueError, TypeError, OverflowError):
        return 0.0
    return number if isfinite(number) and number >= 0 else 0.0


def month_bounds(selected, today):
    first = selected.replace(day=1)
    last = selected.replace(day=monthrange(selected.year, selected.month)[1])
    return first, min(last, today)


def select_month(selected, today, action=None, value=None):
    current = today.replace(day=1)
    selected = selected or current
    try:
        if action == "input":
            candidate = date.fromisoformat(f"{value}-01")
        elif action == "previous":
            candidate = (selected - timedelta(days=1)).replace(day=1)
        elif action == "next":
            _, last = month_bounds(selected, date.max)
            candidate = last + timedelta(days=1)
        else:
            return min(selected, current)
    except (ValueError, OverflowError):
        return selected
    return candidate if candidate <= current else selected


def _number(value, precision=1):
    return f"{value:,.{precision}f}".rstrip("0").rstrip(".").translate(str.maketrans(",.", ".,"))


def _day(value):
    return date.fromisoformat(value).strftime("%d.%m.%Y")


def _average(amount, days, unit):
    return f"{_number(amount / days)} {unit} · {days} kayıtlı gün" if days else "Kayıt yok"


def _cards(cards):
    return '<dl class="insight-cards">' + "".join(
        f'<div><dt>{escape(label)}</dt><dd>{escape(str(value))}</dd></div>' for label, value in cards
    ) + '</dl>'


def _food_ranking(period, label):
    names = {normalize_name(food): food for _, _, food, _ in period.meals}
    return sorted(((label(names[key]), count) for key, count in period.food_counts.items()),
                  key=lambda entry: (-entry[1], entry[0].casefold()))


def _leaders(rank):
    return " / ".join(name for name, count in rank if count == rank[0][1]) if rank else "Kayıt yok"


def _list(title, lines, icon):
    return (
        f'<section class="insight-detail"><h4><span aria-hidden="true">{icon}</span> {escape(title)}</h4>'
        + ('<ul>' + "".join(f'<li>{escape(line)}</li>' for line in lines) + '</ul>'
           if lines else '<p>Kayıt yok.</p>') + '</section>'
    )


def render_habits(current, previous, today, label):
    meal_days, water_days = len(current.meal_days), len(current.water_days)
    record_days = len(current.meal_days | current.water_days)
    meal_dates = defaultdict(set)
    for day, meal, _, _ in current.meals:
        meal_dates[meal].add(day)
    meal_rank = sorted(((meal, len(days)) for meal, days in meal_dates.items()),
                       key=lambda entry: (-entry[1], entry[0]))
    food_rank = _food_ranking(current, label)
    cards = _cards((
        ("Yemek veya su kaydı olan gün", f"{record_days} / 7"),
        ("Yemek kaydı olan gün", meal_days), ("Su kaydı olan gün", water_days),
        ("Toplam yemek kaydı", len(current.meals)), ("Farklı yemek", len(food_rank)),
        ("Ortalama kayıtlı kalori", _average(current.calories, meal_days, "kcal")),
        ("Ortalama kayıtlı su", _average(current.water_ml, water_days, "ml")),
    ))
    comments = [f"Son 7 günün {record_days} gününde yemek veya su kaydı oluşturdun."] if record_days else []
    if food_rank:
        comments.extend([
            f"{len(food_rank)} farklı yemek kaydettin.",
            f"En sık kaydedilen yemekler · {_leaders(food_rank)} ({food_rank[0][1]} kayıt)",
            f"En çok günde kaydedilen öğünler · {_leaders(meal_rank)} ({meal_rank[0][1]} gün)",
        ])
    comparison = []
    for kind, count, before in (
        ("Yemek", meal_days, len(previous.meal_days)), ("Su", water_days, len(previous.water_days)),
    ):
        if not count or not before:
            comparison.append(f"{kind} kayıtlarını karşılaştırmak için iki dönemde de kayıt gerekli.")
        elif count == before:
            comparison.append(f"Her iki dönemde de {count} gün {kind.lower()} kaydı oluşturdun.")
        else:
            change = "fazla" if count > before else "az"
            comparison.append(f"Önceki döneme göre {abs(count - before)} gün daha {change} {kind.lower()} kaydı oluşturdun.")
    if meal_days and previous.meal_days:
        comparison.append(f"Yemek kaydı sayısı · {len(previous.meals)} → {len(current.meals)}")
        comparison.append(
            f"Kayıtlı gün başına kalori · {_number(previous.calories / len(previous.meal_days))} → "
            f"{_number(current.calories / meal_days)} kcal"
        )
    if water_days and previous.water_days:
        comparison.append(
            f"Kayıtlı gün başına su · {_number(previous.water_ml / len(previous.water_days))} → "
            f"{_number(current.water_ml / water_days)} ml"
        )
    dates = [(today - timedelta(days=offset)).strftime("%d.%m.%Y") for offset in (13, 7, 6, 0)]
    return (
        f'<div class="insight-panel"><p>{dates[2]} – {dates[3]}</p>{cards}'
        f'<div class="insight-details">{_list("Kayıtlarına genel bakış", comments, "📋")}'
        f'{_list(f"Önceki dönem · {dates[0]} – {dates[1]}", comparison, "📅")}</div></div>'
    )


def render_monthly(period, selected, today, label):
    first, last = month_bounds(selected, today)
    current = selected == today.replace(day=1)
    previous_disabled = " disabled" if selected == date.min else ""
    next_disabled = " disabled" if current else ""
    controls = (
        f'<div class="insight-month-nav">'
        f'<button type="button" data-insight-month="previous" aria-label="Önceki ay"{previous_disabled}>‹</button>'
        f'<label>Ay ve yıl <input type="month" value="{selected.isoformat()[:7]}" max="{today.isoformat()[:7]}" required></label>'
        f'<button type="button" data-insight-month="next" aria-label="Sonraki ay"{next_disabled}>›</button></div>'
    )
    dates = f"{_day(first.isoformat())} – {_day(last.isoformat())}"
    incomplete = " · İçinde bulunduğun ay henüz tamamlanmadı." if current else ""
    meals, water = len(period.meal_days), len(period.water_days)
    intro = f'<div class="insight-panel">{controls}<p>{dates}{incomplete}</p>'
    if not (meals or water or period.weights or period.badges):
        return f'{intro}<p>Bu ay için henüz kayıt yok.</p></div>'
    cards = _cards((
        ("Yemek kaydı olan gün", meals), ("Toplam yemek kaydı", len(period.meals)),
        ("Farklı yemek", len(period.food_counts)),
        ("Toplam kayıtlı kalori", f"{_number(period.calories)} kcal" if meals else "Kayıt yok"),
        ("Ortalama kayıtlı kalori", _average(period.calories, meals, "kcal")),
        ("Su kaydı olan gün", water),
        ("Toplam kayıtlı su", f"{_number(period.water_ml)} ml" if water else "Kayıt yok"),
        ("Ortalama kayıtlı su", _average(period.water_ml, water, "ml")),
    ))
    meal_totals = defaultdict(float)
    for _, meal, _, kcal in period.meals:
        meal_totals[meal] += kcal
    ranking = _food_ranking(period, label)
    foods = [f"{food} · {count} kayıt" for food, count in ranking[:5]]
    if len(ranking) > 5 and ranking[4][1] == ranking[5][1]:
        foods.append("Beşinci sırada aynı kayıt sayısına sahip başka yemekler de var.")
    weights = []
    if period.weights:
        first_day, first_weight = period.weights[0]
        weights.append(f"İlk ölçüm · {_day(first_day)} · {_number(first_weight / 1000, 3)} kg")
        if len(period.weights) == 1:
            weights.append("Ay içinde tek ölçüm var. Değişim için iki ölçüm gerekli.")
        else:
            last_day, last_weight = period.weights[-1]
            change = _number(abs(last_weight - first_weight) / 1000, 3)
            sign = "+" if last_weight > first_weight else "−" if last_weight < first_weight else ""
            weights.extend([f"Son ölçüm · {_day(last_day)} · {_number(last_weight / 1000, 3)} kg",
                            f"Değişim · {sign}{change} kg"])
    return (
        f'{intro}{cards}<div class="insight-details">'
        f'{_list("En sık kaydedilen 5 yemek", foods, "🍽️")}'
        f'{_list("Öğünlere göre kalori", [f"{meal} · {_number(value)} kcal" for meal, value in meal_totals.items()], "📊")}'
        f'{_list("Kilo ölçümleri", weights, "📏")}'
        f'{_list("Bu ay kazanılan rozetler", [f"{name} · {_day(day)}" for day, name in period.badges], "🏅")}</div></div>'
    )


MONTH_JS = """
element.addEventListener("click", (event) => {
    const button = event.target.closest("[data-insight-month]");
    if (button && !button.disabled) trigger("click", {action: button.dataset.insightMonth});
});
element.addEventListener("change", (event) => {
    const input = event.target;
    if (input.matches(".insight-month-nav input") && input.value && input.checkValidity()) {
        trigger("click", {action: "input", value: input.value});
    }
});
"""

INSIGHTS_CSS = """
.insight-panel { display:grid; gap:8px; padding:8px; min-width:0; color:var(--brown); }
.insight-panel p, .insight-panel h4 { margin:0; }
.insight-cards, .insight-details { display:grid; grid-template-columns:repeat(auto-fit,minmax(min(100%,175px),1fr)); gap:7px; margin:0; }
.insight-cards > div, .insight-detail { min-width:0; border:1px solid #ead5e0; background:#fff9f1; border-radius:10px; padding:8px; overflow-wrap:anywhere; }
.insight-cards > div:nth-child(3n+1) { background:#f8e4ec; }
.insight-cards > div:nth-child(3n+2) { background:#fff4cd; }
.insight-cards dt, .insight-detail li { font-size:.82rem; }
.insight-cards dd { margin:3px 0 0; font-weight:700; }
.insight-detail ul { margin:5px 0 0; padding-inline-start:18px; }
.insight-month-nav { display:flex; flex-wrap:wrap; align-items:center; gap:6px; }
.insight-month-nav :is(button,input) { min-height:34px; max-width:100%; border:1px solid #e4c4d5; border-radius:8px; padding:3px 8px; background:#fff9f1; color:var(--brown); }
.insight-month-nav button:disabled { opacity:.5; }
"""
