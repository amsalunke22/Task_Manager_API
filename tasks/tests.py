
from django.test import TestCase
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from .models import Task


class TaskModelTests(TestCase):

    def create_task(self, title="Parent task", parent=None):
        return Task.objects.create(
            title=title,
            description="Test description",
            parent=parent,
        )

    def test_valid_task(self):
        task = self.create_task()
        task.full_clean()

        self.assertIsNone(task.parent_id)

    def test_empty_title(self):
        task = Task(
            title="   ",
            description="Valid description",
        )

        with self.assertRaises(ValidationError):
            task.full_clean()

    def test_self_parent(self):
        task = self.create_task()
        task.parent = task

        with self.assertRaises(ValidationError):
            task.full_clean()

    def test_subtask_of_subtask(self):
        parent = self.create_task()
        child = self.create_task(
            title="Child task",
            parent=parent,
        )

        grandchild = Task(
            title="Grandchild",
            description="Should not be allowed",
            parent=child,
        )

        with self.assertRaises(ValidationError):
            grandchild.full_clean()

    def test_parent_with_children_cannot_become_subtask(self):
        parent = self.create_task()
        self.create_task(
            title="Existing child",
            parent=parent,
        )

        other_parent = self.create_task(
            title="Another parent"
        )

        parent.parent = other_parent

        with self.assertRaises(ValidationError):
            parent.full_clean()

    def test_database_rejects_invalid_priority(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Task.objects.create(
                    title="Invalid priority",
                    description="Testing database constraint",
                    priority="urgent",
                )


from datetime import date

from django.test import SimpleTestCase
from .ai import parse_task_text


class TaskTextParserTests(SimpleTestCase):

    def test_tomorrow(self):
        result = parse_task_text(
            "Pay electricity bill tomorrow",
            date(2026, 11, 22),
        )

        self.assertEqual(
            result["title"], "Pay electricity bill"
        )
        self.assertEqual(
            result["due_date"], "2026-11-23"
        )

    def test_monthly_first_day(self):
        result = parse_task_text(
            "Remind me to pay rent on the 1st of every month",
            date(2026, 11, 22),
        )

        self.assertEqual(result["title"], "pay rent")
        self.assertEqual(result["due_date"], "2026-12-01")
        self.assertEqual(result["recurrence"], "monthly")

    def test_year_boundary(self):
        result = parse_task_text(
            "Pay bill tomorrow",
            date(2026, 12, 31),
        )

        self.assertEqual(
            result["due_date"], "2027-01-01"
        )

    def test_month_without_31st(self):
        result = parse_task_text(
            "Pay bill on the 31st of every month",
            date(2027, 2, 1),
        )

        self.assertEqual(
            result["due_date"], "2027-03-31"
        )

    def test_no_date(self):
        result = parse_task_text(
            "Learn Django",
            date(2026, 11, 22),
        )

        self.assertIsNone(result["due_date"])
        self.assertEqual(result["recurrence"], "none")

    def test_invalid_day(self):
        with self.assertRaises(ValueError):
            parse_task_text(
                "Pay bill on the 32nd",
                date(2026, 11, 22),
            )

    def test_empty_text(self):
        with self.assertRaises(ValueError):
            parse_task_text(
                "   ",
                date(2026, 11, 22),
            )

    def test_conflicting_dates(self):
        with self.assertRaises(ValueError):
            parse_task_text(
                "Pay rent tomorrow on the 1st",
                date(2026, 11, 22),
            )
     

from datetime import date
from unittest.mock import patch

from rest_framework.test import APITestCase

from .models import Task
from .serializers import TaskSerializer

from .idempotency import (
    IDEMPOTENCY_STORE,
    IDEMPOTENCY_LOCK,
)


class FromTextAPITests(APITestCase):

    url = "/api/tasks/from-text/"

    def test_valid_natural_language_task(self):
        with patch(
            "tasks.views.timezone.localdate",
            return_value=date(2026, 11, 23),
        ):
            response = self.client.post(
                self.url,
                {
                    "text": (
                        "Remind me to pay rent "
                        "on the 1st of every month"
                    )
                },
                format="json",
            )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(Task.objects.count(), 1)

        task = Task.objects.first()

        self.assertEqual(task.title, "pay rent")
        self.assertEqual(
            task.due_date,
            date(2026, 12, 1),
        )
        self.assertEqual(task.recurrence, "monthly")

    def test_empty_text_returns_400(self):
        response = self.client.post(
            self.url,
            {"text": "   "},
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(Task.objects.count(), 0)

    def test_numeric_text_returns_400(self):
        response = self.client.post(
            self.url,
            {"text": 123},
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(Task.objects.count(), 0)

    @patch("tasks.views.parse_task_text")
    def test_parser_exception_returns_502(self, mock_parser):
        mock_parser.side_effect = RuntimeError(
            "Simulated parser failure"
        )

        response = self.client.post(
            self.url,
            {"text": "Pay rent tomorrow"},
            format="json",
        )

        self.assertEqual(response.status_code, 502)
        self.assertEqual(
            response.data["error"]["code"],
            "PARSER_ERROR",
        )
        self.assertEqual(Task.objects.count(), 0)

    @patch("tasks.views.parse_task_text")
    def test_invalid_parser_output_returns_502(
        self, mock_parser
    ):
        mock_parser.return_value = {
            "title": "",
            "description": "Generated description",
            "due_date": None,
            "recurrence": "none",
        }

        response = self.client.post(
            self.url,
            {"text": "Pay rent tomorrow"},
            format="json",
        )

        self.assertEqual(response.status_code, 502)
        self.assertEqual(Task.objects.count(), 0)

    @patch("tasks.views.parse_task_text")
    def test_impossible_generated_date_returns_502(
        self, mock_parser
    ):
        mock_parser.return_value = {
            "title": "Pay rent",
            "description": "Generated description",
            "due_date": "2026-02-30",
            "recurrence": "none",
        }

        response = self.client.post(
            self.url,
            {"text": "Pay rent"},
            format="json",
        )

        self.assertEqual(response.status_code, 502)
        self.assertEqual(Task.objects.count(), 0)


from rest_framework.test import APITestCase
from .models import Task


class BreakdownAPITests(APITestCase):

    def setUp(self):
        self.parent = Task.objects.create(
            title="Learn Django and PostgreSQL",
            description="Backend preparation",
        )

        self.url = (
            f"/api/tasks/{self.parent.id}/breakdown/"
        )

    def test_successful_breakdown(self):
        response = self.client.post(
            self.url,
            {},
            format="json",
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(len(response.data), 2)
        self.assertEqual(self.parent.subtasks.count(), 2)
        self.assertEqual(Task.objects.count(), 3)


    def test_cannot_break_down_subtask(self):
        child = Task.objects.create(
            title="Existing child",
            description="A subtask",
            parent=self.parent,
        )

        response = self.client.post(
            f"/api/tasks/{child.id}/breakdown/",
            {},
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(Task.objects.count(), 2)
        self.assertEqual(child.subtasks.count(), 0)

    def test_nonexistent_parent(self):
        response = self.client.post(
            "/api/tasks/999999/breakdown/",
            {},
            format="json",
        )

        self.assertEqual(response.status_code, 404)
        self.assertEqual(Task.objects.count(), 1)

    def test_no_breakdown_possible(self):
        self.parent.title = "Learn Django"
        self.parent.save(update_fields=["title"])

        response = self.client.post(
            self.url,
            {},
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.parent.subtasks.count(), 0)

    @patch("tasks.views.break_down_task")
    def test_invalid_generated_item_saves_nothing(
        self, mock_breakdown
    ):
        mock_breakdown.return_value = [
            {
                "title": "Valid subtask",
                "description": "Valid description",
            },
            {
                "title": "",
                "description": "Invalid description",
            },
        ]

        response = self.client.post(
            self.url,
            {},
            format="json",
        )

        self.assertEqual(response.status_code, 502)
        self.assertEqual(
            response.data["error"]["code"],
            "BREAKDOWN_ERROR",
        )
        self.assertEqual(self.parent.subtasks.count(), 0)
        self.assertEqual(Task.objects.count(), 1)

    @patch("tasks.views.break_down_task")
    def test_invalid_generator_type(self, mock_breakdown):
        mock_breakdown.return_value = {
            "title": "Not a list"
        }

        response = self.client.post(
            self.url,
            {},
            format="json",
        )

        self.assertEqual(response.status_code, 502)
        self.assertEqual(self.parent.subtasks.count(), 0)

    def test_unexpected_request_body(self):
        response = self.client.post(
            self.url,
            {"title": "Unexpected input"},
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.parent.subtasks.count(), 0)

    def test_atomic_rollback_when_second_save_fails(self):
        """
        First subtask saves successfully.
        Second save raises an exception.

        Expected: database rolls back the first save.
        """

        original_save = TaskSerializer.save
        save_count = 0

        def simulated_save(serializer, **kwargs):
            nonlocal save_count

            save_count += 1

            if save_count == 2:
                raise RuntimeError(
                    "Simulated second-save failure"
                )

            return original_save(serializer, **kwargs)

        with patch.object(
            TaskSerializer,
            "save",
            autospec=True,
            side_effect=simulated_save,
        ):
            with self.assertRaises(RuntimeError):
                self.client.post(
                    self.url,
                    {},
                    format="json",
                )

        self.assertEqual(save_count, 2)

        # No partial subtasks should remain.
        self.assertEqual(self.parent.subtasks.count(), 0)

        # Only the original parent should exist.
        self.assertEqual(Task.objects.count(), 1)


class IdempotencyCreateTests(APITestCase):

    url = "/api/tasks/"

    def setUp(self):
        # Clear the in-memory cache before each test.
        with IDEMPOTENCY_LOCK:
            IDEMPOTENCY_STORE.clear()

        self.payload = {
            "title": "Pay rent",
            "description": "Monthly rent payment",
            "priority": "high",
        }

        self.headers = {
            "HTTP_IDEMPOTENCY_KEY": "test-key-123"
        }

    def test_same_key_same_body_creates_one_task(self):
        first = self.client.post(
            self.url,
            self.payload,
            format="json",
            **self.headers,
        )

        second = self.client.post(
            self.url,
            self.payload,
            format="json",
            **self.headers,
        )

        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 201)

        self.assertEqual(
            first.data["id"],
            second.data["id"],
        )

        self.assertEqual(Task.objects.count(), 1)

    def test_same_key_different_body_returns_422(self):
        first = self.client.post(
            self.url,
            self.payload,
            format="json",
            **self.headers,
        )

        changed = {
            **self.payload,
            "title": "Pay electricity bill",
        }

        second = self.client.post(
            self.url,
            changed,
            format="json",
            **self.headers,
        )

        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 422)

        self.assertEqual(
            second.data["error"]["code"],
            "IDEMPOTENCY_CONFLICT",
        )

        self.assertEqual(Task.objects.count(), 1)

    def test_failed_request_is_not_cached(self):
        invalid = {
            **self.payload,
            "title": "",
        }

        first = self.client.post(
            self.url,
            invalid,
            format="json",
            **self.headers,
        )

        second = self.client.post(
            self.url,
            self.payload,
            format="json",
            **self.headers,
        )

        self.assertEqual(first.status_code, 400)
        self.assertEqual(second.status_code, 201)
        self.assertEqual(Task.objects.count(), 1)

    def test_without_key_creates_separate_tasks(self):
        first = self.client.post(
            self.url,
            self.payload,
            format="json",
        )

        second = self.client.post(
            self.url,
            self.payload,
            format="json",
        )

        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 201)

        self.assertNotEqual(
            first.data["id"],
            second.data["id"],
        )

        self.assertEqual(Task.objects.count(), 2)


class IdempotencyAdvancedTests(APITestCase):

    def setUp(self):
        # Clear cached requests before each test.
        with IDEMPOTENCY_LOCK:
            IDEMPOTENCY_STORE.clear()

        self.text_url = "/api/tasks/from-text/"

    def tearDown(self):
        # Avoid leaking cached responses into other tests.
        with IDEMPOTENCY_LOCK:
            IDEMPOTENCY_STORE.clear()

    def test_from_text_parser_called_only_once(self):

        generated_task = {
            "title": "Pay rent",
            "description": "Pay rent tomorrow",
            "due_date": "2026-12-01",
            "recurrence": "none",
        }

        with patch(
            "tasks.views.parse_task_text",
            return_value=generated_task,
        ) as mock_parser:

            first = self.client.post(
                self.text_url,
                {"text": "Pay rent tomorrow"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="text-key-001",
            )

            second = self.client.post(
                self.text_url,
                {"text": "Pay rent tomorrow"},
                format="json",
                HTTP_IDEMPOTENCY_KEY="text-key-001",
            )

            # The parser must execute only once.
            self.assertEqual(mock_parser.call_count, 1)

        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 201)

        self.assertEqual(
            first.data["id"],
            second.data["id"],
        )

        # No duplicate database row.
        self.assertEqual(Task.objects.count(), 1)

    def test_from_text_same_key_different_body(self):

        headers = {
            "HTTP_IDEMPOTENCY_KEY": "text-key-002"
        }

        first = self.client.post(
            self.text_url,
            {"text": "Pay rent tomorrow"},
            format="json",
            **headers,
        )

        second = self.client.post(
            self.text_url,
            {"text": "Pay electricity bill tomorrow"},
            format="json",
            **headers,
        )

        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 422)
        self.assertEqual(Task.objects.count(), 1)

        self.assertEqual(
            second.data["error"]["code"],
            "IDEMPOTENCY_CONFLICT",
        )

    def test_failed_parser_output_not_cached(self):

        headers = {
            "HTTP_IDEMPOTENCY_KEY": "text-key-003"
        }

        # First attempt returns invalid generated data.
        with patch(
            "tasks.views.parse_task_text",
            return_value={
                "title": "",
                "description": "Invalid generated task",
            },
        ):
            first = self.client.post(
                self.text_url,
                {"text": "Pay rent"},
                format="json",
                **headers,
            )

        self.assertEqual(first.status_code, 502)
        self.assertEqual(Task.objects.count(), 0)

        # Retry with the same key and corrected parser output.
        with patch(
            "tasks.views.parse_task_text",
            return_value={
                "title": "Pay rent",
                "description": "Monthly rent payment",
                "recurrence": "none",
            },
        ):
            second = self.client.post(
                self.text_url,
                {"text": "Pay rent"},
                format="json",
                **headers,
            )

        self.assertEqual(second.status_code, 201)
        self.assertEqual(Task.objects.count(), 1)

    def test_breakdown_generator_called_only_once(self):

        parent = Task.objects.create(
            title="Learn Django and PostgreSQL",
            description="Backend preparation",
        )

        url = f"/api/tasks/{parent.id}/breakdown/"

        generated = [
            {
                "title": "Learn Django",
                "description": "Study Django framework",
            },
            {
                "title": "PostgreSQL",
                "description": "Practice SQL queries",
            },
        ]

        with patch(
            "tasks.views.break_down_task",
            return_value=generated,
        ) as mock_breakdown:

            first = self.client.post(
                url,
                {},
                format="json",
                HTTP_IDEMPOTENCY_KEY="breakdown-key-001",
            )

            second = self.client.post(
                url,
                {},
                format="json",
                HTTP_IDEMPOTENCY_KEY="breakdown-key-001",
            )

            # Breakdown must execute only once.
            self.assertEqual(
                mock_breakdown.call_count, 1
            )

        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 201)

        self.assertEqual(first.data, second.data)

        # One parent + two subtasks.
        self.assertEqual(Task.objects.count(), 3)
        self.assertEqual(parent.subtasks.count(), 2)

    def test_same_key_on_different_endpoints_conflicts(self):

        key = "shared-key-001"

        first = self.client.post(
            "/api/tasks/",
            {
                "title": "Test task",
                "description": "Testing key scope",
            },
            format="json",
            HTTP_IDEMPOTENCY_KEY=key,
        )

        second = self.client.post(
            self.text_url,
            {"text": "Pay rent tomorrow"},
            format="json",
            HTTP_IDEMPOTENCY_KEY=key,
        )

        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 422)
        self.assertEqual(Task.objects.count(), 1)



