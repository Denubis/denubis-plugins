"""Detect automated tests that freeze raw documentation wording."""

import ast
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

_RAW_STRING_METHODS = {
    "casefold",
    "join",
    "lower",
    "lstrip",
    "removeprefix",
    "removesuffix",
    "replace",
    "rstrip",
    "split",
    "splitlines",
    "strip",
    "upper",
}
_CONTENT_PROBE_METHODS = {"count", "endswith", "find", "index", "startswith"}
_REGEX_PROBE_METHODS = {"fullmatch", "match", "search"}
_WORDING_COMPARE_OPERATORS = (ast.Eq, ast.NotEq, ast.In, ast.NotIn)
_TEMP_PATH_FIXTURES = frozenset(
    {"tmp_path", "tmpdir", "tmp_path_factory", "tmpdir_factory"}
)
_TEMP_PATH_METHODS = frozenset({"glob", "joinpath", "mktemp", "resolve", "rglob"})
_TEMP_PATH_CONSTRUCTORS = frozenset({"TemporaryDirectory", "mkdtemp"})
_ASSIGNMENTS = (ast.Assign, ast.AnnAssign)
_LOOPS = (ast.For, ast.AsyncFor)


@dataclass(frozen=True)
class Violation:
    """One raw-document wording assertion."""

    filename: str
    line: int

    def __str__(self) -> str:
        """Render a location and actionable failure."""
        return (
            f"{self.filename}:{self.line}: raw documentation wording assertion; "
            "test processed behavior or move the expectation to a review rubric"
        )


@dataclass(frozen=True)
class _Scope:
    """The names that hold a path or a document's raw text inside one function."""

    document_path_names: set[str]
    temp_path_names: set[str]
    raw_names: set[str]
    raw_functions: set[str]


def _mentions_markdown(module: ast.Module) -> bool:
    return any(
        isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and node.value.lower().endswith(".md")
        for node in ast.walk(module)
    )


def _is_markdown_literal(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and node.value.lower().endswith(".md")
    )


def _function_parameter_names(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
) -> set[str]:
    args = function.args
    parameters = [*args.posonlyargs, *args.args, *args.kwonlyargs]
    return {parameter.arg for parameter in parameters}


def _is_temp_path_call(
    call: ast.Call,
    *,
    temp_path_names: set[str],
) -> bool:
    function = call.func
    if isinstance(function, ast.Name):
        if function.id in _TEMP_PATH_CONSTRUCTORS:
            return True
        return (
            function.id == "Path"
            and bool(call.args)
            and _is_temp_path_expression(
                call.args[0],
                temp_path_names=temp_path_names,
            )
        )
    if isinstance(function, ast.Attribute):
        if function.attr in _TEMP_PATH_CONSTRUCTORS:
            return True
        return function.attr in _TEMP_PATH_METHODS and _is_temp_path_expression(
            function.value,
            temp_path_names=temp_path_names,
        )
    return False


def _is_temp_path_expression(
    expression: ast.expr,
    *,
    temp_path_names: set[str],
) -> bool:
    if isinstance(expression, ast.Name):
        return expression.id in temp_path_names
    if isinstance(expression, ast.BinOp) and isinstance(expression.op, ast.Div):
        return _is_temp_path_expression(
            expression.left,
            temp_path_names=temp_path_names,
        )
    if isinstance(expression, ast.JoinedStr):
        return any(
            isinstance(value, ast.FormattedValue)
            and _is_temp_path_expression(
                value.value,
                temp_path_names=temp_path_names,
            )
            for value in expression.values
        )
    if isinstance(expression, ast.Call):
        return _is_temp_path_call(expression, temp_path_names=temp_path_names)
    return False


def _assigned_names(targets: list[ast.expr]) -> set[str]:
    return {
        node.id
        for target in targets
        for node in ast.walk(target)
        if isinstance(node, ast.Name)
    }


