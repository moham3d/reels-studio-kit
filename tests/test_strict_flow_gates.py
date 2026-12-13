import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import flow_json_prompt
import publish_all


def _valid_cover_json(
    title: str = "مدينة تحت الأرض",
    subtitle: str = "اكتشفها راجل بالصدفة وعاشت فيها ٢٠ ألف شخص",
    include_subtitle: bool = True,
    subtitle_height: float = 0.038,
) -> dict:
    elements = [
        {
            "id": "headline",
            "type": "text",
            "text": title,
            "box": {"x": 0.5, "y": 0.055, "width": 0.85, "height": 0.068},
            "styling": "large bold Arabic headline",
            "description": "Large bold Arabic hook headline at the top",
        },
        {
            "id": "main_art",
            "type": "illustration",
            "box": {"x": 0.5, "y": 0.5, "width": 0.9, "height": 0.65},
            "description": "Subterranean ancient stone city carved into volcanic rock",
        },
    ]
    if include_subtitle:
        elements.append(
            {
                "id": "subtitle",
                "type": "text",
                "text": subtitle,
                "box": {"x": 0.5, "y": 0.112, "width": 0.80, "height": subtitle_height},
                "styling": "smaller Arabic description",
                "description": "Smaller Arabic description below the title",
            }
        )
    return {
        "task": "image_generation",
        "aspect_ratio": "9:16",
        "coordinate_system": {
            "origin": "top_left",
            "range": "0.0_to_1.0",
            "box_format": "center_x, center_y, width, height",
        },
        "elements": elements,
    }


def test_prose_prompt_rejected_with_reason():
    res = flow_json_prompt.validate_strict_flow_json(
        "Vertical 9:16 illustration of an underground city",
        require_arabic_text=False,
        role="scene[1]",
    )
    assert res["ok"] is False
    assert res["code"] == "FLOW_PROMPT_NOT_JSON"
    assert res["hint"]
    assert res["guide_url"] == "/reels/api/flow-json/guide"


def test_cover_without_arabic_text_rejected():
    prompt = _valid_cover_json(title="UNDERGROUND CITY", subtitle="HIDDEN FOR CENTURIES")
    res = flow_json_prompt.validate_strict_flow_json(prompt, require_arabic_text=True, role="cover")
    assert res["ok"] is False
    assert res["code"] == "COVER_TEXT_MISSING"
    assert "Arabic" in res["detail"]


def test_cover_without_description_rejected():
    prompt = _valid_cover_json(title="مدينة تحت الأرض", include_subtitle=False)
    res = flow_json_prompt.validate_strict_flow_json(prompt, require_arabic_text=True, role="cover")
    assert res["ok"] is False
    assert res["code"] == "COVER_TITLE_AND_DESCRIPTION_REQUIRED"


def test_cover_with_arabic_hook_accepted():
    prompt = json.dumps(_valid_cover_json("مدينة تحت الأرض", "اكتشفها راجل بالصدفة"), ensure_ascii=False)
    res = flow_json_prompt.validate_strict_flow_json(prompt, require_arabic_text=True, role="cover")
    assert res["ok"] is True
    assert res["code"] == "FLOW_JSON_OK"


def test_publish_key_check_and_browser_fallback():
    keys = publish_all.verify_publish_keys()
    assert set(keys.keys()) == {"youtube", "facebook", "instagram", "tiktok"}
    assert publish_all._should_meta_cdp_fallback(RuntimeError("Token expired")) is True
    assert publish_all._should_meta_cdp_fallback(RuntimeError("Missing final.mp4")) is False
