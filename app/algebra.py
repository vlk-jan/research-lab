"""Safe symbolic algebra checker for the Arithmancer (MT-8).

Stdlib-only by default, with optional SymPy support when installed. Untrusted text
is NEVER passed to eval(), compile(), or sympy.sympify(): expressions are parsed
strictly via ast.parse(..., mode="eval") against a tight allowlist of numbers,
plain symbol names, basic arithmetic, bounded powers, and whitelisted math
functions/constants.

Critical invariant: "not shown equal" is NEVER reported as "not equal".
equal(a, b) reports equal=False only when a concrete numeric counterexample or
an exact non-zero polynomial/rational difference proves inequality.
"""
from __future__ import annotations

import argparse
import ast
from dataclasses import dataclass
from fractions import Fraction
import json
import keyword
import math
import random
import re
import sys

try:
    import sympy as _sympy
except ImportError:
    _sympy = None

MAX_LENGTH = 500
MAX_DEPTH = 25
MAX_NODES = 200
MAX_EXPONENT = 20
MAX_POLY_DEGREE = 20
MAX_POLY_TERMS = 500
MAX_INT_BITS = 200
MAX_SYMBOL_LEN = 32

ALLOWED_FUNCS = frozenset({"sin", "cos", "tan", "exp", "log", "sqrt", "abs"})
CONSTANTS = frozenset({"pi", "e"})
SYMBOL_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")
NUMERIC_SAMPLES = 24
NUMERIC_REL_TOL = 1e-6


class AlgebraError(ValueError):
    """Raised when an expression or argument violates the algebra grammar or limits."""


@dataclass(frozen=True)
class Num:
    value: Fraction


@dataclass(frozen=True)
class Const:
    name: str


@dataclass(frozen=True)
class Sym:
    name: str


@dataclass(frozen=True)
class Unary:
    op: str
    arg: Expr


@dataclass(frozen=True)
class BinOp:
    op: str
    left: Expr
    right: Expr


@dataclass(frozen=True)
class Call:
    func: str
    arg: Expr


Expr = Num | Const | Sym | Unary | BinOp | Call


def validate_symbol(name: str) -> str:
    """Validate a plain variable name (no leading underscore, no dunder, not reserved)."""
    if not isinstance(name, str) or not name or len(name) > MAX_SYMBOL_LEN:
        raise AlgebraError("Invalid symbol name")
    if name.startswith("_") or "__" in name or not SYMBOL_RE.fullmatch(name):
        raise AlgebraError(f"Disallowed symbol name: {name!r}")
    if keyword.iskeyword(name) or name in ("None", "True", "False"):
        raise AlgebraError(f"Disallowed keyword as symbol: {name!r}")
    if name in ALLOWED_FUNCS or name in CONSTANTS:
        raise AlgebraError(f"Reserved name cannot be used as variable: {name!r}")
    return name


def _const_numeric_value(expr: Expr) -> Fraction | None:
    """Return exact Fraction value if expr is a purely numeric constant tree, else None."""
    if isinstance(expr, Num):
        return expr.value
    if isinstance(expr, Unary):
        v = _const_numeric_value(expr.arg)
        if v is None:
            return None
        return -v if expr.op == "-" else v
    if isinstance(expr, BinOp):
        lv = _const_numeric_value(expr.left)
        rv = _const_numeric_value(expr.right)
        if lv is None or rv is None:
            return None
        if expr.op == "+":
            res = lv + rv
        elif expr.op == "-":
            res = lv - rv
        elif expr.op == "*":
            res = lv * rv
        elif expr.op == "/":
            if rv == 0:
                return None
            res = lv / rv
        elif expr.op == "**":
            if rv.denominator != 1 or abs(rv.numerator) > MAX_EXPONENT:
                return None
            exp_i = rv.numerator
            if lv == 0 and exp_i < 0:
                return None
            res = lv ** exp_i
        else:
            return None
        if res.numerator.bit_length() > MAX_INT_BITS or res.denominator.bit_length() > MAX_INT_BITS:
            return None
        return res
    return None


