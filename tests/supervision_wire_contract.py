"""Generate the wire-contract snapshot from the daemon, MCP and CLI entry points."""

from __future__ import annotations

import argparse
import ast
import inspect
import json
import textwrap
from functools import cached_property
from operator import attrgetter
from pathlib import Path
from types import FunctionType, MethodType, ModuleType
from typing import TYPE_CHECKING, Any
from unittest.mock import create_autospec, patch

from denubis_supervision import requests
from denubis_supervision.cli import build_parser, command_to_rpc
from denubis_supervision.mail import Mail, MailSource
from denubis_supervision.mail_store import MailStore
from denubis_supervision.mcp_server import TOOL_TO_RPC, SupervisionMCPServer
from denubis_supervision.protocol import Request
from denubis_supervision.requests import OPERATIONS
from denubis_supervision.service import (
    InMemoryStore,
    SupervisionService,
)
from denubis_supervision.wake import format_wake_pointer

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

SNAPSHOT = Path(__file__).with_name("fixtures") / "supervision_wire_contract.json"
_PACKAGE = SupervisionService.__module__.split(".")[0]
_COMPREHENSIONS = (ast.GeneratorExp, ast.ListComp, ast.SetComp, ast.DictComp)

type _Function = FunctionType | MethodType
type _Parameter = dict[str, Any]
type _Path = frozenset[tuple[_Function, str]]
type _MappingReference = ast.Name | ast.Attribute


class WireContractError(ValueError):
    """A registered operation could not be described from its implementation."""


def _is_name(node: ast.AST, name: str) -> bool:
    return isinstance(node, ast.Name) and node.id == name


def _writes(scope: ast.AST, name: str) -> list[ast.Name]:
    return [
        node
        for node in ast.walk(scope)
        if isinstance(node, ast.Name)
        and node.id == name
        and isinstance(node.ctx, ast.Store | ast.Del)
    ]


