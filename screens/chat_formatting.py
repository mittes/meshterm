"""Shared formatting helpers for the chat views (Channel_chat/Contact_chat)."""

from datetime import datetime


def format_timestamp(ts):
    """Format a unix timestamp: time only for today, date+time otherwise."""
    dt = datetime.fromtimestamp(ts)
    if dt.date() == datetime.now().date():
        return dt.strftime("%H:%M")
    return dt.strftime("%Y-%m-%d %H:%M")
