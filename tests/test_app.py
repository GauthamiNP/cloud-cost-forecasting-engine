from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import ui
from costengine import generator

APP = str(Path(__file__).parent.parent / "streamlit_app.py")
PAGES = ["overview", "forecast", "anomalies", "budgets", "savings", "what_if", "data"]


def open_page(page, upload=None):
    app = AppTest.from_file(APP, default_timeout=120)
    if upload is not None:
        app.session_state["upload"] = upload
    if page != "overview":  # open the page directly, as a bookmarked link would
        app.switch_page(f"views/{page}.py")
    app.run()
    assert not app.exception, app.exception
    return app


@pytest.mark.parametrize("page", PAGES)
def test_page_renders(page):
    assert open_page(page).title


@pytest.mark.parametrize("page", PAGES[:-1])
def test_page_handles_a_small_export_without_tags(page):
    items, _ = generator.generate(start="2026-10-01", end="2026-10-20")
    small = items[["line_item_usage_start_date", "line_item_product_code",
                   "line_item_unblended_cost"]]
    tidy, _ = ui.ingest.normalize(small)
    open_page(page, {"store": ui.BillingStore(tidy), "id": "small", "name": "small.csv"})


def test_traffic_slider_raises_the_scenario():
    app = open_page("what_if")
    app.slider[0].set_value(50).run()
    assert not app.exception
    values = {m.label: m.value for m in app.metric}
    assert not values["Difference"].startswith("-") and values["Difference"] != "$0"