def parse_expr(text: str) -> Expr:
    """Safely parse a mathematical expression string into an Expr AST."""
    if not isinstance(text, str):
        raise AlgebraError("Expression must be a string")
    if len(text) > MAX_LENGTH:
        raise AlgebraError(f"Expression exceeds maximum length of {MAX_LENGTH} characters")
    if not text.strip():
        raise AlgebraError("Expression cannot be empty")
    if re.search(r"[\x00-\x08\x0b-\x1f\ud800-\udfff]", text):
        raise AlgebraError("Expression contains disallowed control characters")
    try:
        tree = ast.parse(text.strip(), mode="eval")
    except (SyntaxError, RecursionError, ValueError) as exc:
        raise AlgebraError(f"Invalid expression syntax: {exc}") from None

    node_count = 0

    def walk(node: ast.AST, depth: int) -> Expr:
        nonlocal node_count
        if depth > MAX_DEPTH:
            raise AlgebraError(f"Expression exceeds maximum depth of {MAX_DEPTH}")
        node_count += 1
        if node_count > MAX_NODES:
            raise AlgebraError(f"Expression exceeds maximum size of {MAX_NODES} nodes")

        if isinstance(node, ast.Constant):
            val = node.value
            if isinstance(val, bool) or not isinstance(val, (int, float)):
                raise AlgebraError("Only numeric constants are allowed")
            if isinstance(val, float):
                if not math.isfinite(val):
                    raise AlgebraError("Non-finite numeric constant is not allowed")
                if abs(val) > 1e18:
                    raise AlgebraError("Numeric constant is too large")
                frac = Fraction(str(val))
            else:
                if val.bit_length() > 64:
                    raise AlgebraError("Integer constant is too large")
                frac = Fraction(val, 1)
            return Num(frac)

        if isinstance(node, ast.Name):
            name = node.id
            if name in CONSTANTS:
                return Const(name)
            if name in ALLOWED_FUNCS:
                raise AlgebraError(f"Function {name!r} must be called with an argument")
            validate_symbol(name)
            return Sym(name)

        if isinstance(node, ast.UnaryOp):
            if isinstance(node.op, ast.UAdd):
                return walk(node.operand, depth + 1)
            if isinstance(node.op, ast.USub):
                return Unary("-", walk(node.operand, depth + 1))
            raise AlgebraError(f"Disallowed unary operator: {type(node.op).__name__}")

        if isinstance(node, ast.BinOp):
            op_map = {
                ast.Add: "+",
                ast.Sub: "-",
                ast.Mult: "*",
                ast.Div: "/",
                ast.Pow: "**",
            }
            op = op_map.get(type(node.op))
            if op is None:
                raise AlgebraError(f"Disallowed binary operator: {type(node.op).__name__}")
            left = walk(node.left, depth + 1)
            right = walk(node.right, depth + 1)
            if op == "**":
                exp_val = _const_numeric_value(right)
                if exp_val is not None and abs(exp_val) > MAX_EXPONENT:
                    raise AlgebraError(f"Exponent {exp_val} exceeds maximum bound {MAX_EXPONENT}")
            return BinOp(op, left, right)

        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name):
                raise AlgebraError("Only direct calls to whitelisted math functions are allowed")
            fname = node.func.id
            if fname not in ALLOWED_FUNCS:
                raise AlgebraError(f"Disallowed function call: {fname!r}")
            if node.keywords or len(node.args) != 1:
                raise AlgebraError(f"Function {fname!r} requires exactly one positional argument")
            return Call(fname, walk(node.args[0], depth + 1))

        raise AlgebraError(f"Disallowed syntax: {type(node).__name__}")

    return walk(tree.body, 1)


def free_symbols(expr: Expr) -> set[str]:
    """Return the set of variable symbol names appearing in expr."""
    if isinstance(expr, Sym):
        return {expr.name}
    if isinstance(expr, (Num, Const)):
        return set()
    if isinstance(expr, (Unary, Call)):
        return free_symbols(expr.arg)
    return free_symbols(expr.left) | free_symbols(expr.right)


def has_transcendental(expr: Expr) -> bool:
    """Return True if expr contains any non-rational function call, constant, or non-integer power."""
    if isinstance(expr, Const):
        return True
    if isinstance(expr, (Num, Sym)):
        return False
    if isinstance(expr, Unary):
        return has_transcendental(expr.arg)
    if isinstance(expr, Call):
        return True
    if expr.op == "**":
        ev = _const_numeric_value(expr.right)
        if ev is None or ev.denominator != 1:
            return True
    return has_transcendental(expr.left) or has_transcendental(expr.right)


# ------------------------------------------------------------------ Formatting

_PREC = {"+": 1, "-": 1, "*": 2, "/": 2, "u-": 3, "**": 4}


