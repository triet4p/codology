"""One generic Python consumer for every governed queue fixture.

The consumer holds only a host-issued fixture surface. It builds one logical
request, compares the direct query with the read-only Function, then resolves
concrete refs from the same admitted page. It has no domain name, table,
column, grant, provider or principal branch.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import final

from codology.errors import CodologyError
from codology.host.read.set_read_handoff import ResolvedHandoff
from codology.host.read.set_read_query import SetReadPage
from codology.read.query import QueryRow
from codology.read.set_read_contract import SetReadRequest
from examples.domain_read.fixture import QueueFixture

DefinitionView = tuple[str, str]


@dataclass(frozen=True, slots=True)
class ConsumerPage:
    """The value-free shape a consumer can observe from any queued page."""

    keys: tuple[str, ...]
    definitions: tuple[DefinitionView, ...]
    values: tuple[Mapping[str, object], ...]
    count: int | None
    has_cursor: bool


@dataclass(frozen=True, slots=True)
class ConsumerReport:
    """One end-to-end observation: query, Function and concrete refs."""

    direct: ConsumerPage
    function: ConsumerPage
    refs: tuple[ResolvedHandoff, ...]
    admission: str


def _page(rows: Sequence[QueryRow[object]], count: int | None, cursor: str | None) -> ConsumerPage:
    return ConsumerPage(
        keys=tuple(row.key for row in rows),
        definitions=tuple((row.definition.identity, row.definition.version) for row in rows),
        values=tuple(row.values for row in rows),
        count=count,
        has_cursor=cursor is not None,
    )


def refusal(call: Callable[[], object]) -> CodologyError:
    """Capture the one coarse refusal a public surface is allowed to show."""
    try:
        call()
    except CodologyError as exc:
        return exc
    raise AssertionError("the call was expected to refuse")


@final
class QueueConsumer:
    """One consumer instance bound to one host fixture surface."""

    __slots__ = ("_fixture",)

    def __init__(self, fixture: QueueFixture) -> None:
        self._fixture = fixture

    def query(self, request: SetReadRequest) -> ConsumerPage:
        page: SetReadPage = self._fixture.read(request)
        return _page(page.rows, page.count, page.next_cursor)

    def function(self, cursor: str = "") -> ConsumerPage:
        result = self._fixture.invoke(cursor)
        page = result.value
        assert result.provenance.definition == self._fixture.function
        return _page(page.rows, page.count, page.next_cursor)

    def refs(self, request: SetReadRequest) -> tuple[ResolvedHandoff, ...]:
        page = self._fixture.materialize(request)
        return tuple(self._fixture.resolve(item.ref, item.definition) for item in page.objects)

    def run(self, request: SetReadRequest, cursor: str = "") -> ConsumerReport:
        """Run all three public steps and require one logical projection."""
        direct = self.query(request)
        function = self.function(cursor)
        refs = self.refs(request)
        if (direct.keys, direct.definitions, direct.values, direct.count) != (
            function.keys,
            function.definitions,
            function.values,
            function.count,
        ):
            raise AssertionError("query and Function disagree on the logical page")
        if len(refs) != len(direct.keys):
            raise AssertionError("not every concrete row produced a ref")
        for resolved, key in zip(refs, direct.keys, strict=True):
            if resolved.key != key:
                raise AssertionError("a resolved ref does not name its source row")
        return ConsumerReport(direct, function, refs, f"admission:{len(direct.keys)}")


__all__ = ["ConsumerPage", "ConsumerReport", "QueueConsumer", "refusal"]
