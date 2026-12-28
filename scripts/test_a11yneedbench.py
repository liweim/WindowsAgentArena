"""Verify all generated pages, then exercise the site in Chromium over HTTP."""
from collections import Counter
from functools import partial, lru_cache
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
from threading import Thread
from urllib.parse import urlsplit

from bs4 import BeautifulSoup
from PIL import Image

from build_a11yneedbench import ROOT, EXAMPLES, RESULTS, SITE, GROUPS, PAPER, SHOW_ALL_TASKS, screenshot_source, paper_references, task_path

@lru_cache(maxsize=None)
def read_html(path):
    return BeautifulSoup(path.read_text(encoding="utf-8"), "html.parser")


def check_files():
    tasks = [json.loads(p.read_text()) for p in EXAMPLES.rglob("*.json")]
    tasks.sort(key=lambda task: (GROUPS.index(task["user_group"]), task["id"]))
    home = read_html(SITE / "index.html")
    cards = home.select(".task-card")
    assert len(tasks) == 159
    refs = paper_references(PAPER.read_text())
    featured = [task for task in tasks if task_path(task) in refs]
    assert len(featured) == 29
    assert "cognitive/management-training_session_calendar" in refs
    sony_source, sony_step = screenshot_source("hearing/consumption-sony_alpha")
    assert sony_step == 0
    assert sony_source == RESULTS / "hearing/consumption-sony_alpha/operations/step_0.png"
    published = tasks if SHOW_ALL_TASKS else featured
    expected_keys = {task_path(task) for task in published}
    assert len(cards) == len(published)
    assert Counter(card["data-group"] for card in cards) == Counter(task["user_group"] for task in published)
    assert bool(home.select(".scope-filter")) == SHOW_ALL_TASKS
    if SHOW_ALL_TASKS:
        assert home.select_one(".gallery-footnote") is None
    else:
        assert home.select_one(".gallery-footnote").get_text() == "The full task gallery will be available after the paper is accepted."
    assert not list((SITE / "initial-images").rglob("*.png"))
    assert not home.select("#task-count, .stats, .group-filter span, .scope-filter span")
    assert not home.select(".hero-links")
    assert not (SITE / "code.html").exists()
    assert not (SITE / "code.md").exists()
    assert not (SITE / "code-assets").exists()
    for folder, suffix in (("images", ".png"), ("thumbnails", ".webp"), ("tasks", ".html")):
        actual = {str(path.relative_to(SITE / folder).with_suffix("")) for path in (SITE / folder).rglob(f"*{suffix}")}
        assert actual == expected_keys, (folder, actual - expected_keys, expected_keys - actual)
    assert sum(not card.has_attr("hidden") for card in cards) == 29
    for card, task in zip(cards, published):
        key = task_path(task)
        assert card.a["href"] == f"tasks/{key}.html"
        path = SITE / card.a["href"]
        detail = read_html(path)
        assert [node.get_text() for node in detail.select(".instruction")] == [task["instruction"]]
        assert detail.select_one("dd").get_text() == task["id"]
        assert "Paper appearance" not in [label.get_text() for label in detail.select("dt")]
        original = SITE / "images" / f"{key}.png"
        source, screenshot_step = screenshot_source(key)
        assert original.read_bytes() == source.read_bytes()
        if screenshot_step:
            assert detail.select_one("#initial").get_text() == "Task interface"
            image_note = detail.select_one(".image-note")
            assert image_note.get_text() == "Task material shown during early execution."
            assert image_note.a is None
        else:
            assert detail.select_one("#initial").get_text() == "Initial interface"
            assert detail.select_one(".image-note") is None
        assert not detail.select(".breadcrumb, .eyebrow")
        assert len(detail.select(f'a[href="../../images/{key}.png"]')) == 1
        assert not detail.select('a[href*="initial-images"]')
        with Image.open(original) as image:
            image.verify()
        with Image.open(SITE / card.img["src"]) as thumbnail:
            assert thumbnail.size == (400, 250)
            thumbnail.verify()
        assert (path.parent / detail.select_one(".full-image img")["src"]).resolve() == original
        assert (card["data-paper"] == "true") == (key in refs)
        scopes = {"all": tasks} if SHOW_ALL_TASKS else {}
        if key in refs:
            scopes["paper"] = featured
        assert len(detail.select(".task-nav")) == len(scopes)
        assert all(link.get_text() == "Task gallery" for link in detail.select(".back-link"))
        for scope, sequence in scopes.items():
            index = sequence.index(task)
            for rel, offset in (("prev", -1), ("next", 1)):
                expected = SITE / "tasks" / f"{task_path(sequence[(index + offset) % len(sequence)])}.html"
                links = detail.select(f'nav[data-nav-scope="{scope}"] a[rel="{rel}"]')
                assert len(links) == 1
                for link in links:
                    assert (path.parent / urlsplit(link["href"]).path).resolve() == expected
                    assert urlsplit(link["href"]).query == ("scope=all" if scope == "all" else "")
    for path in SITE.rglob("*.html"):
        soup = read_html(path)
        assert soup.html["lang"] == "en"
        assert not soup.select(".brand")
        for node in soup.select("[href], [src]"):
            value = node.get("href", node.get("src"))
            parsed = urlsplit(value)
            if parsed.scheme:
                assert parsed.scheme in ("http", "https", "mailto")
                continue
            target = (path.parent / parsed.path).resolve() if parsed.path else path
            assert target.is_file() and target.is_relative_to(SITE), (path, value)
            if parsed.fragment and target.suffix == ".html":
                assert read_html(target).find(id=parsed.fragment), (path, value)
    rows = home.select("#results-table tbody tr")
    assert [r.th.get_text() for r in rows] == ["CoAct-1", "Agent S3", "HiSA", "LocalLoop", "CondiGUI"]
    expected_means = [
        [8.8, 18.9, 34.9, 10.1, 46.5, 2.4, 7.7, 10.3, 15.4, 378.8, 34.5, 29.9],
        [20.4, 44.3, 51.6, 23.9, 46.3, 13.1, 21.8, 21.8, 25.6, 689.0, 33.5, 19.5],
        [25.2, 52.8, 51.3, 27.7, 47.7, 34.5, 30.8, 16.7, 17.9, 248.3, 27.1, 13.0],
        [28.3, 50.9, 55.3, 22.6, 55.6, 35.7, 25.6, 26.9, 24.4, 275.9, 29.0, 11.1],
        [48.1, 60.7, 70.8, 12.6, 79.3, 47.6, 47.4, 43.6, 53.8, 420.6, 28.1, None],
    ]
    for row, expected in zip(rows, expected_means):
        assert [float(td["data-sort"]) if td["data-sort"] else None for td in row.select("td")] == expected
    print(f"PASS: {len(published)} independent pages, exact instructions, PNG byte equality, {len(published)} thumbnails, exact published scope, screenshot overrides and simplified task pages, gallery footnote, navigation, all internal URLs, Table 3 cells.", flush=True)


