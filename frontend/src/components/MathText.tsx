import React from "react";

/**
 * Render clean inline math typography in React:
 * - Stacked fractions for d/dx, dy/dx, (f(x+h)-f(x))/h, (a+b)/(c+d), 1/x, \frac{a}{b}
 * - Real <sup> exponents for x^2, x^(n+1), e^{-x}
 * - Real <sub> subscripts for a_0, lim_(x → ∞)
 */

const PAREN_GROUP = "\\((?:[^()\\n]|\\([^()\\n]*\\)){1,64}\\)";
const BRACE_GROUP = "\\{(?:[^{}]|\\{[^{}]*\\})+\\}";
const ATOM = `(?:${PAREN_GROUP}|[0-9]+|[A-Za-z](?:\\^[0-9A-Za-z]+|\\([^()\\n]{1,18}\\))?)`;

const TOKEN_RE = new RegExp(
  [
    `\\\\frac${BRACE_GROUP}${BRACE_GROUP}`,
    `(?<![A-Za-z0-9_/:])(?:d|∂|Δ)(?:\\^?2|²)?[A-Za-z]?\\s*\\/\\s*(?:d|∂|Δ)[A-Za-z](?:\\^?2|²)?(?![A-Za-z0-9_/])`,
    `(?<![A-Za-z0-9_/:])${ATOM}\\s*\\/\\s*${ATOM}(?![A-Za-z0-9_/])`,
    `\\^\\{[^{}]+\\}`,
    `\\^\\([^()]+\\)`,
    `[A-Za-z0-9)\\]]\\^-?[A-Za-z0-9]+`,
    `_\\{[^{}]+\\}`,
    `_\\([^()]+\\)`,
    `(?<![A-Za-z0-9_])(?:lim|log|[A-Za-z]|∫|∑)_[A-Za-z0-9∞]+(?![A-Za-z0-9_])`,
    `\\*\\*[^*]+\\*\\*`,
  ].join("|"),
  "g"
);

function renderInlineScripts(text: string, keyPrefix: string): React.ReactNode[] {
  const parts: React.ReactNode[] = [];
  let last = 0;
  const re =
    /(\^\{([^{}]+)\}|\^\(([^()]+)\)|([A-Za-z0-9)\]])\^(-?[A-Za-z0-9]+)|_\{([^{}]+)\}|_\(([^()]+)\)|(?<![A-Za-z0-9_])(lim|log|[A-Za-z]|∫|∑)_([A-Za-z0-9∞]+)(?![A-Za-z0-9_]))/g;
  let m: RegExpExecArray | null;
  let idx = 0;

  while ((m = re.exec(text)) !== null) {
    if (m.index > last) {
      parts.push(text.slice(last, m.index));
    }
    if (m[2] || m[3]) {
      parts.push(<sup key={`${keyPrefix}-s-${idx++}`}>{m[2] || m[3]}</sup>);
    } else if (m[4] && m[5]) {
      parts.push(
        <React.Fragment key={`${keyPrefix}-s-${idx++}`}>
          {m[4]}
          <sup>{m[5]}</sup>
        </React.Fragment>
      );
    } else if (m[6] || m[7]) {
      parts.push(<sub key={`${keyPrefix}-b-${idx++}`}>{m[6] || m[7]}</sub>);
    } else if (m[8] && m[9]) {
      parts.push(
        <React.Fragment key={`${keyPrefix}-b-${idx++}`}>
          {m[8]}
          <sub>{m[9]}</sub>
        </React.Fragment>
      );
    }
    last = re.lastIndex;
  }
  if (last < text.length) parts.push(text.slice(last));
  return parts;
}

function stripOuterParens(s: string): string {
  const t = s.trim();
  if (!t.startsWith("(") || !t.endsWith(")")) return t;
  let depth = 0;
  for (let i = 0; i < t.length; i++) {
    if (t[i] === "(") depth += 1;
    else if (t[i] === ")") depth -= 1;
    if (depth === 0 && i < t.length - 1) return t;
  }
  return t.slice(1, -1).trim();
}

