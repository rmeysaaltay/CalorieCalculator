"""Meal history transactions and the compact editor."""
from html import escape
from uuid import uuid4

from src.calorie_calculator import calculate_total_calories, get_kcal_value


COLUMNS = "id,user_key,logged_at,meal_type,food_name,grams,calories,batch_id,portion_mode,portion_count"


def find_meal(connection, owner, day, meal_id):
    row = connection.execute(
        f"SELECT {COLUMNS} FROM meals WHERE id=? AND user_key=? AND istanbul_day(logged_at)=?",
        (meal_id, owner, day),
    ).fetchone()
    if not row:
        raise ValueError("Bu öğün kaydı bulunamadı.")
    if not row[7]:
        return [row]
    return connection.execute(
        f"SELECT {COLUMNS} FROM meals WHERE user_key=? AND batch_id=? AND istanbul_day(logged_at)=? ORDER BY id",
        (owner, row[7], day),
    ).fetchall()


def make_draft(action, owner, day, rows):
    return {"action": action, "owner": owner, "day": day, "rows": rows, "token": uuid4().hex}


def validate_components(rows, items, allowed_foods, *, editing):
    if not isinstance(items, list) or len(items) != len(rows):
        raise ValueError("Yemek bilgilerini kontrol et.")
    result = []
    for row, item in zip(rows, items):
        if not isinstance(item, dict):
            raise ValueError("Yemek bilgilerini kontrol et.")
        food = item.get("food") if editing else row[4]
        try:
            grams = float(item.get("grams"))
        except (TypeError, ValueError, OverflowError):
            grams = 0
        if not 1 <= grams <= 5000 or (food not in allowed_foods and food != row[4]):
            raise ValueError("Her yemek için 1–5000 g arasında bir gramaj ve geçerli bir yemek seç.")
        unchanged = food == row[4] and grams == row[5]
        result.append((food, grams, calculate_total_calories(food, grams),
                       row[8] if unchanged else "Gram", row[9] if unchanged else None))
    return result


def save_edit(connection, draft, items, meal_type, allowed_foods):
    connection.execute("BEGIN IMMEDIATE")
    rows = draft["rows"]
    current = find_meal(connection, draft["owner"], draft["day"], rows[0][0])
    if current != rows:
        raise ValueError("Öğün değişti. Düzenlemeyi yeniden aç.")
    values = validate_components(rows, items, allowed_foods, editing=True)
    connection.executemany(
        "UPDATE meals SET meal_type=?, food_name=?, grams=?, calories=?, portion_mode=?, portion_count=? "
        "WHERE id=? AND user_key=?",
        [(meal_type, *item, row[0], draft["owner"]) for row, item in zip(rows, values)],
    )


def render_editor(draft, food_choices, meal_types, message="", items=None, selected_type=None):
    editing = draft["action"] == "edit"
    rows = draft["rows"]
    fields = []
    for index, row in enumerate(rows):
        item = items[index] if isinstance(items, list) and index < len(items) else None
        item = item if isinstance(item, dict) else {}
        food, grams = item.get("food", row[4]), item.get("grams", row[5])
        if editing:
            choices = food_choices if row[4] in {key for _, key in food_choices} else [*food_choices, (row[4], row[4])]
            options = "".join(
                f'<option value="{escape(key)}" data-kcal="{get_kcal_value(key):g}"'
                f'{" selected" if key == food else ""}>{escape(label)}</option>'
                for label, key in choices
            )
            dish = f'<label>Yemek adı<select name="food">{options}</select></label>'
        else:
            label = next((label for label, key in food_choices if key == row[4]), row[4])
            dish = f'<span data-kcal="{get_kcal_value(row[4]):g}">{escape(label)}</span>'
        fields.append(
            f'<div class="meal-editor-item">{dish}<label>Gramaj (g)'
            f'<input name="grams" type="number" value="{escape(str(grams))}" min="1" max="5000" step="any" required>'
            '</label></div>'
        )
    title = "Öğünü düzenle" if editing else "Öğünü tekrar tüket"
    options = "".join(
        f'<option{" selected" if kind == (selected_type or rows[0][3]) else ""}>{kind}</option>'
        for kind in meal_types
    )
    return (
        f'<dialog class="history-editor" aria-labelledby="history-editor-title"><form data-token="{draft["token"]}">'
        f'<h3 id="history-editor-title">{title}</h3><label>Öğün türü<select name="meal_type">{options}</select></label>'
        f'{"".join(fields)}<output aria-live="polite"></output>'
        f'{f"<p role=alert>{escape(message)}</p>" if message else ""}'
        '<div class="history-editor-actions"><button type="button" data-meal-cancel>Vazgeç</button>'
        '<button type="submit">Kaydet</button></div></form></dialog>'
    )


