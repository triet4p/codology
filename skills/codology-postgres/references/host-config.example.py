"""Sample host-declared PostgreSQL configuration — placeholders only.

Copy the *shape*, never the values: every angle-bracketed token below is a
placeholder to be filled from the host's own secret/config store at runtime.
This file is never imported by the skill's verification script and contains
no real endpoint, role password, or credential of any kind.
"""

from codology.adapters.postgres.binding import PostgresHost

# Role-based DSNs: the writer DSN signs in as ``writer_role``; the optional
# reader DSN signs in as ``reader_role``. The adapter reads no environment
# variable and supplies no default endpoint, schema, or role — the host
# passes every fact explicitly (``src/codology/adapters/postgres/binding.py``,
# ``PostgresHost``).
host = PostgresHost(
    schema="<schema-name>",
    dsn="postgresql://<writer-role>:<writer-password>@<host>:<port>/<database>",
    mapping_version="<mapping-version>",
    writer_role="<writer-role>",
    reader_role="<reader-role>",
    read_dsn="postgresql://<reader-role>:<reader-password>@<host>:<port>/<database>",
)
