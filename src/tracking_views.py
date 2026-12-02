"""Read-only water history and meal streaks."""

from contextlib import closing
from datetime import date, timedelta
from html import escape
from itertools import groupby
from math import ceil
from pathlib import Path
import sqlite3

from src.nutrition_features import GLASS_ML


def _read_table(path, table, query, params, istanbul_day=None):
    path = Path(path).expanduser().resolve()
    if not path.is_file():
        return []
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as connection:
        if istanbul_day is not None:
            connection.create_function("istanbul_day", 1, istanbul_day, deterministic=True)
        if not connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone():
            return []
        return connection.execute(query, params).fetchall()


def water_history(path, owner, today, days):
    start = today - timedelta(days=days - 1)
    records = dict(_read_table(
        path, "water_intake",
        "SELECT day, glasses FROM water_intake WHERE user_key=? AND day BETWEEN ? AND ?",
        (owner, start.isoformat(), today.isoformat()),
    ))
    return [(day, records.get(day.isoformat())) for day in
            (start + timedelta(days=offset) for offset in range(days))]


def meal_dates(path, owner, today, istanbul_day):
    return {date.fromisoformat(day) for day, in _read_table(
        path, "meals",
        "SELECT DISTINCT istanbul_day(logged_at) FROM meals WHERE user_key=? AND istanbul_day(logged_at)<=?",
        (owner, today.isoformat()), istanbul_day,
    )}


def streak_lengths(days, today):
    days = {day for day in days if day <= today}
    longest = current_run = 0
    previous = None
    ending = {}
    for day in sorted(days):
        current_run = current_run + 1 if previous and (day - previous).days == 1 else 1
        longest = max(longest, current_run)
        ending[day] = current_run
        previous = day
    return ending.get(today, ending.get(today - timedelta(days=1), 0)), longest


def render_streak(days, today):
    current, longest = streak_lengths(days, today)
    weekday_names = ("Pzt", "Sal", "Çar", "Per", "Cum", "Cmt", "Paz")
    week = [today - timedelta(days=offset) for offset in reversed(range(7))]
    markers = "".join(
        f'<li title="{day:%d.%m.%Y} · {"Kayıt var" if day in days else "Kayıt yok"}"'
        f' aria-label="{day:%d.%m.%Y} · {"Kayıt var" if day in days else "Kayıt yok"}">'
        f'<span>{weekday_names[day.weekday()]}</span>'
        f'<b aria-hidden="true" class="{"streak-recorded" if day in days else ""}">'
        f'{"✓" if day in days else "·"}</b></li>' for day in week
    )
    return (
        '<section class="streak-card"><div class="streak-copy">'
        '<h3><span aria-hidden="true">📅</span> Kayıt Serim</h3>'
        f'<span>Mevcut seri <strong>{current} gün</strong></span>'
        f'<span>En uzun seri <strong>{longest} gün</strong></span></div>'
        f'<ul class="streak-week" aria-label="Son 7 günün yemek kayıtları">{markers}</ul></section>'
    )


def _number(value):
    return f"{value:,.2f}".rstrip("0").rstrip(".").translate(str.maketrans(",.", ".,"))


def water_summary(series, *, include_details=True):
    observed = [(day, glasses) for day, glasses in series if glasses is not None]
    if not observed:
        return '<p class="tracking-empty">Bu dönemde su kaydı yok.</p>'
    total = sum(glasses for _, glasses in observed) * GLASS_ML
    maximum = max(glasses for _, glasses in observed)
    leaders = [day for day, glasses in observed if glasses == maximum]
    peak = ", ".join(f"{day:%d.%m}" for day in leaders) if len(leaders) <= 3 else f"{len(leaders)} gün eşit"
    cards = (
        ("Toplam", f"{_number(total / 1000)} L", ""),
        ("Günlük ortalama", f"{_number(total / (1000 * len(observed)))} L", f"{len(observed)} kayıtlı gün"),
        ("En yüksek", f"{_number(maximum * GLASS_ML / 1000)} L", peak),
    )
    summary = '<dl class="water-history-cards">' + "".join(
        f'<div><dt>{label}</dt><dd>{value}</dd>'
        + (f'<small>{caption}</small>' if caption else "") + '</div>'
        for label, value, caption in cards
    ) + '</dl>'
    details = water_details(series) if include_details else ""
    return f'<div class="water-history-summary">{summary}{details}</div>'


