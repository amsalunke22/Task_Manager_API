
# Task Manager REST API

A RESTful task management backend built with Django REST Framework and PostgreSQL.

The application supports task CRUD operations, natural-language task creation, subtasks, automatic breakdown, idempotent requests, filtering, search, sorting, and pagination.

## Technology Stack

- Python 3.14
- Django 5.2
- Django REST Framework
- PostgreSQL 17
- Docker Compose
- django-filter
- Python unittest / Django test framework

## Features

### Task Management
- Create, retrieve, update, and delete tasks
- Required task title and description
- Priority: low, medium, high
- Completion status
- Optional due date
- Recurrence: none, daily, weekly, monthly
- Automatic creation and update timestamps

### Natural-Language Task Creation
- Convert plain-English instructions into task data
- Interpret supported expressions such as "tomorrow"
- Recognize supported monthly recurrence expressions
- Validate generated data before database insertion
- Return an error when parsing or generated data is invalid

The parser is currently rule-based and is designed to be replaceable with an LLM implementation.

### Subtasks
- Create subtasks under an existing parent
- List subtasks of a parent
- Restrict task hierarchy to one subtask level
- Cascade-delete subtasks when their parent is deleted

### Automatic Breakdown
- Break a parent task into smaller tasks
- Split supported task titles containing commas or "and"
- Validate every generated subtask before saving
- Use PostgreSQL transactions to prevent partial saves
- Reject attempts to break down existing subtasks

### Idempotency
An optional `Idempotency-Key` header is supported for:

- `POST /api/tasks/`
- `POST /api/tasks/from-text/`
- `POST /api/tasks/{id}/breakdown/`

Behavior:
- First successful request executes normally
- Identical retry returns the original successful response
- Reusing a key with a different request returns HTTP 422
- Failed responses are not cached
- Requests without a key execute normally

The idempotency store is in memory. It is not persistent across server restarts or shared across multiple server processes.

### Task Querying
- Filter by priority, completion, recurrence and parent
- Filter by exact due date or inclusive date range
- Search titles and descriptions
- Order by supported fields
- Page-number pagination
- Maximum page size: 100
- Validation of malformed or unsupported query parameters

## Project Structure

```text
Task_Manager_API/
├── config/
│   ├── settings.py
│   └── urls.py
├── tasks/
│   ├── models.py
│   ├── serializers.py
│   ├── views.py
│   ├── urls.py
│   ├── ai.py
│   ├── filters.py
│   ├── pagination.py
│   ├── idempotency.py
│   ├── api_errors.py
│   ├── tests.py
│   └── migrations/
├── manage.py
├── compose.yaml
├── requirements.txt
├── .env.example
└── README.md
```

## Local Setup

### Prerequisites

- Python 3.14
- Docker Desktop with Docker Compose
- Git

### 1. Clone the repository

```powershell
git clone <YOUR_REPOSITORY_URL>
cd Task_Manager_API
```

### 2. Create a virtual environment

```powershell
py -3.14 -m venv .venv
```

### 3. Install dependencies

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### 4. Configure environment variables

Create `.env` from `.env.example` and supply the required configuration values.

The variables must match the names referenced in `config/settings.py` and `compose.yaml`.

Never commit `.env` or production credentials.

### 5. Start PostgreSQL

```powershell
docker compose up -d
docker compose ps
```

The development configuration maps PostgreSQL to port 5433 on the host.

### 6. Apply migrations

```powershell
.\.venv\Scripts\python.exe manage.py migrate
```

### 7. Run the API

```powershell
.\.venv\Scripts\python.exe manage.py runserver
```

Development API base URL:

`http://127.0.0.1:8000/api/`

## API Endpoints