from datetime import date

from rest_framework.test import APITestCase

from .models import Task


class TaskFilteringTests(APITestCase):

    def setUp(self):
        self.url = "/api/tasks/"

        # Three matching tasks with different due dates.
        self.create_task(
            "Django basics", "Learn views",
            "high", False, 3
        )

        self.create_task(
            "Advanced Django", "Learn serializers",
            "high", False, 1
        )

        self.create_task(
            "Django ORM", "ORM query tuning",
            "high", False, 2
        )

        # These records must be excluded by the
        # combined filter/search conditions.
        self.create_task(
            "Django completed", "Already finished",
            "high", True, 4
        )

        self.create_task(
            "Flask basics", "Another framework",
            "high", False, 5
        )

        self.create_task(
            "Django low priority", "Read documentation",
            "low", False, 6
        )

    def create_task(
        self, title, description,
        priority, completed, due_day
    ):
        return Task.objects.create(
            title=title,
            description=description,
            priority=priority,
            completed=completed,
            due_date=date(2026, 12, due_day),
        )

    def test_combined_filter_search_order_pagination(self):
        response = self.client.get(
            self.url,
            {
                "priority": "high",
                "completed": "false",
                "search": "Django",
                "ordering": "due_date",
                "page": 1,
                "page_size": 2,
            },
        )

        self.assertEqual(response.status_code, 200)

        # Three records satisfy all conditions.
        self.assertEqual(response.data["count"], 3)

        # First page contains only two.
        results = response.data["results"]
        self.assertEqual(len(results), 2)

        # Ordered by earliest due date.
        titles = [task["title"] for task in results]

        self.assertEqual(
            titles,
            ["Advanced Django", "Django ORM"],
        )

        # A second page must exist.
        self.assertIsNotNone(response.data["next"])
        self.assertIsNone(response.data["previous"])

        # Verify the remaining matching record.
        second_page = self.client.get(
            self.url,
            {
                "priority": "high",
                "completed": "false",
                "search": "Django",
                "ordering": "due_date",
                "page": 2,
                "page_size": 2,
            },
        )

        self.assertEqual(second_page.status_code, 200)
        self.assertEqual(second_page.data["count"], 3)
        self.assertEqual(
            second_page.data["results"][0]["title"],
            "Django basics",
        )

    def test_search_description(self):
        response = self.client.get(
            self.url,
            {"search": "query tuning"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)

        self.assertEqual(
            response.data["results"][0]["title"],
            "Django ORM",
        )

    def test_no_matching_tasks(self):
        response = self.client.get(
            self.url,
            {"priority": "high", "search": "Kubernetes"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 0)
        self.assertEqual(response.data["results"], [])

    def test_invalid_page_number(self):
        response = self.client.get(
            self.url,
            {"page": 999},
        )

        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            response.data["error"]["code"],
            "NOT_FOUND",
        )

    def test_default_pagination_limit(self):
        # Six records already exist.
        # Add eight more, giving us fourteen tasks.
        for index in range(8):
            Task.objects.create(
                title=f"Additional task {index}",
                description="Pagination test data",
            )

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 14)
        self.assertEqual(
            len(response.data["results"]), 10
        )
        self.assertIsNotNone(response.data["next"])


    def test_inclusive_due_date_range(self):
        # Both date boundaries should be included.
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
        # February 30 is not a valid date.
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
        # Check malformed, zero and negative page sizes.
        for value in ("abc", "0", "-5"):
            with self.subTest(value=value):
                response = self.client.get(
                    self.url,
                    {"page_size": value},
                )

                self.assertEqual(
                    response.status_code,
                    400,
                )

    def test_repeated_query_parameter(self):
        # A parameter should not appear twice.
        response = self.client.get(
            self.url
            + "?priority=high&priority=low"
        )

        self.assertEqual(response.status_code, 400)

    def test_stable_ordering_for_equal_dates(self):
        # One existing task already has December 1
        # as its due date.
        new_task = Task.objects.create(
            title="Another December 1 task",
            description="Testing ordering stability",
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

        # IDs should break ties in due_date.
        self.assertLess(first_id, second_id)
        self.assertEqual(second_id, new_task.id)

    def test_large_page_size_is_capped(self):
        # Six tasks already exist in setUp().
        # Add 110 more tasks.
        Task.objects.bulk_create([
            Task(
                title=f"Bulk task {index}",
                description="Pagination cap testing",
            )
            for index in range(110)
        ])

        response = self.client.get(
            self.url,
            {"page_size": 1000},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 116)

        # Our configured maximum is 100.
        self.assertEqual(
            len(response.data["results"]),
            100,
        )

        self.assertIsNotNone(response.data["next"])


class TaskCRUDContractTests(APITestCase):
    """
    Integration tests for the public Task CRUD API.

    Each test starts with one task in an isolated
    test database.
    """

    def setUp(self):
        self.list_url = "/api/tasks/"

        self.task = Task.objects.create(
            title="Review backend architecture",
            description="Document the API endpoints",
            priority="medium",
            completed=False,
        )

        self.detail_url = (
            f"/api/tasks/{self.task.id}/"
        )

    def assert_error_shape(
        self, response, expected_status, expected_code=None
    ):
        """
        Verify the standardized API error contract.
        """
        self.assertEqual(
            response.status_code, expected_status
        )

        self.assertIsInstance(response.data, dict)
        self.assertIn("error", response.data)

        error = response.data["error"]

        self.assertIn("code", error)
        self.assertIn("message", error)
        self.assertIn("details", error)

        self.assertIsInstance(error["details"], list)

        if expected_code is not None:
            self.assertEqual(
                error["code"], expected_code
            )

    # -----------------------------------------
    # 1. READ
    # -----------------------------------------

    def test_list_returns_paginated_response(self):
        response = self.client.get(self.list_url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(
            len(response.data["results"]), 1
        )

        self.assertEqual(
            response.data["results"][0]["id"],
            self.task.id,
        )

    def test_retrieve_existing_task(self):
        response = self.client.get(self.detail_url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.data["title"],
            "Review backend architecture",
        )

    # -----------------------------------------
    # 2. CREATE
    # -----------------------------------------

    def test_create_valid_task(self):
        payload = {
            "title": "Prepare README",
            "description": "Document the REST API",
            "priority": "high",
            "completed": False,
            "due_date": "2026-12-15",
        }

        response = self.client.post(
            self.list_url,
            payload,
            format="json",
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(Task.objects.count(), 2)

        created = Task.objects.get(
            pk=response.data["id"]
        )

        self.assertEqual(created.title, "Prepare README")
        self.assertEqual(created.priority, "high")

    # -----------------------------------------
    # 3. FULL UPDATE (PUT)
    # -----------------------------------------

    def test_put_replaces_task_fields(self):
        payload = {
            "title": "Updated architecture",
            "description": "Rewrite documentation",
            "priority": "high",
            "completed": True,
            "due_date": "2026-12-15",
            "recurrence": "none",
        }

        response = self.client.put(
            self.detail_url,
            payload,
            format="json",
        )

        self.assertEqual(response.status_code, 200)

        self.task.refresh_from_db()

        self.assertEqual(
            self.task.title,
            "Updated architecture",
        )
        self.assertEqual(self.task.priority, "high")
        self.assertTrue(self.task.completed)

    # -----------------------------------------
    # 4. PARTIAL UPDATE (PATCH)
    # -----------------------------------------

    def test_patch_changes_only_supplied_fields(self):
        original_title = self.task.title
        original_description = self.task.description

        response = self.client.patch(
            self.detail_url,
            {"completed": True},
            format="json",
        )

        self.assertEqual(response.status_code, 200)

        self.task.refresh_from_db()

        self.assertTrue(self.task.completed)
        self.assertEqual(
            self.task.title, original_title
        )
        self.assertEqual(
            self.task.description,
            original_description,
        )

    # -----------------------------------------
    # 5. DELETE
    # -----------------------------------------

    def test_delete_task(self):
        response = self.client.delete(
            self.detail_url
        )

        self.assertEqual(response.status_code, 204)
        self.assertEqual(Task.objects.count(), 0)

        # The deleted task must no longer be available.
        get_response = self.client.get(
            self.detail_url
        )

        self.assert_error_shape(
            get_response, 404, "NOT_FOUND"
        )

    def test_deleting_parent_deletes_subtasks(self):
        child = Task.objects.create(
            title="Child task",
            description="Linked to the parent",
            parent=self.task,
        )

        response = self.client.delete(
            self.detail_url
        )

        self.assertEqual(response.status_code, 204)

        # Both parent and child must be removed.
        self.assertFalse(
            Task.objects.filter(pk=self.task.id).exists()
        )

        self.assertFalse(
            Task.objects.filter(pk=child.id).exists()
        )

    # -----------------------------------------
    # 6. NOT FOUND
    # -----------------------------------------

    def test_missing_task_returns_404(self):
        missing_url = "/api/tasks/999999999/"

        responses = [
            self.client.get(missing_url),
            self.client.patch(
                missing_url,
                {"completed": True},
                format="json",
            ),
            self.client.delete(missing_url),
        ]

        for response in responses:
            self.assert_error_shape(
                response, 404, "NOT_FOUND"
            )

    # -----------------------------------------
    # 7. STRICT VALIDATION
    # -----------------------------------------

    def test_empty_title_and_description(self):
        invalid_payloads = [
            {
                "title": "   ",
                "description": "Valid description",
            },
            {
                "title": "Valid title",
                "description": "   ",
            },
        ]

        for payload in invalid_payloads:
            with self.subTest(payload=payload):
                response = self.client.post(
                    self.list_url,
                    payload,
                    format="json",
                )

                self.assert_error_shape(
                    response, 400, "VALIDATION_ERROR"
                )

        # No invalid tasks were created.
        self.assertEqual(Task.objects.count(), 1)

    def test_invalid_priority_boolean_and_date(self):
        base = {
            "title": "New task",
            "description": "Testing validation",
        }

        invalid_fields = [
            {"priority": "urgent"},
            {"completed": "false"},
            {"due_date": "2026-02-30"},
        ]

        for invalid in invalid_fields:
            with self.subTest(invalid=invalid):
                payload = {**base, **invalid}

                response = self.client.post(
                    self.list_url,
                    payload,
                    format="json",
                )

                self.assert_error_shape(
                    response, 400, "VALIDATION_ERROR"
                )

        self.assertEqual(Task.objects.count(), 1)

    def test_unknown_and_readonly_fields(self):
        base = {
            "title": "New task",
            "description": "Strict field validation",
        }

        invalid_fields = [
            {"unexpected": "value"},
            {"id": 99999},
            {"parent": self.task.id},
        ]

        for invalid in invalid_fields:
            with self.subTest(invalid=invalid):
                response = self.client.post(
                    self.list_url,
                    {**base, **invalid},
                    format="json",
                )

                self.assert_error_shape(
                    response, 400, "VALIDATION_ERROR"
                )

        self.assertEqual(Task.objects.count(), 1)

    # -----------------------------------------
    # 8. FAILED UPDATE MUST NOT CHANGE DATA
    # -----------------------------------------

    def test_put_missing_required_description(self):
        original_title = self.task.title

        response = self.client.put(
            self.detail_url,
            {"title": "Incomplete replacement"},
            format="json",
        )

        self.assert_error_shape(
            response, 400, "VALIDATION_ERROR"
        )

        self.task.refresh_from_db()

        self.assertEqual(
            self.task.title, original_title
        )

    def test_invalid_patch_does_not_modify_task(self):
        original_title = self.task.title
        original_priority = self.task.priority

        response = self.client.patch(
            self.detail_url,
            {
                "title": "Attempted change",
                "priority": "urgent",
            },
            format="json",
        )

        self.assert_error_shape(
            response, 400, "VALIDATION_ERROR"
        )

        self.task.refresh_from_db()

        self.assertEqual(
            self.task.title, original_title
        )

        self.assertEqual(
            self.task.priority, original_priority
        )

    # -----------------------------------------
    # 9. MALFORMED JSON
    # -----------------------------------------

    def test_malformed_json_returns_400(self):
        response = self.client.generic(
            "POST",
            self.list_url,
            data='{"title": "Incomplete",',
            content_type="application/json",
        )

        self.assert_error_shape(
            response, 400
        )

        # Malformed JSON must not create any task.
        self.assertEqual(Task.objects.count(), 1)


class TaskCrossEndpointTests(APITestCase):
    """
    Verify interactions between different Task API
    endpoints and protection against invalid operations.
    """

    def setUp(self):
        # Reset the in-memory idempotency cache.
        with IDEMPOTENCY_LOCK:
            IDEMPOTENCY_STORE.clear()

        self.parent = Task.objects.create(
            title="Learn Django and PostgreSQL",
            description="Backend interview preparation",
            priority="high",
        )

        self.subtasks_url = (
            f"/api/tasks/{self.parent.id}/subtasks/"
        )

        self.breakdown_url = (
            f"/api/tasks/{self.parent.id}/breakdown/"
        )

    def tearDown(self):
        # Prevent cached responses leaking into
        # other automated tests.
        with IDEMPOTENCY_LOCK:
            IDEMPOTENCY_STORE.clear()

    # -----------------------------------------
    # 1. CREATE AND READ SUBTASK
    # -----------------------------------------

    def test_create_subtask_then_retrieve_it(self):
        response = self.client.post(
            self.subtasks_url,
            {
                "title": "Review Django migrations",
                "description": "Study migration commands",
            },
            format="json",
        )

        self.assertEqual(response.status_code, 201)

        child_id = response.data["id"]

        # Verify actual database relationship.
        child = Task.objects.get(pk=child_id)
        self.assertEqual(
            child.parent_id, self.parent.id
        )

        # Retrieve children using the API.
        result = self.client.get(self.subtasks_url)

        self.assertEqual(result.status_code, 200)
        self.assertEqual(len(result.data), 1)
        self.assertEqual(
            result.data[0]["id"], child_id
        )

        self.assertEqual(Task.objects.count(), 2)

    # -----------------------------------------
    # 2. PREVENT NESTED SUBTASKS
    # -----------------------------------------

    def test_cannot_create_grandchild(self):
        child = Task.objects.create(
            title="Existing child",
            description="First-level subtask",
            parent=self.parent,
        )

        url = f"/api/tasks/{child.id}/subtasks/"

        response = self.client.post(
            url,
            {
                "title": "Grandchild",
                "description": "Must be rejected",
            },
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(Task.objects.count(), 2)
        self.assertEqual(child.subtasks.count(), 0)

    # -----------------------------------------
    # 3. INVALID PARENT ID
    # -----------------------------------------

    def test_missing_parent_subtask_endpoints(self):
        url = "/api/tasks/999999/subtasks/"

        get_response = self.client.get(url)

        post_response = self.client.post(
            url,
            {
                "title": "Orphan child",
                "description": "Missing parent",
            },
            format="json",
        )

        self.assertEqual(get_response.status_code, 404)
        self.assertEqual(post_response.status_code, 404)

        # Only our original parent should exist.
        self.assertEqual(Task.objects.count(), 1)

    # -----------------------------------------
    # 4. CLIENT CANNOT OVERRIDE PARENT
    # -----------------------------------------

    def test_parent_field_cannot_be_supplied(self):
        response = self.client.post(
            self.subtasks_url,
            {
                "title": "Injected parent",
                "description": "Parent override attempt",
                "parent": 999999,
            },
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(Task.objects.count(), 1)

    # -----------------------------------------
    # 5. FILTER BY PARENT
    # -----------------------------------------

    def test_filter_list_by_parent(self):
        child = Task.objects.create(
            title="Child task",
            description="Filter testing",
            parent=self.parent,
        )

        # Create another root task that must
        # not appear in the filtered results.
        Task.objects.create(
            title="Unrelated root task",
            description="Not a child",
        )

        response = self.client.get(
            "/api/tasks/",
            {"parent": self.parent.id},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)

        result = response.data["results"][0]
        self.assertEqual(result["id"], child.id)

    # -----------------------------------------
    # 6. MANUAL SUBTASK + AUTOMATIC BREAKDOWN
    # -----------------------------------------

    def test_manual_and_generated_subtasks_coexist(self):
        manual = self.client.post(
            self.subtasks_url,
            {
                "title": "Review API fundamentals",
                "description": "Manual subtask",
            },
            format="json",
        )

        self.assertEqual(manual.status_code, 201)

        generated = self.client.post(
            self.breakdown_url,
            {},
            format="json",
        )

        self.assertEqual(generated.status_code, 201)
        self.assertEqual(len(generated.data), 2)

        # One manual + two generated children.
        self.assertEqual(
            self.parent.subtasks.count(), 3
        )

        # One parent + three children.
        self.assertEqual(Task.objects.count(), 4)

        result = self.client.get(self.subtasks_url)

        self.assertEqual(result.status_code, 200)
        self.assertEqual(len(result.data), 3)

    # -----------------------------------------
    # 7. CASCADE DELETE AFTER BREAKDOWN
    # -----------------------------------------

    def test_delete_parent_after_breakdown(self):
        generated = self.client.post(
            self.breakdown_url,
            {},
            format="json",
        )

        self.assertEqual(generated.status_code, 201)
        self.assertEqual(Task.objects.count(), 3)

        response = self.client.delete(
            f"/api/tasks/{self.parent.id}/"
        )

        self.assertEqual(response.status_code, 204)

        # Parent and generated subtasks are gone.
        self.assertEqual(Task.objects.count(), 0)

    # -----------------------------------------
    # 8. FROM-TEXT TASK FOLLOWED BY BREAKDOWN
    # -----------------------------------------

    @patch("tasks.views.parse_task_text")
    def test_from_text_then_breakdown(self, mock_parser):
        mock_parser.return_value = {
            "title": "Study Python and PostgreSQL",
            "description": "Interview preparation",
            "priority": "high",
            "recurrence": "none",
        }

        created = self.client.post(
            "/api/tasks/from-text/",
            {"text": "Study Python and PostgreSQL"},
            format="json",
        )

        self.assertEqual(created.status_code, 201)

        generated_parent_id = created.data["id"]

        breakdown = self.client.post(
            f"/api/tasks/{generated_parent_id}/breakdown/",
            {},
            format="json",
        )

        self.assertEqual(breakdown.status_code, 201)
        self.assertEqual(len(breakdown.data), 2)

        self.assertEqual(
            Task.objects.filter(
                parent_id=generated_parent_id
            ).count(),
            2,
        )

        # Original parent + text-generated parent
        # + two newly generated children.
        self.assertEqual(Task.objects.count(), 4)

    # -----------------------------------------
    # 9. IDEMPOTENCY AFTER RESOURCE DELETION
    # -----------------------------------------

    def test_retry_after_deletion_does_not_recreate(self):
        payload = {
            "title": "Temporary task",
            "description": "Idempotency replay test",
        }

        headers = {
            "HTTP_IDEMPOTENCY_KEY": "delete-retry-001"
        }

        first = self.client.post(
            "/api/tasks/",
            payload,
            format="json",
            **headers,
        )

        self.assertEqual(first.status_code, 201)

        task_id = first.data["id"]

        deleted = self.client.delete(
            f"/api/tasks/{task_id}/"
        )

        self.assertEqual(deleted.status_code, 204)

        # Retry the exact original request.
        retry = self.client.post(
            "/api/tasks/",
            payload,
            format="json",
            **headers,
        )

        # Cached success is replayed.
        self.assertEqual(retry.status_code, 201)
        self.assertEqual(retry.data["id"], task_id)

        # But deletion must not be undone.
        self.assertFalse(
            Task.objects.filter(pk=task_id).exists()
        )

        self.assertEqual(Task.objects.count(), 1)

    # -----------------------------------------
    # 10. MALFORMED JSON ON CUSTOM ACTIONS
    # -----------------------------------------

    def test_malformed_json_on_custom_actions(self):
        urls = [
            "/api/tasks/from-text/",
            self.breakdown_url,
        ]

        for url in urls:
            with self.subTest(url=url):
                response = self.client.generic(
                    "POST",
                    url,
                    data='{"invalid":',
                    content_type="application/json",
                )

                self.assertEqual(response.status_code, 400)
                self.assertIn("error", response.data)

        self.assertEqual(Task.objects.count(), 1)

    # -----------------------------------------
    # 11. INVALID BREAKDOWN MUST NOT DELETE
    #     OR CHANGE EXISTING MANUAL CHILDREN
    # -----------------------------------------

    @patch("tasks.views.break_down_task")
    def test_invalid_breakdown_preserves_manual_child(
        self, mock_breakdown
    ):
        manual_child = Task.objects.create(
            title="Existing manual child",
            description="Must remain unchanged",
            parent=self.parent,
        )

        mock_breakdown.return_value = [
            {
                "title": "Valid generated child",
                "description": "This is valid",
            },
            {
                "title": "",
                "description": "Invalid generated title",
            },
        ]

        response = self.client.post(
            self.breakdown_url,
            {},
            format="json",
        )

        self.assertEqual(response.status_code, 502)

        # No generated child may be persisted.
        self.assertEqual(Task.objects.count(), 2)

        # The original manual child remains.
        self.assertTrue(
            Task.objects.filter(
                pk=manual_child.id,
                parent=self.parent,
            ).exists()
        )

        self.assertEqual(
            self.parent.subtasks.count(), 1
        )