def check_browser():
    from playwright.sync_api import sync_playwright

    class QuietHandler(SimpleHTTPRequestHandler):
        def log_message(self, *_args):
            pass

    # Test both the repository subpath and a standalone publication root.
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(QuietHandler, directory=str(ROOT)))
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_port}/{SITE.relative_to(ROOT).as_posix()}/index.html"
    standalone = ThreadingHTTPServer(("127.0.0.1", 0), partial(QuietHandler, directory=str(SITE)))
    standalone_thread = Thread(target=standalone.serve_forever, daemon=True)
    standalone_thread.start()
    standalone_url = f"http://127.0.0.1:{standalone.server_port}/index.html"
    try:
        with sync_playwright() as playwright:
            options = {}
            if os.environ.get("CHROMIUM_EXECUTABLE"):
                options["executable_path"] = os.environ["CHROMIUM_EXECUTABLE"]
            browser = playwright.chromium.launch(**options)
            page = browser.new_page(viewport={"width": 1440, "height": 1000})
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.on("response", lambda response: errors.append(response.url) if response.status >= 400 else None)
            for homepage_url in (standalone_url, url):
                page.goto(homepage_url)
                assert page.locator(".hero-links").count() == 0
                assert page.locator(".task-card:visible").count() == 29
            print("PASS: Both serving modes display the gallery without a Code button.", flush=True)
            assert page.locator(".task-card:visible").count() == 29
            dimensions = page.locator("main").evaluate("(main) => ({width: main.clientWidth, left: main.getBoundingClientRect().left, right: innerWidth - main.getBoundingClientRect().right})")
            assert dimensions["width"] == 1040
            assert dimensions["left"] == dimensions["right"] == 200
            assert page.locator(".table-scroll").evaluate("(table) => table.scrollWidth === table.clientWidth")
            if not SHOW_ALL_TASKS:
                assert page.locator(".gallery-footnote").inner_text() == "The full task gallery will be available after the paper is accepted."
            if SHOW_ALL_TASKS:
                assert page.locator('.scope-filter[data-scope="paper"]').get_attribute("aria-pressed") == "true"
            else:
                assert page.locator(".scope-filter").count() == 0
                page.goto(url + "?scope=all")
                assert page.locator(".task-card:visible").count() == 29
                assert page.request.get(url.replace("index.html", "tasks/visual/communication-add_contact.html")).status == 404
                assert page.request.get(url.replace("index.html", "tasks/cognitive/management-training_session_calendar.html")).status == 200
                page.goto(url)
            page.locator(".task-card:visible a").first.click()
            assert page.locator(".back-link:visible").inner_text() == "Task gallery"
            assert page.locator(".task-nav:visible").count() == 1
            starting = page.url
            page.locator('nav:visible a[rel="prev"]').first.click()
            assert page.locator(".back-link:visible").inner_text() == "Task gallery"
            page.locator('nav:visible a[rel="next"]').first.click()
            assert page.url == starting
            page.locator(".back-link:visible").first.click()
            assert page.locator(".task-card:visible").count() == 29
            if SHOW_ALL_TASKS:
                page.locator('.scope-filter[data-scope="all"]').click()
                assert page.locator(".task-card:visible").count() == 159
            counts = Counter(page.locator(".task-card:visible").evaluate_all("(cards) => cards.map(c => c.dataset.group)"))
            for group in GROUPS:
                page.locator(f'.group-filter[data-group="{group}"]').click()
                assert page.locator(".task-card:visible").count() == counts[group]
            page.locator('.group-filter[data-group="all"]').click()
            sample = json.loads((EXAMPLES / "visual/service-accessible_parking_renewal_notice.json").read_text())
            page.locator("#search").fill(sample["id"])
            assert page.locator(".task-card:visible").count() == 1
            wrong_difficulty = next(d for d in ("easy", "medium", "hard") if d != sample["difficulty"])
            page.locator("#difficulty").select_option(wrong_difficulty)
            assert page.locator("#empty").is_visible()
            page.locator("#difficulty").select_option(sample["difficulty"])
            assert page.locator(".task-card:visible").count() == 1
            page.locator("#domain").select_option(sample["category"])
            assert page.locator(".task-card:visible").count() == 1
            page.locator(".task-card:visible a").click()
            assert page.locator(".instruction").count() == 1
            assert page.locator(".full-image img").evaluate("(img) => img.complete && img.naturalWidth === 1280")
            assert page.locator(".task-nav:visible").count() == 1
            assert page.locator('.image-note a').count() == 0
            page.screenshot(path="/tmp/a11yneedbench-detail.png")
            detail_url = page.url
            page.locator('nav:visible a[rel="next"]').first.click()
            assert page.url != detail_url
            page.locator('nav:visible a[rel="prev"]').first.click()
            assert page.url == detail_url
            page.locator(".back-link:visible").first.click()
            assert page.locator(".task-card:target:visible").count() == 1
            if SHOW_ALL_TASKS:
                assert page.locator(".task-card:visible").count() == 159
                assert "scope=all" in page.url
                page.locator('.scope-filter[data-scope="paper"]').click()
            assert page.locator(".task-card:visible").count() == 29
            page.goto(url)
            for column in range(13):
                button = page.locator(f'button[data-column="{column}"]')
                for _ in range(2):
                    button.click()
                    direction = button.locator("..").get_attribute("aria-sort")
                    values = page.locator("#results-table tbody tr").evaluate_all(
                        f"(rows) => rows.map(r => r.cells[{column}].dataset.sort)")
                    if "" in values:
                        assert values[-1] == ""
                        values.pop()
                    if column:
                        values = list(map(float, values))
                    assert values == sorted(values, reverse=direction == "descending"), (column, direction, values)
            page.goto(url)
            page.screenshot(path="/tmp/a11yneedbench-desktop.png")
            page.locator("#tasks").scroll_into_view_if_needed()
            page.screenshot(path="/tmp/a11yneedbench-gallery.png")
            page.set_viewport_size({"width": 390, "height": 844})
            page.goto(url)
            assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
            page.locator(".task-card:visible a").first.click()
            page.wait_for_load_state("load")
            page.locator(".full-image img").wait_for(state="visible")
            assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
            page.screenshot(path="/tmp/a11yneedbench-mobile.png")
            assert not errors, errors
            print(f"PASS: Chromium {browser.version}, standalone and subpath gallery, 29 paper tasks, full gallery setting {SHOW_ALL_TASKS}, scoped navigation, gallery filters/search, all 13 sortable columns in both directions, mobile layout, zero page/HTTP errors.", flush=True)
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        standalone.shutdown()
        standalone.server_close()


if __name__ == "__main__":
    check_files()
    check_browser()
