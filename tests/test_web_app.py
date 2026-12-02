import importlib.util
import sqlite3
import sys
import tempfile
import types
import unittest
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def load_web_module():
    """Gradio kurulmadan arayüz geri çağrılarını test etmek için küçük bir taklit kullanır."""
    fake_gradio = types.SimpleNamespace(update=lambda **kwargs: kwargs)
    spec = importlib.util.spec_from_file_location("web_main_for_test", PROJECT_ROOT / "main.py")
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {"gradio": fake_gradio}):
        assert spec.loader is not None
        spec.loader.exec_module(module)
    return module


class WebAppCallbackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.web_app = load_web_module()

    def test_manual_calorie_callback_uses_existing_calculator(self):
        total, per_100g, message = self.web_app.calculate_calories_for_selection("baklava", 150)
        self.assertEqual(total, "645.0 kcal")
        self.assertIn("100 g başına: 430.0 kcal", per_100g)
        self.assertNotIn("referans porsiyon", per_100g.lower())
        self.assertIn("yaklaşık", message)

    def test_missing_model_reports_status_without_manual_selection_text(self):
        with patch.object(self.web_app, "is_model_available", return_value=False):
            message = self.web_app.recognize_uploaded_food("meal.jpg", ["baklava"])
        self.assertIn("Fotoğraf analizi şu anda tamamlanamıyor", message)
        self.assertNotIn("Listeden yemek seç", message)

    def test_recognition_shows_turkish_food_name_and_calorie_estimate(self):
        prediction = types.SimpleNamespace(food_name="adana-kebap", confidence=0.93)
        with (
            patch.object(self.web_app, "is_model_available", return_value=True),
            patch.object(self.web_app, "is_inference_available", return_value=True),
            patch.object(self.web_app, "predict_food", return_value=prediction),
            patch.object(self.web_app, "calculate_total_calories", return_value=350.0),
        ):
            message = self.web_app.recognize_uploaded_food("meal.jpg", ["adana-kebap"])
        self.assertIn("Adana Kebap", message)
        self.assertIn("350.0 kcal / 100 g", message)
        self.assertNotIn("güven", message.casefold())

    def test_recognition_returns_dropdown_value_for_selected_food(self):
        prediction = types.SimpleNamespace(food_name="adana-kebap", confidence=0.93)
        with (
            patch.object(self.web_app, "is_model_available", return_value=True),
            patch.object(self.web_app, "is_inference_available", return_value=True),
            patch.object(self.web_app, "predict_food", return_value=prediction),
            patch.object(self.web_app, "calculate_total_calories", return_value=250.0),
        ):
            selected_food, message = self.web_app.recognize_uploaded_food(
                "meal.jpg", ["adana-kebap"], include_food=True
            )
        self.assertEqual(selected_food, "adana-kebap")
        self.assertIn("Adana Kebap", message)

    def test_ui_recognition_callback_updates_dropdown_selection(self):
        prediction = types.SimpleNamespace(food_name="adana-kebap", confidence=0.93)
        with (
            patch.object(self.web_app, "is_model_available", return_value=True),
            patch.object(self.web_app, "is_inference_available", return_value=True),
            patch.object(self.web_app, "predict_food", return_value=prediction),
            patch.object(self.web_app, "calculate_total_calories", return_value=250.0),
        ):
            selection_update, message = self.web_app.recognize_uploaded_food_for_ui("meal.jpg", ["adana-kebap"])
        self.assertEqual(selection_update, {"value": "adana-kebap"})
        self.assertIn("Adana Kebap", message)

    def test_food_choices_only_include_class_names_with_calorie_data(self):
        choices = self.web_app.get_food_choices(["adana-kebap", "olmayan-yemek"])
        self.assertEqual(choices, [("Adana Kebap", "adana-kebap")])

    def test_food_add_menu_contains_all_102_searchable_food_choices_and_live_preview(self):
        choices = self.web_app.get_food_choices(self.web_app.load_class_names())
        self.assertEqual(len(choices), 102)
        preview = self.web_app.render_component_preview("pilav", 150)
        self.assertIn("Pilav", preview)
        self.assertIn("150 g", preview)
        self.assertIn("195.0 kcal", preview)
        empty_preview = self.web_app.render_component_preview(None, 100)
        self.assertIn("Bir yemek seç", empty_preview)

    def test_selected_food_calorie_uses_custom_gram_amount(self):
        result = self.web_app.calculate_selected_food_calories("baklava", 150)
        self.assertIn("Baklava", result)
        self.assertIn("645.0 kcal", result)
        self.assertIn("Porsiyon: 150 g", result)
        self.assertIn("100 g başına: 430.0 kcal", result)

    def test_preset_and_manual_grams_stay_in_sync(self):
        self.assertEqual(self.web_app.sync_grams_from_preset(200, 100), 200)
        self.assertEqual(self.web_app.sync_grams_from_preset(-1, 175), 175)
        self.assertEqual(self.web_app.sync_preset_from_grams(150), {"value": 150})
        self.assertEqual(self.web_app.sync_preset_from_grams(175), {"value": -1})

    def test_empty_photo_has_a_clear_message(self):
        message = self.web_app.recognize_uploaded_food(None, ["baklava"])
        self.assertIn("Lütfen önce JPG, JPEG veya PNG", message)

    def test_refresh_theme_and_auto_analysis_flow_are_present(self):
        self.assertIn("--cream:#FFF9F1", self.web_app.APP_CSS)
        self.assertIn("--lavender:#C8B3ED", self.web_app.APP_CSS)
        self.assertIn("--lavender-dark:#76559E", self.web_app.APP_CSS)
        self.assertIn("button.primary:hover", self.web_app.APP_CSS)
        self.assertIn("IntersectionObserver", self.web_app.ANIMATION_HEAD)
        self.assertIn("prefers-reduced-motion", self.web_app.APP_CSS)
        source = (PROJECT_ROOT / "main.py").read_text(encoding="utf-8")
        self.assertIn('label="Yemek"', source)
        self.assertIn('("100 g", 100)', source)
        self.assertIn('("250 g", 250)', source)
        self.assertIn('("Özel gramaj", -1)', source)
        self.assertIn("image_input.upload(", source)
        self.assertIn("recognize_food_flow", source)
        self.assertIn("Yemeği değiştir", source)
        self.assertIn('gr.Tab("Öğünlerim"', source)
        self.assertNotIn('gr.Tab("Yemek kataloğu"', source)
        self.assertEqual(source.count("with gr.Tab("), 4)
        self.assertNotIn("search_catalog", source)

    def test_analysis_page_has_searchable_food_add_preview_and_daily_save_controls(self):
        source = (PROJECT_ROOT / "main.py").read_text(encoding="utf-8")
        analysis_markup = source.split('with gr.Tab("Yemek analizi"', 1)[1].split(
            'with gr.Tab("Kalori takibim"', 1
        )[0]
        self.assertIn('elem_id="component-add-food"', analysis_markup)
        self.assertIn("filterable=True, num_choices_shown=None", analysis_markup)
        self.assertIn('elem_id="component-preview"', analysis_markup)
        self.assertIn('elem_id="analysis-meal-type"', analysis_markup)
        self.assertIn('elem_id="save-analyzed-meal"', analysis_markup)
        self.assertIn("save_analyzed_meal_for_browser", source)
        self.assertIn("analysis-pending", source)
        self.assertIn('show_progress="hidden"', source)
        self.assertNotIn('show_progress="minimal"', source)
        self.assertNotIn("gr.Progress()", source)

    def test_hero_food_demo_rotates_dishes_without_claiming_real_model_results(self):
        source = (PROJECT_ROOT / "main.py").read_text(encoding="utf-8")
        self.assertIn('id="phone-demo-food"', source)
        self.assertIn('id="phone-demo-food-name"', source)
        self.assertIn('id="phone-demo-calories"', source)
        self.assertNotIn("ÖRNEK SİMÜLASYON", source)
        self.assertNotIn("Dekoratif örnek", source)
        self.assertIn("const startHeroFoodCarousel", self.web_app.ANIMATION_HEAD)
        self.assertIn("prefers-reduced-motion: reduce", self.web_app.ANIMATION_HEAD)
        for dish in ("Baklava", "Adana kebap", "Mantı", "İskender", "Yaprak sarma", "Mercimek çorbası"):
            self.assertIn(dish, self.web_app.ANIMATION_HEAD)
        for animation in ("phone-float", "camera-focus", "phone-scan", "result-pop"):
            self.assertIn(f"@keyframes {animation}", self.web_app.APP_CSS)
        self.assertIn(".phone-demo-photo.is-switching", self.web_app.APP_CSS)

    def test_analysis_page_has_compact_visible_controls_and_truthful_single_food_copy(self):
        source = (PROJECT_ROOT / "main.py").read_text(encoding="utf-8")
        analysis_markup = source.split('with gr.Tab("Yemek analizi"', 1)[1].split(
            'with gr.Tab("Kalori takibim"', 1
        )[0]
        self.assertIn('height=230, elem_id="food-upload"', analysis_markup)
        self.assertIn('"Fotoğrafı analiz et", variant="primary"', analysis_markup)
        self.assertIn("visible=True", analysis_markup)
        self.assertIn("Fotoğraf yüklediğinde yemek otomatik seçilir", analysis_markup)
        self.assertNotIn("prediction-candidates", analysis_markup)
        self.assertNotIn("prediction-candidate-controls", analysis_markup)
        self.assertIn('elem_id="component-summary"', analysis_markup)
        self.assertIn('elem_id="component-add-row"', analysis_markup)
        self.assertIn('elem_id="component-rows"', analysis_markup)
        self.assertIn('elem_id="component-editor"', analysis_markup)
        self.assertIn('elem_id="component-remove"', analysis_markup)
        self.assertIn('gr.Button("−"', analysis_markup)
        self.assertIn('gr.Button("+"', analysis_markup)
        self.assertNotIn("Satır seç", analysis_markup)
        self.assertNotIn("Satırı güncelle", analysis_markup)
        self.assertNotIn("Düzenlemeyi uygula", analysis_markup)
        self.assertIn(".component-total-card", self.web_app.APP_CSS)
        self.assertIn("#component-add-row", self.web_app.APP_CSS)
        self.assertIn("#component-rows label:hover", self.web_app.APP_CSS)

    def test_component_row_selector_exposes_food_portion_calories_for_edit_or_remove(self):
        components = self.web_app.add_food_component([], "baklava", 150)
        _state, _summary, component_choice, selected_food, grams, editor_visibility, _message = self.web_app._component_editor_view(components)
        option_label = component_choice["choices"][0][0]
        self.assertIn("Baklava", option_label)
        self.assertIn("150 g", option_label)
        self.assertIn("645 kcal", option_label)
        self.assertEqual(component_choice["value"], "baklava")
        self.assertEqual(selected_food["value"], "baklava")
        self.assertEqual(grams, 150)
        self.assertEqual(editor_visibility["visible"], True)

    def test_analysis_total_summary_is_present_even_before_food_selection(self):
        summary = self.web_app.render_component_total([])
        self.assertIn("Toplam kalori", summary)
        self.assertIn("0.0 kcal", summary)

    def test_inline_component_edit_and_portion_buttons_update_calories_immediately(self):
        components = self.web_app.add_food_component([], "baklava", 100)
        selected = self.web_app._select_component_for_edit("baklava", components)
        self.assertEqual(selected[0], {"value": "baklava"})
        self.assertEqual(selected[1], 100)
        self.assertEqual(selected[2], {"visible": True})

        edited = self.web_app._edit_component_from_ui(components, "baklava", "pilav", 150)
        self.assertEqual(edited[0][0]["food_name"], "pilav")
        self.assertEqual(edited[0][0]["grams"], 150)
        self.assertIn("195.0 kcal", edited[1])
        self.assertEqual(edited[3], {"value": "pilav"})

        primary_edit = self.web_app._edit_component_from_ui(
            components, "baklava", "pilav", 150, "baklava",
        )
        self.assertIn("Pilav", primary_edit[7])
        self.assertEqual(primary_edit[8], {"value": "pilav"})
        self.assertEqual(primary_edit[9], "pilav")
        increased = self.web_app._adjust_component_from_ui(primary_edit[0], "pilav", 150, 25, "pilav")
        self.assertEqual(increased[0][0]["grams"], 175)
        self.assertEqual(increased[0][0]["calories"], 227.5)
        removed = self.web_app._remove_component_from_ui(increased[0], "pilav", "pilav")
        self.assertEqual(removed[0], [])
        self.assertIn("0.0 kcal", removed[1])
        self.assertEqual(removed[9], None)

    def test_portion_change_keeps_the_selected_component_row_and_total_in_sync(self):
        components = self.web_app.components_from_predictions(
            SimpleNamespace(food_name="baklava", confidence=0.95), 100,
        )
        result, updated_components, summary = self.web_app.refresh_analysis_components(
            "baklava", 150, "Gram", 1, 200, components, "baklava",
        )
        self.assertIn("645.0 kcal", result)
        self.assertEqual(updated_components[0]["grams"], 150.0)
        self.assertEqual(updated_components[0]["calories"], 645.0)
        self.assertIn("150 g", summary)
        self.assertIn("645.0 kcal", summary)

    def test_auto_recognition_returns_calories_without_manual_food_prompt(self):
        with (
            patch.object(self.web_app, "is_model_available", return_value=True),
            patch.object(self.web_app, "is_inference_available", return_value=True),
            patch.object(self.web_app, "predict_food", return_value=types.SimpleNamespace(food_name="baklava", confidence=0.95)),
        ):
            selection, status, change_button, hint, retry, result = self.web_app.recognize_food_flow(
                "meal.jpg", 150, "Gram", 1, 200, ["baklava"]
            )
        self.assertEqual(selection, {"value": "baklava", "visible": True})
        self.assertEqual(change_button, {"visible": False})
        self.assertEqual(hint, {"visible": False})
        self.assertEqual(retry, {"visible": True})
        self.assertIn("645.0 kcal", result)
        self.assertIn("150 g", result)
        self.assertIn("otomatik güncellenir", status)

    def test_auto_recognition_exposes_manual_fallback_when_model_is_unavailable(self):
        with (
            patch.object(self.web_app, "is_model_available", return_value=False),
            patch.object(self.web_app, "is_inference_available", return_value=False),
        ):
            selection, status, change_button, hint, retry, result = self.web_app.recognize_food_flow(
                "meal.jpg", 100, "Gram", 1, 200, ["baklava"]
            )
        self.assertEqual(selection, {"value": None, "visible": True})
        self.assertIn("fotoğraf analizi şu anda tamamlanamıyor", status.lower())
        self.assertEqual(change_button, {"visible": False})
        self.assertEqual(hint, {"visible": True})
        self.assertEqual(retry, {"visible": True})
        self.assertIn("listeden seç", result.lower())

    def test_meal_add_delete_and_tracking_views_use_saved_values(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(self.web_app, "TRACKING_DB", Path(directory) / "tracking.sqlite3"):
                request = SimpleNamespace(session_hash="tracking-test")
                status, meals_html, choices, dashboard_html, statistics_html = self.web_app.add_meal_to_log_for_ui(
                    "baklava", 150, "Gram", 1, 200, "Kahvaltı", request
                )
                self.assertEqual(status, "Öğün günlük takibe eklendi.")
                self.assertIn("645 kcal", meals_html)
                self.assertIn('data-count="645"', dashboard_html)
                self.assertIn("son 7 gün", statistics_html.casefold())
                self.assertEqual(len(choices["choices"]), 1)

                delete_status, _, meals_after_delete, dashboard_after_delete, _ = self.web_app.delete_meal_entry(
                    choices["choices"][0][1], request
                )
                self.assertEqual(delete_status, "Öğün kaydı silindi.")
                self.assertNotIn("645 kcal", meals_after_delete)
                self.assertIn('data-count="0"', dashboard_after_delete)

    def test_meals_view_filters_selected_date_and_keeps_meal_groups(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(self.web_app, "TRACKING_DB", Path(directory) / "tracking.sqlite3"):
                request = SimpleNamespace(session_hash="date-filter-user")
                other_request = SimpleNamespace(session_hash="date-filter-other")
                today = date.today().isoformat()
                past = (date.today() - timedelta(days=3)).isoformat()
                self.web_app.add_meal_to_log("baklava", 100, "Gram", 1, 200, "Kahvaltı", request)
                self.web_app.add_meal_to_log("pilav", 100, "Gram", 1, 200, "Öğle yemeği", request)
                self.web_app.add_meal_to_log("baklava", 100, "Gram", 1, 200, "Kahvaltı", other_request)
                with self.web_app._tracking_connection() as connection:
                    own_id = connection.execute(
                        "SELECT id FROM meals WHERE user_key=? AND food_name='baklava'", ("date-filter-user",)
                    ).fetchone()[0]
                    connection.execute("UPDATE meals SET logged_at=? WHERE id=?", (past, own_id))

                past_html = self.web_app.render_meals(request, past)
                today_html = self.web_app.render_meals(request, today)
                self.assertIn("Baklava", past_html)
                self.assertNotIn("Pilav", past_html)
                self.assertIn("Kahvaltı", past_html)
                self.assertIn("Akşam yemeği", past_html)
                self.assertIn("Pilav", today_html)
                self.assertNotIn("Baklava", today_html)
                self.assertEqual(len(self.web_app.meal_delete_choices(request, past)), 1)
                self.assertNotIn("Baklava", self.web_app.render_meals(other_request, past))

    def test_meal_edit_recalculates_calories_and_refreshes_dashboard_and_statistics(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(self.web_app, "TRACKING_DB", Path(directory) / "tracking.sqlite3"):
                request = SimpleNamespace(session_hash="edit-owner")
                other_request = SimpleNamespace(session_hash="edit-other")
                self.web_app.add_meal_to_log("baklava", 100, "Gram", 1, 200, "Kahvaltı", request)
                with self.web_app._tracking_connection() as connection:
                    meal_id = connection.execute(
                        "SELECT id FROM meals WHERE user_key=?", ("edit-owner",)
                    ).fetchone()[0]

                status, meals, _choices, dashboard, statistics = self.web_app.update_meal_entry(
                    meal_id, "pilav", 200, date.today().isoformat(), request
                )
                self.assertEqual(status, "Öğün kaydı güncellendi.")
                self.assertIn("200 g", meals)
                self.assertIn("260 kcal", meals)
                self.assertIn('data-count="260"', dashboard)
                self.assertIn("260</b>", statistics)

                denied_update = self.web_app.update_meal_entry(
                    meal_id, "baklava", 100, date.today().isoformat(), other_request
                )
                self.assertEqual(denied_update[0], "Bu öğün kaydı bulunamadı.")
                denied_delete = self.web_app.delete_meal_entry(
                    meal_id, other_request, date.today().isoformat()
                )
                self.assertEqual(denied_delete[0], "Bu öğün kaydı bulunamadı.")
                with self.web_app._tracking_connection() as connection:
                    row = connection.execute(
                        "SELECT user_key, food_name, grams, calories FROM meals WHERE id=?", (meal_id,)
                    ).fetchone()
                self.assertEqual(row, ("edit-owner", "pilav", 200.0, 260.0))

                deleted = self.web_app.delete_meal_entry(meal_id, request, date.today().isoformat())
                self.assertEqual(deleted[0], "Öğün kaydı silindi.")
                self.assertIn('data-count="0"', deleted[3])

    def test_daily_goal_defaults_persists_per_user_and_updates_tracking_views(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(self.web_app, "TRACKING_DB", Path(directory) / "tracking.sqlite3"):
                request = SimpleNamespace(session_hash="goal-user")
                browser_id = "a" * 32
                other_browser_id = "b" * 32
                self.assertEqual(self.web_app.load_daily_calorie_goal(browser_id), 2000)
                self.web_app.add_meal_to_log("baklava", 100, "Gram", 1, 200, "Kahvaltı", request)
                status, dashboard, statistics = self.web_app.save_daily_calorie_goal(1800, browser_id, request)
                self.assertEqual(status, "Günlük kalori hedefin kaydedildi.")
                self.assertEqual(self.web_app.load_daily_calorie_goal(browser_id), 1800)
                self.assertEqual(self.web_app.load_daily_calorie_goal(other_browser_id), 2000)
                self.assertIn('data-count="1800"', dashboard)
                self.assertIn("/ 1.800 kcal", statistics)
                self.assertIn("hedefinden 1370 kcal kaldı", statistics)

                # Re-opening the SQLite-backed accessor represents a page reload.
                self.assertEqual(self.web_app.load_daily_calorie_goal(browser_id), 1800)
                with self.web_app._tracking_connection() as connection:
                    self.assertEqual(connection.execute("SELECT COUNT(*) FROM meals").fetchone()[0], 1)

    def test_saved_meals_survive_browser_refresh_with_new_gradio_session_without_duplicates(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(self.web_app, "TRACKING_DB", Path(directory) / "tracking.sqlite3"):
                browser_id = "e" * 32
                first_request = SimpleNamespace(session_hash="session-before-refresh")
                saved = self.web_app.save_analyzed_meal_for_browser(
                    [{"food_name": "pilav", "grams": 175}], "Öğle yemeği",
                    browser_id, "first-save", first_request,
                )
                self.assertIn("günlük öğünlerine kaydedildi", saved[0])
                self.assertIn("175 g", saved[2])
                self.assertIn("228 kcal", saved[2])

                # F5 creates a different Gradio session hash; the browser ID is stable.
                refreshed_request = SimpleNamespace(session_hash="session-after-refresh")
                loaded = self.web_app.initialize_user_tracking(browser_id, refreshed_request)
                self.assertIn("175 g", loaded[3])
                self.assertIn("228 kcal", loaded[3])
                self.assertEqual(len(loaded[4]["choices"]), 1)
                with self.web_app._tracking_connection() as connection:
                    self.assertEqual(connection.execute("SELECT COUNT(*) FROM meals").fetchone()[0], 1)

                second = self.web_app.save_analyzed_meal_for_browser(
                    [{"food_name": "baklava", "grams": 80}], "Ara öğün",
                    browser_id, "second-save", refreshed_request,
                )
                self.assertIn("Seçtiğin 1 yemek", second[0])
                reloaded = self.web_app.initialize_user_tracking(browser_id, first_request)
                self.assertIn("175 g", reloaded[3])
                self.assertIn("228 kcal", reloaded[3])
                self.assertIn("80 g", reloaded[3])
                self.assertIn("344 kcal", reloaded[3])
                with self.web_app._tracking_connection() as connection:
                    self.assertEqual(connection.execute("SELECT COUNT(*) FROM meals").fetchone()[0], 2)

    def test_registered_gradio_save_reload_and_restart_use_persistent_sqlite_owner(self):
        import gradio

        with tempfile.TemporaryDirectory() as directory:
            database_path = Path(directory) / "tracking.sqlite3"
            request = SimpleNamespace(session_hash="temporary-session-before-refresh")
            with patch.object(self.web_app, "TRACKING_DB", database_path):
                # This record represents a session-keyed save made after v1 had
                # already run; v2 must recover it without dropping the row.
                with self.web_app._tracking_connection() as connection:
                    connection.execute(
                        "INSERT INTO app_migrations(migration_key) VALUES(?)",
                        ("stable_browser_meal_owner_v1",),
                    )
                    connection.execute(
                        "INSERT INTO meal_save_batches(user_key,batch_id,saved_at) VALUES(?,?,?)",
                        ("short-session", "legacy-batch", "2026-01-01T00:00:00+00:00"),
                    )
                self.web_app.add_meal_to_log(
                    "baklava", 100, "Gram", 1, 200, "Kahvaltı", request,
                )

                with patch.object(self.web_app, "gr", gradio):
                    app = self.web_app.create_demo()
                callbacks = [item.fn for item in app.fns.values()]
                save_callback = next(fn for fn in callbacks if fn.__name__ == "save_analyzed_meal_for_browser")
                load_callback = next(fn for fn in callbacks if fn.__name__ == "initialize_user_tracking")

                saved = save_callback(
                    [
                        {"food_name": "pilav", "grams": 200},
                        {"food_name": "anne-koftesi", "grams": 150},
                    ],
                    "Öğle yemeği", None, "test-batch-token-0000000000000000", request,
                )
                self.assertIn("Seçtiğin 2 yemek", saved[0])
                browser_id = saved[-1]
                self.assertEqual(len(browser_id), 32)

                # Close and reopen SQLite directly: two components were written
                # as separate rows, with separate grams and calculated calories.
                connection = sqlite3.connect(str(database_path))
                saved_rows = connection.execute(
                    "SELECT food_name,grams,calories FROM meals WHERE user_key=? ORDER BY food_name",
                    (browser_id,),
                ).fetchall()
                self.assertEqual(len(saved_rows), 2)
                self.assertEqual({row[0] for row in saved_rows}, {"pilav", "anne-koftesi"})
                self.assertIn(("pilav", 200.0, 260.0), saved_rows)
                self.assertEqual(connection.execute("PRAGMA integrity_check").fetchone()[0], "ok")
                connection.close()

                # A page reload claims the leftover legacy session row and then
                # reads every current meal from SQLite under the browser ID.
                reloaded = load_callback(browser_id, SimpleNamespace(session_hash="after-refresh"))
                self.assertIn("Baklava", reloaded[3])
                self.assertIn("Pilav", reloaded[3])
                self.assertIn("200 g", reloaded[3])
                self.assertIn("Anne Köftesi", reloaded[3])
                with sqlite3.connect(str(database_path)) as connection:
                    self.assertEqual(
                        connection.execute("SELECT COUNT(*) FROM meals WHERE user_key=?", (browser_id,)).fetchone()[0],
                        3,
                    )
                    self.assertEqual(
                        connection.execute("SELECT COUNT(*) FROM app_migrations WHERE migration_key='stable_browser_meal_owner_v2'").fetchone()[0],
                        1,
                    )
                    self.assertEqual(
                        connection.execute("SELECT COUNT(*) FROM meal_save_batches WHERE user_key=? AND batch_id='legacy-batch'", (browser_id,)).fetchone()[0],
                        1,
                    )

                # Reimporting the app simulates a process restart; its registered
                # load callback still finds the same rows without duplicates.
                restarted = load_web_module()
                with patch.object(restarted, "gr", gradio):
                    restarted_app = restarted.create_demo()
                restarted_load = next(
                    item.fn for item in restarted_app.fns.values()
                    if getattr(item.fn, "__name__", "") == "initialize_user_tracking"
                )
                with patch.object(restarted, "TRACKING_DB", database_path):
                    after_restart = restarted_load(browser_id, SimpleNamespace(session_hash="after-restart"))
                self.assertIn("Baklava", after_restart[3])
                self.assertIn("Pilav", after_restart[3])
                with sqlite3.connect(str(database_path)) as connection:
                    self.assertEqual(connection.execute("SELECT COUNT(*) FROM meals").fetchone()[0], 3)

    def test_local_tracking_recovers_browser_and_session_records_and_latest_goal(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "tracking.sqlite3"
            with patch.object(self.web_app, "TRACKING_DB", database):
                browser_owner = "a" * 32
                old_session = SimpleNamespace(session_hash="old-session")
                self.web_app.add_components_to_log_for_ui(
                    [{"food_name": "baklava", "grams": 100}],
                    "Kahvaltı", old_session, user_key=browser_owner,
                )
                self.web_app.add_meal_to_log("pilav", 100, "Gram", 1, 200, "Öğle yemeği", old_session)
                self.web_app.save_daily_calorie_goal(2100, browser_owner, old_session)
                owner = self.web_app.LOCAL_TRACKING_OWNER
                for session in ("refreshed", "new-browser"):
                    goal, dashboard, statistics, meals, _ = self.web_app.initialize_user_tracking(
                        owner, SimpleNamespace(session_hash=session)
                    )
                    self.assertEqual(goal, 2100)
                    self.assertIn('data-count="560"', dashboard)
                    self.assertIn("2.100", statistics)
                    self.assertIn("Baklava", meals)
                    self.assertIn("Pilav", meals)
                with sqlite3.connect(database) as connection:
                    self.assertEqual(
                        connection.execute("SELECT id, user_key FROM meals ORDER BY id").fetchall(),
                        [(1, owner), (2, owner)],
                    )

    def test_tracking_calendar_filters_istanbul_days_and_keeps_combination_totals(self):
        import gradio

        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "calendar.sqlite3"
            with patch.object(self.web_app, "TRACKING_DB", database):
                owner = self.web_app.LOCAL_TRACKING_OWNER
                request = SimpleNamespace(session_hash="calendar-test")
                with self.web_app._tracking_connection() as connection:
                    connection.executemany(
                        "INSERT INTO meals(user_key,logged_at,meal_type,food_name,grams,calories,batch_id) "
                        "VALUES(?,?,?,?,?,?,?)",
                        [
                            (owner, "2025-12-31T21:30:00+00:00", "Akşam yemeği", "pilav", 200, 260, "combo"),
                            (owner, "2026-01-01T00:30:00+03:00", "Akşam yemeği", "anne-koftesi", 150, 375, "combo"),
                            ("other-user", "2026-01-02", "Kahvaltı", "baklava", 100, 430, None),
                        ],
                    )
                def click(action, day, state=None):
                    event = gradio.EventData(None, {"action": action, "date": day})
                    return self.web_app.select_tracking_calendar(owner, state, request, event)

                html, state = click("day", "2026-01-01")
                self.assertIn("1 Ocak 2026, Perşembe", html)
                self.assertIn('data-count="635"', html)
                self.assertIn('data-calendar-day="2026-01-01" aria-label="1 Ocak 2026, yemek kaydı var" aria-pressed="true"', html)
                self.assertIn("Güncel kalori hedefi", html)
                self.assertIn("Pirinç Pilavı", html)
                self.assertIn("200 g", html)
                self.assertIn("Anne Köftesi", html)
                self.assertIn("Kombinasyon toplamı <b>635 kcal", html)
                self.assertIn('data-calendar-month="2025-12-01"', html)
                self.assertIn('data-calendar-month="2026-02-01"', html)

                html, state = click("month", "2025-12-01", state)
                self.assertIn("Aralık 2025", html)
                self.assertIn("1 Ocak 2026, Perşembe", html)
                self.assertNotIn("calendar-dot", html)
                html, _ = click("day", "2026-01-02", state)
                self.assertIn("Bu tarihte yemek kaydı bulunmuyor.", html)
                self.assertIn('data-count="0"', html)
                self.assertNotIn("Baklava", html)

    def test_tracking_calendar_refreshes_markers_after_save_and_delete(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "calendar.sqlite3"
            with patch.object(self.web_app, "TRACKING_DB", database):
                owner = self.web_app.LOCAL_TRACKING_OWNER
                request = SimpleNamespace(session_hash="calendar-save")
                today = self.web_app._today()
                state = (today.isoformat(), today.replace(day=1).isoformat())
                saved = self.web_app.save_analyzed_meal_for_browser(
                    [{"food_name": "pilav", "grams": 100}], "Kahvaltı", owner, "calendar-batch",
                    request, selected_date="2025-12-31", calendar_state=state,
                )
                self.assertIn("calendar-dot", saved[4])
                self.assertIn('data-count="130"', saved[4])
                reloaded = self.web_app.initialize_user_tracking(owner, SimpleNamespace(session_hash="new-session"))
                self.assertIn("calendar-dot", reloaded[1])
                restarted_module = load_web_module()
                with patch.object(restarted_module, "TRACKING_DB", database):
                    self.assertIn("calendar-dot", restarted_module.initialize_user_tracking(owner, request)[1])
                meal_id = self.web_app._meal_entries(owner, today.isoformat())[0][0]
                deleted = self.web_app.delete_meal_entry_for_browser(meal_id, today, owner, request, state)
                self.assertNotIn("calendar-dot", deleted[3])
                self.assertIn("Bu tarihte yemek kaydı bulunmuyor.", deleted[3])

    def test_all_registered_gradio_events_hide_automatic_progress_ui(self):
        import gradio

        with patch.object(self.web_app, "gr", gradio):
            app = self.web_app.create_demo()
        self.assertTrue(app.config["dependencies"])
        self.assertTrue(all(item.get("show_progress") == "hidden" for item in app.config["dependencies"]))

    def test_first_browser_load_claims_legacy_session_keyed_meals_once(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(self.web_app, "TRACKING_DB", Path(directory) / "tracking.sqlite3"):
                legacy_request = SimpleNamespace(session_hash="old-ephemeral-session")
                self.web_app.add_meal_to_log(
                    "pilav", 175, "Gram", 1, 200, "Öğle yemeği", legacy_request,
                )
                browser_id = "f" * 32
                loaded = self.web_app.initialize_user_tracking(
                    browser_id, SimpleNamespace(session_hash="refreshed-session")
                )
                self.assertIn("175 g", loaded[3])
                self.assertIn("228 kcal", loaded[3])
                with self.web_app._tracking_connection() as connection:
                    self.assertEqual(connection.execute("SELECT COUNT(*) FROM meals").fetchone()[0], 1)
                    self.assertEqual(connection.execute("SELECT DISTINCT user_key FROM meals").fetchone()[0], browser_id)

    def test_daily_goal_rejects_invalid_values_without_overwriting_saved_goal(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(self.web_app, "TRACKING_DB", Path(directory) / "tracking.sqlite3"):
                request = SimpleNamespace(session_hash="goal-validation")
                browser_id = "c" * 32
                self.web_app.save_daily_calorie_goal(2200, browser_id, request)
                status, _dashboard, _statistics = self.web_app.save_daily_calorie_goal(0, browser_id, request)
                self.assertIn("500 ile 10.000 kcal", status)
                self.assertEqual(self.web_app.load_daily_calorie_goal(browser_id), 2200)

    def test_statistics_use_real_user_rows_for_7_and_30_day_metrics_and_goal(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(self.web_app, "TRACKING_DB", Path(directory) / "tracking.sqlite3"):
                request = SimpleNamespace(session_hash="stats-owner")
                today = date.today()
                rows = [
                    (today.isoformat(), "Kahvaltı", "pilav", 100, 1200),
                    (today.isoformat(), "Öğle yemeği", "baklava", 100, 1200),
                    ((today - timedelta(days=1)).isoformat(), "Öğle yemeği", "baklava", 100, 1000),
                    ((today - timedelta(days=2)).isoformat(), "Akşam yemeği", "sulu-kuru-fasulye-yemegi", 100, 2000),
                    ((today - timedelta(days=3)).isoformat(), "Ara öğün", "pilav", 100, 100),
                    ((today - timedelta(days=31)).isoformat(), "Akşam yemeği", "baklava", 100, 999),
                ]
                with self.web_app._tracking_connection() as connection:
                    connection.executemany(
                        "INSERT INTO meals(user_key, logged_at, meal_type, food_name, grams, calories) "
                        "VALUES(?,?,?,?,?,?)",
                        [("stats-owner", *row) for row in rows]
                        + [("someone-else", today.isoformat(), "Kahvaltı", "baklava", 100, 5000)],
                    )
                browser_id = "d" * 32
                self.web_app.save_daily_calorie_goal(2000, browser_id, request)
                html = self.web_app.render_statistics(request, browser_id)
                self.assertIn("GÜNLÜK ORTALAMA", html)
                self.assertIn("183", html)  # 5,500 kcal / 30 calendar days
                self.assertIn("HAFTALIK TOPLAM", html)
                self.assertIn("5500", html)
                self.assertIn("AYLIK TOPLAM", html)
                self.assertIn("SON 30 GÜN", html)
                self.assertIn("2/30 gün", html)
                self.assertIn("Hedef altı: 28 gün", html)
                self.assertIn("Hedef üstü: 1 gün", html)
                self.assertIn("2 kez", html)
                self.assertNotIn("5.000 kcal", html)

    def test_statistics_and_meal_views_tolerate_invalid_legacy_numeric_values(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(self.web_app, "TRACKING_DB", Path(directory) / "tracking.sqlite3"):
                request = SimpleNamespace(session_hash="invalid-legacy-row")
                with self.web_app._tracking_connection() as connection:
                    connection.execute(
                        "INSERT INTO meals(user_key, logged_at, meal_type, food_name, grams, calories) "
                        "VALUES(?,?,?,?,?,?)",
                        ("invalid-legacy-row", date.today().isoformat(), "Kahvaltı", "baklava", "bozuk", "bozuk"),
                    )
                dashboard = self.web_app.render_dashboard(request)
                statistics = self.web_app.render_statistics(request)
                meals = self.web_app.render_meals(request)
                self.assertIn('data-count="0"', dashboard)
                self.assertIn("GÜNLÜK ORTALAMA", statistics)
                self.assertIn("Baklava", meals)
                self.assertIn("0 g", meals)

    def test_two_component_meal_uses_database_calories_without_duplicate_foods(self):
        components = self.web_app.add_food_component([], "sulu-kuru-fasulye-yemegi", 180)
        components = self.web_app.add_food_component(components, "pilav", 150)
        # Adding the same dish combines its grams instead of counting it twice.
        components = self.web_app.add_food_component(components, "pilav", 50)
        self.assertEqual(len(components), 2)
        self.assertEqual(components[1]["grams"], 200)
        # 180g beans (234 kcal) + 200g pilaf (260 kcal) = 494 kcal.
        summary = self.web_app.render_component_summary(components)
        self.assertIn("234.0 kcal", summary)
        self.assertIn("260.0 kcal", summary)
        self.assertIn("494.0 kcal", summary)

    def test_component_model_supports_single_and_multiple_predictions_with_optional_metadata(self):
        single = self.web_app.components_from_predictions(
            SimpleNamespace(food_name="baklava", confidence=0.91), 150
        )
        self.assertEqual(len(single), 1)
        self.assertEqual(single[0]["food_name"], "baklava")
        self.assertEqual(single[0]["grams"], 150.0)
        self.assertEqual(single[0]["confidence"], 0.91)
        self.assertEqual(single[0]["calories"], 645.0)
        self.assertIsNone(single[0]["bbox"])

        multiple = self.web_app.components_from_predictions([
            {"food_name": "baklava", "confidence": 0.9, "grams": 120, "bbox": [1, 2, 30, 40]},
            {"food_name": "pilav", "confidence": 0.8, "grams": 200},
        ])
        self.assertEqual([item["grams"] for item in multiple], [120.0, 200.0])
        self.assertEqual(multiple[0]["bbox"], (1.0, 2.0, 30.0, 40.0))
        self.assertIsNone(multiple[1]["bbox"])
        self.assertEqual(sum(item["calories"] for item in multiple), 776.0)
        self.assertIn("776.0 kcal", self.web_app.render_component_summary(multiple))

    def test_component_name_can_be_corrected_removed_and_calories_recomputed(self):
        components = self.web_app.add_food_component(
            [], "baklava", 100, confidence=0.9, bbox=(10, 20, 30, 40)
        )
        components = self.web_app.update_food_component(
            components, "baklava", 150, new_food_name="pilav"
        )
        self.assertEqual(len(components), 1)
        self.assertEqual(components[0]["food_name"], "pilav")
        self.assertEqual(components[0]["grams"], 150.0)
        self.assertEqual(components[0]["calories"], 195.0)
        self.assertIsNone(components[0]["confidence"])
        self.assertEqual(components[0]["bbox"], (10.0, 20.0, 30.0, 40.0))
        components = self.web_app.remove_food_component(components, "pilav")
        self.assertEqual(components, [])

    def test_component_rejects_unknown_food_and_duplicate_add_keeps_merge_behavior(self):
        with self.assertRaises((ValueError, KeyError)):
            self.web_app.add_food_component([], "not-a-real-food", 100)
        components = self.web_app.add_food_component([], "pilav", 100, confidence=0.7)
        components = self.web_app.add_food_component(components, "pilav", 50)
        self.assertEqual(len(components), 1)
        self.assertEqual(components[0]["grams"], 150.0)
        self.assertEqual(components[0]["confidence"], 0.7)

    def test_two_component_meal_is_saved_once_and_reflected_in_meals_dashboard_and_statistics(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(self.web_app, "TRACKING_DB", Path(directory) / "tracking.sqlite3"):
                request = SimpleNamespace(session_hash="multi-component-test")
                components = [
                    {"food_name": "sulu-kuru-fasulye-yemegi", "grams": 180},
                    {"food_name": "pilav", "grams": 150},
                ]
                status, meals, _choices, dashboard, statistics = self.web_app.add_components_to_log_for_ui(
                    components, "Öğle yemeği", request, batch_id="save-once"
                )
                self.assertEqual(status, "Seçtiğin 2 yemek günlük öğünlerine kaydedildi · Öğle yemeği.")
                self.assertIn("234 kcal", meals)
                self.assertIn("195 kcal", meals)
                self.assertIn('data-count="429"', dashboard)
                self.assertIn("429", statistics)
                self.assertIn("Kuru Fasulye", self.web_app.render_meals(request, date.today()))
                with self.web_app._tracking_connection() as connection:
                    rows = connection.execute(
                        "SELECT meal_type, food_name, grams, calories, logged_at FROM meals WHERE user_key=? ORDER BY id",
                        ("multi-component-test",),
                    ).fetchall()
                self.assertEqual(len(rows), 2)
                self.assertTrue(all(row[0] == "Öğle yemeği" for row in rows))
                self.assertTrue(all("T" in row[4] for row in rows))

                duplicate_status, *_ = self.web_app.add_components_to_log_for_ui(
                    components, "Öğle yemeği", request, batch_id="save-once"
                )
                self.assertIn("az önce kaydedildi", duplicate_status)
                self.assertEqual(len(self.web_app._meal_entries("multi-component-test", date.today().isoformat())), 2)

    def test_empty_or_invalid_meal_cannot_be_saved(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(self.web_app, "TRACKING_DB", Path(directory) / "tracking.sqlite3"):
                request = SimpleNamespace(session_hash="invalid-save-test")
                status, *_ = self.web_app.add_components_to_log_for_ui([], "Öğle yemeği", request)
                self.assertIn("Yemek ekle", status)
                status, *_ = self.web_app.add_components_to_log_for_ui(
                    [{"food_name": "pilav", "grams": 100}], "Atıştırma", request,
                )
                self.assertIn("öğle, akşam", status)
                self.assertEqual(self.web_app._meal_entries("invalid-save-test"), [])

    def test_analysis_save_callback_persists_and_refreshes_all_tracking_views(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(self.web_app, "TRACKING_DB", Path(directory) / "tracking.sqlite3"):
                request = SimpleNamespace(session_hash="analysis-save-test")
                result = self.web_app.save_analyzed_meal_for_browser(
                    [{"food_name": "pilav", "grams": 150}], "Kahvaltı", "", "save-token", request,
                )
                self.assertIn("günlük öğünlerine kaydedildi", result[0])
                self.assertEqual(result[0], result[1])
                self.assertIn("Pilav", result[2])
                self.assertIn('data-count="195"', result[4])
                self.assertIn("195", result[5])
                self.assertEqual(result[6], [])
                self.assertIn("0.0 kcal", result[7])
                self.assertNotEqual(result[13], "save-token")
                self.assertEqual(len(result[-1]), 32)
                rows = self.web_app._meal_entries(result[-1], date.today().isoformat())
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0][1:4], ("Kahvaltı", "pilav", 150.0))

    def test_component_gram_update_remove_and_single_food_flow(self):
        components = self.web_app.add_food_component([], "baklava", 100)
        components = self.web_app.add_food_component(components, "pilav", 150)
        components = self.web_app.update_food_component(components, "pilav", 200)
        self.assertEqual(self.web_app.render_component_summary(components).count("kcal</strong>"), 3)
        components = self.web_app.remove_food_component(components, "pilav")
        self.assertEqual(len(components), 1)
        self.assertEqual(components[0]["food_name"], "baklava")
        self.assertEqual(components[0]["grams"], 100.0)
        self.assertIn("430.0 kcal", self.web_app.render_component_summary(components))

    def test_single_classifier_prediction_seeds_one_editable_component(self):
        progress_updates = []
        progress = lambda value, **kwargs: progress_updates.append((value, kwargs.get("desc")))
        with (
            patch.object(self.web_app, "is_model_available", return_value=True),
            patch.object(self.web_app, "is_inference_available", return_value=True),
            patch.object(self.web_app, "predict_food", return_value=types.SimpleNamespace(food_name="baklava", confidence=0.95)),
        ):
            result = self.web_app._recognize_meal_flow("meal.jpg", 150, "Gram", 1, 200, ["baklava"], progress)
        self.assertEqual(result[6][0]["food_name"], "baklava")
        self.assertEqual(result[6][0]["grams"], 150.0)
        self.assertEqual(result[6][0]["confidence"], 0.95)
        self.assertIsNone(result[6][0]["bbox"])
        self.assertIn("645.0 kcal", result[5])
        self.assertEqual(result[8], "baklava")
        self.assertEqual(progress_updates, [(0, "Yemeğin analiz ediliyor..."), (1, "Analiz tamamlandı")])

    def test_internal_analysis_errors_are_logged_but_not_shown_to_users(self):
        with (
            patch.object(self.web_app, "is_model_available", return_value=True),
            patch.object(self.web_app, "is_inference_available", return_value=True),
            patch.object(self.web_app, "predict_food", side_effect=self.web_app.PredictionError("YOLO failed at /private/path/model.pt")),
            self.assertLogs(self.web_app.LOGGER, level="ERROR"),
        ):
            message = self.web_app.recognize_uploaded_food("meal.jpg", ["baklava"])
        self.assertIn("Yemek analizi şu anda tamamlanamadı", message)
        self.assertNotIn("YOLO", message)
        self.assertNotIn("/private/path", message)

    def test_registered_gradio_upload_callback_routes_prediction_into_food_and_calories(self):
        import gradio

        with patch.object(self.web_app, "gr", gradio):
            demo = self.web_app.create_demo()
        photo_callbacks = [
            binding for binding in demo.fns.values()
            if getattr(binding.fn, "__name__", "") in {
                "recognize_uploaded_meal", "reset_analysis_for_upload", "clear_photo_analysis",
            }
        ]
        self.assertEqual(len(photo_callbacks), 5)
        for binding in photo_callbacks:
            expected = 15 if binding.fn.__name__ == "clear_photo_analysis" else 14
            self.assertEqual(len(binding.outputs), expected)
        callback = next(
            binding.fn for binding in photo_callbacks
            if binding.fn.__name__ == "recognize_uploaded_meal"
        )
        prediction = [
            types.SimpleNamespace(food_name=name, confidence=confidence)
            for name, confidence in (("baklava", 0.95), ("pilav", 0.72), ("anne-koftesi", 0.61))
        ]
        with (
            patch.object(self.web_app, "is_model_available", return_value=True),
            patch.object(self.web_app, "is_inference_available", return_value=True),
            patch.object(self.web_app, "predict_food", return_value=prediction),
        ):
            outputs = callback("/tmp/gradio-upload.jpg", 150, "Gram", 1, 200)

        self.assertEqual(len(outputs), 14)
        self.assertEqual(outputs[0], {"value": "baklava", "visible": True})
        self.assertEqual(outputs[8], "baklava")
        self.assertEqual([item["food_name"] for item in outputs[6]], ["baklava"])
        self.assertEqual(outputs[6][0]["grams"], 150.0)
        self.assertIn("645.0 kcal", outputs[5])

    def test_manual_correction_keeps_other_foods_and_their_portions(self):
        components = self.web_app.add_food_component([], "baklava", 150, confidence=0.95)
        components = self.web_app.add_food_component(components, "pilav", 100)
        result = self.web_app._manual_food_component_flow(
            "lahmacun", 150, "Gram", 1, 200, components, "baklava",
        )
        self.assertEqual([item["food_name"] for item in result[3]], ["pilav", "lahmacun"])
        self.assertEqual([item["grams"] for item in result[3]], [100.0, 150.0])
        self.assertEqual([item["calories"] for item in result[3]], [130.0, 375.0])
        self.assertEqual(result[5], "lahmacun")
        self.assertIn("505.0 kcal", result[4])

    def test_clearing_photo_clears_the_image_prediction_and_components(self):
        outputs = self.web_app.clear_photo_analysis()
        self.assertEqual(len(outputs), 15)
        self.assertIsNone(outputs[0]["value"])
        self.assertIsNone(outputs[1]["value"])
        self.assertEqual(outputs[7], [])
        self.assertIsNone(outputs[9])

    def test_new_upload_clears_stale_results_before_analysis_starts(self):
        outputs = self.web_app.reset_analysis_for_upload()
        self.assertEqual(len(outputs), 14)
        self.assertIsNone(outputs[0]["value"])
        self.assertIn('class="analysis-pending"', outputs[1])
        self.assertEqual(outputs[5], "")
        self.assertEqual(outputs[6], [])
        self.assertIsNone(outputs[8])

if __name__ == "__main__":
    unittest.main()
