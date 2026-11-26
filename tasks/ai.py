
import calendar
import re

from datetime import date, timedelta

from django.db import transaction

from rest_framework import status
from rest_framework.decorators import action
from rest_framework.response import Response

from .models import Task
from .api_errors import error_response, serializer_error_details


def next_day_of_month(today: date, day: int) -> date:
    """
    Find the next calendar occurrence of a day.

    Example:
        today = 2026-11-22
        day = 1
        result = 2026-12-01
    """

    if not 1 <= day <= 31:
        raise ValueError("Day must be between 1 and 31")

    for offset in range(13):
        month_index = today.month - 1 + offset

        year = today.year + month_index // 12
        month = month_index % 12 + 1

        last_day = calendar.monthrange(year, month)[1]

        # Skip months without the requested day.
        if day > last_day:
            continue

        candidate = date(year, month, day)

        if candidate >= today:
            return candidate

    raise ValueError("Could not find a valid date")


def parse_task_text(text: str, today: date) -> dict:
    """
    Convert a natural-language task into structured data.

    Args:
        text: User's natural-language task
        today: Reference date for relative date parsing

    Returns:
        Dictionary containing title, description,
        due_date and recurrence.

    Raises:
        ValueError: If the text cannot be parsed safely.
    """

    if not isinstance(text, str) or not text.strip():
        raise ValueError("Task text must not be empty")

    original = " ".join(text.split())

    # Detect supported date expressions.
    has_tomorrow = bool(
        re.search(r"\btomorrow\b", original, re.IGNORECASE)
    )

    is_monthly = bool(
        re.search(r"\bevery\s+month\b", original, re.IGNORECASE)
    )

    ordinal_match = re.search(
        r"\b(\d{1,3})(st|nd|rd|th)\b",
        original,
        re.IGNORECASE,
    )

    if has_tomorrow and (ordinal_match or is_monthly):
        raise ValueError("Conflicting date instructions")

    due_date = None

    if has_tomorrow:
        due_date = today + timedelta(days=1)

    elif ordinal_match:
        day = int(ordinal_match.group(1))
        due_date = next_day_of_month(today, day)

    # Extract an actionable title.
    title = original

    title = re.sub(
        r"^remind\s+me\s+to\s+",
        "",
        title,
        flags=re.IGNORECASE,
    )

    title = re.sub(
        r"\bon\s+the\s+\d{1,3}(?:st|nd|rd|th)\b",
        " ",
        title,
        flags=re.IGNORECASE,
    )

    title = re.sub(
        r"\bon\s+\d{1,3}(?:st|nd|rd|th)\b",
        " ",
        title,
        flags=re.IGNORECASE,
    )

    title = re.sub(
        r"\b\d{1,3}(?:st|nd|rd|th)\b",
        " ",
        title,
        flags=re.IGNORECASE,
    )

    title = re.sub(
        r"\bof\s+every\s+month\b",
        " ",
        title,
        flags=re.IGNORECASE,
    )

    title = re.sub(
        r"\bevery\s+month\b",
        " ",
        title,
        flags=re.IGNORECASE,
    )

    title = re.sub(
        r"\btomorrow\b",
        " ",
        title,
        flags=re.IGNORECASE,
    )

    title = re.sub(r"\s+", " ", title)
    title = title.strip(" ,.;:-")

    if not title:
        raise ValueError("Could not extract a task title")

    return {
        "title": title,
        "description": original,
        "due_date": (
            due_date.isoformat() if due_date else None
        ),
        "recurrence": "monthly" if is_monthly else "none",
    }

def break_down_task(task) -> list[dict]:
    """
    Convert a parent task into a list of subtask dictionaries.

    Version 1: Rule-based implementation.

    This function does not write to the database.
    """

    # Split on commas or the standalone word "and".
    parts = re.split(
        r"\s*,\s*|\s+and\s+",
        task.title.strip(),
        flags=re.IGNORECASE,
    )

    # No meaningful breakdown is possible.
    if len(parts) < 2:
        return []

    # Prevent generating excessive subtasks.
    if len(parts) > 10:
        raise ValueError("Maximum 10 subtasks allowed")

    # Reject ambiguous expressions with empty components.
    if any(not part.strip() for part in parts):
        raise ValueError("Empty breakdown component")

    # Reject duplicate generated titles.
    normalized = [part.strip().casefold() for part in parts]

    if len(normalized) != len(set(normalized)):
        raise ValueError("Duplicate breakdown components")

    subtasks = []

    for part in parts:
        subtask = {
            "title": part.strip(),
            "description": f"Part of: {task.title}",
            "priority": task.priority,
            "completed": False,
            "due_date": (
                task.due_date.isoformat()
                if task.due_date
                else None
            ),
            "recurrence": "none",
        }

        subtasks.append(subtask)

    return subtasks
