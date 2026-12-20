"""
Convert math notation (both LaTeX and plain-text math like x^2, x^(n+1), d/dx, (a+b)/c)
into:
  1. Clean readable Unicode text (`clean_math_notation`), and
  2. Publication-grade PDF HTML with true `<sup>`/`<sub>` and razor-sharp 4x vector SVG
     stacked fractions (`math_text_to_pdf_html`) for PyMuPDF `Story`.
"""
import html
import re

import fitz  # PyMuPDF

_SIMPLE_REPLACEMENTS: list[tuple[str, str]] = [
    (r"\\Longleftrightarrow", "⇔"),
    (r"\\Leftrightarrow", "⇔"),
    (r"\\Longrightarrow", "⇒"),
    (r"\\Rightarrow", "⇒"),
    (r"\\Leftarrow", "⇐"),
    (r"\\longrightarrow", "→"),
    (r"\\rightarrow", "→"),
    (r"\\leftarrow", "←"),
    (r"\\mapsto", "↦"),
    (r"\\implies", "⇒"),
    (r"\\iff", "⇔"),
    (r"\\to(?![A-Za-z])", "→"),
    (r"\\infty(?![A-Za-z])", "∞"),
    (r"\\leq(?![A-Za-z])", "≤"),
    (r"\\le(?![A-Za-z])", "≤"),
    (r"\\geq(?![A-Za-z])", "≥"),
    (r"\\ge(?![A-Za-z])", "≥"),
    (r"\\neq(?![A-Za-z])", "≠"),
    (r"\\ne(?![A-Za-z])", "≠"),
    (r"\\approx(?![A-Za-z])", "≈"),
    (r"\\equiv(?![A-Za-z])", "≡"),
    (r"\\sim(?![A-Za-z])", "~"),
    (r"\\pm(?![A-Za-z])", "±"),
    (r"\\mp(?![A-Za-z])", "∓"),
    (r"\\times(?![A-Za-z])", "×"),
    (r"\\cdot(?![A-Za-z])", "·"),
    (r"\\div(?![A-Za-z])", "÷"),
    (r"\\partial(?![A-Za-z])", "∂"),
    (r"\\nabla(?![A-Za-z])", "∇"),
    (r"\\int(?![A-Za-z])", "∫"),
    (r"\\sum(?![A-Za-z])", "∑"),
    (r"\\prod(?![A-Za-z])", "∏"),
    (r"\\forall(?![A-Za-z])", "∀"),
    (r"\\exists(?![A-Za-z])", "∃"),
    (r"\\notin(?![A-Za-z])", "∉"),
    (r"\\in(?![A-Za-z])", "∈"),
    (r"\\subseteq(?![A-Za-z])", "⊆"),
    (r"\\subset(?![A-Za-z])", "⊂"),
    (r"\\supseteq(?![A-Za-z])", "⊇"),
    (r"\\supset(?![A-Za-z])", "⊃"),
    (r"\\cup(?![A-Za-z])", "∪"),
    (r"\\cap(?![A-Za-z])", "∩"),
    (r"\\emptyset(?![A-Za-z])", "∅"),
    (r"\\varnothing(?![A-Za-z])", "∅"),
    (r"\\neg(?![A-Za-z])", "¬"),
    (r"\\lnot(?![A-Za-z])", "¬"),
    (r"\\land(?![A-Za-z])", "∧"),
    (r"\\lor(?![A-Za-z])", "∨"),
    (r"\\alpha(?![A-Za-z])", "α"),
    (r"\\beta(?![A-Za-z])", "β"),
    (r"\\gamma(?![A-Za-z])", "γ"),
    (r"\\Gamma(?![A-Za-z])", "Γ"),
    (r"\\delta(?![A-Za-z])", "δ"),
    (r"\\Delta(?![A-Za-z])", "Δ"),
    (r"\\varepsilon(?![A-Za-z])", "ε"),
    (r"\\epsilon(?![A-Za-z])", "ε"),
    (r"\\zeta(?![A-Za-z])", "ζ"),
    (r"\\eta(?![A-Za-z])", "η"),
    (r"\\theta(?![A-Za-z])", "θ"),
    (r"\\Theta(?![A-Za-z])", "Θ"),
    (r"\\lambda(?![A-Za-z])", "λ"),
    (r"\\Lambda(?![A-Za-z])", "Λ"),
    (r"\\mu(?![A-Za-z])", "μ"),
    (r"\\pi(?![A-Za-z])", "π"),
    (r"\\Pi(?![A-Za-z])", "Π"),
    (r"\\rho(?![A-Za-z])", "ρ"),
    (r"\\sigma(?![A-Za-z])", "σ"),
    (r"\\Sigma(?![A-Za-z])", "Σ"),
    (r"\\tau(?![A-Za-z])", "τ"),
    (r"\\varphi(?![A-Za-z])", "φ"),
    (r"\\phi(?![A-Za-z])", "φ"),
    (r"\\Phi(?![A-Za-z])", "Φ"),
    (r"\\psi(?![A-Za-z])", "ψ"),
    (r"\\omega(?![A-Za-z])", "ω"),
    (r"\\Omega(?![A-Za-z])", "Ω"),
    (r"\\ldots(?![A-Za-z])", "…"),
    (r"\\cdots(?![A-Za-z])", "⋯"),
    (r"\\dots(?![A-Za-z])", "…"),
    (r"\\lim(?![A-Za-z])", "lim"),
    (r"\\sin(?![A-Za-z])", "sin"),
    (r"\\cos(?![A-Za-z])", "cos"),
    (r"\\tan(?![A-Za-z])", "tan"),
    (r"\\sec(?![A-Za-z])", "sec"),
    (r"\\csc(?![A-Za-z])", "csc"),
    (r"\\cot(?![A-Za-z])", "cot"),
    (r"\\ln(?![A-Za-z])", "ln"),
    (r"\\log(?![A-Za-z])", "log"),
    (r"\\exp(?![A-Za-z])", "exp"),
    (r"\\max(?![A-Za-z])", "max"),
    (r"\\min(?![A-Za-z])", "min"),
    (r"\\left\s*", ""),
    (r"\\right\s*", ""),
    (r"\\(?:quad|qquad)(?![A-Za-z])", "  "),
    (r"\\[,;:!]", " "),
]

