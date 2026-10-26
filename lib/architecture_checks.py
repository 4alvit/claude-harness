"""Static dependency contracts, not a sandbox or a side-effect audit."""
from __future__ import annotations

import ast
from bisect import bisect_right
from dataclasses import dataclass
from pathlib import Path
import posixpath
import re
import stat
import sys

PURE_IMPORTS = {
    "operation_contracts": frozenset(),
    "evidence_task_contracts": frozenset({"operation_contracts"}),
    "task_recipes": frozenset(),
    "routing_observation": frozenset(),
}
NATIVE_ROOT = "execution_backend"
PROVIDER_MODULES = frozenset({
    "fcc_harness_client", "fcc_vision", "fcc_vision_server", "gateway_runtime",
    "local_fcc_registration", "context_count",
})
IO_MODULES = frozenset({
    "os", "io", "subprocess", "socket", "http", "urllib", "sqlite3", "shutil",
    "tempfile", "ctypes", "multiprocessing", "threading", "asyncio", "importlib",
})
BROWSER_ROOT = "workbench/ui/src"
BROWSER_PACKAGES = frozenset({"@xterm/xterm", "@xterm/addon-fit", "@xterm/xterm/css/xterm.css"})
MAX_SOURCE_BYTES = 2 * 1024 * 1024


@dataclass(frozen=True)
class Import:
    module: str
    line: int
    symbols: tuple[str, ...] = ()


def python_imports(source: str) -> tuple[list[Import], list[int]]:
    """Collect every scope, including lazy and optional imports."""
    tree = ast.parse(source)
    imports, dynamic = [], []
    import_modules, import_functions = {"importlib"}, set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.extend(Import(alias.name, node.lineno) for alias in node.names)
            import_modules.update(alias.asname or alias.name for alias in node.names if alias.name == "importlib")
        elif isinstance(node, ast.ImportFrom):
            if node.level > 1:
                imports.append(Import("<parent-relative-import>", node.lineno))
            elif node.module in (None, "lib"):
                imports.extend(Import("lib." + alias.name, node.lineno) for alias in node.names)
            else:
                imports.append(Import(("lib." if node.level else "") + node.module, node.lineno,
                                      tuple(alias.name for alias in node.names)))
            if not node.level and node.module == "importlib":
                import_functions.update(alias.asname or alias.name for alias in node.names if alias.name == "import_module")
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            target = node.func
            if ((isinstance(target, ast.Name) and target.id in {"__import__"} | import_functions)
                    or (isinstance(target, ast.Attribute) and target.attr == "import_module"
                        and isinstance(target.value, ast.Name) and target.value.id in import_modules)):
                dynamic.append(node.lineno)
    return imports, dynamic


def local_name(module: str, available: set[str]) -> str | None:
    parts = module.split(".")
    candidate = parts[1] if parts[0] == "lib" and len(parts) > 1 else parts[0]
    return candidate if candidate in available else None


@dataclass(frozen=True)
class Token:
    kind: str
    value: str
    line: int


def _js_string(raw: str) -> str:
    def escape(match):
        value = match[1]
        if value.startswith("u{"):
            return chr(int(value[2:-1], 16))
        if value.startswith(("u", "x")):
            return chr(int(value[1:], 16))
        return {"n": "\n", "r": "\r", "t": "\t", "b": "\b", "f": "\f", "v": "\v", "0": "\0", "\n": "", "\r\n": ""}.get(value, value)
    return re.sub(r"\\(u\{[0-9a-fA-F]+\}|u[0-9a-fA-F]{4}|x[0-9a-fA-F]{2}|\r\n|[\s\S])", escape, raw)


