"""ROLL-UP: how a non-additive measure (a ratio) is computed for a set, from its additive components.

A ratio such as the cost performance index cannot be summed or averaged over a set of subjects: the
set's figure is the ratio of the SUMS of its components (sum of earned value over sum of actual cost),
never the mean of the members' ratios. An output row declares this on the measure:

    cpi: {label: "...", rolls_up: {components: {bcwp: bcwp, acwp: acwp},
                                   formula: "bcwp / acwp", undefined_when: "acwp == 0"}}

`components` maps a local name used in the formula to the key of a sibling measure of the same row
(each of which is itself additive). `formula` is a closed arithmetic grammar over those names. It is
parsed by a small recursive-descent parser into frozen nodes and evaluated exactly in `Decimal`;
nothing is ever handed to `eval`, `compile` or a Python parser. `max(a, b)` is the one function: exactly two
arguments, each a full expression (the clamp `max(0, required - committed)` is not linear, so a measure
that needs it declares `rolls_up` and is never summed). `undefined_when` is optional and only
gives the REASON when a component is zero (`<name> == 0`); ANY zero divisor makes the figure
undefined, declared or not. An undefined figure is an `Undefined` value, never 0, 1 or infinity.

One function, `roll_up`, serves one member and a whole set, so both come from one definition.

Pure and stdlib only. Imports as `utils.rollup` in the flattened image and `agent_fleet.utils.rollup`
in the repo; it imports nothing from the fleet.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from decimal import Context, Decimal, InvalidOperation
from typing import Any, Iterable, Mapping, Optional, Union

_NAME = re.compile(r"[a-z][a-z0-9_]*")
_TOKEN = re.compile(r"\s*(?:(?P<num>[0-9]+(?:\.[0-9]+)?)|(?P<name>[a-z][a-z0-9_]*)|(?P<op>[-+*/(),]))")
_UNDEFINED_WHEN = re.compile(r"\s*([a-z][a-z0-9_]*)\s*==\s*0\s*")
_ALLOWED_KEYS = frozenset({"components", "formula", "undefined_when"})
_HELD = ("`held` is withdrawn (12-06): a component is summed; a row that needs a held component "
         "brings it back with its live case")
_CTX = Context(prec=34)

Unit = dict[str, int]


@dataclass(frozen=True)
class Name:
    name: str
    paren: bool = False

    @property
    def text(self) -> str:
        return self.name


@dataclass(frozen=True)
class Num:
    literal: str
    paren: bool = False

    @property
    def text(self) -> str:
        return self.literal


@dataclass(frozen=True)
class BinOp:
    op: str
    left: "Node"
    right: "Node"
    paren: bool = False

    @property
    def text(self) -> str:
        return f"{_wrapped(self.left)} {self.op} {_wrapped(self.right)}"


@dataclass(frozen=True)
class Max:
    left: "Node"
    right: "Node"
    paren: bool = False

    @property
    def text(self) -> str:
        return f"max({self.left.text}, {self.right.text})"


Node = Union[Name, Num, BinOp, Max]


def _wrapped(node: Node) -> str:
    return f"({node.text})" if node.paren else node.text


@dataclass(frozen=True)
class RollUp:
    components: tuple[tuple[str, str], ...]     # (local name, measure key), declaration order
    formula: str                                # whitespace-normalised
    undefined_when: Optional[str]               # normalised `<name> == 0`, or None
    tree: Node


@dataclass(frozen=True)
class Undefined:
    reason: str
    declared: bool
    expression: str


# ---- the grammar ----------------------------------------------------------------------------------

def _tokenize(formula: str) -> list[tuple[str, str, int]]:
    out: list[tuple[str, str, int]] = []
    pos = 0
    while True:
        if formula[pos:].strip() == "":
            return out
        m = _TOKEN.match(formula, pos)
        if m is None:
            bad = pos + (len(formula[pos:]) - len(formula[pos:].lstrip()))
            raise ValueError(f"formula {formula!r}: unexpected character {formula[bad]!r} at position {bad}")
        kind = m.lastgroup or ""
        out.append((kind, m.group(kind), m.start(kind)))
        pos = m.end()


class _Parser:
    def __init__(self, formula: str) -> None:
        self.formula = formula
        self.tokens = _tokenize(formula)
        self.i = 0

    def _fail(self, what: str) -> ValueError:
        if self.i < len(self.tokens):
            _, tok, pos = self.tokens[self.i]
            return ValueError(f"formula {self.formula!r}: {what}, found {tok!r} at position {pos}")
        return ValueError(f"formula {self.formula!r}: {what}, found the end of the formula")

    def _peek(self) -> tuple[str, str]:
        if self.i < len(self.tokens):
            return self.tokens[self.i][0], self.tokens[self.i][1]
        return "", ""

    def parse(self) -> Node:
        if not self.tokens:
            raise ValueError(f"formula {self.formula!r}: is empty")
        node = self._expr()
        if self.i != len(self.tokens):
            raise self._fail("expected an operator")
        return node

    def _expr(self) -> Node:
        node = self._term()
        while self._peek() in (("op", "+"), ("op", "-")):
            op = self.tokens[self.i][1]
            self.i += 1
            node = BinOp(op, node, self._term())
        return node

    def _term(self) -> Node:
        node = self._atom()
        while self._peek() in (("op", "*"), ("op", "/")):
            op = self.tokens[self.i][1]
            self.i += 1
            node = BinOp(op, node, self._atom())
        return node

    def _atom(self) -> Node:
        kind, tok = self._peek()
        if kind == "name":
            follows_paren = self.i + 1 < len(self.tokens) and self.tokens[self.i + 1][1] == "("
            if follows_paren and tok != "max":
                raise ValueError(f"formula {self.formula!r}: `{tok}(` is a call to a function; the only "
                                 f"function is `max`")
            if tok == "max":
                if not follows_paren:
                    self.i += 1
                    raise self._fail("`max` is a function and needs `(a, b)`")
                self.i += 1
                return self._max()
            self.i += 1
            return Name(tok)
        if kind == "num":
            self.i += 1
            return Num(tok)
        if (kind, tok) == ("op", "("):
            self.i += 1
            inner = self._expr()
            if self._peek() != ("op", ")"):
                raise self._fail("expected `)`")
            self.i += 1
            return _with_paren(inner)
        raise self._fail("expected a name, a number or `(`")


    def _max(self) -> Node:
        self.i += 1                                  # the `(`
        args = [self._expr()]
        while self._peek() == ("op", ","):
            self.i += 1
            args.append(self._expr())
        if self._peek() != ("op", ")"):
            raise self._fail("expected `,` or `)` in `max(...)`")
        if len(args) != 2:
            raise ValueError(f"formula {self.formula!r}: `max` takes exactly two arguments, found {len(args)}")
        self.i += 1
        return Max(args[0], args[1])


def _with_paren(node: Node) -> Node:
    return replace(node, paren=True)


def parse_formula(formula: str) -> Node:
    """The closed grammar: names, numerals, `+ - * /`, parentheses. ValueError names formula and position."""
    if not isinstance(formula, str):
        raise ValueError(f"formula {formula!r}: is not a string")
    return _Parser(formula).parse()


def _names(node: Node) -> list[str]:
    if isinstance(node, Name):
        return [node.name]
    if isinstance(node, Num):
        return []
    return _names(node.left) + _names(node.right)


def _has_division(node: Node) -> bool:
    if isinstance(node, BinOp):
        return node.op == "/" or _has_division(node.left) or _has_division(node.right)
    if isinstance(node, Max):
        return _has_division(node.left) or _has_division(node.right)
    return False


def _has_max(node: Node) -> bool:
    if isinstance(node, Max):
        return True
    if isinstance(node, BinOp):
        return _has_max(node.left) or _has_max(node.right)
    return False


def _is_zero_numeral(node: Node) -> bool:
    return isinstance(node, Num) and Decimal(node.literal) == 0


# ---- units ----------------------------------------------------------------------------------------

def _unit_of(unit: Optional[str]) -> Unit:
    return {} if unit is None else {unit: 1}


def _fmt(unit: Unit) -> str:
    if not unit:
        return "dimensionless"
    return " * ".join(b if e == 1 else f"{b}^{e}" for b, e in sorted(unit.items()))


def _combine(a: Unit, b: Unit, sign: int) -> Unit:
    out = dict(a)
    for base, exp in b.items():
        out[base] = out.get(base, 0) + sign * exp
    return {k: v for k, v in out.items() if v != 0}


def _unit_check(node: Node, units: Mapping[str, Unit], formula: str) -> Unit:
    if isinstance(node, Name):
        return units[node.name]
    if isinstance(node, Num):
        return {}
    left = _unit_check(node.left, units, formula)
    right = _unit_check(node.right, units, formula)
    if isinstance(node, Max):
        if _is_zero_numeral(node.left):
            return right                      # zero is zero in any unit
        if _is_zero_numeral(node.right):
            return left
        if left != right:
            raise ValueError(f"formula {formula!r}: `{node.text}` compares unlike units "
                             f"({_fmt(left)} and {_fmt(right)}); a numeral other than zero is dimensionless")
        return left
    if node.op in "+-":
        if left != right:
            raise ValueError(f"formula {formula!r}: `{node.text}` adds or subtracts unlike units "
                             f"({_fmt(left)} and {_fmt(right)})")
        return left
    return _combine(left, right, 1 if node.op == "*" else -1)


# ---- declaration ----------------------------------------------------------------------------------

def parse_rollup(raw: Any, *, components_units: Mapping[str, Optional[str]],
                 declared_unit: Optional[str]) -> RollUp:
    """Parse and check one `rolls_up` mapping. `components_units` maps each local component name to the
    unit of the measure it names (the caller resolves it); `declared_unit` is the measure's own unit."""
    if not isinstance(raw, Mapping):
        raise ValueError(f"rolls_up {raw!r}: is not a mapping")
    if "held" in raw:
        raise ValueError(f"rolls_up: {_HELD}")
    extra = sorted(str(k) for k in set(raw) - _ALLOWED_KEYS)
    if extra:
        raise ValueError(f"rolls_up carries {extra}; it holds {sorted(_ALLOWED_KEYS)} only")
    for key in ("components", "formula"):
        if key not in raw:
            raise ValueError(f"rolls_up declares no {key!r}")
    comps = raw["components"]
    if not isinstance(comps, Mapping) or not comps:
        raise ValueError(f"rolls_up components {comps!r}: is not a non-empty mapping")
    pairs: list[tuple[str, str]] = []
    for local, key in comps.items():
        if isinstance(key, Mapping) and "held" in key:
            raise ValueError(f"rolls_up component {local!r}: {_HELD}")
        if not isinstance(local, str) or _NAME.fullmatch(local) is None:
            raise ValueError(f"rolls_up component name {local!r}: is not a name matching ^[a-z][a-z0-9_]*$")
        if local == "max":
            raise ValueError("rolls_up component name 'max': is reserved for the function `max(a, b)`")
        if not isinstance(key, str) or not key:
            raise ValueError(f"rolls_up component {local!r}: {key!r} is not a measure key (a string)")
        pairs.append((local, key))
    formula_raw = raw["formula"]
    tree = parse_formula(formula_raw)
    text = tree.text
    used = set(_names(tree))
    declared = {local for local, _ in pairs}
    unknown = sorted(used - declared)
    if unknown:
        raise ValueError(f"formula {text!r}: names {unknown}, which are not declared components {sorted(declared)}")
    unused = sorted(declared - used)
    if unused:
        raise ValueError(f"formula {text!r}: declared components {unused} are not used")
    if not _has_division(tree) and not _has_max(tree):
        raise ValueError(f"formula {text!r}: has no division and no `max`; a formula over additive components "
                         f"with only `+ - *` is additive itself: declare `additive_over`, not `rolls_up` "
                         f"(`max` is not linear, so a formula with it is rolled up)")
    missing = sorted(declared - set(components_units))
    if missing:
        raise ValueError(f"rolls_up: no unit supplied for components {missing}")
    result = _unit_check(tree, {k: _unit_of(components_units[k]) for k in declared}, text)
    want = _unit_of(declared_unit)
    if result != want:
        raise ValueError(f"formula {text!r}: computes unit {_fmt(result)}, the measure declares {_fmt(want)}")
    undefined_when: Optional[str] = None
    if raw.get("undefined_when") is not None or "undefined_when" in raw:
        uw = raw["undefined_when"]
        m = _UNDEFINED_WHEN.fullmatch(uw) if isinstance(uw, str) else None
        if m is None:
            raise ValueError(f"undefined_when {uw!r}: is not `<name> == 0`")
        if m.group(1) not in declared:
            raise ValueError(f"undefined_when {uw!r}: {m.group(1)!r} is not a declared component {sorted(declared)}")
        if not _has_division(tree):
            raise ValueError(f"undefined_when {uw!r}: formula {text!r} has no division, so no divisor can be zero")
        undefined_when = f"{m.group(1)} == 0"
    return RollUp(tuple(pairs), text, undefined_when, tree)


