"""Combined Member traversal and LibraryLoanQueue reads on one file."""

from __future__ import annotations

from pathlib import Path

import pytest

from codology.errors import CodologyError
from codology.host.read.function_call import FunctionCallDenied
from codology.host.read.function_set_read import FunctionSetPage
from examples.library_queue_traversal.declarations import BR, ILL, MEMBER
from examples.library_queue_traversal.wiring import CombinedFixture, combined_fixture


def _queue_walk(fixture: CombinedFixture) -> tuple[list[tuple[str, str]], list[int | None]]:
    keys: list[tuple[str, str]] = []
    counts: list[int | None] = []
    cursor = ""
    while True:
        page: FunctionSetPage = fixture.invoke(cursor)
        keys.extend((row.definition.identity, row.key) for row in page.rows)
        counts.append(page.count)
        if page.next_cursor is None:
            return keys, counts
        cursor = page.next_cursor


@pytest.mark.parametrize("layout", ["primary", "remapped"])
def test_member_edges_and_queue_agree_on_authorized_active_set(tmp_path: Path, layout: str) -> None:
    with combined_fixture(tmp_path / layout, layout) as fixture:
        book_page = fixture.reader.read(MEMBER, links=("book_reservations",), count=True)
        loan_page = fixture.reader.read(MEMBER, links=("interlibrary_loans",), count=True)
        assert [row.key for row in book_page.rows] == ["BR-4", "BR-2", "BR-3", "BR-1"]
        assert book_page.count == 4
        assert [row.key for row in loan_page.rows] == ["ILL-3", "ILL-1", "ILL-2"]
        assert loan_page.count == 3

        queue_keys, counts = _queue_walk(fixture)
        assert queue_keys == [
            (BR.identity, "BR-2"),
            (ILL.identity, "ILL-1"),
            (BR.identity, "BR-3"),
            (BR.identity, "BR-1"),
            (ILL.identity, "ILL-2"),
        ]
        assert counts == [5, 5, 5]

        traversed = {(BR.identity, row.key) for row in book_page.rows} | {
            (ILL.identity, row.key) for row in loan_page.rows
        }
        assert traversed & set(queue_keys) == set(queue_keys)
        assert traversed - set(queue_keys) == {(BR.identity, "BR-4"), (ILL.identity, "ILL-3")}


def test_queue_refuses_before_fetch_when_member_read_revoked(tmp_path: Path) -> None:
    with combined_fixture(tmp_path / "revoked", "primary") as fixture:
        principal = fixture.principal()
        calls_before = fixture.provider_calls
        fixture.revoke("query", ILL.identity, "read")
        with pytest.raises(FunctionCallDenied):
            fixture.invoke(principal=principal)
        assert fixture.provider_calls == calls_before
        with pytest.raises(CodologyError):
            fixture.reader.read(MEMBER, links=("interlibrary_loans",))


def test_retired_row_leaves_traversal_and_queue_together(tmp_path: Path) -> None:
    with combined_fixture(tmp_path / "retired", "primary") as fixture:
        fixture.retire(BR, "BR-2")
        book_page = fixture.reader.read(MEMBER, links=("book_reservations",), count=True)
        assert [row.key for row in book_page.rows] == ["BR-4", "BR-3", "BR-1"]
        assert book_page.count == 3
        queue_keys, counts = _queue_walk(fixture)
        assert [key for _identity, key in queue_keys] == ["ILL-1", "BR-3", "BR-1", "ILL-2"]
        assert counts == [4, 4]