def format_expr(expr: Expr, parent_prec: int = 0, right_of_sub_or_div: bool = False) -> str:
    """Render an Expr back into clean, re-parseable mathematical syntax."""
    if isinstance(expr, Num):
        f = expr.value
        if f.denominator == 1:
            s = str(f.numerator)
            if f.numerator < 0 and parent_prec > _PREC["u-"]:
                return f"({s})"
            return s
        s = f"{f.numerator}/{f.denominator}"
        if parent_prec >= _PREC["*"]:
            return f"({s})"
        return s
    if isinstance(expr, Const):
        return expr.name
    if isinstance(expr, Sym):
        return expr.name
    if isinstance(expr, Unary):
        inner = format_expr(expr.arg, _PREC["u-"])
        s = f"-{inner}"
        return f"({s})" if parent_prec > _PREC["u-"] else s
    if isinstance(expr, Call):
        return f"{expr.func}({format_expr(expr.arg, 0)})"
    op = expr.op
    prec = _PREC[op]
    if op == "**":
        left_s = format_expr(expr.left, prec + 1)
        right_s = format_expr(expr.right, prec)
        s = f"{left_s}**{right_s}"
    elif op in ("+", "-"):
        left_s = format_expr(expr.left, prec)
        right_s = format_expr(expr.right, prec, right_of_sub_or_div=(op == "-"))
        s = f"{left_s} {op} {right_s}"
    else:
        left_s = format_expr(expr.left, prec)
        right_s = format_expr(expr.right, prec, right_of_sub_or_div=(op == "/"))
        s = f"{left_s}{op}{right_s}"
    need_parens = prec < parent_prec or (prec == parent_prec and right_of_sub_or_div)
    return f"({s})" if need_parens else s


# ------------------------------------------------------------------ Structural simplification

def _struct_simplify(expr: Expr) -> Expr:
    """Apply basic local algebraic simplifications without blowing up size."""
    if isinstance(expr, (Num, Const, Sym)):
        return expr
    if isinstance(expr, Unary):
        a = _struct_simplify(expr.arg)
        if isinstance(a, Num):
            return Num(-a.value)
        if isinstance(a, Unary) and a.op == "-":
            return a.arg
        return Unary("-", a)
    if isinstance(expr, Call):
        a = _struct_simplify(expr.arg)
        if isinstance(a, Num):
            v = a.value
            if expr.func == "abs":
                return Num(abs(v))
            if expr.func == "sin" and v == 0:
                return Num(Fraction(0))
            if expr.func == "cos" and v == 0:
                return Num(Fraction(1))
            if expr.func == "tan" and v == 0:
                return Num(Fraction(0))
            if expr.func == "exp" and v == 0:
                return Num(Fraction(1))
            if expr.func == "log" and v == 1:
                return Num(Fraction(0))
            if expr.func == "sqrt":
                if v == 0:
                    return Num(Fraction(0))
                if v == 1:
                    return Num(Fraction(1))
        if expr.func == "log" and isinstance(a, Const) and a.name == "e":
            return Num(Fraction(1))
        return Call(expr.func, a)

    left = _struct_simplify(expr.left)
    right = _struct_simplify(expr.right)
    op = expr.op

    if isinstance(left, Num) and isinstance(right, Num):
        lv, rv = left.value, right.value
        if op == "+":
            res = lv + rv
        elif op == "-":
            res = lv - rv
        elif op == "*":
            res = lv * rv
        elif op == "/" and rv != 0:
            res = lv / rv
        elif op == "**" and rv.denominator == 1 and abs(rv.numerator) <= MAX_EXPONENT and not (lv == 0 and rv.numerator < 0):
            res = lv ** rv.numerator
        else:
            res = None
        if res is not None and res.numerator.bit_length() <= MAX_INT_BITS and res.denominator.bit_length() <= MAX_INT_BITS:
            return Num(res)

    if op == "+":
        if isinstance(left, Num) and left.value == 0:
            return right
        if isinstance(right, Num) and right.value == 0:
            return left
        if isinstance(right, Unary) and right.op == "-":
            return _struct_simplify(BinOp("-", left, right.arg))
    elif op == "-":
        if isinstance(right, Num) and right.value == 0:
            return left
        if isinstance(left, Num) and left.value == 0:
            return _struct_simplify(Unary("-", right))
        if left == right:
            return Num(Fraction(0))
    elif op == "*":
        if (isinstance(left, Num) and left.value == 0) or (isinstance(right, Num) and right.value == 0):
            return Num(Fraction(0))
        if isinstance(left, Num) and left.value == 1:
            return right
        if isinstance(right, Num) and right.value == 1:
            return left
        if isinstance(left, Num) and left.value == -1:
            return _struct_simplify(Unary("-", right))
        if isinstance(right, Num) and right.value == -1:
            return _struct_simplify(Unary("-", left))
    elif op == "/":
        if isinstance(left, Num) and left.value == 0 and not (isinstance(right, Num) and right.value == 0):
            return Num(Fraction(0))
        if isinstance(right, Num) and right.value == 1:
            return left
        if isinstance(right, Num) and right.value == -1:
            return _struct_simplify(Unary("-", left))
    elif op == "**":
        if isinstance(right, Num) and right.value == 0:
            return Num(Fraction(1))
        if isinstance(right, Num) and right.value == 1:
            return left
        if isinstance(left, Num) and left.value == 1:
            return Num(Fraction(1))
        if isinstance(left, Call) and left.func == "sqrt" and isinstance(right, Num) and right.value == 2:
            return left.arg

    return BinOp(op, left, right)


