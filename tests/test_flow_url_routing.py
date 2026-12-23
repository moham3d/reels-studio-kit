"""Unit tests for separate Flow Videos and Flow Images project URL routing and credit guards."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import flow_bulk_matcher as fbm
import flow_media

VIDEOS_URL = "https://flow.google.com/project/7c03c310-bac0-45c3-aac7-9310c5d42ab7"
IMAGES_URL = "https://flow.google.com/project/bb76c748-12e9-4ab6-9ee6-34e63f514357"


class FakePage:
    def __init__(self, url: str = "about:blank", body_text: str = "Google Flow workspace"):
        self.url = url
        self.body_text = body_text
        self.goto_calls: list[str] = []

    async def goto(self, url: str, **_kwargs):
        self.goto_calls.append(url)
        self.url = url

    async def inner_text(self, _selector: str) -> str:
        return self.body_text


class FakeContext:
    def __init__(self, pages: list[FakePage]):
        self.pages = list(pages)

    async def new_page(self) -> FakePage:
        pg = FakePage()
        self.pages.append(pg)
        return pg


class FakeBrowser:
    def __init__(self, contexts: list[FakeContext]):
        self.contexts = contexts


def test_default_flow_urls_are_separated(monkeypatch):
    monkeypatch.delenv("REELS_FLOW_IMAGES_URL", raising=False)
    monkeypatch.delenv("REELS_FLOW_VIDEOS_URL", raising=False)
    assert flow_media.DEFAULT_FLOW_VIDEOS_URL == VIDEOS_URL
    assert flow_media.DEFAULT_FLOW_IMAGES_URL == IMAGES_URL
    assert flow_media.get_flow_url("image") == IMAGES_URL
    assert flow_media.get_flow_url("images") == IMAGES_URL
    assert flow_media.get_flow_url("flow-images") == IMAGES_URL
    assert flow_media.get_flow_url("cover") == IMAGES_URL
    assert flow_media.get_flow_url("bg") == IMAGES_URL
    assert flow_media.get_flow_url("video") == VIDEOS_URL
    assert flow_media.get_flow_url("videos") == VIDEOS_URL
    assert flow_media.get_flow_url("flow-videos") == VIDEOS_URL
    assert flow_media.get_flow_urls() == {"images": IMAGES_URL, "videos": VIDEOS_URL}

    with pytest.raises(ValueError):
        flow_media.get_flow_url("audio")


def test_env_overrides_are_independent(monkeypatch):
    custom_img = "https://flow.google.com/project/11111111-2222-3333-4444-555555555555"
    custom_vid = "https://flow.google.com/project/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"

    monkeypatch.setenv("REELS_FLOW_IMAGES_URL", custom_img)
    monkeypatch.delenv("REELS_FLOW_VIDEOS_URL", raising=False)
    assert flow_media.get_flow_url("image") == custom_img
    assert flow_media.get_flow_url("video") == VIDEOS_URL

    monkeypatch.setenv("REELS_FLOW_VIDEOS_URL", custom_vid)
    assert flow_media.get_flow_url("image") == custom_img
    assert flow_media.get_flow_url("video") == custom_vid


def test_flow_project_key_normalization():
    k_vid = flow_media._flow_project_key(VIDEOS_URL)
    k_img = flow_media._flow_project_key(IMAGES_URL)
    assert k_vid == "project/7c03c310-bac0-45c3-aac7-9310c5d42ab7"
    assert k_img == "project/bb76c748-12e9-4ab6-9ee6-34e63f514357"
    assert k_vid != k_img
    assert flow_media._flow_project_key(f"{VIDEOS_URL}/edit?tab=1#top") == k_vid
    assert flow_media._flow_project_key(VIDEOS_URL.upper()) == k_vid


def test_find_or_open_flow_page_reuses_exact_project_tab(monkeypatch):
    monkeypatch.delenv("REELS_FLOW_IMAGES_URL", raising=False)
    monkeypatch.delenv("REELS_FLOW_VIDEOS_URL", raising=False)

    vid_tab = FakePage(VIDEOS_URL)
    img_tab = FakePage(IMAGES_URL)
    browser = FakeBrowser([FakeContext([vid_tab, img_tab])])

    got_img = asyncio.run(flow_media._find_or_open_flow_page(browser, media_type="image"))
    got_vid = asyncio.run(flow_media._find_or_open_flow_page(browser, media_type="video"))

    assert got_img is img_tab
    assert got_vid is vid_tab
    assert img_tab.goto_calls == []
    assert vid_tab.goto_calls == []
    assert len(browser.contexts[0].pages) == 2


def test_find_or_open_flow_page_opens_new_tab_without_clobbering_other_project(monkeypatch):
    monkeypatch.delenv("REELS_FLOW_IMAGES_URL", raising=False)
    monkeypatch.delenv("REELS_FLOW_VIDEOS_URL", raising=False)

    async def _fast_sleep(_sec):
        return None

    monkeypatch.setattr(flow_media.asyncio, "sleep", _fast_sleep)

    # Only Videos tab is open -> requesting Images must open a separate tab
    vid_tab = FakePage(VIDEOS_URL)
    ctx = FakeContext([vid_tab])
    browser = FakeBrowser([ctx])

    img_tab = asyncio.run(flow_media._find_or_open_flow_page(browser, media_type="image"))
    assert img_tab is not vid_tab
    assert vid_tab.url == VIDEOS_URL
    assert vid_tab.goto_calls == []
    assert img_tab.url == IMAGES_URL
    assert img_tab.goto_calls == [IMAGES_URL]
    assert len(ctx.pages) == 2

    # Next request for Images reuses the newly opened tab; Videos still reuses vid_tab
    assert asyncio.run(flow_media._find_or_open_flow_page(browser, media_type="image")) is img_tab
    assert asyncio.run(flow_media._find_or_open_flow_page(browser, media_type="video")) is vid_tab


def test_find_or_open_flow_page_reuses_generic_landing_tab(monkeypatch):
    monkeypatch.delenv("REELS_FLOW_IMAGES_URL", raising=False)
    monkeypatch.delenv("REELS_FLOW_VIDEOS_URL", raising=False)

    async def _fast_sleep(_sec):
        return None

    monkeypatch.setattr(flow_media.asyncio, "sleep", _fast_sleep)

    landing = FakePage("https://labs.google/fx/tools/flow")
    ctx = FakeContext([landing])
    browser = FakeBrowser([ctx])

    pg = asyncio.run(flow_media._find_or_open_flow_page(browser, media_type="video"))
    assert pg is landing
    assert pg.url == VIDEOS_URL
    assert pg.goto_calls == [VIDEOS_URL]
    assert len(ctx.pages) == 1


def test_assert_flow_project_blocks_wrong_project_to_protect_credits(monkeypatch):
    monkeypatch.delenv("REELS_FLOW_IMAGES_URL", raising=False)
    monkeypatch.delenv("REELS_FLOW_VIDEOS_URL", raising=False)

    vid_tab = FakePage(VIDEOS_URL)
    img_tab = FakePage(IMAGES_URL)

    # Matching tabs pass
    asyncio.run(flow_media._assert_flow_project(vid_tab, "video"))
    asyncio.run(flow_media._assert_flow_project(img_tab, "image"))

    # Cross-project tabs are strictly blocked before spending credits
    with pytest.raises(flow_media.FlowGenerationError, match="wrong Flow tab"):
        asyncio.run(flow_media._assert_flow_project(vid_tab, "image"))
    with pytest.raises(flow_media.FlowGenerationError, match="wrong Flow tab"):
        asyncio.run(flow_media._assert_flow_project(img_tab, "video"))

    # Auth redirect raises FlowAuthRequiredError
    auth_tab = FakePage("https://accounts.google.com/v3/signin")
    with pytest.raises(flow_media.FlowAuthRequiredError):
        asyncio.run(flow_media._assert_flow_project(auth_tab, "image"))


def test_bulk_matcher_tab_matching_targets_images_project_not_videos():
    assert fbm.DEFAULT_FLOW_IMAGES_URL == IMAGES_URL
    assert fbm._match_flow_tab_url(IMAGES_URL, fbm.DEFAULT_FLOW_IMAGES_URL) is True
    assert fbm._match_flow_tab_url(VIDEOS_URL, fbm.DEFAULT_FLOW_IMAGES_URL) is False
    assert fbm._match_flow_tab_url(VIDEOS_URL, VIDEOS_URL) is True
    assert fbm._match_flow_tab_url(IMAGES_URL, "flow.google.com") is True


def test_normalize_media_key_deduplicates_img_thumb_and_video_src():
    base = "https://flow.google.com/asb/AEOJRHfu1PecFbj8rPHTKLYUs3FCd3hd"
    assert flow_media._normalize_media_key(f"{base}=s512-rw") == base
    assert flow_media._normalize_media_key(f"{base}=s0") == base
    assert flow_media._normalize_media_key(f"{base}?token=abc#frag") == base
    assert flow_media._normalize_media_key(base) == base


class FakeElement:
    def __init__(self, text: str = "", aria: str | None = None, visible: bool = True, disabled: bool = False):
        self._text = text
        self._aria = aria
        self._visible = visible
        self._disabled = disabled
        self.clicks = 0
        self.pressed: list[str] = []

    async def is_visible(self) -> bool:
        return self._visible

    async def is_disabled(self) -> bool:
        return self._disabled

    async def inner_text(self) -> str:
        return self._text

    async def get_attribute(self, name: str):
        if name == "aria-label":
            return self._aria
        return None

    async def click(self):
        self.clicks += 1

    async def press(self, key: str):
        self.pressed.append(key)


class FakeLocator:
    def __init__(self, elements: list[FakeElement]):
        self._elements = elements

    @property
    def first(self) -> FakeElement:
        return self._elements[0] if self._elements else FakeElement(visible=False)

    async def count(self) -> int:
        return len(self._elements)

    def nth(self, idx: int) -> FakeElement:
        return self._elements[idx]


class FakeDomPage(FakePage):
    def __init__(self, url: str, selectors: dict[str, list[FakeElement]]):
        super().__init__(url=url)
        self._selectors = selectors

    def locator(self, selector: str) -> FakeLocator:
        return FakeLocator(self._selectors.get(selector, []))


def test_click_submit_button_ignores_show_thinking_and_suggestion_chips():
    show_thinking = FakeElement(text="Show thinking\narrow_forward_ios", aria=None, visible=True, disabled=False)
    create_chip = FakeElement(text="Create a few versions of an image", aria=None, visible=True, disabled=False)
    create_session = FakeElement(text="edit_square\nCreate new session", aria=None, visible=True, disabled=False)
    real_submit = FakeElement(text="arrow_forward", aria="Start generation", visible=True, disabled=False)

    page = FakeDomPage(
        VIDEOS_URL,
        {
            "button[aria-label='Start generation']": [real_submit],
            "button[type='submit']": [real_submit],
            "button": [show_thinking, create_chip, create_session, real_submit],
        },
    )
    box = FakeElement(visible=True)

    clicked = asyncio.run(flow_media._click_submit_button(page, box))
    assert clicked == "Start generation"
    assert real_submit.clicks == 1
    assert show_thinking.clicks == 0
    assert create_chip.clicks == 0
    assert create_session.clicks == 0


def test_maybe_approve_flow_generation_clicks_exact_approve_only(monkeypatch):
    async def _fast_sleep(_sec):
        return None

    monkeypatch.setattr(flow_media.asyncio, "sleep", _fast_sleep)

    approve = FakeElement(text="check\nApprove", visible=True, disabled=False)
    always_approve = FakeElement(text="check\nAlways approve in project", visible=True, disabled=False)
    reject = FakeElement(text="close\nReject", visible=True, disabled=False)
    disabled_approve = FakeElement(text="Approve", visible=True, disabled=True)

    page = FakeDomPage(
        VIDEOS_URL,
        {"button": [disabled_approve, approve, always_approve, reject]},
    )

    assert asyncio.run(flow_media._maybe_approve_flow_generation(page)) is True
    assert approve.clicks == 1
    assert always_approve.clicks == 0
    assert reject.clicks == 0
    assert disabled_approve.clicks == 0