def _bindings(node: ast.AST) -> list[tuple[ast.expr, set[str]]]:
    """Each expression a statement binds, with the names it binds it to."""
    match node:
        case ast.Assign(targets=targets, value=value):
            return [(value, _assigned_names(targets))]
        case ast.AnnAssign(target=target, value=ast.expr() as value):
            return [(value, _assigned_names([target]))]
        case (
            ast.For(target=target, iter=value) | ast.AsyncFor(target=target, iter=value)
        ):
            return [(value, _assigned_names([target]))]
        case ast.With(items=items) | ast.AsyncWith(items=items):
            return [
                (item.context_expr, _assigned_names([item.optional_vars]))
                for item in items
                if item.optional_vars is not None
            ]
    return []


def _names_bound_to(
    statements: Iterable[ast.AST],
    matches: Callable[[ast.expr, set[str]], bool],
    *,
    known: Iterable[str] = (),
) -> set[str]:
    """``known`` and every name bound, directly or through another, to a match.

    ``matches`` reads an expression and the names found so far. The passes repeat
    until one adds nothing, so a name may be used above the line that binds it.
    """
    names = set(known)
    bindings = [binding for node in statements for binding in _bindings(node)]
    changed = True
    while changed:
        changed = False
        for value, bound in bindings:
            if not bound <= names and matches(value, names):
                names |= bound
                changed = True
    return names


def _temp_path_names_in_function(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
) -> set[str]:
    return _names_bound_to(
        ast.walk(function),
        lambda value, names: _is_temp_path_expression(value, temp_path_names=names),
        known=_function_parameter_names(function) & _TEMP_PATH_FIXTURES,
    )


def _is_document_path_expression(
    expression: ast.expr,
    *,
    document_path_names: set[str],
    temp_path_names: set[str],
) -> bool:
    if _is_temp_path_expression(expression, temp_path_names=temp_path_names):
        return False
    if _is_markdown_literal(expression):
        result = True
    elif isinstance(expression, ast.Name):
        result = expression.id in document_path_names
    elif isinstance(expression, ast.BinOp):
        result = _is_document_path_expression(
            expression.left,
            document_path_names=document_path_names,
            temp_path_names=temp_path_names,
        ) or _is_document_path_expression(
            expression.right,
            document_path_names=document_path_names,
            temp_path_names=temp_path_names,
        )
    elif isinstance(expression, ast.JoinedStr):
        result = any(_is_markdown_literal(value) for value in expression.values)
    elif isinstance(expression, ast.Call):
        function = expression.func
        is_path_constructor = isinstance(function, ast.Name) and function.id == "Path"
        is_path_enumerator = isinstance(function, ast.Attribute) and function.attr in {
            "glob",
            "rglob",
        }
        result = (is_path_constructor or is_path_enumerator) and any(
            _is_document_path_expression(
                argument,
                document_path_names=document_path_names,
                temp_path_names=temp_path_names,
            )
            for argument in expression.args
        )
    else:
        result = False
    return result


def _module_document_path_names(module: ast.Module) -> set[str]:
    return _names_bound_to(
        (node for node in module.body if isinstance(node, _ASSIGNMENTS)),
        lambda value, names: _is_document_path_expression(
            value, document_path_names=names, temp_path_names=set()
        ),
    )


def _document_path_names_in_function(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    *,
    module_document_paths: set[str],
    temp_path_names: set[str],
) -> set[str]:
    return _names_bound_to(
        (
            node
            for node in ast.walk(function)
            if isinstance(node, (*_ASSIGNMENTS, *_LOOPS))
        ),
        lambda value, names: _is_document_path_expression(
            value, document_path_names=names, temp_path_names=temp_path_names
        ),
        known=module_document_paths,
    )


def _is_raw_text_call(call: ast.Call, scope: _Scope) -> bool:
    function = call.func
    if isinstance(function, ast.Name):
        return function.id in scope.raw_functions
    if not isinstance(function, ast.Attribute):
        return False
    if function.attr == "read_text":
        return _is_document_path_expression(
            function.value,
            document_path_names=scope.document_path_names,
            temp_path_names=scope.temp_path_names,
        )
    return function.attr in _RAW_STRING_METHODS and _any_raw_text(
        [function.value, *call.args], scope
    )


