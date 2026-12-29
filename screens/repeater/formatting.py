import re


def _fmt_timeago(secs):
    """Formats uptime in seconds as e.g. '3d 4h 5m'."""
    if secs is None:
        return "?"
    secs = int(secs)
    d, rem = divmod(secs, 86400)
    h, rem = divmod(rem, 3600)
    m, s = divmod(rem, 60)
    parts = []
    if d:
        parts.append(f"{d}d")
    if h or d:
        parts.append(f"{h}h")
    parts.append(f"{m}m")
    if not d and not h:
        parts.append(f"{s}s")
    return " ".join(parts)


def _fmt_value(value):
    """Formats an LPP value (scalar, list or dict) as a string."""
    if isinstance(value, dict):
        return ", ".join(f"{k}={_fmt_value(v)}" for k, v in value.items())
    if isinstance(value, (list, tuple)):
        return ", ".join(_fmt_value(v) for v in value)
    return str(value)


def _fmt_airtime(secs):
    """Formats airtime in seconds (as reported by the radio,
    which already divides milliseconds by 1000) as a
    human-readable duration, e.g. '1d 2h 3m 4s'."""
    if secs is None:
        return "?"
    try:
        secs = int(secs)
    except (TypeError, ValueError):
        return str(secs)
    d, rem = divmod(secs, 86400)
    h, rem = divmod(rem, 3600)
    m, s = divmod(rem, 60)
    parts = []
    if d:
        parts.append(f"{d}d")
    if h:
        parts.append(f"{h}h")
    if m:
        parts.append(f"{m}m")
    if s or not parts:
        parts.append(f"{s}s")
    return " ".join(parts)


def _fmt_num(value):
    """Formats an integer counter with a space as thousands
    separator, e.g. 100000 -> '100 000'. Non-integers (and None)
    are passed through as-is."""
    if value is None:
        return "?"
    if isinstance(value, int):
        return f"{value:,}".replace(",", " ")
    return str(value)


# Units per Cayenne LPP sensor type (names as sent by the meshcore lib).
_LPP_UNITS = {
    "temperature": "°C",
    "humidity": "%",
    "illuminance": "lx",
    "barometer": "hPa",
    "voltage": "V",
    "current": "A",
    "frequency": "Hz",
    "percentage": "%",
    "altitude": "m",
    "concentration": "ppm",
    "power": "W",
    "distance": "m",
    "energy": "kWh",
    "direction": "°",
    "time": "s",
    "load": "N",
}

# Units for the individual keys of multi-field readings (gps, etc).
_LPP_KEY_UNITS = {
    "latitude": "°",
    "longitude": "°",
    "altitude": "m",
}


def _fmt_reading(sensor_type, value):
    """Formats an LPP value, appending the sensor's unit when known."""
    if isinstance(value, dict):
        parts = []
        for k, v in value.items():
            unit = _LPP_KEY_UNITS.get(k, "")
            parts.append(f"{k}={_fmt_value(v)}{unit}")
        return ", ".join(parts)
    # Small currents are easier to read in mA (e.g. 0.05 A -> 50 mA)
    if sensor_type == "current" and isinstance(value, (int, float)) \
            and value and abs(value) < 0.1:
        return f"{value * 1000:g} mA"
    text = _fmt_value(value)
    unit = _LPP_UNITS.get(sensor_type)
    return f"{text} {unit}" if unit else text


def _clean_cli_reply(reply):
    """Strips the remote CLI's echoed prompt ("> ") from each result
    line so the table shows just the value. None passes through."""
    if not isinstance(reply, str):
        return reply
    lines = (re.sub(r"^\s*>+\s?", "", line) for line in reply.splitlines())
    return "\n".join(lines).strip()
