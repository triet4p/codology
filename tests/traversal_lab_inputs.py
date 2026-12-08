"""Synthetic lab declarations and SQLite fixture for Link search refusals.

The staged application carries no internal edge and no declaration cycle, so
this module supplies a separate synthetic graph for visibility, cycle and
search-bound vectors. It owns declarations, bindings and seed rows only; the
caller builds authority, toolsets and readers in the installed child.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

from codology import DefinitionKey, LinkedDeclarations, ModuleDeclarations, link, load
from codology.declarations import Link, Module, ObjectType
from codology.model.linking import NotExported
from codology.read.mapping import ResourceBinding
from codology.read.query import LinkBinding

LAB_ALPHA = DefinitionKey("guide.lab_alpha", "1.0.0")
LAB_BETA = DefinitionKey("guide.lab_beta", "1.0.0")
LAB_RESERVE = DefinitionKey("guide.lab_reserve", "1.0.0")
LAB_BORROWER = DefinitionKey("guide.lab_borrower", "1.0.0")

TENANT = "tenant-guide"
SCOPE = "scope-guide"


class LabAlpha(ObjectType):
    """Source node with one navigable and one internal edge to the same target."""

    identity = LAB_ALPHA.identity
    version = LAB_ALPHA.version
    label: str
    alpha_to_beta = Link["guide.lab_beta", "one", "navigable", "optional"]
    alpha_internal = Link["guide.lab_beta", "one", "internal", "optional"]


class LabBeta(ObjectType):
    """Target node whose navigable edge back to Alpha completes a cycle."""

    identity = LAB_BETA.identity
    version = LAB_BETA.version
    label: str
    rank: int
    beta_to_alpha = Link["guide.lab_alpha", "one", "navigable", "optional"]


class _LabModule(Module):
    identity = "guide.lab_declared_module"
    version = "1.0.0"
    exports = (LabAlpha, LabBeta)


LAB_DECLARATIONS: LinkedDeclarations = link(
    load(ModuleDeclarations(_LabModule, (LabAlpha, LabBeta)))
)

LAB_BINDINGS: tuple[ResourceBinding, ...] = (
    ResourceBinding(
        LAB_ALPHA.identity,
        LAB_ALPHA.version,
        "lab_alphas",
        ("label", "beta_ref", "beta_internal_ref"),
        tenant_column="tenant",
        scope_column="scope",
        links=(
            LinkBinding("alpha_to_beta", LAB_BETA, "navigable", "beta_ref"),
            LinkBinding("alpha_internal", LAB_BETA, "internal", "beta_internal_ref"),
        ),
    ),
    ResourceBinding(
        LAB_BETA.identity,
        LAB_BETA.version,
        "lab_betas",
        ("label", "rank", "alpha_ref"),
        tenant_column="tenant",
        scope_column="scope",
        links=(LinkBinding("beta_to_alpha", LAB_ALPHA, "navigable", "alpha_ref"),),
    ),
)

_LAB_SCHEMA = """
CREATE TABLE lab_alphas (
    id TEXT NOT NULL, tenant TEXT NOT NULL, scope TEXT NOT NULL,
    label TEXT NOT NULL, beta_ref TEXT, beta_internal_ref TEXT,
    version INTEGER NOT NULL,
    PRIMARY KEY (tenant, id),
    FOREIGN KEY (tenant, beta_ref) REFERENCES lab_betas (tenant, id),
    FOREIGN KEY (tenant, beta_internal_ref) REFERENCES lab_betas (tenant, id));
CREATE TABLE lab_betas (
    id TEXT NOT NULL, tenant TEXT NOT NULL, scope TEXT NOT NULL,
    label TEXT NOT NULL, rank INTEGER NOT NULL, alpha_ref TEXT,
    version INTEGER NOT NULL,
    PRIMARY KEY (tenant, id),
    FOREIGN KEY (tenant, alpha_ref) REFERENCES lab_alphas (tenant, id));
"""

_LAB_ALPHA_ROWS = (
    ("LA-1", "alpha-one", "LB-1", "LB-1"),
    ("LA-2", "alpha-two", "LB-2", "LB-2"),
)
_LAB_BETA_ROWS = (
    ("LB-1", "beta-one", 1, "LA-1"),
    ("LB-2", "beta-two", 2, "LA-2"),
)


def build_lab_database(root: Path) -> Path:
    """Create a fresh, constrained lab fixture beside the caller's scratch root."""
    root.mkdir(parents=True, exist_ok=True)
    database = root / "lab.sqlite3"
    if database.exists():
        raise FileExistsError(f"lab fixture destination must be new: {database}")
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript(_LAB_SCHEMA)
        connection.executemany(
            "INSERT INTO lab_alphas "
            "(id, tenant, scope, label, beta_ref, beta_internal_ref, version) "
            "VALUES (?, ?, ?, ?, NULL, NULL, 1)",
            [(key, TENANT, SCOPE, label) for key, label, _, _ in _LAB_ALPHA_ROWS],
        )
        connection.executemany(
            "INSERT INTO lab_betas "
            "(id, tenant, scope, label, rank, alpha_ref, version) "
            "VALUES (?, ?, ?, ?, ?, NULL, 1)",
            [(key, TENANT, SCOPE, label, rank) for key, label, rank, _ in _LAB_BETA_ROWS],
        )
        connection.executemany(
            "UPDATE lab_alphas SET beta_ref = ?, beta_internal_ref = ? WHERE tenant = ? AND id = ?",
            [(beta, internal, TENANT, key) for key, _, beta, internal in _LAB_ALPHA_ROWS],
        )
        connection.executemany(
            "UPDATE lab_betas SET alpha_ref = ? WHERE tenant = ? AND id = ?",
            [(alpha, TENANT, key) for key, _, _, alpha in _LAB_BETA_ROWS],
        )
        connection.commit()
    return database


def lab_projection() -> dict[str, tuple[str, ...]]:
    """The logical field projection carried by the lab domain descriptor."""
    return {
        LAB_ALPHA.identity: ("label",),
        LAB_BETA.identity: ("label", "rank"),
    }


class LabReserve(ObjectType):
    """A definition a private module never exports."""

    identity = LAB_RESERVE.identity
    version = LAB_RESERVE.version
    label: str


class _PrivateModule(Module):
    identity = "guide.lab_private_module"
    version = "1.0.0"
    exports = ()


class LabBorrower(ObjectType):
    """An exported definition whose declared Link reaches an unexported node."""

    identity = LAB_BORROWER.identity
    version = LAB_BORROWER.version
    label: str
    reserves = Link["guide.lab_reserve", "one", "navigable", "optional"]


class _BorrowerModule(Module):
    identity = "guide.lab_borrower_module"
    version = "1.0.0"
    exports = (LabBorrower,)


def unexported_link_error() -> NotExported:
    """Return the Link-phase refusal for a cross-module unexported target."""
    try:
        link(
            load(
                ModuleDeclarations(_PrivateModule, (LabReserve,)),
                ModuleDeclarations(_BorrowerModule, (LabBorrower,)),
            )
        )
    except NotExported as error:
        return error
    raise AssertionError("Link accepted a cross-module reference to an unexported definition")