# ------------------------------------------------------------------ Exact polynomial / rational engine

Monomial = tuple[tuple[str, int], ...]
Poly = dict[Monomial, Fraction]


class _PolyBailout(Exception):
    """Raised when an expression cannot be represented compactly as a rational function."""


def _poly_clean(p: Poly) -> Poly:
    out = {m: c for m, c in p.items() if c != 0}
    if len(out) > MAX_POLY_TERMS:
        raise _PolyBailout()
    for c in out.values():
        if c.numerator.bit_length() > MAX_INT_BITS or c.denominator.bit_length() > MAX_INT_BITS:
            raise _PolyBailout()
    return out


def _poly_const(c: Fraction) -> Poly:
    return {} if c == 0 else {(): c}


def _poly_atom(key: str) -> Poly:
    return {((key, 1),): Fraction(1)}


def _poly_add(a: Poly, b: Poly) -> Poly:
    out = dict(a)
    for m, c in b.items():
        nc = out.get(m, Fraction(0)) + c
        if nc == 0:
            out.pop(m, None)
        else:
            out[m] = nc
    return _poly_clean(out)


def _poly_neg(a: Poly) -> Poly:
    return {m: -c for m, c in a.items()}


def _poly_sub(a: Poly, b: Poly) -> Poly:
    return _poly_add(a, _poly_neg(b))


def _mul_mono(m1: Monomial, m2: Monomial) -> Monomial:
    d = dict(m1)
    for k, e in m2:
        d[k] = d.get(k, 0) + e
    total = sum(d.values())
    if total > MAX_POLY_DEGREE:
        raise _PolyBailout()
    return tuple(sorted(d.items()))


def _poly_mul(a: Poly, b: Poly) -> Poly:
    if not a or not b:
        return {}
    if len(a) * len(b) > MAX_POLY_TERMS * 4:
        raise _PolyBailout()
    out: Poly = {}
    for m1, c1 in a.items():
        for m2, c2 in b.items():
            m = _mul_mono(m1, m2)
            out[m] = out.get(m, Fraction(0)) + c1 * c2
    return _poly_clean(out)


def _poly_pow(a: Poly, exp: int) -> Poly:
    if exp < 0 or exp > MAX_EXPONENT:
        raise _PolyBailout()
    res = _poly_const(Fraction(1))
    base = a
    e = exp
    while e > 0:
        if e & 1:
            res = _poly_mul(res, base)
        e >>= 1
        if e:
            base = _poly_mul(base, base)
    return res


def _pythagorean_reduce(p: Poly, atom_exprs: dict[str, Expr]) -> Poly:
    """Replace sin(u)**2 with 1 - cos(u)**2 repeatedly so Pythagorean identities cancel."""
    sin_keys = {}
    for key, ex in list(atom_exprs.items()):
        if isinstance(ex, Call) and ex.func == "sin":
            cos_expr = Call("cos", ex.arg)
            cos_key = _atom_key(cos_expr)
            atom_exprs.setdefault(cos_key, cos_expr)
            sin_keys[key] = cos_key
    if not sin_keys:
        return p

    cur = p
    for _ in range(MAX_EXPONENT):
        changed = False
        nxt: Poly = {}
        for m, c in cur.items():
            md = dict(m)
            hit = next((k for k, e in md.items() if k in sin_keys and e >= 2), None)
            if hit is None:
                nxt[m] = nxt.get(m, Fraction(0)) + c
                continue
            changed = True
            cos_key = sin_keys[hit]
            # Split hit**e = hit**(e-2) * (1 - cos_key**2)
            md[hit] -= 2
            if md[hit] == 0:
                del md[hit]
            m_one = tuple(sorted(md.items()))
            nxt[m_one] = nxt.get(m_one, Fraction(0)) + c
            md_cos = dict(md)
            md_cos[cos_key] = md_cos.get(cos_key, 0) + 2
            if sum(md_cos.values()) > MAX_POLY_DEGREE:
                raise _PolyBailout()
            m_cos = tuple(sorted(md_cos.items()))
            nxt[m_cos] = nxt.get(m_cos, Fraction(0)) - c
        cur = _poly_clean(nxt)
        if not changed:
            break
    return cur


