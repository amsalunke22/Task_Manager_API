
from django.utils import timezone
from django.db import transaction

from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from .idempotency import idempotent_post
from .pagination import TaskPagination

import re
from datetime import date

from .filters import TaskFilter, StableOrderingFilter



from django_filters.rest_framework import DjangoFilterBackend
from rest_framework.filters import SearchFilter

from .models import Task
from .serializers import TaskSerializer, FromTextInputSerializer
from .api_errors import error_response, serializer_error_details

from .ai import parse_task_text, break_down_task
from .api_errors import (
    error_response,
    serializer_error_details,
)


class TaskViewSet(viewsets.ModelViewSet):
    queryset = Task.objects.all()
    serializer_class = TaskSerializer

    # Filtering, searching and ordering.
    filter_backends = [
        DjangoFilterBackend,
        SearchFilter,
        StableOrderingFilter,
    ]

    filterset_class = TaskFilter

    # Fields searched using the ?search= parameter.
    search_fields = [
        "title",
        "description",
    ]

    # Fields clients are allowed to order by.
    ordering_fields = [
        "id",
        "title",
        "priority",
        "due_date",
        "created_at",
        "updated_at",
    ]

    # Default ordering when ?ordering= is absent.
    ordering = ["-created_at", "-id"]
    pagination_class = TaskPagination


    def list(self, request, *args, **kwargs):
        """
        Validate task-list query parameters, then delegate
        normal filtering, search, ordering and pagination
        to DRF's existing list implementation.
        """

        params = request.query_params
        errors = []

        allowed = {
            "priority",
            "completed",
            "due_date",
            "due_date_from",
            "due_date_to",
            "recurrence",
            "parent",
            "search",
            "ordering",
            "page",
            "page_size",
            "format",
        }

        # 1. Reject unknown and repeated query parameters.
        for name in params.keys():

            if name not in allowed:
                errors.append({
                    "field": name,
                    "issue": "Unknown query parameter",
                })
                continue

            if len(params.getlist(name)) != 1:
                errors.append({
                    "field": name,
                    "issue": "Parameter must appear only once",
                })

            if name != "format" and not params.get(name, "").strip():
                errors.append({
                    "field": name,
                    "issue": "Parameter must not be empty",
                })

        # 2. Require exact lowercase boolean values.
        completed = params.get("completed")

        if completed and completed not in ("true", "false"):
            errors.append({
                "field": "completed",
                "issue": "Must be true or false",
            })

        # 3. Validate date format and actual calendar dates.
        parsed_dates = {}

        for name in (
            "due_date",
            "due_date_from",
            "due_date_to",
        ):
            raw = params.get(name)

            if not raw:
                continue

            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
                errors.append({
                    "field": name,
                    "issue": "Must use YYYY-MM-DD",
                })
                continue

            try:
                parsed_dates[name] = date.fromisoformat(raw)

            except ValueError:
                errors.append({
                    "field": name,
                    "issue": "Invalid calendar date",
                })

        # 4. Reject a reversed date range.
        start = parsed_dates.get("due_date_from")
        end = parsed_dates.get("due_date_to")

        if start and end and start > end:
            errors.append({
                "field": "due_date_from",
                "issue": "Must not be later than due_date_to",
            })

        # 5. Reject unsupported ordering fields.
        raw_ordering = params.get("ordering")

        if raw_ordering:
            for item in raw_ordering.split(","):

                field = (
                    item[1:]
                    if item.startswith("-")
                    else item
                )

                if field not in self.ordering_fields:
                    errors.append({
                        "field": "ordering",
                        "issue": f"Unsupported ordering: {item}",
                    })

        # 6. Validate positive page and page-size numbers.
        for name in ("page", "page_size"):
            raw = params.get(name)

            if not raw:
                continue

            # DRF supports ?page=last.
            if name == "page" and raw == "last":
                continue

            valid = (
                raw.isascii()
                and raw.isdigit()
                and len(raw) <= 18
                and int(raw) > 0
            )

            if not valid:
                errors.append({
                    "field": name,
                    "issue": "Must be a positive integer",
                })

        # 7. Return consistent validation errors.
        if errors:
            return error_response(
                code="VALIDATION_ERROR",
                message="Validation failed",
                details=errors,
                status=status.HTTP_400_BAD_REQUEST,
            )

        # 8. DRF handles the actual database query.
        return super().list(request, *args, **kwargs)



    @idempotent_post
    def create(self, request, *args, **kwargs):
        return super().create(
            request, *args, **kwargs
        )



    @action(
        detail=False,
        methods=["post"],
        url_path="from-text",
    )
    @idempotent_post
    def from_text(self, request):
        # Step 1: Validate client input.
        input_serializer = FromTextInputSerializer(
            data=request.data
        )

        if not input_serializer.is_valid():
            return error_response(
                code="VALIDATION_ERROR",
                message="Validation failed",
                details=serializer_error_details(
                    input_serializer.errors
                ),
                status=status.HTTP_400_BAD_REQUEST,
            )

        text = input_serializer.validated_data["text"]

        # Step 2: Generate structured task data.
        try:
            parsed_data = parse_task_text(
                text,
                timezone.localdate(),
            )

        except Exception:
            return error_response(
                code="PARSER_ERROR",
                message="Could not parse task text",
                details=[
                    {
                        "field": "text",
                        "issue": "Parser failed",
                    }
                ],
                status=status.HTTP_502_BAD_GATEWAY,
            )

        # Step 3: Validate generated output.
        task_serializer = self.get_serializer(
            data=parsed_data
        )

        if not task_serializer.is_valid():
            return error_response(
                code="PARSER_ERROR",
                message="Generated task is invalid",
                details=serializer_error_details(
                    task_serializer.errors
                ),
                status=status.HTTP_502_BAD_GATEWAY,
            )

        # Step 4: Save only validated data.
        self.perform_create(task_serializer)

        return Response(
            task_serializer.data,
            status=status.HTTP_201_CREATED,
        )

    def _find_task_by_id(self, raw_id):
        """
        Return a Task for a valid positive ID,
        otherwise return None.
        """

        try:
            task_id = int(raw_id)
        except (TypeError, ValueError):
            return None

        if not 1 <= task_id <= 9223372036854775807:
            return None

        return self.get_queryset().filter(pk=task_id).first()

    @action(
        detail=True,
        methods=["get", "post"],
        url_path="subtasks",
    )
    def subtasks(self, request, pk=None):
        # Step 1: Find the parent task.
        parent = self._find_task_by_id(pk)

        if parent is None:
            return error_response(
                code="NOT_FOUND",
                message="Parent task not found",
                details=[],
                status=status.HTTP_404_NOT_FOUND,
            )

        self.check_object_permissions(request, parent)

        # Step 2: Handle GET.
        if request.method == "GET":
            children = parent.subtasks.all()

            serializer = self.get_serializer(
                children,
                many=True,
            )

            return Response(
                serializer.data,
                status=status.HTTP_200_OK,
            )

        # Step 3: Reject children of subtasks.
        if parent.parent_id is not None:
            return error_response(
                code="VALIDATION_ERROR",
                message="Validation failed",
                details=[
                    {
                        "field": "parent",
                        "issue": (
                            "A subtask cannot have its own subtasks"
                        ),
                    }
                ],
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Step 4: Validate incoming subtask data.
        serializer = self.get_serializer(
            data=request.data
        )

        if not serializer.is_valid():
            return error_response(
                code="VALIDATION_ERROR",
                message="Validation failed",
                details=serializer_error_details(
                    serializer.errors
                ),
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Step 5: Save with the parent from the URL.
        serializer.save(parent=parent)

        return Response(
            serializer.data,
            status=status.HTTP_201_CREATED,
        )


    @action(
        detail=True,
        methods=["post"],
        url_path="breakdown",
    )
    @idempotent_post
    def breakdown(self, request, pk=None):

        # No additional request fields are needed.
        if not isinstance(request.data, dict) or request.data:
            return error_response(
                code="VALIDATION_ERROR",
                message="Validation failed",
                details=[{
                    "field": "body",
                    "issue": "Request body must be an empty object",
                }],
                status=status.HTTP_400_BAD_REQUEST,
            )

        # A transaction protects the entire operation.
        with transaction.atomic():

            # Step 1: Validate the parent ID.
            try:
                task_id = int(pk)

                if not 1 <= task_id <= 9223372036854775807:
                    raise ValueError("Invalid task ID")

                parent = (
                    self.get_queryset()
                    .select_for_update()
                    .get(pk=task_id)
                )

            except (TypeError, ValueError, OverflowError, Task.DoesNotExist):
                return error_response(
                    code="NOT_FOUND",
                    message="Parent task not found",
                    details=[],
                    status=status.HTTP_404_NOT_FOUND,
                )

            self.check_object_permissions(request, parent)

            # Step 2: Prevent breakdown of an existing subtask.
            if parent.parent_id is not None:
                return error_response(
                    code="VALIDATION_ERROR",
                    message="Validation failed",
                    details=[{
                        "field": "parent",
                        "issue": "A subtask cannot be broken down",
                    }],
                    status=status.HTTP_400_BAD_REQUEST,
                )

            # Step 3: Generate candidate subtasks.
            try:
                generated = break_down_task(parent)

            except ValueError:
                return error_response(
                    code="VALIDATION_ERROR",
                    message="Task cannot be broken down",
                    details=[{
                        "field": "title",
                        "issue": "Unsupported or ambiguous breakdown",
                    }],
                    status=status.HTTP_400_BAD_REQUEST,
                )

            except Exception:
                return error_response(
                    code="BREAKDOWN_ERROR",
                    message="Breakdown generation failed",
                    details=[],
                    status=status.HTTP_502_BAD_GATEWAY,
                )

            # Step 4: Validate the generator's structure.
            if not isinstance(generated, list):
                return error_response(
                    code="BREAKDOWN_ERROR",
                    message="Invalid generated output",
                    details=[],
                    status=status.HTTP_502_BAD_GATEWAY,
                )

            if not generated:
                return error_response(
                    code="VALIDATION_ERROR",
                    message="Task cannot be broken down",
                    details=[{
                        "field": "title",
                        "issue": "No separate tasks could be identified",
                    }],
                    status=status.HTTP_400_BAD_REQUEST,
                )

            if len(generated) > 10:
                return error_response(
                    code="BREAKDOWN_ERROR",
                    message="Too many generated subtasks",
                    details=[],
                    status=status.HTTP_502_BAD_GATEWAY,
                )

            # Step 5: Validate EVERY item before saving.
            serializers = []
            errors = []

            for index, item in enumerate(generated):

                if not isinstance(item, dict):
                    errors.append({
                        "field": f"subtasks[{index}]",
                        "issue": "Expected an object",
                    })
                    continue

                serializer = self.get_serializer(data=item)

                if not serializer.is_valid():
                    for detail in serializer_error_details(
                        serializer.errors
                    ):
                        errors.append({
                            "field": (
                                f"subtasks[{index}]."
                                f"{detail['field']}"
                            ),
                            "issue": detail["issue"],
                        })

                else:
                    serializers.append(serializer)

            # If any item is invalid, save nothing.
            if errors:
                return error_response(
                    code="BREAKDOWN_ERROR",
                    message="Generated subtasks are invalid",
                    details=errors,
                    status=status.HTTP_502_BAD_GATEWAY,
                )

            # Step 6: Save everything atomically.
            created = []

            for serializer in serializers:
                child = serializer.save(parent=parent)
                created.append(child)

        # Transaction committed successfully.
        return Response(
            self.get_serializer(created, many=True).data,
            status=status.HTTP_201_CREATED,
        )


from rest_framework.test import APITestCase
from .models import Task


class BreakdownAPITests(APITestCase):


    def test_inclusive_due_date_range(self):
        response = self.client.get(
            self.url,
            {
                "due_date_from": "2026-12-02",
                "due_date_to": "2026-12-04",
                "ordering": "due_date",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 3)

        titles = [
            task["title"]
            for task in response.data["results"]
        ]

        self.assertEqual(
            titles,
            [
                "Django ORM",
                "Django basics",
                "Django completed",
            ],
        )

    def test_invalid_calendar_date(self):
        response = self.client.get(
            self.url,
            {"due_date_from": "2026-02-30"},
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.data["error"]["code"],
            "VALIDATION_ERROR",
        )

    def test_reversed_date_range(self):
        response = self.client.get(
            self.url,
            {
                "due_date_from": "2026-12-20",
                "due_date_to": "2026-12-01",
            },
        )

        self.assertEqual(response.status_code, 400)

    def test_invalid_boolean_filter(self):
        response = self.client.get(
            self.url,
            {"completed": "maybe"},
        )

        self.assertEqual(response.status_code, 400)

    def test_invalid_priority_filter(self):
        response = self.client.get(
            self.url,
            {"priority": "urgent"},
        )

        self.assertEqual(response.status_code, 400)

    def test_unknown_query_parameter(self):
        response = self.client.get(
            self.url,
            {"unknown_field": "value"},
        )

        self.assertEqual(response.status_code, 400)

    def test_invalid_ordering_field(self):
        response = self.client.get(
            self.url,
            {"ordering": "unknown_field"},
        )

        self.assertEqual(response.status_code, 400)

    def test_invalid_page_size(self):
        for invalid_value in ("abc", "0", "-5"):

            with self.subTest(value=invalid_value):
                response = self.client.get(
                    self.url,
                    {"page_size": invalid_value},
                )

                self.assertEqual(
                    response.status_code, 400
                )

    def test_repeated_query_parameter(self):
        response = self.client.get(
            self.url + "?priority=high&priority=low"
        )

        self.assertEqual(response.status_code, 400)

    def test_stable_ordering_for_equal_dates(self):
        from datetime import date

        new_task = Task.objects.create(
            title="Another task due on December 1",
            description="Same date as an existing task",
            due_date=date(2026, 12, 1),
        )

        query = {
            "due_date": "2026-12-01",
            "ordering": "due_date",
            "page_size": 1,
        }

        first = self.client.get(
            self.url,
            {**query, "page": 1},
        )

        second = self.client.get(
            self.url,
            {**query, "page": 2},
        )

        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)

        first_id = first.data["results"][0]["id"]
        second_id = second.data["results"][0]["id"]

        # Equal dates must be ordered by ID.
        self.assertLess(first_id, second_id)
        self.assertEqual(second_id, new_task.id)

    def test_large_page_size_is_capped(self):
        # Six tasks are created by setUp().
        # Add 110 more: 116 records in total.
        Task.objects.bulk_create([
            Task(
                title=f"Bulk task {index}",
                description="Pagination cap test",
            )
            for index in range(110)
        ])

        response = self.client.get(
            self.url,
            {"page_size": 1000},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 116)
        self.assertEqual(
            len(response.data["results"]), 100
        )
        self.assertIsNotNone(response.data["next"])


    def setUp(self):
        # Create a parent task in the test database.
        self.parent = Task.objects.create(
            title="Learn Django and PostgreSQL",
            description="Backend preparation",
        )

        self.url = (
            f"/api/tasks/{self.parent.id}/breakdown/"
        )

    def test_successful_breakdown(self):
        # Call the breakdown endpoint.
        response = self.client.post(
            self.url,
            {},
            format="json",
        )

        # Verify HTTP response.
        self.assertEqual(response.status_code, 201)

        # Two subtasks should be generated.
        self.assertEqual(len(response.data), 2)

        # Verify parent-child relationship.
        self.assertEqual(
            self.parent.subtasks.count(),
            2,
        )

        # One parent + two children.
        self.assertEqual(Task.objects.count(), 3)