# ---- evaluation -----------------------------------------------------------------------------------

def to_decimal(x: Any) -> Decimal:
    """THE conversion of a served number to Decimal: `Decimal(str(x))`. Refuses bool, None, NaN, infinity."""
    if isinstance(x, bool) or not isinstance(x, (int, float, str, Decimal)):
        raise ValueError(f"{x!r}: not a number that converts to Decimal")
    try:
        d = Decimal(str(x))
    except InvalidOperation:
        raise ValueError(f"{x!r}: not a number that converts to Decimal") from None
    if not d.is_finite():
        raise ValueError(f"{x!r}: NaN and infinity do not convert")
    return d


class _ZeroDivisor(Exception):
    def __init__(self, text: str) -> None:
        self.text = text


def _value(node: Node, values: Mapping[str, Decimal]) -> Decimal:
    if isinstance(node, Name):
        return values[node.name]
    if isinstance(node, Num):
        return Decimal(node.literal)
    a = _value(node.left, values)
    b = _value(node.right, values)
    if isinstance(node, Max):
        return a if a >= b else b
    if node.op == "+":
        return _CTX.add(a, b)
    if node.op == "-":
        return _CTX.subtract(a, b)
    if node.op == "*":
        return _CTX.multiply(a, b)
    if b == 0:
        divisor = node.right
        bare = divisor.text
        raise _ZeroDivisor(bare)
    return _CTX.divide(a, b)