def _atom_key(expr: Expr) -> str:
    return format_expr(expr)


def _to_rational(expr: Expr, atom_exprs: dict[str, Expr]) -> tuple[Poly, Poly]:
    """Convert an Expr into a rational pair (num_poly, den_poly) over algebraic atoms."""
    expr = _struct_simplify(expr)
    if isinstance(expr, Num):
        return _poly_const(expr.value), _poly_const(Fraction(1))
    if isinstance(expr, (Sym, Const)):
        key = expr.name
        atom_exprs.setdefault(key, expr)
        return _poly_atom(key), _poly_const(Fraction(1))
    if isinstance(expr, Unary):
        n, d = _to_rational(expr.arg, atom_exprs)
        return _poly_neg(n), d
    if isinstance(expr, Call):
        if expr.func == "tan":
            sin_e = Call("sin", expr.arg)
            cos_e = Call("cos", expr.arg)
            sk, ck = _atom_key(sin_e), _atom_key(cos_e)
            atom_exprs.setdefault(sk, sin_e)
            atom_exprs.setdefault(ck, cos_e)
            return _poly_atom(sk), _poly_atom(ck)
        key = _atom_key(expr)
        atom_exprs.setdefault(key, expr)
        return _poly_atom(key), _poly_const(Fraction(1))

    op = expr.op
    if op == "**":
        ev = _const_numeric_value(expr.right)
        if ev is not None and ev.denominator == 1 and abs(ev.numerator) <= MAX_EXPONENT:
            n, d = _to_rational(expr.left, atom_exprs)
            k = ev.numerator
            if k >= 0:
                return _poly_pow(n, k), _poly_pow(d, k)
            if not n:
                raise _PolyBailout()
            return _poly_pow(d, -k), _poly_pow(n, -k)
        key = _atom_key(expr)
        atom_exprs.setdefault(key, expr)
        return _poly_atom(key), _poly_const(Fraction(1))

    n1, d1 = _to_rational(expr.left, atom_exprs)
    n2, d2 = _to_rational(expr.right, atom_exprs)
    if op == "+":
        return _poly_add(_poly_mul(n1, d2), _poly_mul(n2, d1)), _poly_mul(d1, d2)
    if op == "-":
        return _poly_sub(_poly_mul(n1, d2), _poly_mul(n2, d1)), _poly_mul(d1, d2)
    if op == "*":
        return _poly_mul(n1, n2), _poly_mul(d1, d2)
    if op == "/":
        if not n2:
            raise _PolyBailout()
        return _poly_mul(n1, d2), _poly_mul(d1, n2)
    raise _PolyBailout()


def _cancel_common_monomial(num: Poly, den: Poly) -> tuple[Poly, Poly]:
    """Cancel common monomial factor and normalize denominator leading coefficient to 1."""
    if not num or not den:
        return num, den
    # Common monomial GCD
    all_monos = list(num.keys()) + list(den.keys())
    common = dict(all_monos[0])
    for m in all_monos[1:]:
        md = dict(m)
        for k in list(common):
            if k not in md:
                del common[k]
            else:
                common[k] = min(common[k], md[k])
        if not common:
            break
    if common:
        def strip(p: Poly) -> Poly:
            out: Poly = {}
            for m, c in p.items():
                md = dict(m)
                for k, e in common.items():
                    md[k] -= e
                    if md[k] == 0:
                        del md[k]
                out[tuple(sorted(md.items()))] = c
            return out
        num, den = strip(num), strip(den)
    # Normalize scalar so leading term of denominator has coeff 1
    if len(den) == 1 and () in den:
        scale = den[()]
        num = {m: c / scale for m, c in num.items()}
        den = {(): Fraction(1)}
    else:
        lead_m = sorted(den.keys(), key=lambda m: (-sum(e for _, e in m), m))[0]
        scale = den[lead_m]
        num = {m: c / scale for m, c in num.items()}
        den = {m: c / scale for m, c in den.items()}
    return num, den


