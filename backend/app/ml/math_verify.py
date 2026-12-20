"""
Lightweight local symbolic math & student-answer equivalence verifier powered by SymPy.

Runs in milliseconds on CPU with zero extra model RAM, giving small local LLMs
verified algebraic ground truth for derivatives, integrals, limits, equations,
and student-attempt grading.
"""
from __future__ import annotations

from dataclasses import dataclass
import re

import sympy as sp
from sympy.parsing.sympy_parser import (
    convert_xor,
    implicit_multiplication_application,
    parse_expr,
    standard_transformations,
)

_TRANSFORMS = standard_transformations + (
    implicit_multiplication_application,
    convert_xor,
)

_SAFE_LOCALS: dict[str, object] = {
    "x": sp.Symbol("x"),
    "y": sp.Symbol("y"),
    "z": sp.Symbol("z"),
    "t": sp.Symbol("t"),
    "u": sp.Symbol("u"),
    "v": sp.Symbol("v"),
    "n": sp.Symbol("n"),
    "k": sp.Symbol("k"),
    "h": sp.Symbol("h"),
    "a": sp.Symbol("a"),
    "b": sp.Symbol("b"),
    "c": sp.Symbol("c"),
    "theta": sp.Symbol("theta"),
    "sin": sp.sin,
    "cos": sp.cos,
    "tan": sp.tan,
    "sec": sp.sec,
    "csc": sp.csc,
    "cot": sp.cot,
    "asin": sp.asin,
    "acos": sp.acos,
    "atan": sp.atan,
    "arcsin": sp.asin,
    "arccos": sp.acos,
    "arctan": sp.atan,
    "sinh": sp.sinh,
    "cosh": sp.cosh,
    "tanh": sp.tanh,
    "ln": sp.log,
    "log": sp.log,
    "exp": sp.exp,
    "sqrt": sp.sqrt,
    "abs": sp.Abs,
    "Abs": sp.Abs,
    "pi": sp.pi,
    "e": sp.E,
    "E": sp.E,
    "oo": sp.oo,
    "inf": sp.oo,
    "infinity": sp.oo,
}

_SUPERSCRIPT_MAP = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻", "0123456789+-")


@dataclass
class MathVerification:
    operation: str
    computed_display: str
    prompt_note: str
    badge_label: str
    student_equivalent: bool | None = None


def _replace_latex_frac(s: str) -> str:
    pattern = re.compile(r"\\frac\{([^{}]+)\}\{([^{}]+)\}")
    for _ in range(4):
        nxt = pattern.sub(r"(\1)/(\2)", s)
        if nxt == s:
            break
        s = nxt
    return s


def _normalize_expr_text(raw: str) -> str:
    s = raw.strip()
    if not s:
        return ""
    s = s.replace("\\(", "").replace("\\)", "").replace("\\[", "").replace("\\]", "").replace("$", "")
    s = _replace_latex_frac(s)
    s = re.sub(r"\\sqrt\{([^{}]+)\}", r"sqrt(\1)", s)
    s = re.sub(r"\\(sin|cos|tan|sec|csc|cot|ln|log|exp|arcsin|arccos|arctan)\b", r"\1", s)
    s = s.replace("\\cdot", "*").replace("\\times", "*").replace("\\pi", "pi").replace("\\infty", "oo")
    s = s.replace("−", "-").replace("–", "-").replace("×", "*").replace("·", "*").replace("÷", "/")
    s = s.replace("π", "pi").replace("∞", "oo").replace("θ", "theta")
    s = re.sub(r"√\s*\(([^()]+)\)", r"sqrt(\1)", s)
    s = re.sub(r"√([A-Za-z0-9]+)", r"sqrt(\1)", s)
    # Convert Unicode superscripts like x² or x⁻¹ -> x^(2), x^(-1)
    s = re.sub(r"([⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻]+)", lambda m: f"^({m.group(1).translate(_SUPERSCRIPT_MAP)})", s)
    # Remove trailing punctuation / words
    s = re.sub(r"[?.!,;:]+$", "", s).strip()
    return s