class _Source:
    def __init__(self, function: _Function) -> None:
        lines, self.start = inspect.getsourcelines(function)
        [definition] = ast.parse(textwrap.dedent("".join(lines))).body
        if not isinstance(definition, ast.FunctionDef):
            raise WireContractError(f"{function.__qualname__}: expected a function")
        self.function = function
        self.definition = definition
        self.parents = {
            child: parent
            for parent in ast.walk(definition)
            for child in ast.iter_child_nodes(parent)
        }

    def error(self, node: ast.AST, reason: str) -> WireContractError:
        line = self.start + getattr(node, "lineno", 1) - 1
        return WireContractError(f"{self.function.__qualname__}:{line}: {reason}")

    def resolve_function(self, reference: ast.expr) -> _Function:
        function = self.function
        module = inspect.getmodule(function)
        namespace = vars(module) if module is not None else {}
        value = None
        match reference:
            case ast.Name(id=name):
                value = namespace.get(name)
            case ast.Attribute(value=ast.Name(id="self"), attr=name) if isinstance(
                function, MethodType
            ):
                value = getattr(function.__self__, name, None)
            case ast.Attribute(
                value=ast.Attribute(value=ast.Name(id="self"), attr=component),
                attr=name,
            ) if isinstance(function, MethodType):
                owner = vars(function.__self__).get(component)
                value = getattr(owner, name, None)
            case ast.Attribute(value=ast.Name(id=alias), attr=name):
                module = namespace.get(alias)
                if isinstance(module, ModuleType):
                    value = getattr(module, name, None)
        if not isinstance(value, FunctionType | MethodType) or (
            value.__module__.split(".")[0] != _PACKAGE
        ):
            raise self.error(
                reference, f"cannot follow mapping into {ast.unparse(reference)}"
            )
        return value

    def _loop_scopes(
        self, key: ast.Name
    ) -> Iterator[tuple[ast.For | ast.comprehension, ast.AST]]:
        current: ast.AST = key
        while current in self.parents:
            current = self.parents[current]
            if isinstance(current, ast.For):
                if all(key not in ast.walk(stmt) for stmt in current.orelse):
                    yield current, current
            elif isinstance(current, _COMPREHENSIONS):
                yield from self._visible_generators(key, current)

    @staticmethod
    def _visible_generators(
        key: ast.Name,
        current: ast.GeneratorExp | ast.ListComp | ast.SetComp | ast.DictComp,
    ) -> Iterator[tuple[ast.comprehension, ast.AST]]:
        for generator in current.generators:
            if key in ast.walk(generator.iter):
                break
            yield generator, current
            if key in ast.walk(generator):
                break

    def _local_iterable(self, name: ast.Name) -> ast.expr | None:
        writes = _writes(self.definition, name.id)
        if len(writes) != 1:
            return None
        [target] = writes
        binding = self.parents[target]
        if name.id in inspect.signature(self.function).parameters or (
            target.lineno,
            target.col_offset,
        ) >= (name.lineno, name.col_offset):
            return None
        if (isinstance(binding, ast.Assign) and binding.targets == [target]) or (
            isinstance(binding, ast.AnnAssign) and binding.target is target
        ):
            value = binding.value
        else:
            return None
        if isinstance(value, ast.List) and any(
            self._other_list_use(name, node) for node in self.parents
        ):
            return None
        return value

    def _other_list_use(self, name: ast.Name, node: ast.AST) -> bool:
        if (
            not isinstance(node, ast.Name)
            or node.id != name.id
            or not isinstance(node.ctx, ast.Load)
        ):
            return False
        parent = self.parents[node]
        return not (
            isinstance(parent, ast.For | ast.comprehension) and parent.iter is node
        )

    def keys(self, key: ast.expr) -> list[str]:
        if isinstance(key, ast.Constant) and isinstance(key.value, str):
            return [key.value]
        if isinstance(key, ast.Name):
            return self._loop_keys(key)
        raise self.error(key, f"unreadable mapping key {ast.unparse(key)}")

    def _loop_keys(self, key: ast.Name) -> list[str]:
        for loop, scope in self._loop_scopes(key):
            if not _is_name(loop.target, key.id) or key in ast.walk(loop.iter):
                continue
            if _writes(scope, key.id) != [loop.target]:
                break
            iterable = (
                self._local_iterable(loop.iter)
                if isinstance(loop.iter, ast.Name)
                else loop.iter
            )
            if isinstance(iterable, ast.Tuple | ast.List):
                return self._literal_keys(iterable, key)
            break
        raise self.error(key, f"unreadable mapping key {ast.unparse(key)}")

    def _literal_keys(self, iterable: ast.Tuple | ast.List, key: ast.Name) -> list[str]:
        keys = []
        for part in iterable.elts:
            if not isinstance(part, ast.Constant) or not isinstance(part.value, str):
                raise self.error(key, f"unreadable mapping key {ast.unparse(key)}")
            keys.append(part.value)
        return keys


def _optional(default: ast.expr | None) -> dict[str, Any]:
    if default is None:
        return {"required": False, "default": None}
    try:
        return {"required": False, "default": ast.literal_eval(default)}
    except ValueError, TypeError, SyntaxError:
        return {
            "required": False,
            "default": ast.unparse(default),
            "default_is_expression": True,
        }


def _from_get(source: _Source, attribute: ast.Attribute) -> list[_Parameter]:
    call = source.parents.get(attribute)
    if (
        attribute.attr != "get"
        or not isinstance(call, ast.Call)
        or call.func is not attribute
        or call.keywords
        or len(call.args) not in (1, 2)
        or any(isinstance(arg, ast.Starred) for arg in call.args)
    ):
        raise source.error(
            attribute, f"unsupported mapping use {ast.unparse(attribute)}"
        )
    key, *default = call.args
    optional = _optional(default[0] if default else None)
    return [{"name": name, **optional} for name in source.keys(key)]


def _from_delegation(
    source: _Source, call: ast.Call, reference: _MappingReference, path: _Path
) -> list[_Parameter]:
    function = source.resolve_function(call.func)
    if any(isinstance(arg, ast.Starred) for arg in call.args) or any(
        keyword.arg is None for keyword in call.keywords
    ):
        raise source.error(call, f"cannot bind mapping in {ast.unparse(call)}")
    keywords = {item.arg: item.value for item in call.keywords if item.arg is not None}
    try:
        bound = inspect.signature(function).bind_partial(*call.args, **keywords)
    except TypeError as exc:
        raise source.error(call, f"cannot bind mapping in {ast.unparse(call)}") from exc
    for name, value in bound.arguments.items():
        if value is reference:
            return _handler_parameters(function, name, path)
    raise source.error(reference, f"unreadable mapping argument in {ast.unparse(call)}")