HISTORY_LIST_JS = """
element.addEventListener("click", (event) => {
    const button = event.target.closest("[data-meal-action]");
    if (button) trigger("click", {action: button.dataset.mealAction, id: button.dataset.mealId});
});
"""

HISTORY_EDITOR_JS = """
const preview = (form) => {
    let total = 0;
    for (const row of form.querySelectorAll(".meal-editor-item")) {
        const grams = row.querySelector("input");
        const choice = row.querySelector("select")?.selectedOptions[0] || row.querySelector("[data-kcal]");
        if (!grams.validity.valid) {
            form.querySelector("output").textContent = "";
            return;
        }
        total += Number(choice.dataset.kcal) * Number(grams.value) / 100;
    }
    form.querySelector("output").textContent = "Toplam · " + total.toLocaleString("tr-TR", {maximumFractionDigits: 1}) + " kcal";
};
const open = () => {
    const dialog = element.querySelector("dialog");
    if (!dialog || dialog.open) return;
    preview(dialog.querySelector("form"));
    dialog.showModal();
};
new MutationObserver(open).observe(element, {childList: true, subtree: true});
open();
element.addEventListener("input", (event) => {
    if (event.target.form) preview(event.target.form);
});
const cancel = (dialog) => {
    dialog.close();
    trigger("click", {action: "cancel", token: dialog.querySelector("form").dataset.token});
};
element.addEventListener("cancel", (event) => {
    event.preventDefault();
    cancel(event.target);
}, true);
element.addEventListener("click", (event) => {
    if (event.target.closest("[data-meal-cancel]")) cancel(event.target.closest("dialog"));
});
element.addEventListener("submit", (event) => {
    const form = event.target;
    if (!form.matches("dialog form")) return;
    event.preventDefault();
    const button = form.querySelector("[type=submit]");
    if (button.disabled) return;
    button.disabled = true;
    form.querySelector("[data-meal-cancel]").disabled = true;
    const items = Array.from(form.querySelectorAll(".meal-editor-item"), row => ({
        grams: row.querySelector("input").value, food: row.querySelector("select")?.value,
    }));
    trigger("click", {action: "save", token: form.dataset.token, meal_type: form.elements.meal_type.value, items});
});
"""

HISTORY_CSS = """
#meal-log-view .history-actions { display:inline-flex; gap:3px; flex-shrink:0; }
#meal-log-view .history-actions button {
    width:32px; height:32px; min-width:32px; min-height:32px; padding:0; border-radius:8px; background:#eee7fa; color:#59476b;
}
#meal-history-editor:not(:has(dialog)) { display:none; }
#meal-history-editor { position:absolute; }
#meal-history-editor .history-editor {
    position:fixed; inset:50% auto auto 50%; margin:0; transform:translate(-50%,-50%);
    width:min(440px,calc(100% - 24px)); max-height:calc(100dvh - 24px);
    overflow:auto; padding:16px; border:1px solid #C8B3ED; border-radius:16px; background:#fcf9ff; color:#453752;
}
#meal-history-editor .history-editor::backdrop { background:#30233e55; }
#meal-history-editor :is(form,label) { display:grid; gap:6px; }
#meal-history-editor form { gap:10px; }
#meal-history-editor .meal-editor-item { display:grid; grid-template-columns:minmax(0,1fr) 6.5rem; gap:6px; align-items:end; }
#meal-history-editor :is(input,select,button) {
    min-width:0; max-width:100%; min-height:36px; padding:4px 6px; border:1px solid #dcccee; border-radius:8px;
    background:#fff; color:inherit; font:inherit;
}
#meal-history-editor select { appearance:auto; }
#meal-history-editor .history-editor-actions { display:flex; justify-content:end; gap:6px; }
#meal-history-editor [type=submit] { background:#C8B3ED; }
"""