def _safe_parse(expr_str: str) -> sp.Expr | None:
    cleaned = _normalize_expr_text(expr_str)
    if not cleaned or len(cleaned) > 220:
        return None
    # Reject obviously prose strings
    if len(cleaned.split()) > 16:
        return None
    if any(bad in cleaned for bad in ("__", "import", "lambda", "eval", "exec", "open")):
        return None
    try:
        expr = parse_expr(cleaned, local_dict=_SAFE_LOCALS, transformations=_TRANSFORMS, evaluate=True)
        if isinstance(expr, sp.Basic):
            return expr
        return None
    except Exception:
        return None


def _format_sympy(expr: sp.Basic) -> str:
    txt = str(expr)
    txt = txt.replace("**", "^").replace("log(", "ln(").replace("oo", "∞").replace("pi", "π")
    txt = re.sub(r"\bE\b", "e", txt)
    # Clean multiplication `3*x` -> `3x` while preserving `2*3`
    txt = re.sub(r"(\d)\*([A-Za-z(])", r"\1\2", txt)
    txt = re.sub(r"([A-Za-z)])\*([A-Za-z(])", r"\1·\2", txt)
    return txt


def _expressions_equivalent(a: sp.Expr, b: sp.Expr, allow_constant_shift: bool = False) -> bool:
    try:
        diff = sp.simplify(a - b)
        if diff == 0:
            return True
        if allow_constant_shift and diff.is_number:
            return True
        if sp.simplify(sp.trigsimp(diff)) == 0:
            return True
        # Fast numerical fallback on free symbols (catches equivalent trig/log forms)
        syms = sorted(list((a.free_symbols | b.free_symbols)), key=lambda s: s.name)
        if 0 < len(syms) <= 2:
            test_vals = [0.37, 1.13, 2.29]
            diffs: list[complex] = []
            for v in test_vals:
                subs = {s: v + 0.17 * idx for idx, s in enumerate(syms)}
                va = complex(a.evalf(subs=subs))
                vb = complex(b.evalf(subs=subs))
                diffs.append(va - vb)
            if all(abs(d) < 1e-6 for d in diffs):
                return True
            if allow_constant_shift and all(abs(d - diffs[0]) < 1e-6 for d in diffs):
                return True
    except Exception:
        return False
    return False


def _extract_student_expr(student_answer: str, strip_plus_c: bool = False) -> sp.Expr | None:
    s = student_answer.strip()
    if not s or len(s) > 400:
        return None
    # If multi-line, prefer the last line or after `=`
    lines = [ln.strip() for ln in s.splitlines() if ln.strip()]
    candidate = lines[-1] if lines else s
    # Strip common lead-ins ("I got ...", "answer is ...", "f'(x) = ...")
    candidate = re.sub(
        r"^(?:i\s+got|my\s+answer(?:\s+is)?|answer(?:\s+is)?|so|therefore|thus|result(?:\s+is)?)\s*[:=]?\s*",
        "",
        candidate,
        flags=re.IGNORECASE,
    ).strip()
    if "=" in candidate:
        candidate = candidate.split("=")[-1].strip()
    if strip_plus_c:
        candidate = re.sub(r"\+\s*[Cc]\b", "", candidate).strip()
    return _safe_parse(candidate)


def _extract_var(text: str, default: str = "x") -> sp.Symbol:
    m = re.search(r"\b(?:with\s+respect\s+to|w\.?r\.?t\.?|for)\s+([a-z])\b", text, re.IGNORECASE)
    if m and m.group(1).lower() in _SAFE_LOCALS:
        sym = _SAFE_LOCALS[m.group(1).lower()]
        if isinstance(sym, sp.Symbol):
            return sym
    return sp.Symbol(default)