def _read_reference(
    source: _Source, reference: _MappingReference, path: _Path
) -> list[_Parameter]:
    parent = source.parents[reference]
    if not isinstance(reference.ctx, ast.Load):
        raise source.error(reference, f"unsupported mapping use {ast.unparse(parent)}")
    if (
        isinstance(parent, ast.Subscript)
        and parent.value is reference
        and isinstance(parent.ctx, ast.Load)
    ):
        return [{"name": key, "required": True} for key in source.keys(parent.slice)]
    if isinstance(parent, ast.Attribute) and parent.value is reference:
        return _from_get(source, parent)
    if (
        isinstance(parent, ast.Compare)
        and len(parent.ops) == 1
        and isinstance(parent.ops[0], ast.In | ast.NotIn)
        and parent.comparators == [reference]
    ):
        return [{"name": key, "required": False} for key in source.keys(parent.left)]
    return _read_call_argument(source, reference, path)


def _read_call_argument(
    source: _Source, reference: _MappingReference, path: _Path
) -> list[_Parameter]:
    parent = source.parents[reference]
    if isinstance(parent, ast.Call) and reference in parent.args:
        return _from_delegation(source, parent, reference, path)
    if isinstance(parent, ast.keyword) and parent.arg is not None:
        call = source.parents[parent]
        if isinstance(call, ast.Call):
            return _from_delegation(source, call, reference, path)
    raise source.error(reference, f"unsupported mapping use {ast.unparse(parent)}")


def _mapping_reads(
    source: _Source, scope: ast.AST, mapping: str, path: _Path
) -> list[_Parameter]:
    return [
        item
        for node in ast.walk(scope)
        if isinstance(node, ast.Name) and node.id == mapping
        for item in _read_reference(source, node, path)
    ]


def _handler_parameters(
    function: _Function, mapping: str, path: _Path
) -> list[_Parameter]:
    source = _Source(function)
    current = (function, mapping)
    if current in path:
        raise source.error(source.definition, "recursive mapping delegation")
    return _mapping_reads(source, source.definition, mapping, path | {current})


def _keyword_parameters(function: _Function) -> list[_Parameter]:
    parameters = []
    for parameter in inspect.signature(function).parameters.values():
        if parameter.name == "caller_presence_id":
            continue
        if parameter.kind in (parameter.POSITIONAL_ONLY, parameter.VAR_POSITIONAL):
            continue
        if parameter.kind == parameter.VAR_KEYWORD:
            raise WireContractError(
                f"{function.__qualname__}: unbounded keyword parameters"
            )
        if parameter.default is parameter.empty:
            parameters.append({"name": parameter.name, "required": True})
        else:
            parameters.append(
                {
                    "name": parameter.name,
                    "required": False,
                    "default": parameter.default,
                }
            )
    return parameters


def _ordered(parameters: Iterable[_Parameter]) -> list[_Parameter]:
    distinct = {
        (item["name"], json.dumps(item, sort_keys=True)): item for item in parameters
    }
    return [distinct[key] for key in sorted(distinct)]


class _RouterProbe(SupervisionService):
    @cached_property
    def mail(self) -> Mail:
        """Describe mail without the PostgreSQL that keeps it."""
        store = create_autospec(MailStore, instance=True)
        source = MailSource(
            store=store,
            adapters={},
            can_wake=bool,
            notify=lambda _owner: None,
            read_errors=(),
        )
        return Mail(store=store, adapters={}, source=source, places=dict)

    def _dispatch_rpc(
        self,
        method: str,
        params: dict[str, Any],
        *,
        caller_presence_id: str | None = None,
    ) -> dict[str, Any]:
        return {"keys": sorted(params)}


