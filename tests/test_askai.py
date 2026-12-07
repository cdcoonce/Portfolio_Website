"""Ask AI tab: chat panel wired to the live Lambda assistant.

The tab issues a real network call to the Lambda Function URL, so every test
stubs ``**/*.on.aws/**`` and clears (or seeds) localStorage BEFORE navigation.
That means building the page by hand from the ``browser`` + ``base_url``
fixtures rather than using the pre-navigated ``page`` fixture. Pure rate-limit /
markdown logic is covered by the Jest unit suite; here we assert DOM wiring:
greeting render, send-on-click, send-on-Enter, blank guard, the error bubble,
and the rate-limit lockout.
"""

import json

import pytest

from helpers import switch_tab, wait_hydrated

pytestmark = pytest.mark.e2e

STUB_REPLY = "Charles built several Python projects."
ERROR_TEXT = "Sorry, something went wrong. Please try again."


def _reply_ok(route):
    """Fulfill the Lambda call with a successful, stubbed assistant reply."""
    route.fulfill(
        status=200,
        content_type="application/json",
        body=json.dumps({"response": STUB_REPLY}),
    )


def _reply_500(route):
    """Fulfill the Lambda call with a server error to exercise the catch path."""
    route.fulfill(
        status=500,
        content_type="application/json",
        body=json.dumps({"error": "boom"}),
    )


RATE_LIMIT_TEXT = "I'm getting a lot of questions right now. Please try again in a few minutes."


def _reply_429(route):
    """Fulfill the Lambda call with a server-side rate limit (429 + Retry-After)."""
    route.fulfill(
        status=429,
        content_type="application/json",
        headers={"Retry-After": "120"},
        body=json.dumps({"error": "Too many requests. Please try again later."}),
    )


def _open_askai(browser, base_url, *, handler=_reply_ok, init_script="window.localStorage.clear();"):
    """Build a fresh, hydrated page on the Ask AI tab.

    Network stubbing and localStorage seeding are installed BEFORE ``goto`` so
    they are in place for the island's first render.
    """
    pg = browser.new_page()
    pg.route("**/*.on.aws/**", handler)  # set up BEFORE goto
    pg.add_init_script(init_script)
    pg.goto(base_url)
    wait_hydrated(pg)
    switch_tab(pg, "ai")
    return pg


def test_structure_and_greeting(browser, base_url):
    pg = _open_askai(browser, base_url)
    try:
        assert pg.locator('[data-testid="askai"]').is_visible()
        assert pg.locator('[data-testid="askai-input"]').count() == 1
        assert pg.locator('[data-testid="askai-send"]').count() == 1
        messages = pg.locator('[data-testid="askai-messages"]')
        assert messages.is_visible()
        assert messages.get_attribute("role") == "log"
        assert messages.get_attribute("aria-live") == "polite"

        # The conversation opens with exactly one assistant greeting bubble.
        greeting = pg.locator(".bubble--assistant")
        assert greeting.count() == 1
        assert "Charles" in greeting.first.inner_text()
        assert pg.locator('[data-testid="msg-user"]').count() == 0
    finally:
        pg.close()


def test_send_appends_user_and_assistant_bubbles(browser, base_url):
    pg = _open_askai(browser, base_url)
    try:
        question = "What has Charles built with Python?"
        pg.fill('[data-testid="askai-input"]', question)
        pg.click('[data-testid="askai-send"]')

        pg.wait_for_selector('[data-testid="msg-user"]')
        assert pg.locator('[data-testid="msg-user"]').count() == 1
        assert pg.locator(".bubble--user").inner_text() == question

        pg.wait_for_selector(f'.bubble--assistant:has-text("{STUB_REPLY}")')
    finally:
        pg.close()


def test_enter_key_sends(browser, base_url):
    pg = _open_askai(browser, base_url)
    try:
        question = "Tell me about Charles's dashboards."
        inp = pg.locator('[data-testid="askai-input"]')
        inp.fill(question)
        inp.press("Enter")

        pg.wait_for_selector('[data-testid="msg-user"]')
        assert pg.locator(".bubble--user").inner_text() == question
        pg.wait_for_selector(f'.bubble--assistant:has-text("{STUB_REPLY}")')
    finally:
        pg.close()


def test_blank_input_does_not_send(browser, base_url):
    pg = _open_askai(browser, base_url)
    try:
        pg.fill('[data-testid="askai-input"]', "   ")
        pg.click('[data-testid="askai-send"]')
        # Whitespace-only text is trimmed away and never reaches the transcript.
        assert pg.locator('[data-testid="msg-user"]').count() == 0
    finally:
        pg.close()


def test_error_shows_failure_bubble(browser, base_url):
    pg = _open_askai(browser, base_url, handler=_reply_500)
    try:
        pg.fill('[data-testid="askai-input"]', "This request will fail.")
        pg.click('[data-testid="askai-send"]')
        pg.wait_for_selector(f'.bubble--assistant:has-text("{ERROR_TEXT}")')
    finally:
        pg.close()


