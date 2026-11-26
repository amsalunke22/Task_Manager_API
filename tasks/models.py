
from django.db import models
from django.core.exceptions import ValidationError


class Task(models.Model):

    # Choices
    class Priority(models.TextChoices):
        LOW = "low", "Low"
        MEDIUM = "medium", "Medium"
        HIGH = "high", "High"

    class Recurrence(models.TextChoices):
        NONE = "none", "None"
        DAILY = "daily", "Daily"
        WEEKLY = "weekly", "Weekly"
        MONTHLY = "monthly", "Monthly"

    # Database fields
    title = models.CharField(max_length=200)
    description = models.TextField()

    completed = models.BooleanField(default=False)

    priority = models.CharField(
        max_length=6,
        choices=Priority.choices,
        default=Priority.MEDIUM,
    )

    due_date = models.DateField(
        null=True,
        blank=True,
    )

    recurrence = models.CharField(
        max_length=7,
        choices=Recurrence.choices,
        default=Recurrence.NONE,
    )

    parent = models.ForeignKey(
        "self",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="subtasks",
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # Model-level validation
    def clean(self):
        super().clean()

        errors = {}

        if not isinstance(self.title, str) or not self.title.strip():
            errors["title"] = "Title must not be empty."

        if (
            not isinstance(self.description, str)
            or not self.description.strip()
        ):
            errors["description"] = "Description must not be empty."

        if self.parent_id is not None:

            # A task cannot be its own parent.
            if self.pk is not None and self.parent_id == self.pk:
                errors["parent"] = "A task cannot be its own parent."

            else:
                parent_data = Task.objects.filter(
                    pk=self.parent_id
                ).values("parent_id").first()

                # Prevent nested subtasks.
                if (
                    parent_data
                    and parent_data["parent_id"] is not None
                ):
                    errors["parent"] = (
                        "A subtask cannot have its own subtasks."
                    )

                # A parent with children cannot become a subtask.
                if self.pk is not None and self.subtasks.exists():
                    errors["parent"] = (
                        "A task with subtasks cannot become a subtask."
                    )

        if errors:
            raise ValidationError(errors)

    # Database-level constraints
    class Meta:
        ordering = ["-created_at", "-id"]

        constraints = [
            models.CheckConstraint(
                condition=models.Q(
                    priority__in=["low", "medium", "high"]
                ),
                name="task_valid_priority",
            ),

            models.CheckConstraint(
                condition=models.Q(
                    recurrence__in=[
                        "none", "daily", "weekly", "monthly"
                    ]
                ),
                name="task_valid_recurrence",
            ),

            models.CheckConstraint(
                condition=(
                    models.Q(parent_id__isnull=True)
                    | ~models.Q(parent_id=models.F("id"))
                ),
                name="task_not_own_parent",
            ),

            models.CheckConstraint(
                condition=~models.Q(title=""),
                name="task_title_not_empty",
            ),

            models.CheckConstraint(
                condition=~models.Q(description=""),
                name="task_description_not_empty",
            ),
        ]

    def __str__(self):
        return self.title
