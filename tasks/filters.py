
from django_filters import rest_framework as filters
from rest_framework.filters import OrderingFilter

from .models import Task


class TaskFilter(filters.FilterSet):
    """
    Supports exact-match filters and inclusive date ranges.
    """

    due_date_from = filters.DateFilter(
        field_name="due_date",
        lookup_expr="gte",
    )

    due_date_to = filters.DateFilter(
        field_name="due_date",
        lookup_expr="lte",
    )

    class Meta:
        model = Task
        fields = [
            "priority",
            "completed",
            "due_date",
            "recurrence",
            "parent",
        ]


class StableOrderingFilter(OrderingFilter):
    """
    Add ID as a tie-breaker for ordering.

    For example:
        ordering=due_date
    becomes:
        ORDER BY due_date ASC, id ASC

    This avoids ambiguous ordering when multiple tasks
    have the same due date.
    """

    def get_ordering(self, request, queryset, view):
        ordering = super().get_ordering(
            request, queryset, view
        )

        if not ordering:
            return ordering

        if not any(
            field.lstrip("-") == "id"
            for field in ordering
        ):
            return [*ordering, "id"]

        return ordering