def water_details(series):
    if not any(glasses is not None for _, glasses in series):
        return ""
    rows = "".join(
        f'<li><time datetime="{day.isoformat()}">{day:%d.%m.%Y}</time>'
        f'<span>{escape("Kayıt yok" if glasses is None else f"{glasses} bardak · {glasses * GLASS_ML} ml")}</span></li>'
        for day, glasses in series
    )
    return (
        '<details class="water-history-days"><summary>Günlerin kayıt ayrıntıları</summary>'
        f'<ul>{rows}</ul></details>'
    )


def water_chart_svg(series):
    """Render the same observations in viewBoxes sized for wide and narrow screens."""
    return '<div class="water-chart">' + "".join(
        _water_svg(series, width, layout) for width, layout in ((740, "wide"), (340, "narrow"))
    ) + '</div>'


def _water_svg(series, width, layout):
    measured = [(index, glasses * GLASS_ML / 1000) for index, (_, glasses) in enumerate(series)
                if glasses is not None]
    peak = max((value for _, value in measured), default=0)
    ticks_step = max(1, ceil(peak / 4))
    ceiling = max(3, ticks_step * ceil(peak / ticks_step))
    height, left, right, top, bottom = 216, 37, width - 21, 27, 182
    gradient_id = f"water-chart-fill-{layout}"
    weekly = len(series) == 7

    def x(index):
        return left + (right - left) * index / max(1, len(series) - 1)

    def y(value):
        return bottom - (bottom - top) * value / ceiling

    grid = "".join(
        f'<line class="water-chart-grid" x1="{left}" x2="{right}" y1="{y(tick):.2f}" y2="{y(tick):.2f}"/>'
        f'<text class="water-chart-axis" x="{left - 8}" y="{y(tick) + 4:.2f}" text-anchor="end">{tick} L</text>'
        for tick in range(0, ceiling + 1, ticks_step)
    )
    areas, curves = [], []
    for _, group in groupby(enumerate(measured), key=lambda item: item[1][0] - item[0]):
        points = [(x(index), y(value)) for _, (index, value) in group]
        if len(points) < 2:
            continue
        start_x, start_y = points[0]
        path = [f"M {start_x:.2f} {start_y:.2f}"]
        for (x1, y1), (x2, y2) in zip(points, points[1:]):
            # Both controls share their endpoint's height, so the curve has horizontal
            # tangents at observations and stays between those two measured values.
            handle = (x2 - x1) * .42
            path.append(f"C {x1 + handle:.2f} {y1:.2f} {x2 - handle:.2f} {y2:.2f} {x2:.2f} {y2:.2f}")
        line = " ".join(path)
        areas.append(
            f'<path class="water-chart-area" fill="url(#{gradient_id})" '
            f'd="{line} L {points[-1][0]:.2f} {bottom} L {start_x:.2f} {bottom} Z"/>'
        )
        curves.append(f'<path class="water-chart-line" d="{line}"/>')
    points = []
    for index, value in measured:
        day = series[index][0]
        label = f"{_number(value)} L"
        description = f"{day:%d.%m.%Y} · {label}"
        if value == 0:
            description += " kayıtlı"
        points.append(
            f'<circle class="water-chart-point" cx="{x(index):.2f}" cy="{y(value):.2f}" r="3.5" '
            f'data-day="{day.isoformat()}" data-litres="{value:g}"><title>{description}</title></circle>'
        )
        if weekly:
            points.append(
                f'<text class="water-chart-value" x="{x(index):.2f}" y="{y(value) - 10:.2f}" '
                f'text-anchor="middle">{label}</text>'
            )
    weekdays = ("Pzt", "Sal", "Çar", "Per", "Cum", "Cmt", "Paz")
    x_ticks = range(len(series)) if weekly else [0, 5, 10, 15, 20, 25, len(series) - 1]
    dates = "".join(
        f'<text class="water-chart-axis" x="{x(index):.2f}" y="{bottom + 23}" text-anchor="middle">'
        f'{weekdays[series[index][0].weekday()] if weekly else series[index][0].strftime("%d.%m")}</text>'
        for index in x_ticks
    )
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" class="water-chart-{layout}" '
        f'viewBox="0 0 {width} {height}" role="img" aria-label="Günlere göre kayıtlı su tüketimi, litre">'
        f'<defs><linearGradient id="{gradient_id}" gradientUnits="userSpaceOnUse" '
        f'x1="0" x2="0" y1="{top}" y2="{bottom}">'
        '<stop offset="0%" stop-color="#9CCFE8" stop-opacity=".52"/>'
        '<stop offset="100%" stop-color="#9CCFE8" stop-opacity="0"/></linearGradient></defs>'
        f'{grid}{"".join(areas)}{"".join(curves)}{"".join(points)}{dates}</svg>'
    )