def _trim_expr_clause(raw: str) -> str:
    s = raw.strip()
    # Stop before trailing instructions like "and explain...", "using ...", "at x = 2"
    s = re.split(
        r"\b(?:using|by\s+using|and\s+explain|and\s+simplify|show\s+your|explain|step\s+by\s+step)\b|\bat\s+[a-z]\s*=",
        s,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0]
    s = re.sub(r"^[(\[]?\s*(?:f|g|y)\s*\([a-z]\)\s*=\s*", "", s, flags=re.IGNORECASE)
    s = re.sub(r"^y\s*=\s*", "", s, flags=re.IGNORECASE)
    s = re.sub(r"[?.!,;:]+$", "", s).strip()
    return s


def verify_question_math(question: str, student_answer: str | None = None) -> MathVerification | None:
    """
    Attempt to symbolically compute the exact answer for standard calculus/algebra prompts
    and (if provided) check symbolic equivalence of the student's attempted answer.
    Returns None cleanly if the question is conceptual / non-symbolic.
    """
    q = (question or "").strip()
    if not q or len(q) > 600:
        return None

    q_norm = q.replace("−", "-").replace("–", "-")
    var = _extract_var(q_norm)

    # 1. Limit: "lim_{x -> a} expr" or "limit as x approaches a of expr"
    lim_match = re.search(
        r"(?:lim(?:it)?\s*(?:_?\{?\(?([a-z])\s*(?:->|→|\\to|approaches)\s*([^)}\s,]+)\)?\}?|as\s+([a-z])\s*(?:->|→|approaches)\s*([^\s,]+))\s*(?:of\s+)?)(.+)",
        q_norm,
        re.IGNORECASE,
    )
    if lim_match:
        vname = (lim_match.group(1) or lim_match.group(3) or "x").lower()
        pt_raw = lim_match.group(2) or lim_match.group(4) or "0"
        expr_raw = _trim_expr_clause(lim_match.group(5))
        v_sym = sp.Symbol(vname)
        dir_arg = "+"
        if pt_raw.endswith("+"):
            pt_raw = pt_raw[:-1]
            dir_arg = "+"
        elif pt_raw.endswith("-"):
            pt_raw = pt_raw[:-1]
            dir_arg = "-"
        else:
            dir_arg = "+-"
        pt = _safe_parse(pt_raw)
        expr = _safe_parse(expr_raw)
        if pt is not None and expr is not None:
            try:
                res = sp.simplify(sp.limit(expr, v_sym, pt, dir=dir_arg))
                if not isinstance(res, sp.Limit):
                    disp = _format_sympy(res)
                    return _finalize(
                        operation="limit",
                        target=res,
                        computed_display=disp,
                        desc=f"lim ({vname} → {_format_sympy(pt)}) {_format_sympy(expr)} = {disp}",
                        student_answer=student_answer,
                    )
            except Exception:
                pass

    # 2. Derivative: "d/dx (...)", "differentiate ...", "derivative of ...", "find f'(x) ... f(x) = ..."
    deriv_match = re.search(
        r"(?:d\s*/\s*d([a-z])\s*(?:of\s+)?(.+)|(?:differentiate|derivative\s+of)\s+(.+)|find\s+[a-z]'\(([a-z])\)\s+(?:if|for|when|where)\s+[a-z]\([a-z]\)\s*=\s*(.+))",
        q_norm,
        re.IGNORECASE,
    )
    if deriv_match:
        vname = (deriv_match.group(1) or deriv_match.group(4) or var.name).lower()
        v_sym = sp.Symbol(vname)
        raw_target = deriv_match.group(2) or deriv_match.group(3) or deriv_match.group(5) or ""
        # Check optional evaluation point "at x = 2"
        at_match = re.search(rf"\bat\s+{vname}\s*=\s*([^\s,?.]+)", raw_target, re.IGNORECASE)
        expr_raw = _trim_expr_clause(raw_target)
        expr = _safe_parse(expr_raw)
        if expr is not None:
            try:
                d_expr = sp.simplify(sp.diff(expr, v_sym))
                if at_match:
                    at_pt = _safe_parse(at_match.group(1))
                    if at_pt is not None:
                        val = sp.simplify(d_expr.subs(v_sym, at_pt))
                        disp = _format_sympy(val)
                        return _finalize(
                            operation="derivative",
                            target=val,
                            computed_display=disp,
                            desc=f"d/d{vname} ({_format_sympy(expr)}) = {_format_sympy(d_expr)}; at {vname} = {_format_sympy(at_pt)} gives {disp}",
                            student_answer=student_answer,
                        )
                disp = _format_sympy(d_expr)
                return _finalize(
                    operation="derivative",
                    target=d_expr,
                    computed_display=disp,
                    desc=f"d/d{vname} ({_format_sympy(expr)}) = {disp}",
                    student_answer=student_answer,
                )
            except Exception:
                pass

    # 3. Definite or Indefinite Integral: "integrate ... dx", "integral of ...", "∫ ..."
    def_int_match = re.search(
        r"(?:integral|integrate)\s+from\s+([^\s]+)\s+to\s+([^\s]+)\s+(?:of\s+)?(.+?)(?:\s+d([a-z])\b|$)",
        q_norm,
        re.IGNORECASE,
    )
    if def_int_match:
        lo = _safe_parse(def_int_match.group(1))
        hi = _safe_parse(def_int_match.group(2))
        vname = (def_int_match.group(4) or var.name).lower()
        expr = _safe_parse(_trim_expr_clause(def_int_match.group(3)))
        if lo is not None and hi is not None and expr is not None:
            try:
                res = sp.simplify(sp.integrate(expr, (sp.Symbol(vname), lo, hi)))
                if not isinstance(res, sp.Integral):
                    disp = _format_sympy(res)
                    return _finalize(
                        operation="definite integral",
                        target=res,
                        computed_display=disp,
                        desc=f"∫ from {_format_sympy(lo)} to {_format_sympy(hi)} of ({_format_sympy(expr)}) d{vname} = {disp}",
                        student_answer=student_answer,
                    )
            except Exception:
                pass

    indef_int_match = re.search(
        r"(?:∫|\\int|integrate|antiderivative\s+of|integral\s+of)\s+(.+?)(?:\s*d([a-z])\b|$)",
        q_norm,
        re.IGNORECASE,
    )
    if indef_int_match:
        raw_body = indef_int_match.group(1)
        vname = (indef_int_match.group(2) or var.name).lower()
        expr = _safe_parse(_trim_expr_clause(raw_body))
        if expr is not None:
            try:
                res = sp.simplify(sp.integrate(expr, sp.Symbol(vname)))
                if not isinstance(res, sp.Integral):
                    disp = f"{_format_sympy(res)} + C"
                    return _finalize(
                        operation="integral",
                        target=res,
                        computed_display=disp,
                        desc=f"∫ ({_format_sympy(expr)}) d{vname} = {disp}",
                        student_answer=student_answer,
                        allow_constant_shift=True,
                    )
            except Exception:
                pass

    # 4. Solve equation: "solve 2x + 3 = 11" or "solve for x: x^2 - 5x + 6 = 0"
    solve_match = re.search(
        r"\bsolve\b(?:\s+for\s+([a-z]))?\s*[:\-]?\s*([^=?.\n]+)=([^?.\n]+)",
        q_norm,
        re.IGNORECASE,
    )
    if solve_match:
        vname = (solve_match.group(1) or var.name).lower()
        lhs = _safe_parse(solve_match.group(2))
        rhs = _safe_parse(_trim_expr_clause(solve_match.group(3)))
        if lhs is not None and rhs is not None:
            try:
                v_sym = sp.Symbol(vname)
                if v_sym not in (lhs.free_symbols | rhs.free_symbols):
                    syms = sorted(list(lhs.free_symbols | rhs.free_symbols), key=lambda s: s.name)
                    if syms:
                        v_sym = syms[0]
                        vname = v_sym.name
                sols = sp.solve(sp.Eq(lhs, rhs), v_sym)
                if sols and len(sols) <= 6:
                    sol_strs = [_format_sympy(sp.simplify(s)) for s in sols]
                    disp = ", ".join(f"{vname} = {s}" for s in sol_strs)
                    note = f"Verified solutions for {_format_sympy(lhs)} = {_format_sympy(rhs)}: {disp}."
                    eq_flag: bool | None = None
                    if student_answer and student_answer.strip():
                        # Check if student parsed value(s) match solution set
                        stu_vals = _extract_solution_set(student_answer)
                        if stu_vals:
                            matched = len(stu_vals) == len(sols) and all(
                                any(_expressions_equivalent(sv, t) for t in sols) for sv in stu_vals
                            )
                            eq_flag = matched
                            if matched:
                                note += f" Student's answer matches the exact solution set ({disp})."
                            else:
                                note += f" Student's answer does NOT match the exact solution set ({disp})."
                    return MathVerification(
                        operation="equation",
                        computed_display=disp,
                        prompt_note=note,
                        badge_label="Math verified",
                        student_equivalent=eq_flag,
                    )
            except Exception:
                pass

    # 5. Factor / Expand / Simplify explicit commands
    alg_match = re.search(r"\b(factor|expand|simplify)\s+(.+)", q_norm, re.IGNORECASE)
    if alg_match:
        op = alg_match.group(1).lower()
        expr = _safe_parse(_trim_expr_clause(alg_match.group(2)))
        if expr is not None:
            try:
                if op == "factor":
                    res = sp.factor(expr)
                elif op == "expand":
                    res = sp.expand(expr)
                else:
                    res = sp.simplify(expr)
                disp = _format_sympy(res)
                return _finalize(
                    operation=op,
                    target=res,
                    computed_display=disp,
                    desc=f"{op}({_format_sympy(expr)}) = {disp}",
                    student_answer=student_answer,
                )
            except Exception:
                pass

    return None