def evaluate(rollup: RollUp, values: Mapping[str, Decimal]) -> Union[Decimal, Undefined]:
    """Exact Decimal value of the formula over `values` (keyed by LOCAL name), or an `Undefined`."""
    want = {local for local, _ in rollup.components}
    if set(values) != want:
        raise ValueError(f"values name {sorted(values)}; the roll-up's components are {sorted(want)}")
    if rollup.undefined_when is not None:
        name = rollup.undefined_when.split("==")[0].strip()
        if values[name] == 0:
            return Undefined(f"undefined: {rollup.undefined_when}", True, rollup.formula)
    try:
        return _value(rollup.tree, values)
    except _ZeroDivisor as zero:
        return Undefined(f"undefined: a divisor is zero ({zero.text})", False, rollup.formula)


def component_sums(rollup: RollUp, rows: Iterable[Mapping[str, Any]]) -> dict[str, Decimal]:
    """Each component's SUM across `rows`, keyed by local name. A row without a component's measure, or
    holding None there, raises: it is not a zero."""
    rows = list(rows)
    if not rows:
        raise ValueError("roll_up over no rows")
    values: dict[str, Decimal] = {}
    for local, key in rollup.components:
        total = Decimal(0)
        for i, row in enumerate(rows):
            if key not in row or row[key] is None:
                raise ValueError(f"row {i} has no value for component {local!r} (measure {key!r}); "
                                 f"a member without the component is not a zero")
            total = _CTX.add(total, to_decimal(row[key]))
        values[local] = total
    return values


