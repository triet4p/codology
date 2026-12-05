"""Run the same consumer over three domains and two physical library mappings."""

from __future__ import annotations

import json
import tempfile
from dataclasses import asdict
from pathlib import Path

from examples.governed_read import consumer, model, wiring


def main() -> None:
    scratch = Path(".tmp")
    scratch.mkdir(exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="governed-read-", dir=scratch))
    for spec, layout in (
        (model.LIBRARY, "primary"),
        (model.LIBRARY, "remapped"),
        (model.CLINIC, "primary"),
        (model.PROCUREMENT_FINANCE, "primary"),
    ):
        report = consumer.run(wiring.build(root, spec, layout=layout))
        summary = {
            "domain": report.domain,
            "keys": [row.key for row in report.explicit.rows],
            "fields": report.explicit.rows[0].fields,
            "count": report.explicit.count,
            "discovered": [row.key for row in report.discovered.rows],
            "resolved": report.resolved.fields,
            "ambiguity": dict(report.ambiguity),
            "no_path": report.no_path["result"],
            "function": None if report.function is None else asdict(report.function),
        }
        print(json.dumps(summary, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