def js_tokens(source: str) -> list[Token]:
    """Recognize module syntax without treating strings/comments as imports.

    Template expressions are inspected. This is a lexical dependency guard;
    the normal build/typecheck remains responsible for complete JS syntax.
    """
    tokens, size = [], len(source)
    lines = [match.start() for match in re.finditer("\n", source)]
    def add(kind, value, offset):
        tokens.append(Token(kind, value, bisect_right(lines, offset) + 1))
    def scan(index, expression=False):
        depth = 0
        while index < size:
            char, start = source[index], index
            if char.isspace():
                index += 1
            elif source.startswith("//", index):
                index = source.find("\n", index)
                if index < 0:
                    return size
            elif source.startswith("/*", index):
                end = source.find("*/", index + 2)
                if end < 0:
                    raise ValueError("Unterminated JavaScript comment")
                index = end + 2
            elif char in "\"'":
                index += 1
                while index < size and source[index] != char:
                    index += 2 if source[index] == "\\" else 1
                if index >= size:
                    raise ValueError("Unterminated JavaScript string")
                add("string", _js_string(source[start + 1:index]), start)
                index += 1
            elif char == "`":
                add("template", "`", start)
                index += 1
                while index < size:
                    if source[index] == "\\":
                        index += 2
                    elif source[index] == "`":
                        index += 1
                        break
                    elif source.startswith("${", index):
                        index = scan(index + 2, True)
                    else:
                        index += 1
                else:
                    raise ValueError("Unterminated JavaScript template")
            elif char == "/" and (not tokens or tokens[-1].value in {"=", "(", "[", ",", ":", "!", ";", "{", "return", "=>"}):
                index += 1
                bracket = False
                while index < size:
                    current = source[index]
                    if current == "\\":
                        index += 2
                        continue
                    if current == "[":
                        bracket = True
                    elif current == "]":
                        bracket = False
                    elif current == "/" and not bracket:
                        index += 1
                        while index < size and source[index].isalpha():
                            index += 1
                        break
                    index += 1
                else:
                    raise ValueError("Unterminated JavaScript regular expression")
                add("regexp", "", start)
            elif char.isalpha() or char in "_$":
                index += 1
                while index < size and (source[index].isalnum() or source[index] in "_$"):
                    index += 1
                add("name", source[start:index], start)
            else:
                if expression and char == "}" and depth == 0:
                    return index + 1
                depth += (char == "{") - (char == "}")
                value = "=>" if source.startswith("=>", index) else char
                add("punctuation", value, start)
                index += len(value)
        if expression:
            raise ValueError("Unterminated JavaScript template expression")
        return index
    scan(0)
    return tokens


def browser_imports(source: str) -> tuple[list[Import], list[int]]:
    tokens = js_tokens(source)
    size = len(tokens)
    imports, dynamic = [], []
    for index, token in enumerate(tokens):
        if token.kind != "name" or token.value not in {"import", "export", "require"}:
            continue
        if index and tokens[index - 1].value == ".":
            continue
        start = index + 1
        if start == size:
            continue
        following = tokens[start]
        if token.value in {"import", "require"} and following.value == "(":
            if start + 2 < size and tokens[start + 1].kind == "string" and tokens[start + 2].value in {")", ","}:
                imports.append(Import(tokens[start + 1].value, token.line))
            else:
                dynamic.append(token.line)
        elif token.value == "import" and following.kind == "string":
            imports.append(Import(following.value, token.line))
        elif (token.value == "import" and following.value != "."
              or token.value == "export" and following.value in {"{", "*", "type"}):
            depth = 0
            for offset in range(start, size):
                part = tokens[offset]
                if part.value == ";":
                    break
                if not depth and part.kind == "name" and part.value in {"const", "let", "function", "class", "export", "import"}:
                    break
                if not depth and part.kind == "name" and part.value == "from":
                    if offset + 1 < size and tokens[offset + 1].kind == "string":
                        imports.append(Import(tokens[offset + 1].value, token.line))
                        break
                depth += (part.value in {"{", "["}) - (part.value in {"}", "]"})
    return imports, dynamic


