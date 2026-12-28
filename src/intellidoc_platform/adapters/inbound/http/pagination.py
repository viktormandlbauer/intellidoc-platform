"""Query parameters of paginated lists."""

from typing import Annotated

from fastapi import Query

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200

Offset = Annotated[int, Query(ge=0, description="Number of items to skip")]
Limit = Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE, description="Page size")]
