from datetime import date
from types import SimpleNamespace

import main


def test_today_meal_chart_excludes_previous_days(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "TRACKING_DB", tmp_path / "tracking.sqlite3")
    monkeypatch.setattr(main, "_today", lambda: date(2026, 11, 27))
    owner = main.LOCAL_TRACKING_OWNER
    with main._tracking_connection() as connection:
        connection.executemany(
            "INSERT INTO meals(user_key, logged_at, meal_type, food_name, grams, calories) VALUES(?,?,?,?,?,?)",
            [
                (owner, "2026-11-26", "Öğle yemeği", "baklava", 100, 430),
                (owner, "2026-11-27", "Öğle yemeği", "ayran", 100, 35),
            ],
        )
    html = main.render_statistics(SimpleNamespace(session_hash=owner))
    daily_chart = html.split('class="simple-chart daily-chart">', 1)[1].split("</article>", 1)[0]
    monthly_distribution = html.split('class="meal-distribution">', 1)[1].split("</article>", 1)[0]
    assert 'title="Öğle yemeği: 35 kcal"' in daily_chart
    assert '465 kcal' in monthly_distribution


def test_corrupt_image_exits_analysis_and_clears_previous_result(tmp_path):
    corrupt = tmp_path / "bozuk.jpg"
    corrupt.write_bytes(b"invalid image")
    demo = main.create_demo()
    recognition = [block for block in demo.fns.values() if block.fn and block.fn.__name__ == "recognize_uploaded_meal"]
    assert len(recognition) == 2
    for block in recognition:
        assert block.preprocess is False
        outputs = block.fn({"path": str(corrupt), "orig_name": corrupt.name}, 100, "Gram", 1, 200)
        assert len(outputs) == len(block.outputs)
        assert outputs[0]["value"] is None
        assert "Fotoğraf okunamadı" in outputs[1]
        assert outputs[6] == []
        assert "0.0 kcal" in outputs[7]


def test_clearing_photo_cancels_pending_analysis_and_waits_for_running_analysis():
    demo = main.create_demo()
    callbacks = {
        index: block for index, block in demo.fns.items()
        if block.fn and block.fn.__name__ in {
            "reset_analysis_for_upload", "recognize_uploaded_meal", "clear_photo_analysis",
        }
    }
    assert len({block.concurrency_id for block in callbacks.values()}) == 1
    jobs = {index for index, block in callbacks.items() if block.fn.__name__ != "clear_photo_analysis"}
    assert any(set(dep["cancels"]) == jobs for dep in demo.get_config_file()["dependencies"])