TRACKING_VIEWS_CSS = """
.streak-card { display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:6px 14px; padding:9px 12px; border:1px solid #ead5e0; border-radius:12px; background:#fff9f1; color:var(--brown); }
.streak-copy { display:flex; flex-wrap:wrap; align-items:center; gap:4px 12px; }
.streak-copy h3 { margin:0; font-size:.92rem; }
.streak-copy > span { font-size:.82rem; }
.streak-week { display:grid; grid-template-columns:repeat(7,minmax(0,1fr)); gap:4px; list-style:none; padding:0; margin:0; }
.streak-week li { display:grid; justify-items:center; min-width:0; color:#655260; font-size:.7rem; padding:2px 3px; }
.streak-week b { color:#766b73; }
.streak-week .streak-recorded { border-radius:8px; background:#f3d8e5; color:#704462; padding:0 4px; }
#water-history [data-testid="accordion-content"] > .column { gap:0; }
#water-history-surface { gap:7px; min-width:0; padding:clamp(8px,2vw,16px); border-radius:18px; background:#fff; }
#water-history-surface > .block { padding:0; min-width:0; }
#water-history-surface .html-container { padding:0; }
#water-history .form:has(#water-history-range) { background:transparent; border:0; box-shadow:none; }
.water-history-heading { display:flex; align-items:center; gap:8px; margin:0; color:#364957; font-size:1rem; font-weight:700; }
.water-history-heading svg { width:23px; height:23px; padding:3px; border-radius:8px; background:#eaf5fc; }
.water-history-summary { min-width:0; }
.water-history-cards { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:7px; margin:0; }
.water-history-cards > div { min-width:0; padding:9px 11px; border-radius:16px; background:#EAF5FC; color:#548EAF; }
.water-history-cards > div:nth-child(2) { background:#F9EAF1; color:#B47794; }
.water-history-cards > div:nth-child(3) { background:#FCF2E3; color:#B4986C; }
.water-history-cards dt { color:#574f59; font-size:.75rem; line-height:1.25; }
#water-history .water-history-cards > div > dd { color:inherit; margin:4px 0 0; font-weight:750; font-size:clamp(.85rem,2vw,1.06rem); white-space:nowrap; }
.water-history-cards small { display:block; margin-top:2px; font-size:.68rem; color:#655c66; }
.water-history-days { font-size:.8rem; color:var(--brown); }
.water-history-days summary { cursor:pointer; }
.water-history-days ul { padding:0; list-style:none; margin:4px 0 0; max-height:150px; overflow:auto; }
.water-history-days li { display:flex; flex-wrap:wrap; justify-content:space-between; gap:4px 8px; padding:3px 4px; border-bottom:1px solid #ead5e0; }
#water-history-range { width:100%; margin-inline:auto; padding:2px 0; background:transparent; }
#water-history-range :is(.wrap,[role=radiogroup]):has(> label) { display:flex; flex-direction:row; flex-wrap:nowrap; gap:4px; width:fit-content; max-width:100%; margin-inline:auto; padding:3px; border-radius:10px; background:#f7f0f4; }
#water-history-range label:has(input[type=radio]) { flex:0 1 auto; padding:5px 9px; margin:0; white-space:nowrap; border:0; border-radius:7px; box-shadow:none; background:transparent; color:#594754; font-size:.8rem; }
#water-history-range label:has(input:checked) { background:#f2d9e6; }
#water-history-range label:has(input:focus-visible) { outline:2px solid #a76280; }
#water-history-range input[type=radio] { position:absolute; opacity:0; width:1px; height:1px; }
#water-history-plot { min-width:0; background:#fff; border:0; }
.water-chart { min-width:0; container-type:inline-size; }
.water-chart svg { display:block; width:100%; height:auto; }
.water-chart .water-chart-narrow { display:none; }
.water-chart-grid { stroke:#e2e9ed; stroke-width:.75; stroke-dasharray:3 4; vector-effect:non-scaling-stroke; }
.water-chart-axis { fill:#596773; font-size:11px; font-weight:500; }
.water-chart-value { fill:#548EAF; font-size:12px; font-weight:700; }
.water-chart-line { fill:none; stroke:#83BBD8; stroke-width:3; stroke-linecap:round; vector-effect:non-scaling-stroke; }
.water-chart-point { fill:#fff; stroke:#83BBD8; stroke-width:1.7; vector-effect:non-scaling-stroke; }
@container (max-width:480px) {
  .water-chart .water-chart-wide { display:none; }
  .water-chart .water-chart-narrow { display:block; }
}
@media (max-width:520px) {
  .water-chart .water-chart-wide { display:none; }
  .water-chart .water-chart-narrow { display:block; }
  .water-history-cards > div { padding:7px; }
  .water-history-cards dt { font-size:.7rem; }
}
"""