function splitTopLevelSlash(tok: string): [string, string] | null {
  let depth = 0;
  for (let i = 0; i < tok.length; i++) {
    const ch = tok[i];
    if (ch === "(" || ch === "{") depth += 1;
    else if (ch === ")" || ch === "}") depth = Math.max(0, depth - 1);
    else if (ch === "/" && depth === 0) {
      return [tok.slice(0, i), tok.slice(i + 1)];
    }
  }
  return null;
}

function parseFracArgs(tok: string): [string, string] | null {
  if (!tok.startsWith("\\frac{")) return null;
  let i = 5;
  const readGroup = (): string | null => {
    if (tok[i] !== "{") return null;
    let depth = 0;
    const start = i + 1;
    for (; i < tok.length; i++) {
      if (tok[i] === "{") depth += 1;
      else if (tok[i] === "}") {
        depth -= 1;
        if (depth === 0) {
          const inner = tok.slice(start, i);
          i += 1;
          return inner;
        }
      }
    }
    return null;
  };
  const num = readGroup();
  const den = readGroup();
  if (num === null || den === null) return null;
  return [num, den];
}

function renderLine(line: string, lineIdx: number): React.ReactNode[] {
  const nodes: React.ReactNode[] = [];
  let last = 0;
  let m: RegExpExecArray | null;
  let k = 0;
  TOKEN_RE.lastIndex = 0;

  while ((m = TOKEN_RE.exec(line)) !== null) {
    if (m.index > last) {
      nodes.push(line.slice(last, m.index));
    }
    const tok = m[0];

    if (tok.startsWith("**") && tok.endsWith("**")) {
      nodes.push(
        <strong key={`b-${lineIdx}-${k++}`}>
          {renderInlineScripts(tok.slice(2, -2), `bs-${lineIdx}-${k}`)}
        </strong>
      );
    } else if (tok.startsWith("\\frac{")) {
      const args = parseFracArgs(tok);
      if (args) {
        nodes.push(
          <span key={`f-${lineIdx}-${k++}`} className="math-frac">
            <span className="math-frac-num">{renderInlineScripts(args[0], `fn-${lineIdx}-${k}`)}</span>
            <span className="math-frac-den">{renderInlineScripts(args[1], `fd-${lineIdx}-${k}`)}</span>
          </span>
        );
      } else {
        nodes.push(tok);
      }
    } else if (tok.includes("/")) {
      const split = splitTopLevelSlash(tok);
      if (!split) {
        nodes.push(tok);
      } else {
        const num = stripOuterParens(split[0]);
        const den = stripOuterParens(split[1]);
        // Skip dates like 12/19 or 0/1
        if (
          /^\d+$/.test(num) &&
          /^\d+$/.test(den) &&
          (Number(num) > 12 || Number(den) > 12 || (num === "0" && den === "1"))
        ) {
          nodes.push(tok);
        } else {
          nodes.push(
            <span key={`f-${lineIdx}-${k++}`} className="math-frac">
              <span className="math-frac-num">{renderInlineScripts(num, `fn-${lineIdx}-${k}`)}</span>
              <span className="math-frac-den">{renderInlineScripts(den, `fd-${lineIdx}-${k}`)}</span>
            </span>
          );
        }
      }
    } else {
      nodes.push(...renderInlineScripts(tok, `t-${lineIdx}-${k++}`));
    }

    last = TOKEN_RE.lastIndex;
  }

  if (last < line.length) {
    nodes.push(line.slice(last));
  }
  return nodes;
}

export function MathText({ text }: { text: string }) {
  const lines = text.split("\n");
  return (
    <div className="tutor-prose">
      {lines.map((line, i) => (
        <React.Fragment key={i}>
          {renderLine(line, i)}
          {i < lines.length - 1 && <br />}
        </React.Fragment>
      ))}
    </div>
  );
}
