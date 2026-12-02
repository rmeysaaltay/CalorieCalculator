"""Daily weight measurements and their compact history view."""

from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from html import escape

WEIGHT_RANGES = {"7": "Son 7 gün", "30": "Son 30 gün", "all": "Tüm zamanlar"}


def create_weight_table(connection):
    connection.execute("""CREATE TABLE IF NOT EXISTS weight_entries (
        user_key TEXT NOT NULL, day TEXT NOT NULL, grams INTEGER NOT NULL CHECK(grams > 0),
        PRIMARY KEY(user_key, day))""")


def measurement_day(value, today):
    try:
        day = date.fromisoformat(value)
    except (TypeError, ValueError):
        raise ValueError("Geçerli bir tarih seç.") from None
    if day > today:
        raise ValueError("Bugünü veya geçmiş bir tarihi seç.")
    return day.isoformat()


def weight_grams(value):
    try:
        kilograms = Decimal(str(value).strip().replace(",", "."))
        if not kilograms.is_finite() or not 0 < kilograms <= 1000:
            raise ValueError
        grams = kilograms * 1000
        if grams != grams.to_integral_value():
            raise ValueError
        return int(grams)
    except (InvalidOperation, ValueError):
        raise ValueError("0 ile 1.000 kg arasında, en fazla üç ondalık basamaklı bir değer gir.") from None


def save_weight(connection, owner, day, grams):
    connection.execute(
        """INSERT INTO weight_entries (user_key, day, grams) VALUES (?, ?, ?)
           ON CONFLICT(user_key, day) DO UPDATE SET grams = excluded.grams""", (owner, day, grams)
    )


def delete_weight(connection, owner, day):
    return bool(connection.execute(
        "DELETE FROM weight_entries WHERE user_key=? AND day=?", (owner, day)
    ).rowcount)


def weight_entries(connection, owner):
    return connection.execute(
        "SELECT day, grams FROM weight_entries WHERE user_key=? ORDER BY day", (owner,)
    ).fetchall()


def filtered_weights(entries, today, period):
    if period == "all":
        return entries
    first = (today - timedelta(days=int(period) - 1)).isoformat()
    return [(day, grams) for day, grams in entries if first <= day <= today.isoformat()]


def _kg(grams):
    return f"{grams / 1000:.3f}".rstrip("0").rstrip(".").replace(".", ",")


def _date_label(day):
    return date.fromisoformat(day).strftime("%d.%m.%Y")


def _weight_chart(entries, today, period):
    if not entries:
        return '<p class="tracking-empty">Bu tarih aralığında kilo kaydı yok.</p>'
    first, last = entries[0][0], entries[-1][0]
    start = date.fromisoformat(first) if period == "all" else today - timedelta(days=int(period) - 1)
    end = date.fromisoformat(last) if period == "all" else today
    span = (end - start).days
    minimum = min(grams for _, grams in entries)
    maximum = max(grams for _, grams in entries)
    points = []
    for day, grams in entries:
        x = 50 if not span else 100 * (date.fromisoformat(day) - start).days / span
        y = 50 if minimum == maximum else 100 * (grams - minimum) / (maximum - minimum)
        label = f"{_date_label(day)} · {_kg(grams)} kg"
        points.append(
            f'<span class="weight-point" role="listitem" aria-label="{label}" tabindex="0" '
            f'style="left:{x:.3f}%;bottom:{y:.3f}%"><span>{label}</span></span>'
        )
    unit = f"{_kg(minimum)} kg" if minimum == maximum else f"{_kg(minimum)}–{_kg(maximum)} kg"
    return (
        f'<div class="weight-chart"><div class="weight-axis">{unit}</div>'
        f'<div class="weight-plot" role="list" aria-label="Günlere göre kilo kayıtları">{"".join(points)}</div>'
        f'<div class="weight-dates"><span>{_date_label(start.isoformat())}</span>'
        f'<span>{_date_label(end.isoformat()) if span else ""}</span></div></div>'
    )


def render_weight_panel(entries, today, period="all", selected=None, message=""):
    current_day = selected or today.isoformat()
    grams = dict(entries).get(current_day)
    options = "".join(
        f'<option value="{day}" data-kg="{_kg(value)}"{" selected" if day == current_day else ""}>'
        f'{_date_label(day)} · {_kg(value)} kg</option>'
        for day, value in reversed(entries)
    )
    filters = "".join(
        f'<button type="button" data-weight-range="{key}" aria-pressed="{str(key == period).lower()}">'
        f'{label}</button>' for key, label in WEIGHT_RANGES.items()
    )
    summary = '<p class="tracking-empty">Henüz kilo kaydın yok.</p>'
    chart = ""
    if entries:
        first, last = entries[0][1], entries[-1][1]
        change = last - first
        signed = ("+" if change > 0 else "−" if change < 0 else "") + _kg(abs(change))
        summary = '<dl class="weight-summary">' + "".join(
            f'<div><dt>{label}</dt><dd>{value} kg</dd></div>'
            for label, value in (("Başlangıç kilosu", _kg(first)), ("Son kayıt", _kg(last)), ("Toplam değişim", signed))
        ) + '</dl>'
        chart = _weight_chart(filtered_weights(entries, today, period), today, period)
    return (
        f'<section class="weight-panel" data-weight-period="{period}">{summary}'
        f'<div class="weight-filters" role="group" aria-label="Grafik tarih aralığı">{filters}</div>{chart}'
        f'<form class="weight-form"><label>Kayıt seç<select data-weight-entry>'
        f'<option value="">Tarih seç</option>{options}</select></label>'
        f'<label>Tarih<input name="day" type="date" value="{current_day}" max="{today.isoformat()}" required></label>'
        f'<label>Kilo (kg)<input name="kg" inputmode="decimal" maxlength="12" value="{_kg(grams) if grams else ""}" required></label>'
        '<button type="submit">Kaydet</button>'
        f'<button type="button" data-weight-delete{"" if grams else " disabled"}>Kaydı sil</button></form>'
        f'<p class="weight-message" role="status">{escape(message)}</p></section>'
    )


