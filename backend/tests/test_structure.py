"""The structure of the debug feature: each folder imports only the folders
its row in ``ALLOWED`` lists, so the layers stay in order."""

import ast
import importlib.util
from collections.abc import Iterator
from pathlib import Path

PACKAGE = "app.features.debug"
DEBUG = Path(__file__).parents[1] / "app" / "features" / "debug"

# service.py and router.py, which sit in no folder of their own.
ROOT = "the root"

# Bottom first: a folder and the folders it may import. The modules of one
# folder may import each other. A new folder gets a row here.
ALLOWED: dict[str, set[str]] = {
    "schemas": set(),
    "kicad": {"schemas"},
    "circuit": {"schemas", "kicad"},
    "circuit/calculations": {"schemas", "kicad", "circuit"},
    "datasheets": {"schemas", "kicad", "circuit"},
    "checks": {"schemas", "kicad", "circuit", "datasheets"},
    "spice": {"schemas", "kicad", "circuit", "circuit/calculations", "datasheets"},
    "spice/regulators": {
        "schemas",
        "kicad",
        "circuit",
        "circuit/calculations",
        "datasheets",
        "spice",
    },
}
ALLOWED["analysis"] = set(ALLOWED)
ALLOWED[ROOT] = set(ALLOWED)


def _folder(path: Path, debug: Path) -> str:
    """The name in ``ALLOWED`` of a folder in the package at ``debug``."""
    return ROOT if path == debug else path.relative_to(debug).as_posix()


def _imported_names(tree: ast.Module, package: str) -> Iterator[tuple[int, str]]:
    """The line and the full dotted name of each import in a module of
    ``package``, imports inside functions included."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node.lineno, alias.name
        elif isinstance(node, ast.ImportFrom):
            source = importlib.util.resolve_name("." * node.level + (node.module or ""), package)
            for alias in node.names:
                yield node.lineno, f"{source}.{alias.name}"


def _imported_folder(name: str, debug: Path) -> str | None:
    """The folder a dotted name is in, or None when it's outside the package."""
    if name != PACKAGE and not name.startswith(f"{PACKAGE}."):
        return None
    path = debug
    for part in name.removeprefix(PACKAGE).split(".")[1:]:
        if not (path / part).is_dir():
            break
        path /= part
    return _folder(path, debug)


def _layer_problems(debug: Path) -> list[str]:
    """One line per import that ``ALLOWED`` doesn't list, and per folder
    without a row, in the package at ``debug``."""
    problems = []
    for file in sorted(debug.rglob("*.py")):
        folder = _folder(file.parent, debug)
        where = f"app/features/debug/{file.relative_to(debug).as_posix()}"
        if folder not in ALLOWED:
            problems.append(f"{where}: {folder} has no row in ALLOWED")
            continue
        package = ".".join([PACKAGE, *file.parent.relative_to(debug).parts])
        for line, name in _imported_names(ast.parse(file.read_text()), package):
            imported = _imported_folder(name, debug)
            if imported not in (None, folder) and imported not in ALLOWED[folder]:
                problems.append(f"{where}:{line} imports {imported}")
    return problems


def test_debug_folders_import_only_the_folders_below_them() -> None:
    assert _layer_problems(DEBUG) == []


def test_layer_problems_name_the_file_the_line_and_the_folder(tmp_path) -> None:
    files = {
        "service.py": "from app.features.debug.analysis import context\n",
        "analysis/context.py": "from app.features.debug import service\n",
        "circuit/calculations/rc.py": "from ..values import parse\n",
        "circuit/values.py": "import json\n\nfrom app.features.debug.circuit import calculations\n",
        "kicad/design.py": (
            "def f():\n"
            "    import app.features.debug.analysis.context\n"
            "    from ..checks import esd\n"
        ),
        "extra/new.py": "",
    }
    for name, source in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source)
    (tmp_path / "checks").mkdir()

    assert _layer_problems(tmp_path) == [
        "app/features/debug/analysis/context.py:1 imports the root",
        "app/features/debug/circuit/values.py:3 imports circuit/calculations",
        "app/features/debug/extra/new.py: extra has no row in ALLOWED",
        "app/features/debug/kicad/design.py:2 imports analysis",
        "app/features/debug/kicad/design.py:3 imports checks",
    ]
