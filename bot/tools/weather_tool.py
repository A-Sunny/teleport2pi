"""
TelePort2PI — Weather Tool
Provides: weather

Current conditions + a few days of forecast for a place, via Open-Meteo
(free, no API key): geocoding.open-meteo.com for the place lookup and
api.open-meteo.com for the forecast.

Registered SAFE (no confirmation) and always on when agent mode is on —
no installer prompt, no config flag. Plain urllib, no new dependency.
"""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

logger = logging.getLogger(__name__)

_GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"
_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
_USER_AGENT = "TelePort2PI/2.0 (weather tool)"

# WMO weather codes (subset) → human description (Open-Meteo docs)
_WMO_CODES = {
    0: "Clear sky", 1: "Mainly clear", 2: "Partly cloudy", 3: "Overcast",
    45: "Fog", 48: "Depositing rime fog",
    51: "Light drizzle", 53: "Moderate drizzle", 55: "Dense drizzle",
    56: "Light freezing drizzle", 57: "Dense freezing drizzle",
    61: "Slight rain", 63: "Moderate rain", 65: "Heavy rain",
    66: "Light freezing rain", 67: "Heavy freezing rain",
    71: "Slight snow", 73: "Moderate snow", 75: "Heavy snow",
    77: "Snow grains",
    80: "Slight rain showers", 81: "Moderate rain showers", 82: "Violent rain showers",
    85: "Slight snow showers", 86: "Heavy snow showers",
    95: "Thunderstorm", 96: "Thunderstorm with slight hail",
    99: "Thunderstorm with heavy hail",
}


def _describe(code) -> str:
    try:
        code = int(code)
    except (TypeError, ValueError):
        return "Unknown"
    return _WMO_CODES.get(code, f"Code {code}")


def _get_json(url: str, timeout: int) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (fixed Open-Meteo hosts)
        return json.loads(resp.read().decode("utf-8", "replace"))


def _num(value, ndigits: int = 0):
    """Format a number, or 'n/a' when absent."""
    if value is None:
        return "n/a"
    try:
        return f"{float(value):.{ndigits}f}"
    except (TypeError, ValueError):
        return "n/a"


def _fmt_place(place: dict) -> str:
    parts = [place.get("name", "Unknown place")]
    if place.get("admin1"):
        parts.append(str(place["admin1"]))
    if place.get("country"):
        parts.append(str(place["country"]))
    # De-duplicate while preserving order ("Singapore, Singapore")
    seen, out = set(), []
    for p in parts:
        if p not in seen:
            seen.add(p)
            out.append(p)
    return ", ".join(out)


def make_weather_tools(timeout: int = 15) -> dict:
    """Return weather handler."""

    def weather(location: str, days: int = 3) -> dict:
        """Current weather + forecast for *location* (city/place name)."""
        location = (location or "").strip()
        if not location:
            return {"success": False, "error": "location is required (e.g. 'Tokyo' or 'Paris, France')."}

        days = max(1, min(int(days or 3), 7))

        try:
            # 1) Geocode the place name → lat/lon
            geo_url = _GEOCODING_URL + "?" + urllib.parse.urlencode(
                {"name": location, "count": 1, "language": "en", "format": "json"}
            )
            geo = _get_json(geo_url, timeout)
            results = geo.get("results") or []
            if not results:
                return {
                    "success": False,
                    "error": f"Couldn't find a place matching '{location}'. Try a city name like 'Tokyo' or 'Paris, France'.",
                }
            place = results[0]
            lat, lon = place.get("latitude"), place.get("longitude")
            if lat is None or lon is None:
                return {"success": False, "error": f"No coordinates found for '{location}'."}
            place_name = _fmt_place(place)
            tz_name = place.get("timezone") or "UTC"

            # 2) Forecast for those coordinates
            params = {
                "latitude": lat,
                "longitude": lon,
                "current": "temperature_2m,relative_humidity_2m,apparent_temperature,is_day,weather_code,wind_speed_10m,wind_direction_10m,pressure_msl",
                "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
                "timezone": "auto",
                "forecast_days": days,
            }
            fc_url = _FORECAST_URL + "?" + urllib.parse.urlencode(params)
            data = _get_json(fc_url, timeout)
        except urllib.error.HTTPError as e:
            return {"success": False, "error": f"Weather service HTTP {e.code}: {e.reason}"}
        except urllib.error.URLError as e:
            return {"success": False, "error": f"Weather service unreachable: {e.reason}"}
        except Exception as e:
            logger.warning("weather tool failed for %r: %s", location, e)
            return {"success": False, "error": f"Weather lookup failed: {e}"}

        lines: list[str] = [f"Weather for {place_name} ({tz_name})"]

        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        lines.append(f"Time: {now_iso}")

        current = data.get("current") or {}
        if current:
            desc = _describe(current.get("weather_code"))
            lines.append(
                f"Now: {desc}, {_num(current.get('temperature_2m'), 1)}°C "
                f"(feels like {_num(current.get('apparent_temperature'), 1)}°C), "
                f"humidity {_num(current.get('relative_humidity_2m'))}%, "
                f"wind {_num(current.get('wind_speed_10m'), 1)} km/h, "
                f"pressure {_num(current.get('pressure_msl'), 0)} hPa"
            )

        daily = data.get("daily") or {}
        times = daily.get("time") or []
        codes = daily.get("weather_code") or []
        highs = daily.get("temperature_2m_max") or []
        lows = daily.get("temperature_2m_min") or []
        precip = daily.get("precipitation_probability_max") or []
        if times:
            lines.append("")
            lines.append("Forecast:")
            for i, day in enumerate(times):
                desc = _describe(codes[i]) if i < len(codes) else "Unknown"
                hi = _num(highs[i], 1) if i < len(highs) else "?"
                lo = _num(lows[i], 1) if i < len(lows) else "?"
                rain = precip[i] if i < len(precip) else None
                rain_str = f", rain {rain}%" if rain is not None else ""
                lines.append(f"- {day}: {desc}, {lo}°C to {hi}°C{rain_str}")

        return {"success": True, "output": "\n".join(lines)}

    return {"weather": weather}


def register_weather_tools(registry, timeout: int = 15) -> None:
    """Register the weather tool into the given ToolRegistry."""
    from .registry import Tool, PermissionLevel

    handlers = make_weather_tools(timeout=timeout)

    registry.register(Tool(
        name="weather",
        description=(
            "Get current weather and a short forecast for a place (city name). "
            "Returns temperature, feels-like, humidity, wind, pressure and the "
            "next few days (min/max, rain chance). Use when the user asks about "
            "the weather in a city or place. Read-only; no API key needed."
        ),
        parameters={
            "type": "object",
            "properties": {
                "location": {
                    "type": "string",
                    "description": "Place name, e.g. 'Tokyo', 'Paris, France', 'Mumbai'",
                },
                "days": {
                    "type": "integer",
                    "description": "Forecast days to include (1-7, default 3)",
                },
            },
            "required": ["location"],
        },
        handler=handlers["weather"],
        permission=PermissionLevel.SAFE,
        category="Weather",
    ))