def _poly_to_expr(p: Poly, atom_exprs: dict[str, Expr]) -> Expr:
    """Convert a Poly back into a clean Expr ordered by descending total degree."""
    if not p:
        return Num(Fraction(0))

    def sort_key(item: tuple[Monomial, Fraction]):
        m, _ = item
        return (-sum(e for _, e in m), m)

    terms = sorted(p.items(), key=sort_key)

    def mono_expr(m: Monomial, abs_coeff: Fraction) -> Expr:
        factors: list[Expr] = []
        if abs_coeff != 1 or not m:
            factors.append(Num(abs_coeff))
        for k, e in m:
            base = atom_exprs.get(k, Sym(k))
            factors.append(base if e == 1 else BinOp("**", base, Num(Fraction(e))))
        acc = factors[0]
        for f in factors[1:]:
            acc = BinOp("*", acc, f)
        return acc

    first_m, first_c = terms[0]
    acc = mono_expr(first_m, abs(first_c))
    if first_c < 0:
        acc = Unary("-", acc)
    for m, c in terms[1:]:
        term = mono_expr(m, abs(c))
        acc = BinOp("+" if c > 0 else "-", acc, term)
    return acc


# ------------------------------------------------------------------ Numeric evaluation

def _eval_float(expr: Expr, env: dict[str, float]) -> float:
    """Safely evaluate an Expr at a numeric assignment; raises on domain/overflow errors."""
    if isinstance(expr, Num):
        return float(expr.value)
    if isinstance(expr, Const):
        return math.pi if expr.name == "pi" else math.e
    if isinstance(expr, Sym):
        return env[expr.name]
    if isinstance(expr, Unary):
        v = _eval_float(expr.arg, env)
        return -v if expr.op == "-" else v
    if isinstance(expr, Call):
        v = _eval_float(expr.arg, env)
        f = expr.func
        if f == "sin":
            res = math.sin(v)
        elif f == "cos":
            res = math.cos(v)
        elif f == "tan":
            res = math.tan(v)
        elif f == "exp":
            if v > 200:
                raise OverflowError("exp overflow")
            res = math.exp(v)
        elif f == "log":
            if v <= 0:
                raise ValueError("log domain")
            res = math.log(v)
        elif f == "sqrt":
            if v < 0:
                raise ValueError("sqrt domain")
            res = math.sqrt(v)
        elif f == "abs":
            res = abs(v)
        else:
            raise AlgebraError(f"Unknown function: {f}")
        if not math.isfinite(res):
            raise OverflowError("non-finite result")
        return res

    lv = _eval_float(expr.left, env)
    rv = _eval_float(expr.right, env)
    op = expr.op
    if op == "+":
        res = lv + rv
    elif op == "-":
        res = lv - rv
    elif op == "*":
        res = lv * rv
    elif op == "/":
        if abs(rv) < 1e-12:
            raise ZeroDivisionError("near-zero divisor")
        res = lv / rv
    elif op == "**":
        if abs(rv) > MAX_EXPONENT:
            raise OverflowError("exponent too large")
        if lv < 0 and rv != int(rv):
            raise ValueError("negative base with non-integer exponent")
        if lv == 0 and rv < 0:
            raise ZeroDivisionError("zero to negative power")
        res = math.pow(lv, rv)
    else:
        raise AlgebraError(f"Unknown operator: {op}")
    if not math.isfinite(res) or abs(res) > 1e100:
        raise OverflowError("non-finite or huge result")
    return res


def _numeric_check(a: Expr, b: Expr) -> tuple[str, dict]:
    """Sample deterministic random points to look for a concrete counterexample.

    Returns ("not_equal", details) if a counterexample is found, else
    ("not_shown_equal", details). NEVER claims equality from samples alone.
    """
    names = sorted(free_symbols(a) | free_symbols(b))
    rng = random.Random(20260101)
    valid = 0
    attempts = 1 if not names else NUMERIC_SAMPLES * 2
    for idx in range(attempts):
        if valid >= NUMERIC_SAMPLES:
            break
        if idx < NUMERIC_SAMPLES:
            env = {v: round(rng.uniform(0.25, 3.0), 4) for v in names}
        else:
            env = {v: round(rng.uniform(-3.0, 3.0), 4) for v in names}
        try:
            va = _eval_float(a, env)
            vb = _eval_float(b, env)
        except (ZeroDivisionError, ValueError, OverflowError):
            continue
        valid += 1
        scale = max(1.0, abs(va), abs(vb))
        if abs(va - vb) > NUMERIC_REL_TOL * scale:
            return "not_equal", dict(
                counterexample=env,
                lhs_value=va,
                rhs_value=vb,
            )
    if valid == 0:
        return "not_shown_equal", dict(
            samples_agreed=0,
            note="Could not evaluate expressions on sample points; not shown equal.",
        )
    return "not_shown_equal", dict(
        samples_agreed=valid,
        note="Not shown equal symbolically; numeric samples agreed with no counterexample found.",
    )


# ------------------------------------------------------------------ Optional SymPy bridge (AST-only, never sympify)