def _is_router_filter(source: _Source, reference: ast.Attribute) -> bool:
    """Identify the items() reads exercised by the dispatch probe."""
    items = source.parents[reference]
    if not isinstance(items, ast.Attribute) or items.attr != "items":
        return False
    call = source.parents[items]
    if (
        not isinstance(call, ast.Call)
        or call.func is not items
        or call.args
        or call.keywords
    ):
        return False
    loop = source.parents[call]
    return (
        isinstance(loop, ast.comprehension)
        and loop.iter is call
        and isinstance(source.parents[loop], ast.DictComp)
    )


def _caller_parameters(router: SupervisionService) -> list[_Parameter]:
    handler = router.handle_request_with_context
    source = _Source(handler)
    request = next(iter(inspect.signature(handler).parameters))
    parameters = []
    for node in ast.walk(source.definition):
        if (
            isinstance(node, ast.Attribute)
            and node.attr == "params"
            and _is_name(node.value, request)
            and not _is_router_filter(source, node)
        ):
            parameters.extend(_read_reference(source, node, frozenset()))
    return _ordered(parameters)


def _caller_parameter_routing(
    router: _RouterProbe, keys: set[str], verbs: Iterable[str]
) -> list[dict[str, list[str]]]:
    by_kept_keys: dict[tuple[str, ...], list[str]] = {}
    for verb in sorted(verbs):
        response = router.handle_request(
            Request(method=verb, params=dict.fromkeys(sorted(keys)))
        )
        if not response.ok or response.result is None:
            raise WireContractError(
                f"cannot observe caller-parameter routing for {verb}: {response.error}"
            )
        kept = tuple(response.result["keys"])
        by_kept_keys.setdefault(kept, []).append(verb)
    return [
        {
            "kept": list(kept),
            "stripped": sorted(keys.difference(kept)),
            "verbs": methods,
        }
        for kept, methods in sorted(by_kept_keys.items())
    ]


def _rpc_contract() -> dict[str, Any]:
    service = _RouterProbe(InMemoryStore())
    [table] = [
        node.value
        for node in ast.parse(inspect.getsource(requests)).body
        if isinstance(node, ast.Assign)
        and any(_is_name(target, "OPERATIONS") for target in node.targets)
    ]
    if not isinstance(table, ast.Dict):
        raise WireContractError("expected a literal RPC dispatch table")
    keys = tuple(ast.literal_eval(key) for key in table.keys if key is not None)
    if len(keys) != len(table.keys) or len(set(keys)) != len(keys):
        raise WireContractError("expected a unique literal RPC verb")
    if keys != service.rpc_verbs:
        raise WireContractError("dispatch table differs from registered RPC verbs")
    verbs = {}
    for verb, row in OPERATIONS.items():
        function = attrgetter(row.handler)(service)
        signature = inspect.signature(function)
        injected = {"caller_presence_id": None} if row.pass_caller else {}
        if row.arguments == "mapping":
            signature.bind({}, **injected)
            mapping = next(iter(signature.parameters))
            parameters = _handler_parameters(function, mapping, frozenset())
        elif row.arguments == "keywords":
            signature.bind_partial(**injected)
            parameters = _keyword_parameters(function)
        else:
            signature.bind(*([None] if row.arguments == "caller" else []))
            parameters = []
        verbs[verb] = _ordered(parameters)
    caller = _caller_parameters(service)
    session = {"presence_id": "wire-contract", "harness": "agy", "endpoint_addr": None}
    with patch.object(service.callers, "calling_session", return_value=session):
        routing = _caller_parameter_routing(
            service, {parameter["name"] for parameter in caller}, verbs
        )
    return {
        "caller_parameters": caller,
        "caller_parameter_routing": routing,
        "verbs": verbs,
    }