_BLACKBOARD_MAP = {"R": "ℝ", "Z": "ℤ", "N": "ℕ", "Q": "ℚ", "C": "ℂ"}
_SUP_MAP = {
    "0": "⁰", "1": "¹", "2": "²", "3": "³", "4": "⁴",
    "5": "⁵", "6": "⁶", "7": "⁷", "8": "⁸", "9": "⁹",
    "+": "⁺", "-": "⁻", "−": "⁻", "n": "ⁿ", "i": "ⁱ",
}

_MEASUREMENT_FONT = fitz.Font("helv")


def _normalize_symbols_keep_structure(text: str) -> str:
    """Strip LaTeX delimiters and normalize symbols while preserving \\frac, ^, and _."""
    out = text
    out = re.sub(r"\\\(\s*(.*?)\s*\\\)", r"\1", out, flags=re.DOTALL)
    out = re.sub(r"\\\[\s*(.*?)\s*\\\]", r"\1", out, flags=re.DOTALL)
    out = re.sub(r"\$\$\s*(.*?)\s*\$\$", r"\1", out, flags=re.DOTALL)
    out = re.sub(r"(?<!\\)\$(?!\s*\d+(?:\.\d+)?(?:\s|$|[,.)]))([^$\n]+?)\$", r"\1", out)
    out = re.sub(
        r"\\mathbb\{([A-Z])\}",
        lambda m: _BLACKBOARD_MAP.get(m.group(1), m.group(1)),
        out,
    )
    for _ in range(2):
        out = re.sub(
            r"\\(?:text|mathrm|mathbf|mathit|mathcal|operatorname|textbf|textit)\{([^{}]*)\}",
            r"\1",
            out,
        )
    for _ in range(2):
        out = re.sub(
            r"\\sqrt\{([^{}]*)\}",
            lambda m: f"√{m.group(1).strip()}"
            if re.fullmatch(r"[A-Za-z0-9]+", m.group(1).strip())
            else f"√({m.group(1).strip()})",
            out,
        )
    for pattern, repl in _SIMPLE_REPLACEMENTS:
        out = re.sub(pattern, repl, out)
    return out