def _to_sympy(expr: Expr):
    """Reconstruct a SymPy expression strictly from our validated Expr AST."""
    assert _sympy is not None
    if isinstance(expr, Num):
        return _sympy.Rational(expr.value.numerator, expr.value.denominator)
    if isinstance(expr, Const):
        return _sympy.pi if expr.name == "pi" else _sympy.E
    if isinstance(expr, Sym):
        return _sympy.Symbol(expr.name, real=True)
    if isinstance(expr, Unary):
        return -_to_sympy(expr.arg)
    if isinstance(expr, Call):
        fn_map = {
            "sin": _sympy.sin,
            "cos": _sympy.cos,
            "tan": _sympy.tan,
            "exp": _sympy.exp,
            "log": _sympy.log,
            "sqrt": _sympy.sqrt,
            "abs": _sympy.Abs,
        }
        return fn_map[expr.func](_to_sympy(expr.arg))
    left = _to_sympy(expr.left)
    right = _to_sympy(expr.right)
    if expr.op == "+":
        return left + right
    if expr.op == "-":
        return left - right
    if expr.op == "*":
        return left * right
    if expr.op == "/":
        return left / right
    if expr.op == "**":
        return left ** right
    raise AlgebraError(f"Unknown operator: {expr.op}")


# ------------------------------------------------------------------ Symbolic differentiation

def _diff_ast(expr: Expr, var: str) -> Expr:
    """Differentiate an Expr with respect to var."""
    if isinstance(expr, (Num, Const)):
        return Num(Fraction(0))
    if isinstance(expr, Sym):
        return Num(Fraction(1 if expr.name == var else 0))
    if isinstance(expr, Unary):
        return Unary("-", _diff_ast(expr.arg, var))
    if isinstance(expr, Call):
        u = expr.arg
        du = _diff_ast(u, var)
        f = expr.func
        if f == "sin":
            return BinOp("*", Call("cos", u), du)
        if f == "cos":
            return BinOp("*", Unary("-", Call("sin", u)), du)
        if f == "tan":
            return BinOp("/", du, BinOp("**", Call("cos", u), Num(Fraction(2))))
        if f == "exp":
            return BinOp("*", Call("exp", u), du)
        if f == "log":
            return BinOp("/", du, u)
        if f == "sqrt":
            return BinOp("/", du, BinOp("*", Num(Fraction(2)), Call("sqrt", u)))
        if f == "abs":
            return BinOp("*", BinOp("/", u, Call("abs", u)), du)
        raise AlgebraError(f"Cannot differentiate {f}")

    u, w = expr.left, expr.right
    du, dw = _diff_ast(u, var), _diff_ast(w, var)
    op = expr.op
    if op == "+":
        return BinOp("+", du, dw)
    if op == "-":
        return BinOp("-", du, dw)
    if op == "*":
        return BinOp("+", BinOp("*", du, w), BinOp("*", u, dw))
    if op == "/":
        return BinOp("/", BinOp("-", BinOp("*", du, w), BinOp("*", u, dw)), BinOp("**", w, Num(Fraction(2))))
    if op == "**":
        if var not in free_symbols(w):
            return BinOp("*", BinOp("*", w, BinOp("**", u, BinOp("-", w, Num(Fraction(1))))), du)
        if var not in free_symbols(u):
            if isinstance(u, Const) and u.name == "e":
                return BinOp("*", expr, dw)
            return BinOp("*", BinOp("*", expr, Call("log", u)), dw)
        return BinOp("*", expr, BinOp("+", BinOp("*", dw, Call("log", u)), BinOp("/", BinOp("*", w, du), u)))
    raise AlgebraError(f"Unknown operator: {op}")


# ------------------------------------------------------------------ Public operations

def simplify(expr_text: str) -> dict:
    """Simplify an expression and return a structured result dict."""
    expr = parse_expr(expr_text)
    if _sympy is not None:
        res = str(_sympy.simplify(_to_sympy(expr)))
        return dict(op="simplify", input=expr_text, result=res, method="sympy")

    simplified = _struct_simplify(expr)
    atom_exprs: dict[str, Expr] = {}
    try:
        num, den = _to_rational(simplified, atom_exprs)
        num = _pythagorean_reduce(num, atom_exprs)
        den = _pythagorean_reduce(den, atom_exprs)
        if den:
            num, den = _cancel_common_monomial(num, den)
            num_e = _poly_to_expr(num, atom_exprs)
            if len(den) == 1 and den.get(()) == 1:
                simplified = _struct_simplify(num_e)
            else:
                den_e = _poly_to_expr(den, atom_exprs)
                simplified = _struct_simplify(BinOp("/", num_e, den_e))
    except _PolyBailout:
        pass
    return dict(op="simplify", input=expr_text, result=format_expr(simplified), method="symbolic")