def check(root: Path) -> dict:
    """Read selected source files and return deterministic import violations."""
    root = Path(root).resolve()
    violations, checked, cache = [], set(), {}
    def issue(path, line, rule, message):
        violations.append({"path": path, "line": line, "rule": rule, "message": message})
    def read(path):
        target = root / path
        if any(part.is_symlink() for part in [target, *target.parents]):
            raise ValueError("Symlink source paths are not inspected")
        if not stat.S_ISREG(target.stat().st_mode):
            raise ValueError("Source is not a regular file")
        with target.open("rb") as source:
            raw = source.read(MAX_SOURCE_BYTES + 1)
        if len(raw) > MAX_SOURCE_BYTES:
            raise ValueError("Source exceeds 2 MiB")
        return raw.decode("utf-8")
    available = {path.stem for path in (root / "lib").glob("*.py")}
    packages = {path.name for path in (root / "lib").glob("*") if path.is_dir()}
    def inspect_python(module):
        path = "lib/" + module + ".py"
        if module not in cache:
            checked.add(path)
            try:
                cache[module] = python_imports(read(path))
            except (OSError, ValueError, SyntaxError, UnicodeError) as error:
                issue(path, getattr(error, "lineno", 1) or 1, "source", str(error))
                cache[module] = ([], [])
        return cache[module]
    for module, allowed in PURE_IMPORTS.items():
        path = "lib/" + module + ".py"
        imports, dynamic = inspect_python(module)
        for ref in imports:
            if local_name(ref.module, packages) is not None:
                issue(path, ref.line, "pure-core", "Local Python packages are outside the reviewed flat-module contract: " + ref.module)
                continue
            local = local_name(ref.module, available)
            top = ref.module.split(".")[0]
            permitted = local in allowed if local is not None else top in sys.stdlib_module_names and top not in IO_MODULES
            if local is None and top == "pathlib":
                permitted = ref.module == "pathlib" and ref.symbols == ("PurePosixPath",)
            if not permitted:
                issue(path, ref.line, "pure-core", "Disallowed dependency: " + ref.module)
        for line in dynamic:
            issue(path, line, "pure-core", "Dynamic imports are outside the pure-core contract")
    pending, visited = [NATIVE_ROOT], set()
    while pending:
        module = pending.pop()
        if module in visited:
            continue
        visited.add(module)
        imports, dynamic = inspect_python(module)
        path = "lib/" + module + ".py"
        for ref in imports:
            if local_name(ref.module, packages) is not None:
                issue(path, ref.line, "native-dependencies", "Local Python packages are outside the reviewed flat-module contract: " + ref.module)
                continue
            local = local_name(ref.module, available)
            if local in PROVIDER_MODULES or ref.module.split(".")[0] == "free_claude_code":
                issue(path, ref.line, "native-dependencies", "Native dependency reaches provider code: " + ref.module)
            elif local:
                pending.append(local)
            elif ref.module.split(".")[0] not in sys.stdlib_module_names:
                issue(path, ref.line, "native-dependencies", "Native dependency is not standard library: " + ref.module)
        for line in dynamic:
            issue(path, line, "native-dependencies", "Dynamic imports require an explicitly inspectable native dependency")
    browser_files = sorted(path for path in (root / BROWSER_ROOT).rglob("*") if path.suffix in {".js", ".jsx", ".ts", ".tsx"})
    if not browser_files:
        issue(BROWSER_ROOT, 1, "source", "Browser source files are missing")
    for path in browser_files:
        relative = path.relative_to(root).as_posix()
        try:
            imports, dynamic = browser_imports(read(relative))
        except (OSError, ValueError, UnicodeError) as error:
            issue(relative, 1, "source", str(error))
            continue
        for ref in imports:
            permitted = ref.module in BROWSER_PACKAGES
            if ref.module.startswith(".") and not any(char in ref.module for char in "\\\x00?#"):
                target = posixpath.normpath(posixpath.join(posixpath.dirname(relative), ref.module))
                permitted = target.startswith(BROWSER_ROOT + "/")
            if not permitted:
                issue(relative, ref.line, "browser-imports", "Browser dependency is outside reviewed source/packages: " + ref.module)
        for line in dynamic:
            issue(relative, line, "browser-imports", "Computed module specifiers require explicit review")
    violations.sort(key=lambda item: (item["path"], item["line"], item["rule"], item["message"]))
    return {"ok": not violations, "violations": violations,
            "checked_python_files": sorted(checked), "checked_browser_files": len(browser_files),
            "scope": "Selected static import boundaries; not a security or side-effect audit"}
