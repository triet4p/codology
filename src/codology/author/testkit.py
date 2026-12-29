"""Reusable author fixture surface for pytest and other local runners.

An author describes one domain with public declarations, a real file-backed
SQLite seed, an optional host mapping and a set of scenario checks. The runner
composes static validation, opt-in preflight, typed query, Function and Action
success/deny/rollback scenarios, and reports which named scenario failed and
why. It imports no test framework and opens no backend of its own; all runtime
evidence comes from the author's real fixture database.

A green static phase is not runtime evidence, and a runtime scenario is never
reported as passed from a stand-in provider or a missing backend.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from codology.actions.binding import Provider
from codology.adapters.sqlite.preflight import HostPreflight, PreflightReport, preflight_binding
from codology.adapters.value_codec import StorageProfile
from codology.model.loading import ModuleDeclarations
from codology.model.validation import AuthorValidation, validate_modules
from codology.read.mapping import ResourceBinding


class ScenarioName(StrEnum):
    """The named checks a domain author can compose into one fixture."""

    VALIDATION = "validation"
    PREFLIGHT = "preflight"
    TYPED_QUERY = "typed_query"
    FUNCTION = "function"
    ACTION_SUCCESS = "action_success"
    ACTION_DENIED = "action_denied"
    ACTION_ROLLBACK = "action_rollback"


RUNTIME_SCENARIOS: frozenset[ScenarioName] = frozenset(
    {
        ScenarioName.TYPED_QUERY,
        ScenarioName.FUNCTION,
        ScenarioName.ACTION_SUCCESS,
        ScenarioName.ACTION_DENIED,
        ScenarioName.ACTION_ROLLBACK,
    }
)

_SEEDED_SCENARIOS: frozenset[ScenarioName] = RUNTIME_SCENARIOS | {
    ScenarioName.PREFLIGHT,
}


class ScenarioStatus(StrEnum):
    """What the runner can honestly say about one scenario."""

    PASSED = "passed"
    FAILED = "failed"
    NOT_RUN = "not run"


@dataclass(frozen=True, slots=True)
class ScenarioResult:
    """One observed scenario outcome and its reason."""

    scenario: ScenarioName
    status: ScenarioStatus
    detail: str


class AuthorCheckError(AssertionError):
    """A scenario check failed with an author-facing reason."""


class AuthorFixtureError(ValueError):
    """A fixture description mixes a scenario with evidence it cannot provide."""


class AuthorTestFailure(AssertionError):
    """A runner was asked to accept an outcome that did not meet its contract."""

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


@dataclass(frozen=True, slots=True)
class AuthorCase:
    """The public inputs one scenario check may use."""

    spec: AuthorFixtureSpec
    scenario: ScenarioName
    database: Path | None
    validation: AuthorValidation
    preflight: PreflightReport | None

    def require_database(self) -> Path:
        """Return the seeded file or name the missing runtime precondition."""
        if self.database is None or not self.database.is_file():
            raise AuthorCheckError(
                f"{self.scenario.value} has no seeded backend file; no substitute was used."
            )
        return self.database


@dataclass(frozen=True, slots=True)
class AuthorScenario:
    """One named check, written by the author against the public API."""

    name: ScenarioName
    check: Callable[[AuthorCase], str]


@dataclass(frozen=True, slots=True)
class AuthorFixtureSpec:
    """One domain's reusable fixture description.

    ``seed`` receives a new, empty directory and returns a freshly seeded
    SQLite file. It is called once per runtime scenario, so success, denial and
    rollback cannot observe each other's writes. A static-only fixture may omit
    it. ``bindings`` and ``provider`` are the host-declared mapping used by the
    preflight scenario; runtime scenario checks may use their own host wiring.
    """

    name: str
    declarations: tuple[ModuleDeclarations, ...]
    scenarios: tuple[AuthorScenario, ...]
    seed: Callable[[Path], Path] | None = None
    bindings: tuple[ResourceBinding, ...] = ()
    provider: Provider | None = None
    storage: StorageProfile = StorageProfile.SQLITE

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise AuthorFixtureError("a fixture needs a non-empty domain name.")
        declarations = tuple(self.declarations)
        if not declarations:
            raise AuthorFixtureError("declarations must contain ModuleDeclarations groups.")
        scenarios = tuple(self.scenarios)
        if not scenarios:
            raise AuthorFixtureError("a fixture needs at least one AuthorScenario.")
        if len({item.name for item in scenarios}) != len(scenarios):
            raise AuthorFixtureError("scenario names must be unique within one fixture.")
        if any(item.name in _SEEDED_SCENARIOS for item in scenarios) and self.seed is None:
            raise AuthorFixtureError("seeded scenarios require a real fixture seed.")
        if (
            any(item.name in RUNTIME_SCENARIOS for item in scenarios)
            and self.storage is not StorageProfile.SQLITE
        ):
            raise AuthorFixtureError("only a real SQLite file can back runtime scenarios.")
        if any(item.name is ScenarioName.PREFLIGHT for item in scenarios) and (
            not self.bindings or self.provider is None
        ):
            raise AuthorFixtureError("preflight needs host-declared bindings and a provider.")
        object.__setattr__(self, "declarations", declarations)
        object.__setattr__(self, "scenarios", scenarios)
        object.__setattr__(self, "bindings", tuple(self.bindings))


@dataclass(frozen=True, slots=True)
class AuthorTestOutcome:
    """All scenario results plus a derived, non-misleading verdict."""

    name: str
    results: tuple[ScenarioResult, ...] = field(default_factory=tuple)

    @property
    def passed(self) -> tuple[ScenarioResult, ...]:
        return tuple(item for item in self.results if item.status is ScenarioStatus.PASSED)

    @property
    def failed(self) -> tuple[ScenarioResult, ...]:
        return tuple(item for item in self.results if item.status is ScenarioStatus.FAILED)

    @property
    def not_run(self) -> tuple[ScenarioResult, ...]:
        return tuple(item for item in self.results if item.status is ScenarioStatus.NOT_RUN)

    @property
    def exit_code(self) -> int:
        """Zero only when every declared scenario actually ran and passed."""
        if self.failed:
            return 1
        if self.not_run:
            return 2
        return 0

    def summary(self) -> str:
        """Render each scenario and the overall verdict."""
        lines = [
            f"{self.name}/{item.scenario.value}: {item.status.value} — {item.detail}"
            for item in self.results
        ]
        if self.failed:
            verdict = "FAILED — at least one declared scenario did not meet its expectation."
        elif self.not_run:
            verdict = "INCOMPLETE — a scenario lacked its precondition and never ran."
        else:
            verdict = "COMPLETE — every declared scenario ran and met its expectation."
        lines.append(f"Outcome: {verdict}")
        return "\n".join(lines)

    def assert_ok(self) -> AuthorTestOutcome:
        """Fail with scenario-specific reasons unless every scenario passed."""
        if self.failed or self.not_run:
            raise AuthorTestFailure(self.summary())
        return self

    def require_failure(self, scenario: ScenarioName, reason: str) -> AuthorTestOutcome:
        """Verify a deliberate failure happened only in ``scenario`` and only for ``reason``."""
        problems = self.failed + self.not_run
        expected = (
            len(self.failed) == 1
            and not self.not_run
            and self.failed[0].scenario is scenario
            and reason in self.failed[0].detail
        )
        if not expected:
            detail = self.summary()
            raise AuthorTestFailure(
                f"expected one {scenario.value} failure containing {reason!r}; got:\n{detail}"
            )
        assert len(problems) == 1
        return self

    def result(self, scenario: ScenarioName) -> ScenarioResult:
        """Find one scenario result by name."""
        for item in self.results:
            if item.scenario is scenario:
                return item
        raise AuthorFixtureError(f"{scenario.value} was not declared in this fixture.")


def check(condition: bool, detail: str) -> None:
    """Raise a named scenario failure instead of a bare assertion."""
    if not condition:
        raise AuthorCheckError(detail)


def check_validation(case: AuthorCase) -> str:
    """Built-in validation scenario: Load, Link and Snapshot must complete."""
    if not case.validation.ok:
        reasons = "; ".join(
            f"{item.phase.value}:{item.code}" for item in case.validation.diagnostics
        )
        raise AuthorCheckError(f"static phases did not complete: {reasons}")
    return "load, link and snapshot completed without a backend or handler"


def check_preflight(case: AuthorCase) -> str:
    """Built-in preflight scenario: the host mapping must seal to this file."""
    if case.preflight is None or not case.preflight.ok:
        reasons = "; ".join(
            f"{item.phase.value}:{item.code}"
            for item in (case.preflight.diagnostics if case.preflight is not None else ())
        )
        raise AuthorCheckError(f"host preflight did not seal the mapping: {reasons or 'no report'}")
    return "host mapping sealed to the exact fixture file"


def check_equal(actual: object, expected: object, label: str) -> None:
    """Fail when an observed value differs from the author's expectation."""
    check(actual == expected, f"{label}: expected {expected!r}, observed {actual!r}")


