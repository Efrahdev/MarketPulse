"""The fence between the live path and everything else, checked from source code.

Two rules for every module in rulebook/live/:
  1. It declares LIVE_INPUTS as a literal tuple of register ids, and every id is a LIVE lens.
  2. It never imports market_pulse.rulebook.lenses or market_pulse.rulebook.challengers, by absolute or
     relative import, so a logged lens or a challenger book cannot reach the order sheet even by accident.

The check reads source with `ast` and runs nothing, so it also works on a module that would fail to import.
"""
import ast
from pathlib import Path

from .registry import BY_ID, Role

PACKAGE = "market_pulse.rulebook"
FORBIDDEN = (f"{PACKAGE}.lenses", f"{PACKAGE}.challengers")
LIVE_DIR = Path(__file__).resolve().parent / "live"


def _resolve(module, level, current):
    """Absolute name of a `from ... import` target seen in module `current` (a dotted name)."""
    if level == 0:
        return module or ""
    parts = current.split(".")
    # `current` is a module; for a package __init__ the caller passes "pkg.__init__", so one level = the package.
    base = parts[:-level]
    return ".".join(base + ([module] if module else []))


def _forbidden(name):
    return any(name == f or name.startswith(f + ".") for f in FORBIDDEN)


def check_source(source, module):
    """Violations (a list of strings) for one live module's source; `module` is its dotted name."""
    try:
        tree = ast.parse(source)
    except SyntaxError as error:
        return [f"{module}: does not parse ({error.msg}, line {error.lineno})"]
    found = []
    declared = None
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if _forbidden(alias.name):
                    found.append(f"{module}: imports {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            target = _resolve(node.module, node.level, module)
            if _forbidden(target):
                found.append(f"{module}: imports from {target}")
            else:
                for alias in node.names:
                    if _forbidden(f"{target}.{alias.name}"):
                        found.append(f"{module}: imports {target}.{alias.name}")
        elif isinstance(node, ast.Call):
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
            if name in ("import_module", "__import__"):
                found.append(f"{module}: dynamic import is not allowed on the live path")
    for node in tree.body:
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
        if any(isinstance(t, ast.Name) and t.id == "LIVE_INPUTS" for t in targets):
            try:
                declared = ast.literal_eval(node.value)
            except ValueError:
                found.append(f"{module}: LIVE_INPUTS must be a literal tuple of ids")
                declared = ()
    if declared is None:
        found.append(f"{module}: does not declare LIVE_INPUTS")
    elif not isinstance(declared, tuple) or not all(isinstance(i, str) for i in declared):
        found.append(f"{module}: LIVE_INPUTS must be a tuple of strings")
    else:
        for lens_id in declared:
            lens = BY_ID.get(lens_id)
            if lens is None:
                found.append(f"{module}: LIVE_INPUTS names {lens_id}, which is not in the register")
            elif lens.role is not Role.LIVE:
                found.append(f"{module}: LIVE_INPUTS names {lens_id}, whose role is {lens.role.value}")
    return found


def check_live_package(directory=LIVE_DIR):
    """Violations across every .py file under rulebook/live/ (an empty list means the fence holds)."""
    found = []
    directory = Path(directory)
    for path in sorted(directory.rglob("*.py")):
        relative = path.relative_to(directory).with_suffix("")
        module = ".".join((f"{PACKAGE}.live", *relative.parts))
        found += check_source(path.read_text(encoding="utf-8"), module)
    return found
