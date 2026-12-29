"""Publisher-Only Studio capabilities descriptor."""

STUDIO_VERSION = "2.0.0-publisher"

CAPABILITIES = {
    "version": STUDIO_VERSION,
    "mode": "publisher_only",
    "retains_only": ["cover", "platform_urls", "metadata"],
    "temp_video_exception": "instagram_scheduled_only",
    "ingestion_modes": ["multipart_upload", "video_url", "local_path"],
    "platforms": {
        "youtube": {"via": "api_only", "supports_native_schedule": True, "supports_reschedule": True, "supports_delete": True},
        "facebook": {"via": "api_with_cdp_fallback", "supports_native_schedule": True, "supports_reschedule": True, "supports_delete": True},
        "instagram": {"via": "api_with_cdp_fallback", "supports_native_schedule": False, "supports_local_temp_schedule": True, "supports_delete": True},
        "tiktok": {"via": "cdp_only", "supports_native_schedule": False, "supports_reschedule": False, "supports_delete": True},
    },
    "agent_keys": {
        "prefix": "rsk_",
        "channel_scoped": True,
        "supports_in_place_update": True,
    },
}