def _mcp_contract(rpc_verbs: set[str]) -> dict[str, Any]:
    server = SupervisionMCPServer(caller_presence_id="wire-contract")
    response = server.handle_message(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    )
    if response is None or "result" not in response:
        raise WireContractError("MCP tools/list did not return a result")
    tools = response["result"]["tools"]
    result = {
        tool["name"]: {
            "input_schema": tool["inputSchema"],
            **({"annotations": tool["annotations"]} if "annotations" in tool else {}),
            "rpc": TOOL_TO_RPC[tool["name"]],
        }
        for tool in tools
    }
    if len(result) != len(tools) or result.keys() != TOOL_TO_RPC.keys():
        raise WireContractError("MCP tools/list and tool dispatch names differ")
    if unknown := set(TOOL_TO_RPC.values()) - rpc_verbs:
        raise WireContractError(f"MCP dispatches unknown RPC verbs: {sorted(unknown)}")
    return result


def _minimal(action: argparse.Action) -> list[str]:
    if not action.required:
        return []
    args = list(action.option_strings[:1])
    if action.nargs == 0:
        return args
    value = "1" if action.type in (int, float) else "example"
    if action.choices is not None:
        value = str(next(iter(action.choices)))
    count = action.nargs if isinstance(action.nargs, int) else 1
    return [*args, *([value] * count)]


def _one_of(parser: argparse.ArgumentParser) -> list[list[str]]:
    return [
        [action.option_strings[0] for action in group._group_actions]
        for group in parser._mutually_exclusive_groups
    ]


def cli_commands(parser: argparse.ArgumentParser) -> dict[str, argparse.ArgumentParser]:
    """Return the parser of each command by its words, one or two.

    The first of two words can be a command alone.
    """
    found = {}
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for word, child in action.choices.items():
                below = cli_commands(child)
                found |= {f"{word} {rest}": leaf for rest, leaf in below.items()}
                if not below or child.get_default("command") is not None:
                    found[word] = child
    return found


def minimal_arguments(parser: argparse.ArgumentParser) -> list[str]:
    """Give a command what it cannot do without."""
    chosen = [
        group._group_actions[0]
        for group in parser._mutually_exclusive_groups
        if group.required
    ]
    return [
        *(argument for action in parser._actions for argument in _minimal(action)),
        *(word for action in chosen for word in (action.option_strings[0], "example")),
    ]


def _cli_contract(rpc_verbs: set[str]) -> dict[str, Any]:
    parser = build_parser()
    result = {}
    for verb, subparser in cli_commands(parser).items():
        actions = [
            action
            for action in subparser._actions
            if not isinstance(action, argparse._HelpAction)
        ]
        parsed = parser.parse_args([*verb.split(), *minimal_arguments(subparser)])
        rpc, params = command_to_rpc(
            parsed, {"TMUX_PANE": "%1", "TMUX": "/tmp/private,100,0"}
        )
        if rpc not in rpc_verbs:
            raise WireContractError(f"CLI {verb!r} dispatches unknown RPC verb {rpc!r}")
        result[verb] = {
            "arguments": [
                {
                    "option_strings": action.option_strings,
                    "dest": action.dest,
                    "required": action.required,
                    "choices": list(action.choices)
                    if action.choices is not None
                    else None,
                    "default": action.default,
                }
                for action in actions
            ],
            **({"one_of": one_of} if (one_of := _one_of(subparser)) else {}),
            "rpc": rpc,
            "parameter_keys": sorted(params),
        }
    return result


def render_contract() -> str:
    """Render a deterministic snapshot of the currently registered interfaces."""
    rpc = _rpc_contract()
    verbs = set(rpc["verbs"])
    contract = {
        "lost_sight_pointer": format_wake_pointer(
            event_id="event", edge_id="edge", kind="lost_sight"
        ),
        "wake_pointer_with_siblings": format_wake_pointer(
            event_id="event",
            edge_id="edge",
            kind="stop",
            turn_id="turn",
            siblings_waiting=1,
        ),
        "rpc": rpc,
        "mcp_tools": _mcp_contract(verbs),
        "cli_verbs": _cli_contract(verbs),
    }
    return json.dumps(contract, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--write", action="store_true", help="Write the checked-in snapshot"
    )
    args = parser.parse_args()
    try:
        snapshot = render_contract()
    except WireContractError as exc:
        parser.exit(1, f"wire contract: {exc}\n")
    if args.write:
        SNAPSHOT.write_text(snapshot, encoding="utf-8")
    else:
        print(snapshot, end="")


if __name__ == "__main__":
    main()
