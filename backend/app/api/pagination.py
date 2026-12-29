"""Standard pagination envelope shared by list endpoints.

Legacy calls that send only ``limit``/``offset`` keep their old array response.
When a caller sends ``page`` or ``page_size``, the endpoint returns the standard
``{items, total, page, page_size, pages, has_more}`` object instead.
"""
from __future__ import annotations


def page_window(page: int | None, page_size: int | None, limit: int, offset: int):
    if page is None and page_size is None:
        return False, None, limit, offset
    resolved_page = max(1, int(page or 1))
    resolved_size = min(200, max(1, int(page_size or min(max(limit, 1), 200))))
    return True, resolved_page, resolved_size, (resolved_page - 1) * resolved_size


def page_result(items: list, total: int, page: int, page_size: int) -> dict:
    total = max(0, int(total))
    pages = (total + page_size - 1) // page_size if page_size else 0
    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": pages,
        "has_more": page < pages,
    }
