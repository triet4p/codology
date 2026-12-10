# Library queue traversal

One load set and one SQLite file carry the library `Member`
(`guide.library_member@1.0.0`) together with both exact
`LibraryLoanQueue@1.0.0` members (`library_fixture.book_reservation@1.0.0`
and `library_fixture.interlibrary_loan@1.0.0`).

`Member` declares a directed navigable edge to each queue member
(`book_reservations`, `interlibrary_loans`). Each queue-member table carries
that edge as a composite foreign key over `(tenant, member)` referencing the
member table in the same file, tenant and scope. A governed Link traversal
out of `Member` therefore reaches exactly the carrier rows, and the queue
view Function over the same rows returns the authorized active set
(pending rows in the session tenant/scope whose lifecycle entry is active
and whose member type is granted). Both layouts — the primary names and a
FIELD-style remap of tables, keys, tenant/scope columns and the carrier
column — serve the same logical rows.

```python
from pathlib import Path

from examples.library_queue_traversal.declarations import MEMBER
from examples.library_queue_traversal.wiring import combined_fixture

with combined_fixture(Path(".tmp/library-queue"), "primary") as fixture:
    reservations = fixture.reader.read(MEMBER, links=("book_reservations",))
    page = fixture.invoke()
```

The fixed tests in `tests/test_library_queue_traversal.py` assert the
traversal/queue agreement, refusal before fetch after a member grant is
revoked, and joint exclusion after a row is retired.
