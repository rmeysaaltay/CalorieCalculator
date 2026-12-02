import re
import shutil
import subprocess

import pytest

import main


def test_analysis_meal_menu_keeps_all_readonly_choices():
    blocks = main.create_demo().config["components"]
    field = next(item["props"] for item in blocks if item["props"].get("elem_id") == "analysis-meal-type")
    assert field["filterable"] is False
    assert [label for label, _ in field["choices"]] == ["Kahvaltı", "Öğle yemeği", "Akşam yemeği", "Ara öğün"]


def test_readonly_meal_keys_cannot_reach_gradio_search():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is needed to exercise the browser key handler")
    listener = re.search(
        r"const mealNavigationKeys = .*?\n    \}, \{capture:true\}\);",
        main.ANIMATION_HEAD,
        re.DOTALL,
    )
    assert listener
    script = """
const assert = require('node:assert/strict');
let keydown, placements = 0;
const placeMealMenu = () => { placements++; };
const requestAnimationFrame = (fn) => fn();
const document = {addEventListener(type, handler, options) {
    assert.equal(type, 'keydown');
    assert.equal(options.capture, true);
    keydown = handler;
}};
""" + listener[0] + """
function simulate(key, inMealMenu) {
    let stopped = false;
    keydown({
        key,
        target: {closest: selector => inMealMenu && selector === '#analysis-meal-type [role="combobox"]'},
        stopPropagation: () => { stopped = true; }
    });
    return stopped;
}
for (const key of ['a', 'Backspace', 'Delete', 'Tab']) assert.equal(simulate(key, true), true);
for (const key of ['ArrowUp', 'ArrowDown', 'Enter', 'Escape', 'Home', 'End']) {
    assert.equal(simulate(key, true), false);
}
assert.equal(simulate('a', false), false);
assert.equal(placements, 6);
"""
    subprocess.run([node, "-e", script], check=True, capture_output=True, text=True)
