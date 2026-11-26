
from rest_framework.pagination import PageNumberPagination


class TaskPagination(PageNumberPagination):
    """
    Paginate the task list.

    Default page size: 10
    Client-requested page size: 1 to 100
    """

    page_size = 10

    page_size_query_param = "page_size"

    max_page_size = 100

    page_query_param = "page"
