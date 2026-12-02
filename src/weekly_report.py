"""Render a searchable Turkish PDF without writing user data to disk."""

from datetime import date
from io import BytesIO

from matplotlib import rc_context
from matplotlib.backends.backend_pdf import FigureCanvasPdf
from matplotlib.figure import Figure
from matplotlib.patches import Rectangle

from src.nutrition_features import GLASS_ML


def weekly_pdf(summary, food_label, meal_types):
    days, daily, water, by_meal, foods = summary
    total = sum(daily.values())
    water_total = sum(water.values()) * GLASS_ML
    brown, mauve, blush = "#40362f", "#765368", "#f6e1e8"
    figure = Figure(figsize=(8.27, 11.69), facecolor="#fff9f1")
    canvas = FigureCanvasPdf(figure)

    def text(x, y, value, size=11, *, bold=False, color=brown):
        figure.text(x, y, value, fontsize=size, color=color, fontfamily="DejaVu Sans",
                    fontweight="bold" if bold else "normal", va="center")

    def band(y, height, color):
        figure.add_artist(Rectangle((.08, y), .84, height,
                                                transform=figure.transFigure,
                                                facecolor=color, edgecolor="none"))

    def day_label(day):
        return date.fromisoformat(day).strftime("%d.%m.%Y")

    band(.816, .13, blush)
    text(.105, .916, "İyi Hisset", 12, color=mauve)
    text(.105, .876, "Haftalık beslenme raporu", 25, bold=True)
    text(.105, .838, f"{day_label(days[0])} – {day_label(days[-1])}", 12)

    band(.728, .068, "#f9eced")
    for x, label, value in (
        (.105, "Haftalık toplam", f"{total:.1f} kcal"),
        (.38, "Günlük ortalama (7 gün)", f"{total / len(days):.1f} kcal"),
        (.70, "Toplam su", f"{water_total} ml"),
    ):
        text(x, .774, label, 10, color=mauve)
        text(x, .745, value, 15, bold=True)

    text(.08, .686, "Günlük kayıtlar", 15, bold=True)
    band(.624, .033, blush)
    for x, label in ((.105, "Tarih"), (.38, "Kalori"), (.68, "Su tüketimi")):
        text(x, .640, label, bold=True)
    for index, day in enumerate(days):
        y = .603 - index * .029
        if index % 2 == 0:
            band(y - .014, .028, "#f9eced")
        text(.105, y, day_label(day))
        text(.38, y, f"{daily[day]:.1f} kcal" if day in daily else "Kayıt yok")
        text(.68, y, f"{water[day] * GLASS_ML} ml" if day in water else "Kayıt yok")

    text(.08, .38, "Öğün dağılımı", 14, bold=True)
    text(.51, .38, "En sık tüketilen yemekler", 14, bold=True)
    if by_meal:
        for index, meal in enumerate(dict.fromkeys((*meal_types, *sorted(by_meal)))):
            if meal in by_meal:
                text(.08, .346 - index * .031, f"{meal} · {by_meal[meal]:.1f} kcal")
    else:
        text(.08, .346, "Öğün kaydı yok.")
    if foods:
        for index, (food, count) in enumerate(foods.most_common(5)):
            text(.51, .346 - index * .031, f"{food_label(food)} · {count} kayıt", 10)
    else:
        text(.51, .346, "Yemek kaydı yok.")
    text(.08, .075, "Günlük ortalama kayıtlı kalorilerin 7 güne bölünmesiyle hesaplanır.", 9, color=mauve)

    output = BytesIO()
    with rc_context({"pdf.fonttype": 42}):
        canvas.print_pdf(output)
    return output.getvalue()
