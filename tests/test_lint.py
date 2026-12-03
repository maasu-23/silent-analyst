"""A small lint, standard library only: syntax, unused imports, bare excepts, stray whitespace."""

import ast
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKIP = {".git", "runs", "build", "__pycache__"}


def python_files():
    for folder, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in SKIP]
        for name in sorted(files):
            if name.endswith(".py"):
                yield os.path.join(folder, name)


def problems_in(path):
    with open(path, encoding="utf-8") as handle:
        source = handle.read()
    try:
        tree = ast.parse(source, path)
    except SyntaxError as exc:
        return [(exc.lineno, "syntax error")]
    found = []
    imported = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported[(alias.asname or alias.name).split(".")[0]] = node.lineno
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                imported[alias.asname or alias.name] = node.lineno
    used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    exported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "__all__"
                                                for t in node.targets):
            exported |= {e.value for e in getattr(node.value, "elts", []) if isinstance(e, ast.Constant)}
    if os.path.basename(path) != "__init__.py":  # an __init__ re-exports on purpose
        for name, line in sorted(imported.items(), key=lambda item: item[1]):
            if name not in used and name not in exported:
                found.append((line, "unused import %s" % name))
    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler) and node.type is None:
            found.append((node.lineno, "bare except"))
    for number, line in enumerate(source.splitlines(), 1):
        if line.rstrip() != line:
            found.append((number, "trailing whitespace"))
        if "\t" in line[:len(line) - len(line.lstrip())]:
            found.append((number, "tab indentation"))
    return found


class TestLint(unittest.TestCase):
    def test_the_repository_is_clean(self):
        report = ["%s:%d: %s" % (os.path.relpath(path, ROOT), line, message)
                  for path in python_files() for line, message in problems_in(path)]
        self.assertEqual(report, [], "\n" + "\n".join(report))

    def test_the_check_catches_what_it_claims_to(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "bad.py")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("import os\nimport sys\ntry:\n    sys.exit\nexcept:\n    pass \n")
            messages = sorted(message for _, message in problems_in(path))
        self.assertEqual(messages, ["bare except", "trailing whitespace", "unused import os"])


if __name__ == "__main__":
    unittest.main()