def clean_math_notation(text: str) -> str:
    """Convert raw LaTeX into clean plain text (retaining x^2 / a/b structure for UI rendering)."""
    if not text:
        return text
    out = _normalize_symbols_keep_structure(text)

    def _frac_to_slash(m: re.Match) -> str:
        num, den = m.group(1).strip(), m.group(2).strip()
        n = num if re.fullmatch(r"[A-Za-z0-9_]+", num) else f"({num})"
        d = den if re.fullmatch(r"[A-Za-z0-9_]+", den) else f"({den})"
        return f"{n}/{d}"

    for _ in range(2):
        out = re.sub(r"\\(?:d|t)?frac\{([^{}]*)\}\{([^{}]*)\}", _frac_to_slash, out)

    out = re.sub(r"\^\{([^{}]+)\}", lambda m: f"^{m.group(1).strip()}" if len(m.group(1).strip()) == 1 else f"^({m.group(1).strip()})", out)
    out = re.sub(
        r"_\{([^{}]+)\}",
        lambda m: f"_{m.group(1).strip()}" if re.fullmatch(r"[A-Za-z0-9]+", m.group(1).strip()) else f"_({m.group(1).strip()})",
        out,
    )
    out = re.sub(r"[ \t]{2,}", " ", out)
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out.strip()


def _inline_sup_for_svg(expr: str) -> str:
    """Format exponents inside an SVG fraction using clean Unicode superscripts or tspan."""
    # Convert x^{2}, x^(2), x^2 to clean Unicode superscript when possible
    def _sup(m: re.Match) -> str:
        val = (m.group(1) or m.group(2) or m.group(3) or "").strip()
        if val and all(ch in _SUP_MAP for ch in val):
            return "".join(_SUP_MAP[ch] for ch in val)
        return f"^{val}"

    expr = re.sub(r"\^\{([^{}]+)\}|\^\(([^()]+)\)|\^([A-Za-z0-9])", _sup, expr)
    expr = re.sub(r"_\{([^{}]+)\}|_\(([^()]+)\)", lambda m: f"_{(m.group(1) or m.group(2)).strip()}", expr)
    return expr.strip()


def _make_fraction_svg(num_raw: str, den_raw: str, font_pt: float = 8.5) -> tuple[bytes, float, float]:
    """Generate a razor-sharp 4x vector SVG for a stacked fraction (numerator over denominator)."""
    num = _inline_sup_for_svg(num_raw)
    den = _inline_sup_for_svg(den_raw)

    # Measure text width with a tiny safety buffer for Unicode glyphs
    num_w = _MEASUREMENT_FONT.text_length(num, fontsize=font_pt) + 1.5 * sum(1 for c in num if ord(c) > 127)
    den_w = _MEASUREMENT_FONT.text_length(den, fontsize=font_pt) + 1.5 * sum(1 for c in den if ord(c) > 127)
    w_pt = max(13.0, max(num_w, den_w) + 6.0)
    h_pt = max(19.0, font_pt * 2.35)
    scale = 4.0

    num_esc = html.escape(num)
    den_esc = html.escape(den)
    bar_y = h_pt * 0.51
    num_y = bar_y - 2.3
    den_y = bar_y + font_pt + 0.6

    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w_pt * scale:.1f}" height="{h_pt * scale:.1f}" '
        f'viewBox="0 0 {w_pt:.2f} {h_pt:.2f}">'
        f'<text x="{w_pt / 2:.2f}" y="{num_y:.2f}" text-anchor="middle" '
        f'font-family="Helvetica, Arial, sans-serif" font-size="{font_pt:.1f}" fill="#14181f">{num_esc}</text>'
        f'<line x1="1.2" y1="{bar_y:.2f}" x2="{w_pt - 1.2:.2f}" y2="{bar_y:.2f}" '
        f'stroke="#14181f" stroke-width="0.78"/>'
        f'<text x="{w_pt / 2:.2f}" y="{den_y:.2f}" text-anchor="middle" '
        f'font-family="Helvetica, Arial, sans-serif" font-size="{font_pt:.1f}" fill="#14181f">{den_esc}</text>'
        f"</svg>"
    )
    return svg.encode("utf-8"), w_pt, h_pt


def _apply_sup_sub_html(escaped_html: str) -> str:
    """Convert exponents and subscripts in already-HTML-escaped text into <sup> and <sub>."""
    out = escaped_html
    # 1. Explicit Unicode superscripts (² ³) -> consistent <sup>
    out = out.replace("²", "<sup>2</sup>").replace("³", "<sup>3</sup>")

    # 2. Exponents: base^{expr}, base^(expr), base^token (avoiding HTML attributes)
    out = re.sub(r"\^\{([^{}]+)\}", r"<sup>\1</sup>", out)
    out = re.sub(r"\^\(([^()]+)\)", r"<sup>\1</sup>", out)
    out = re.sub(
        r"([A-Za-z0-9\)\]])\^(-?[A-Za-z0-9]+)",
        r"\1<sup>\2</sup>",
        out,
    )

    # 3. Subscripts: base_{expr}, base_(expr), or single-char math var like x_0, a_n, f_x
    out = re.sub(r"_\{([^{}]+)\}", r"<sub>\1</sub>", out)
    out = re.sub(r"_\(([^()]+)\)", r"<sub>\1</sub>", out)
    out = re.sub(
        r"(?<![A-Za-z0-9_])(lim|log|[A-Za-z]|∫|∑)_([A-Za-z0-9∞]+)(?![A-Za-z0-9_])",
        r"\1<sub>\2</sub>",
        out,
    )
    return out