def roll_up(rollup: RollUp, rows: Iterable[Mapping[str, Any]]) -> Union[Decimal, Undefined]:
    """The figure of one member or of a set: the formula over each component's SUM across `rows`.
    A row without a component's measure, or holding None there, raises: it is not a zero."""
    return evaluate(rollup, component_sums(rollup, rows))


def result_unit(rollup: RollUp, units: Mapping[str, Optional[str]]) -> Unit:
    """The unit the formula computes when each component (keyed by local name) carries `units[local]`.
    ValueError when the formula adds, subtracts or compares unlike units."""
    return _unit_check(rollup.tree, {local: _unit_of(units[local]) for local, _ in rollup.components}, rollup.formula)


def _substituted(node: Node, values: Mapping[str, Decimal]) -> str:
    if isinstance(node, Name):
        d = format(values[node.name], "f")
        text = f"({d})" if d.startswith("-") else d
    elif isinstance(node, Num):
        text = node.literal
    elif isinstance(node, Max):
        text = f"max({_substituted(node.left, values)}, {_substituted(node.right, values)})"
    else:
        text = f"{_substituted(node.left, values)} {node.op} {_substituted(node.right, values)}"
    return f"({text})" if node.paren and not isinstance(node, (Name, Num, Max)) else text


def working(rollup: RollUp, values: Mapping[str, Decimal], result: Union[Decimal, Undefined]) -> str:
    """The formula, then the formula with the totals substituted, then the result:
    `bcwp / acwp = 1234000 / 1300000 = 0.949...`. An undefined result ends `= undefined (<reason>)`."""
    tail = f"undefined ({result.reason})" if isinstance(result, Undefined) else format(result, "f")
    return f"{rollup.formula} = {_substituted(rollup.tree, values)} = {tail}"