def check_raises(error: type[Exception], call: Callable[[], object], label: str) -> Exception:
    """Fail unless a scenario raises the exact refusal the author declared."""
    unexpected: Exception | None = None
    try:
        call()
    except error as caught:
        return caught
    except Exception as caught:
        unexpected = caught
    if unexpected is not None:
        raise AuthorCheckError(
            f"{label}: expected {error.__name__}, observed {type(unexpected).__name__}"
        )
    raise AuthorCheckError(f"{label}: expected {error.__name__}, no refusal was raised")


def static_scenarios() -> tuple[AuthorScenario, ...]:
    """The two built-in scenarios available to every domain fixture."""
    return (
        AuthorScenario(ScenarioName.VALIDATION, check_validation),
        AuthorScenario(ScenarioName.PREFLIGHT, check_preflight),
    )


def _diagnostic_detail(validation: AuthorValidation) -> str:
    return "; ".join(f"{item.phase.value}:{item.code}" for item in validation.diagnostics)


def run_author_fixture(spec: AuthorFixtureSpec, workspace: Path) -> AuthorTestOutcome:
    """Run every declared scenario on its own fresh fixture and report honestly."""
    target = Path(workspace)
    target.mkdir(parents=True, exist_ok=True)
    validation = validate_modules(*spec.declarations)
    results: list[ScenarioResult] = []
    for scenario in spec.scenarios:
        database: Path | None = None
        preflight: PreflightReport | None = None
        if scenario.name in _SEEDED_SCENARIOS and validation.ok:
            assert spec.seed is not None
            case_root = target / scenario.name.value
            case_root.mkdir(parents=True, exist_ok=True)
            try:
                database = spec.seed(case_root)
            except Exception as caught:
                results.append(
                    ScenarioResult(
                        scenario.name,
                        ScenarioStatus.FAILED,
                        f"fixture seed failed: {type(caught).__name__}: {caught}",
                    )
                )
                continue
        if database is not None and spec.provider is not None:
            preflight = preflight_binding(
                validation,
                HostPreflight(spec.storage, database, spec.bindings, spec.provider),
            )
        if scenario.name in _SEEDED_SCENARIOS and not validation.ok:
            results.append(
                ScenarioResult(
                    scenario.name,
                    ScenarioStatus.NOT_RUN,
                    f"static phases did not complete: {_diagnostic_detail(validation)}",
                )
            )
            continue
        case = AuthorCase(spec, scenario.name, database, validation, preflight)
        try:
            detail = scenario.check(case)
            status, observed = ScenarioStatus.PASSED, detail or "scenario completed"
        except AuthorCheckError as caught:
            status, observed = ScenarioStatus.FAILED, str(caught)
        except AssertionError as caught:
            status, observed = ScenarioStatus.FAILED, str(caught) or "assertion failed"
        except Exception as caught:
            status, observed = (
                ScenarioStatus.FAILED,
                f"{type(caught).__name__}: {caught}",
            )
        results.append(ScenarioResult(scenario.name, status, observed))
    return AuthorTestOutcome(spec.name, tuple(results))


def fixture_runner(spec: AuthorFixtureSpec) -> Callable[[Path], AuthorTestOutcome]:
    """Return the plain callable an author wraps in a pytest fixture.

    No pytest import or plugin registration is needed: ``@pytest.fixture`` in
    the author's own conftest can call the returned runner with ``tmp_path``.
    """

    def run(workspace: Path) -> AuthorTestOutcome:
        return run_author_fixture(spec, workspace)

    return run


__all__ = [
    "RUNTIME_SCENARIOS",
    "AuthorCase",
    "AuthorCheckError",
    "AuthorFixtureError",
    "AuthorFixtureSpec",
    "AuthorScenario",
    "AuthorTestFailure",
    "AuthorTestOutcome",
    "ScenarioName",
    "ScenarioResult",
    "ScenarioStatus",
    "check",
    "check_equal",
    "check_preflight",
    "check_raises",
    "check_validation",
    "fixture_runner",
    "run_author_fixture",
    "static_scenarios",
]