def test_server_429_shows_friendly_message_and_input_stays_usable(browser, base_url):
    pg = _open_askai(browser, base_url, handler=_reply_429)
    try:
        pg.fill('[data-testid="askai-input"]', "This request will be throttled.")
        pg.click('[data-testid="askai-send"]')
        pg.wait_for_selector(f'.bubble--assistant:has-text("{RATE_LIMIT_TEXT}")')

        # The raw seconds are never shown and the generic error is not used.
        assert "120" not in pg.locator('[data-testid="askai-messages"]').inner_text()
        assert ERROR_TEXT not in pg.locator('[data-testid="askai-messages"]').inner_text()

        # The composer is re-enabled and accepts a new question.
        inp = pg.locator('[data-testid="askai-input"]')
        assert inp.is_enabled()
        inp.fill("Try again please.")
        assert inp.input_value() == "Try again please."
        assert pg.locator('[data-testid="askai-send"]').is_enabled()
    finally:
        pg.close()


def test_rate_limit_locks_input(browser, base_url):
    # Seed the storage window full (25 recent timestamps) before the island
    # mounts, so its rate-limit effect locks the composer on first render.
    seed = (
        "const stamps = Array.from({ length: 25 }, () => Date.now());"
        "window.localStorage.setItem('chat_rate_limit', JSON.stringify(stamps));"
    )
    pg = _open_askai(browser, base_url, init_script=seed)
    try:
        pg.wait_for_function(
            "() => document.querySelector('[data-testid=\"askai-hint\"]')"
            "?.textContent.includes('Rate limit reached')"
        )
        assert pg.locator('[data-testid="askai-input"]').is_disabled()
        assert "Rate limit reached" in pg.locator('[data-testid="askai-hint"]').inner_text()
    finally:
        pg.close()


PRIVACY_TEXT = "Questions are logged to improve this assistant. Please don't include personal information."


def test_privacy_notice_visible_with_exact_text(browser, base_url):
    pg = _open_askai(browser, base_url)
    try:
        notice = pg.locator('[data-testid="askai-privacy"]')
        assert notice.is_visible()
        assert notice.inner_text().strip() == PRIVACY_TEXT
        # Plain text: not an alert or live region.
        assert notice.get_attribute("role") is None
        assert notice.get_attribute("aria-live") is None
    finally:
        pg.close()


def test_privacy_notice_fits_at_mobile_width(browser, base_url):
    pg = browser.new_page(viewport={"width": 375, "height": 812})
    pg.route("**/*.on.aws/**", _reply_ok)
    pg.add_init_script("window.localStorage.clear();")
    pg.goto(base_url)
    wait_hydrated(pg)
    switch_tab(pg, "ai")
    try:
        notice = pg.locator('[data-testid="askai-privacy"]')
        assert notice.is_visible()
        box = notice.bounding_box()
        panel = pg.locator(".askai__panel").bounding_box()
        assert box is not None and panel is not None
        assert box["x"] >= panel["x"] - 0.5
        assert box["x"] + box["width"] <= panel["x"] + panel["width"] + 0.5
        assert pg.evaluate(
            "() => document.documentElement.scrollWidth <= document.documentElement.clientWidth"
        )
        # The input stays on screen horizontally alongside the notice.
        inp = pg.locator('[data-testid="askai-input"]').bounding_box()
        assert inp is not None and inp["x"] >= 0 and inp["x"] + inp["width"] <= 375
    finally:
        pg.close()


def test_header_sublabel_says_grounded_not_trained(browser, base_url):
    pg = _open_askai(browser, base_url)
    try:
        sub = pg.locator(".askai__sub")
        assert sub.inner_text().strip() == "Grounded in my projects, skills & experience"
        assert "Trained" not in pg.locator('[data-testid="askai"]').inner_text()
    finally:
        pg.close()


def test_panel_stays_inside_card_at_mobile_width_with_wide_font(browser, base_url):
    """The card's grid track must not grow past the card (clipped content).

    A wide font stands in for platforms whose fallback fonts are wider, so
    the check does not depend on the machine's installed fonts.
    """
    pg = browser.new_page(viewport={"width": 375, "height": 812})
    pg.route("**/*.on.aws/**", _reply_ok)
    pg.add_init_script("window.localStorage.clear();")
    pg.goto(base_url)
    wait_hydrated(pg)
    switch_tab(pg, "ai")
    try:
        pg.add_style_tag(content="* { font-family: 'Courier New', monospace !important; }")
        pg.wait_for_timeout(300)
        card = pg.locator(".askai").bounding_box()
        assert card is not None
        card_right = card["x"] + card["width"]
        for selector in (
            ".askai__sidebar",
            ".askai__panel",
            ".askai__input-row",
            '[data-testid="askai-input"]',
            '[data-testid="askai-send"]',
            '[data-testid="askai-privacy"]',
        ):
            box = pg.locator(selector).first.bounding_box()
            assert box is not None, selector
            assert box["x"] + box["width"] <= card_right + 0.5, (selector, box, card)
    finally:
        pg.close()