def _is_raw_text_expression(expression: ast.expr, scope: _Scope) -> bool:
    match expression:
        case ast.Name(id=name):
            return name in scope.raw_names
        case ast.Call():
            return _is_raw_text_call(expression, scope)
        case ast.BinOp(left=left, right=right):
            return _any_raw_text([left, right], scope)
        case ast.Subscript(value=value):
            return _is_raw_text_expression(value, scope)
        case ast.IfExp(body=body, orelse=orelse):
            return _any_raw_text([body, orelse], scope)
    return False


def _any_raw_text(expressions: Iterable[ast.expr], scope: _Scope) -> bool:
    return any(_is_raw_text_expression(expression, scope) for expression in expressions)


def _function_scope(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    *,
    module_document_paths: set[str],
    raw_functions: set[str],
) -> _Scope:
    temp_path_names = _temp_path_names_in_function(function)
    document_path_names = _document_path_names_in_function(
        function,
        module_document_paths=module_document_paths,
        temp_path_names=temp_path_names,
    )
    scope = _Scope(document_path_names, temp_path_names, set(), raw_functions)
    raw_names = _names_bound_to(
        (node for node in ast.walk(function) if isinstance(node, _ASSIGNMENTS)),
        lambda value, names: _is_raw_text_expression(
            value, replace(scope, raw_names=names)
        ),
    )
    return replace(scope, raw_names=raw_names)


def _raw_returning_functions(
    module: ast.Module,
    *,
    module_document_paths: set[str],
) -> set[str]:
    functions = [
        node
        for node in module.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]
    raw_functions: set[str] = set()
    changed = True
    while changed:
        changed = False
        for function in functions:
            scope = _function_scope(
                function,
                module_document_paths=module_document_paths,
                raw_functions=raw_functions,
            )
            returned = [
                node.value
                for node in ast.walk(function)
                if isinstance(node, ast.Return) and node.value is not None
            ]
            if function.name not in raw_functions and _any_raw_text(returned, scope):
                raw_functions.add(function.name)
                changed = True
    return raw_functions


def _uses_content_probe(expression: ast.expr, scope: _Scope) -> bool:
    for node in ast.walk(expression):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if node.func.attr in _CONTENT_PROBE_METHODS and _is_raw_text_expression(
            node.func.value, scope
        ):
            return True
        if node.func.attr in _REGEX_PROBE_METHODS and _any_raw_text(node.args, scope):
            return True
    return False


def _is_wording_assertion(assertion: ast.Assert, scope: _Scope) -> bool:
    if _uses_content_probe(assertion.test, scope):
        return True
    return any(
        _any_raw_text([comparison.left, *comparison.comparators], scope)
        for comparison in ast.walk(assertion.test)
        if isinstance(comparison, ast.Compare)
        and any(
            isinstance(operator, _WORDING_COMPARE_OPERATORS)
            for operator in comparison.ops
        )
    )


def find_prose_change_assertions(source: str, *, filename: str) -> list[Violation]:
    """Return obvious raw-document wording assertions in one Python test module.

    This is a bounded lint for supported AST shapes, not a proof that prose tests are
    absent or semantically independent.
    """
    module = ast.parse(source, filename=filename)
    if not _mentions_markdown(module):
        return []

    module_document_paths = _module_document_path_names(module)
    raw_functions = _raw_returning_functions(
        module,
        module_document_paths=module_document_paths,
    )
    violations: list[Violation] = []
    for function in ast.walk(module):
        if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        scope = _function_scope(
            function,
            module_document_paths=module_document_paths,
            raw_functions=raw_functions,
        )
        violations.extend(
            Violation(filename=filename, line=assertion.lineno)
            for assertion in ast.walk(function)
            if isinstance(assertion, ast.Assert)
            and _is_wording_assertion(assertion, scope)
        )
    return sorted(violations, key=lambda violation: violation.line)