def _extract_solution_set(student_answer: str) -> list[sp.Expr]:
    cleaned = student_answer.strip()
    cleaned = re.sub(r"^(?:i\s+got|answer(?:\s+is)?)\s*[:=]?\s*", "", cleaned, flags=re.IGNORECASE)
    parts = re.split(r"(?:,|\bor\b|\band\b|;)", cleaned, flags=re.IGNORECASE)
    out: list[sp.Expr] = []
    for p in parts:
        p = p.strip()
        if not p:
            continue
        if "=" in p:
            p = p.split("=")[-1].strip()
        expr = _safe_parse(p)
        if expr is not None:
            out.append(expr)
    return out


def _finalize(
    operation: str,
    target: sp.Expr,
    computed_display: str,
    desc: str,
    student_answer: str | None,
    allow_constant_shift: bool = False,
) -> MathVerification:
    note = f"Verified {operation}: {desc}."
    eq_flag: bool | None = None
    if student_answer and student_answer.strip():
        stu_expr = _extract_student_expr(student_answer, strip_plus_c=allow_constant_shift)
        if stu_expr is not None:
            is_eq = _expressions_equivalent(stu_expr, target, allow_constant_shift=allow_constant_shift)
            eq_flag = is_eq
            if is_eq:
                note += (
                    f" Student's attempted expression ({_format_sympy(stu_expr)}) IS SYMBOLICALLY EQUIVALENT "
                    f"to the verified result ({computed_display})."
                )
            else:
                try:
                    diff_str = _format_sympy(sp.simplify(stu_expr - target))
                    note += (
                        f" Student's attempted expression ({_format_sympy(stu_expr)}) is NOT EQUIVALENT "
                        f"to the verified result ({computed_display}); algebraic difference: {diff_str}."
                    )
                except Exception:
                    note += (
                        f" Student's attempted expression ({_format_sympy(stu_expr)}) is NOT EQUIVALENT "
                        f"to the verified result ({computed_display})."
                    )
    return MathVerification(
        operation=operation,
        computed_display=computed_display,
        prompt_note=note,
        badge_label="Math verified",
        student_equivalent=eq_flag,
    )
