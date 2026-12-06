"""Commit-exact Python AST indexer for pallets/click."""

from __future__ import annotations

import ast
from pathlib import Path

from ..models.knowledge import ModuleNode, SymbolNode

EAGER_CLICK_MODULES = {
    "__init__",
    "_compat",
    "_utils",
    "core",
    "decorators",
    "exceptions",
    "formatting",
    "globals",
    "parser",
    "termui",
    "types",
    "utils",
}

WIN_ONLY_MODULES = {"_winconsole"}


def _module_load_mode(stem: str) -> str:
    if stem in WIN_ONLY_MODULES:
        return "win_only"
    if stem in EAGER_CLICK_MODULES:
        return "eager"
    return "lazy"


def _collect_imports(tree: ast.Module) -> tuple[list[str], list[str]]:
    top_imports: set[str] = set()
    lazy_imports: set[str] = set()

    def _visit(node: ast.AST, is_top: bool, in_type_checking: bool) -> None:
        if isinstance(node, ast.If):
            test_code = ast.unparse(node.test)
            tc = in_type_checking or ("TYPE_CHECKING" in test_code)
            for child in node.body:
                _visit(child, is_top=is_top, in_type_checking=tc)
            for child in node.orelse:
                _visit(child, is_top=is_top, in_type_checking=in_type_checking)
            return
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            for child in node.body:
                _visit(child, is_top=False, in_type_checking=in_type_checking)
            return
        if in_type_checking:
            return
        if isinstance(node, ast.Import):
            for alias in node.names:
                (top_imports if is_top else lazy_imports).add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module:
                (top_imports if is_top else lazy_imports).add(node.module)
        else:
            for sub in ast.iter_child_nodes(node):
                _visit(sub, is_top=is_top, in_type_checking=in_type_checking)

    for stmt in tree.body:
        _visit(stmt, is_top=True, in_type_checking=False)

    return sorted(top_imports), sorted(lazy_imports)


def _format_signature(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    args_src = ast.unparse(node.args)
    ret_src = f" -> {ast.unparse(node.returns)}" if node.returns is not None else ""
    prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
    return f"{prefix} {node.name}({args_src}){ret_src}"


def _doc_summary(node: ast.AST) -> str:
    doc = ast.get_docstring(node) if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef, ast.Module)) else None
    if not doc:
        return ""
    return doc.strip().splitlines()[0][:180]


def index_python_package(worktree: Path, package_rel_dir: str = "src/click") -> list[ModuleNode]:
    """Parse every Python module under ``package_rel_dir`` into structured ModuleNodes."""
    pkg_dir = worktree / package_rel_dir
    modules: list[ModuleNode] = []

    for py_file in sorted(pkg_dir.glob("*.py")):
        rel = py_file.relative_to(worktree).as_posix()
        text = py_file.read_text(encoding="utf-8")
        tree = ast.parse(text, filename=rel)
        load_mode = _module_load_mode(py_file.stem)
        is_eager = load_mode == "eager"
        top_imports, lazy_imports = _collect_imports(tree)

        symbols: list[SymbolNode] = []
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                bases = [ast.unparse(b) for b in node.bases]
                is_td = any("TypedDict" in b for b in bases)
                symbols.append(
                    SymbolNode(
                        qualname=node.name,
                        file_path=rel,
                        kind="typeddict" if is_td else "class",
                        start_line=node.lineno,
                        end_line=node.end_lineno or node.lineno,
                        signature=f"class {node.name}({', '.join(bases)})",
                        is_public=not node.name.startswith("_"),
                        is_eager_module=is_eager,
                        docstring_summary=_doc_summary(node),
                    )
                )
                for child in node.body:
                    if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        symbols.append(
                            SymbolNode(
                                qualname=f"{node.name}.{child.name}",
                                file_path=rel,
                                kind="method",
                                start_line=child.lineno,
                                end_line=child.end_lineno or child.lineno,
                                signature=_format_signature(child),
                                is_public=not child.name.startswith("_") or child.name.startswith("__"),
                                is_eager_module=is_eager,
                                docstring_summary=_doc_summary(child),
                            )
                        )
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                symbols.append(
                    SymbolNode(
                        qualname=node.name,
                        file_path=rel,
                        kind="function",
                        start_line=node.lineno,
                        end_line=node.end_lineno or node.lineno,
                        signature=_format_signature(node),
                        is_public=not node.name.startswith("_"),
                        is_eager_module=is_eager,
                        docstring_summary=_doc_summary(node),
                    )
                )
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                if node.target.id.isupper():
                    symbols.append(
                        SymbolNode(
                            qualname=node.target.id,
                            file_path=rel,
                            kind="constant",
                            start_line=node.lineno,
                            end_line=node.end_lineno or node.lineno,
                            signature=ast.unparse(node),
                            is_public=not node.target.id.startswith("_"),
                            is_eager_module=is_eager,
                        )
                    )

        modules.append(
            ModuleNode(
                path=rel,
                load_mode=load_mode,  # type: ignore[arg-type]
                top_level_imports=top_imports,
                lazy_imports=lazy_imports,
                symbols=symbols,
                line_count=len(text.splitlines()),
            )
        )

    return modules


def extract_public_exports(worktree: Path, init_rel_path: str = "src/click/__init__.py") -> list[str]:
    """Extract all explicit top-level re-exports from ``src/click/__init__.py``."""
    init_path = worktree / init_rel_path
    tree = ast.parse(init_path.read_text(encoding="utf-8"))
    exports: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.level > 0:
            for alias in node.names:
                name = alias.asname or alias.name
                if not name.startswith("_"):
                    exports.append(name)
    return sorted(set(exports))


def extract_allowed_eager_imports(
    worktree: Path, imports_test_rel: str = "tests/test_imports.py"
) -> list[str]:
    """Extract the strict Unix-only ``ALLOWED_IMPORTS`` set from ``tests/test_imports.py``."""
    path = worktree / imports_test_rel
    if not path.exists():
        return []
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "ALLOWED_IMPORTS":
                    if isinstance(node.value, ast.Set):
                        values = [
                            elt.value
                            for elt in node.value.elts
                            if isinstance(elt, ast.Constant) and isinstance(elt.value, str)
                        ]
                        return sorted(set(values))
    return []


def extract_strict_info_dict_classes(
    worktree: Path, info_dict_test_rel: str = "tests/test_info_dict.py"
) -> list[str]:
    """Identify Click classes whose ``to_info_dict()`` outputs are strictly equality-tested."""
    path = worktree / info_dict_test_rel
    if not path.exists():
        return []
    text = path.read_text(encoding="utf-8")
    candidates = [
        "FuncParamType",
        "UnprocessedParamType",
        "StringParamType",
        "Choice",
        "DateTime",
        "IntParamType",
        "IntRange",
        "FloatParamType",
        "FloatRange",
        "BoolParamType",
        "UUIDParameterType",
        "File",
        "Path",
        "Tuple",
        "Parameter",
        "Option",
        "Argument",
        "Command",
        "Group",
        "Context",
    ]
    return [c for c in candidates if c in text or c.replace("ParamType", "") in text]