def delete_with_undo(connection, owner, day, meal_id, now):
    connection.execute("BEGIN IMMEDIATE")
    rows = find_meal(connection, owner, day, meal_id)
    connection.executemany("DELETE FROM meals WHERE id=? AND user_key=?", [(row[0], owner) for row in rows])
    return {**make_draft("undo", owner, day, rows), "expires": now() + 10}


def reserve_operation(connection, owner, key, timestamp):
    return connection.execute(
        "INSERT OR IGNORE INTO meal_save_batches(user_key,batch_id,saved_at) VALUES(?,?,?)",
        (owner, key, timestamp),
    ).rowcount == 1


def restore_deleted(connection, snapshot, now, timestamp):
    connection.execute("BEGIN IMMEDIATE")
    if now() >= snapshot["expires"]:
        return False
    if not reserve_operation(connection, snapshot["owner"], "undo:" + snapshot["token"], timestamp):
        return False
    connection.executemany(
        "INSERT INTO meals(user_key,logged_at,meal_type,food_name,grams,calories,batch_id,portion_mode,portion_count) "
        "VALUES(?,?,?,?,?,?,?,?,?)",
        [row[1:] for row in snapshot["rows"]],
    )
    return True


def render_undo(snapshot):
    return (
        '<div class="history-undo" role="status">Öğün silindi. '
        f'<button type="button" data-meal-undo="{snapshot["token"]}">Geri al</button></div>'
    )


HISTORY_UNDO_JS = """
let timeout;
const start = () => {
    clearTimeout(timeout);
    const toast = element.querySelector(".history-undo");
    if (toast) timeout = setTimeout(() => { toast.hidden = true; }, 10000);
};
new MutationObserver(start).observe(element, {childList: true, subtree: true});
start();
element.addEventListener("click", (event) => {
    const button = event.target.closest("[data-meal-undo]");
    if (!button || button.disabled) return;
    button.disabled = true;
    trigger("click", {token: button.dataset.mealUndo});
});
"""

HISTORY_CSS += """
#meal-history-undo:has(.history-undo:not([hidden])) { position:fixed; bottom:16px; right:16px; width:auto; z-index:30; }
#meal-history-undo:not(:has(.history-undo:not([hidden]))) { display:none; }
#meal-history-undo .history-undo {
    padding:8px 12px; border:1px solid #C8B3ED; border-radius:12px; background:#eee7fa; color:#453752;
}
#meal-history-undo button { margin-left:4px; padding:4px 8px; background:#C8B3ED; color:#453752; font-weight:700; text-decoration:underline; }
"""


def save_repeat(connection, draft, items, meal_type, allowed_foods, timestamp):
    values = validate_components(draft["rows"], items, allowed_foods, editing=False)
    batch = "repeat:" + draft["token"]
    if not reserve_operation(connection, draft["owner"], batch, timestamp):
        return False
    connection.executemany(
        "INSERT INTO meals(user_key,logged_at,meal_type,food_name,grams,calories,batch_id,portion_mode,portion_count) "
        "VALUES(?,?,?,?,?,?,?,?,?)",
        [(draft["owner"], timestamp, meal_type, food, grams, calories, batch, mode, count)
         for food, grams, calories, mode, count in values],
    )
    return True