WEIGHT_JS = """
const syncEntry = (form) => {
    const day = form.elements.day.value;
    const select = form.querySelector("[data-weight-entry]");
    const option = Array.from(select.options).find(item => item.value && item.value === day);
    select.value = option ? day : "";
    form.elements.kg.value = option ? option.dataset.kg : "";
    form.querySelector("[data-weight-delete]").disabled = !option;
};
element.addEventListener("change", (event) => {
    const form = event.target.closest(".weight-form");
    if (!form) return;
    if (event.target.matches("[data-weight-entry]") && event.target.value) {
        form.elements.day.value = event.target.value;
        syncEntry(form);
    }
    if (event.target.name === "day") syncEntry(form);
});
element.addEventListener("submit", (event) => {
    const form = event.target;
    if (!form.matches(".weight-form")) return;
    event.preventDefault();
    trigger("click", {
        action: "save", day: form.elements.day.value, kg: form.elements.kg.value,
        period: form.closest(".weight-panel").dataset.weightPeriod,
    });
});
element.addEventListener("click", (event) => {
    const filter = event.target.closest("[data-weight-range]");
    if (filter) {
        const form = filter.closest(".weight-panel").querySelector(".weight-form");
        trigger("click", {action: "filter", period: filter.dataset.weightRange, day: form.elements.day.value});
    }
    const remove = event.target.closest("[data-weight-delete]");
    if (remove && !remove.disabled) {
        const day = remove.form.elements.day.value;
        if (window.confirm(day.split("-").reverse().join(".") + " tarihli kilo kaydı silinsin mi?")) {
            trigger("click", {action: "delete", day, period: remove.closest(".weight-panel").dataset.weightPeriod});
        }
    }
});
"""

WEIGHT_CSS = """
.weight-panel { display:grid; gap:10px; padding:8px; color:var(--brown); }
.weight-summary { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:6px; margin:0; }
.weight-summary > div { padding:8px; border-radius:10px; background:#f8e4ec; }
.weight-summary > div:nth-child(2) { background:#fff4cd; }
.weight-summary > div:nth-child(3) { background:#fff9f1; }
.weight-summary dt { font-size:.78rem; }
.weight-summary dd { margin:3px 0 0; font-weight:700; overflow-wrap:anywhere; }
.weight-filters, .weight-form { display:flex; flex-wrap:wrap; gap:6px; align-items:end; }
.weight-panel :is(button,input,select) { min-height:34px; max-width:100%; padding:4px 8px; border:1px solid #e4c4d5; border-radius:8px; color:var(--brown); background:#fff; }
.weight-panel button[aria-pressed=true], .weight-form button[type=submit] { background:#f3d8e5; }
.weight-panel button:disabled { opacity:.52; }
.weight-form label { display:grid; gap:3px; max-width:100%; font-size:.82rem; }
.weight-form input[name=kg] { width:8ch; }
.weight-chart { border:1px solid #ead5e0; border-radius:10px; padding:8px 14px; background:#fff9f1; }
.weight-axis, .weight-dates { font-size:.75rem; }
.weight-dates { display:flex; justify-content:space-between; }
.weight-plot { position:relative; height:96px; margin:13px 7px; background:repeating-linear-gradient(to top,#ead5e0 0 1px,transparent 1px 24px); }
.weight-point { position:absolute; transform:translate(-50%,50%); width:11px; height:11px; border:2px solid white; border-radius:50%; background:#9d5376; box-shadow:0 0 0 1px #9d5376; }
.weight-point > span { display:none; position:absolute; z-index:1; bottom:12px; left:50%; transform:translateX(-50%); white-space:nowrap; background:white; border:1px solid #ead5e0; border-radius:6px; padding:3px 5px; font-size:.72rem; }
.weight-point:is(:focus,:hover) > span { display:block; }
.weight-point:first-child > span { left:0; transform:none; }
.weight-point:last-child:not(:first-child) > span { left:auto; right:0; transform:none; }
.weight-message { min-height:1em; margin:0; font-size:.84rem; }
.weight-message:empty { display:none; }
"""