| Method | Endpoint | Description |
|---|---|---|
| GET | `/api/tasks/` | List and query tasks |
| POST | `/api/tasks/` | Create a task |
| GET | `/api/tasks/{id}/` | Retrieve a task |
| PUT | `/api/tasks/{id}/` | Full task update |
| PATCH | `/api/tasks/{id}/` | Partial task update |
| DELETE | `/api/tasks/{id}/` | Delete a task |
| POST | `/api/tasks/from-text/` | Create a task from text |
| GET | `/api/tasks/{id}/subtasks/` | List a parent's subtasks |
| POST | `/api/tasks/{id}/subtasks/` | Create a subtask |
| POST | `/api/tasks/{id}/breakdown/` | Generate subtasks |

## Example: Create a Task

**Request**

```http
POST /api/tasks/
Content-Type: application/json
```

```json
{
  "title": "Learn Django REST Framework",
  "description": "Practice serializers and viewsets",
  "priority": "high",
  "completed": false,
  "due_date": "2026-12-15",
  "recurrence": "none"
}
```

**Response**

HTTP `201 Created`

The response contains the saved task, including its generated ID and timestamps.

## Example: Natural-Language Task Creation

```http
POST /api/tasks/from-text/
Content-Type: application/json
```

```json
{
  "text": "Remind me to pay rent on the 1st of every month"
}
```

The rule-based parser generates structured task attributes, including a monthly recurrence and an upcoming due date.

## Example: Automatic Breakdown

```http
POST /api/tasks/1/breakdown/
Content-Type: application/json
```

```json
{}
```

For a parent titled `Learn Django and PostgreSQL`, the parser can generate two subtasks.

If any generated item fails validation, no generated subtasks are saved.

## Filtering, Search and Pagination

Example:

```http
GET /api/tasks/?priority=high&completed=false&search=Django&ordering=due_date&page=1&page_size=10
```

Supported parameters:

| Parameter | Description |
|---|---|
| `priority` | Exact priority |
| `completed` | `true` or `false` |
| `due_date` | Exact date |
| `due_date_from` | Inclusive start date |
| `due_date_to` | Inclusive end date |
| `recurrence` | Recurrence type |
| `parent` | Parent task ID |
| `search` | Search title and description |
| `ordering` | Supported sort field; `-` for descending |
| `page` | Page number |
| `page_size` | Results per page, capped at 100 |

The task list response includes `count`, `next`, `previous`, and `results`.

## Error Responses

The API uses a consistent error envelope:

```json
{
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "Validation failed",
    "details": [
      {
        "field": "title",
        "issue": "must not be empty"
      }
    ]
  }
}
```

Important HTTP status codes:

| Status | Meaning |
|---|---|
| 200 | Successful retrieval or update |
| 201 | Resource created |
| 204 | Resource deleted |
| 400 | Invalid request |
| 404 | Resource not found |
| 422 | Idempotency key conflict |
| 502 | Invalid or failed generated output |

## Automated Testing

Run all application tests:

```powershell
.\.venv\Scripts\python.exe manage.py test tasks -v 2
```

The tests cover:

- Task model validation
- CRUD operations
- Strict request validation
- Natural-language parsing
- Subtask hierarchy
- Breakdown validation and atomic rollback
- Idempotency and request replay
- Filtering and pagination
- Cross-endpoint behavior
- Standardized error responses

Django creates an isolated test database and destroys it after testing.

## Current Limitations

- Natural-language interpretation is rule-based, not a live LLM integration.
- Automatic breakdown supports limited conjunction and comma patterns.
- Idempotency data is stored only in process memory.
- The in-memory global idempotency lock is not designed for high throughput.
- Page-number pagination can shift when records are inserted or deleted between requests.
- Additional deployment security configuration is required before production use.

## Future Improvements

- Pluggable LLM-based task parsing
- Durable idempotency storage using PostgreSQL or Redis
- User authentication and authorization
- Task ownership and multi-user isolation
- Background task processing
- Structured logging and monitoring
- CI/CD pipeline

## License

Add an appropriate license before public distribution.