def differentiate(expr_text: str, var: str) -> dict:
    """Differentiate an expression with respect to var and return a structured result dict."""
    expr = parse_expr(expr_text)
    var = validate_symbol(var)
    if _sympy is not None:
        res = str(_sympy.simplify(_sympy.diff(_to_sympy(expr), _sympy.Symbol(var, real=True))))
        return dict(op="differentiate", input=expr_text, var=var, result=res, method="sympy")

    raw_diff = _struct_simplify(_diff_ast(expr, var))
    atom_exprs: dict[str, Expr] = {}
    try:
        num, den = _to_rational(raw_diff, atom_exprs)
        num = _pythagorean_reduce(num, atom_exprs)
        den = _pythagorean_reduce(den, atom_exprs)
        if den:
            num, den = _cancel_common_monomial(num, den)
            num_e = _poly_to_expr(num, atom_exprs)
            if len(den) == 1 and den.get(()) == 1:
                raw_diff = _struct_simplify(num_e)
            else:
                den_e = _poly_to_expr(den, atom_exprs)
                raw_diff = _struct_simplify(BinOp("/", num_e, den_e))
    except _PolyBailout:
        pass
    return dict(op="differentiate", input=expr_text, var=var, result=format_expr(raw_diff), method="symbolic")


def equal(lhs_text: str, rhs_text: str) -> dict:
    """Check whether two expressions are algebraically equal.

    Returns status in {"equal", "not_equal", "not_shown_equal"}.
    "not_shown_equal" is NEVER reported as equal=False.
    """
    a = parse_expr(lhs_text)
    b = parse_expr(rhs_text)

    if _sympy is not None:
        sa, sb = _to_sympy(a), _to_sympy(b)
        diff = _sympy.simplify(sa - sb)
        if diff == 0:
            return dict(op="equal", lhs=lhs_text, rhs=rhs_text, equal=True, status="equal", method="sympy")
        if diff.is_Number and diff != 0:
            return dict(op="equal", lhs=lhs_text, rhs=rhs_text, equal=False, status="not_equal",
                        method="sympy", difference=str(diff))
        status, details = _numeric_check(a, b)
        return dict(op="equal", lhs=lhs_text, rhs=rhs_text,
                    equal=(False if status == "not_equal" else None),
                    status=status, method="counterexample" if status == "not_equal" else "numeric_check",
                    **details)

    # Pure-stdlib symbolic check first
    atom_exprs: dict[str, Expr] = {}
    pure_rational = not has_transcendental(a) and not has_transcendental(b)
    try:
        n1, d1 = _to_rational(a, atom_exprs)
        n2, d2 = _to_rational(b, atom_exprs)
        diff_num = _poly_sub(_poly_mul(n1, d2), _poly_mul(n2, d1))
        diff_num = _pythagorean_reduce(diff_num, atom_exprs)
        den = _pythagorean_reduce(_poly_mul(d1, d2), atom_exprs)
        if not diff_num and den:
            return dict(op="equal", lhs=lhs_text, rhs=rhs_text, equal=True, status="equal", method="symbolic")
        if pure_rational and diff_num:
            status, details = _numeric_check(a, b)
            out = dict(op="equal", lhs=lhs_text, rhs=rhs_text, equal=False, status="not_equal", method="symbolic")
            if status == "not_equal":
                out.update(details)
            return out
    except _PolyBailout:
        pass

    # Fall back to randomized numeric counterexample search (never reports equal=False without a counterexample)
    status, details = _numeric_check(a, b)
    return dict(
        op="equal",
        lhs=lhs_text,
        rhs=rhs_text,
        equal=(False if status == "not_equal" else None),
        status=status,
        method="counterexample" if status == "not_equal" else "numeric_check",
        **details,
    )


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Safe symbolic algebra checker for the Arithmancer.")
    ap.add_argument("op", choices=("equal", "simplify", "differentiate"))
    ap.add_argument("--expr", required=True, help="expression (or left-hand side for equal)")
    ap.add_argument("--other", help="right-hand side expression (for equal)")
    ap.add_argument("--var", help="variable to differentiate with respect to (for differentiate)")
    args = ap.parse_args(argv)

    try:
        if args.op == "equal":
            if args.other is None:
                raise AlgebraError("equal requires --other")
            result = equal(args.expr, args.other)
        elif args.op == "simplify":
            result = simplify(args.expr)
        else:
            if args.var is None:
                raise AlgebraError("differentiate requires --var")
            result = differentiate(args.expr, args.var)
    except AlgebraError as exc:
        print(f"Algebra error: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