# Patterns for natural math fractions (carefully avoiding URLs, dates, and English word pairs like and/or)
_LATEX_FRAC_RE = re.compile(r"\\(?:d|t)?frac\{([^{}]+)\}\{([^{}]+)\}")
_DERIV_FRAC_RE = re.compile(
    r"(?<![A-Za-z0-9_/])((?:d|∂|Δ)(?:\^?2|²)?[A-Za-z]?)\s*/\s*((?:d|∂|Δ)[A-Za-z](?:\^?2|²)?)(?![A-Za-z0-9_/])"
)
# Supports up to one level of nested parentheses, e.g. (f(x+h) - f(x))/h
_NESTED_PAREN = r"\((?:[^()\n]|\([^()\n]*\)){1,48}\)"
_ATOM = r"(?:[0-9]+|[A-Za-z](?:\^[0-9A-Za-z]+)?)"
_PAREN_FRAC_RE = re.compile(
    rf"(?<![A-Za-z0-9_/])(?:({_NESTED_PAREN})|({_ATOM}))\s*/\s*(?:({_NESTED_PAREN})|({_ATOM}))(?![A-Za-z0-9_/])"
)


def math_text_to_pdf_html(
    text: str,
    archive: fitz.Archive,
    frac_counter: list[int],
    font_pt: float = 8.4,
) -> str:
    """
    Convert a line of text (with optional **bold**, LaTeX math, or plain math like x^2 and d/dx)
    into clean HTML with real <sup>/<sub> tags and razor-sharp stacked vector SVG fractions.
    """
    normalized = _normalize_symbols_keep_structure(text)
    placeholders: dict[str, str] = {}

    def _register_frac(num: str, den: str) -> str:
        idx = frac_counter[0]
        frac_counter[0] += 1
        fname = f"frac_{idx}.svg"
        svg_bytes, w_pt, h_pt = _make_fraction_svg(num, den, font_pt=font_pt)
        archive.add(svg_bytes, fname)
        token = f"@@FRAC{idx}@@"
        placeholders[token] = (
            f'<img src="{fname}" style="width:{w_pt:.1f}pt; height:{h_pt:.1f}pt; vertical-align:-6.2pt;" />'
        )
        return token

    # 1. Explicit LaTeX \frac{a}{b}
    out = _LATEX_FRAC_RE.sub(lambda m: _register_frac(m.group(1), m.group(2)), normalized)

    # 2. Calculus / differential fractions: d/dx, dy/dx, df/dx, ∂f/∂x, Δy/Δx, d²y/dx²
    out = _DERIV_FRAC_RE.sub(lambda m: _register_frac(m.group(1), m.group(2)), out)

    # 3. Algebraic / numeric fractions: (a+b)/(c+d), (x^2+1)/x, 1/x, 1/2 (skip dates like 12/19/2026)
    def _maybe_paren_frac(m: re.Match) -> str:
        full = m.group(0)
        raw_num = (m.group(1) or m.group(2) or "").strip()
        raw_den = (m.group(3) or m.group(4) or "").strip()
        num = raw_num[1:-1].strip() if raw_num.startswith("(") and raw_num.endswith(")") else raw_num
        den = raw_den[1:-1].strip() if raw_den.startswith("(") and raw_den.endswith(")") else raw_den
        if not num or not den:
            return full
        # Skip 0/1 knapsack or 12/19 dates if both are pure numbers > 12 or 0/1
        if num.isdigit() and den.isdigit() and (int(num) > 12 or int(den) > 12 or (num == "0" and den == "1")):
            return full
        return _register_frac(num, den)

    out = _PAREN_FRAC_RE.sub(_maybe_paren_frac, out)

    # 4. Escape HTML, format **bold**, apply <sup>/<sub>, then restore stacked SVG fraction imgs
    escaped = html.escape(out)
    escaped = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", escaped)
    escaped = _apply_sup_sub_html(escaped)

    for token, img_tag in placeholders.items():
        escaped = escaped.replace(token, img_tag)

    return escaped
