"""``ms-settings:`` pages for each ``system.toggle`` setting (shared by backends)."""

from __future__ import annotations

SETTINGS_URIS: dict[str, str] = {
    "wifi": "ms-settings:network-wifi",
    "bluetooth": "ms-settings:bluetooth",
    "dark_mode": "ms-settings:colors",
    "night_light": "ms-settings:nightlight",
    "focus": "ms-settings:focus",  # Windows 10 uses ms-settings:quiethours
    "airplane": "ms-settings:network-airplanemode",
}

__all__ = ["SETTINGS_URIS"]
