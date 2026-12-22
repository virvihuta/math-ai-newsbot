"""Turn the LaTeX in arXiv titles and abstracts into plain Unicode text.

    "A proof of the Bollob\\'as--Leader conjecture"  ->  "A proof of the Bollobás–Leader conjecture"
    "Sidon sets in $\\mathbb F_2^{11}$"               ->  "Sidon sets in 𝔽₂¹¹"

It handles what shows up in titles (accents, dashes, common symbols, blackboard bold,
simple sub- and superscripts) and otherwise just drops the markup, so it never makes
text worse than the raw LaTeX.
"""
from __future__ import annotations

import re
import unicodedata

ACCENTS = {"'": "\u0301", "`": "\u0300", '"': "\u0308", "^": "\u0302", "~": "\u0303", "=": "\u0304",
           ".": "\u0307", "u": "\u0306", "v": "\u030c", "H": "\u030b", "c": "\u0327", "k": "\u0328"}
LETTERS = {"ss": "ß", "o": "ø", "O": "Ø", "l": "ł", "L": "Ł", "ae": "æ", "AE": "Æ", "oe": "œ",
           "i": "ı", "aa": "å", "AA": "Å"}
SYMBOLS = {
    "le": "≤", "leq": "≤", "ge": "≥", "geq": "≥", "ne": "≠", "neq": "≠", "times": "×", "cdot": "·",
    "infty": "∞", "to": "→", "rightarrow": "→", "mapsto": "↦", "in": "∈", "notin": "∉",
    "subset": "⊂", "subseteq": "⊆", "cup": "∪", "cap": "∩", "sim": "∼", "approx": "≈", "equiv": "≡",
    "pm": "±", "ell": "ℓ", "partial": "∂", "nabla": "∇", "sum": "∑", "prod": "∏", "int": "∫",
    "sqrt": "√", "oplus": "⊕", "otimes": "⊗", "ldots": "…", "dots": "…", "cdots": "⋯", "emptyset": "∅",
    "forall": "∀", "exists": "∃", "neg": "¬", "wedge": "∧", "vee": "∨", "circ": "∘", "mid": "|",
    "langle": "⟨", "rangle": "⟩", "lfloor": "⌊", "rfloor": "⌋", "lceil": "⌈", "rceil": "⌉",
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ε", "varepsilon": "ε",
    "zeta": "ζ", "eta": "η", "theta": "θ", "vartheta": "ϑ", "iota": "ι", "kappa": "κ",
    "lambda": "λ", "mu": "μ", "nu": "ν", "xi": "ξ", "pi": "π", "rho": "ρ", "sigma": "σ",
    "tau": "τ", "upsilon": "υ", "phi": "φ", "varphi": "φ", "chi": "χ", "psi": "ψ", "omega": "ω",
    "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ", "Lambda": "Λ", "Xi": "Ξ", "Pi": "Π", "Sigma": "Σ",
    "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω", "log": "log", "ln": "ln", "exp": "exp", "sin": "sin",
    "cos": "cos", "max": "max", "min": "min", "lim": "lim", "deg": "deg", "det": "det", "dim": "dim",
    "gcd": "gcd", "mod": "mod", "bmod": "mod", "pmod": "mod", "quad": " ", "qquad": " ",
    ",": " ", ";": " ", ":": " ", "!": "", " ": " ", "&": "&", "%": "%", "$": "$", "#": "#", "_": "_",
    "{": "{", "}": "}",
}
BLACKBOARD = {"C": "ℂ", "H": "ℍ", "N": "ℕ", "P": "ℙ", "Q": "ℚ", "R": "ℝ", "Z": "ℤ"}
SUP = dict(zip("0123456789+-=()nidkjmxyabcehlopqrstuvwT", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿⁱᵈᵏʲᵐˣʸᵃᵇᶜᵉʰˡᵒᵖᑫʳˢᵗᵘᵛʷᵀ"))
SUB = dict(zip("0123456789+-=()aehijklmnoprstuvx", "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎ₐₑₕᵢⱼₖₗₘₙₒₚᵣₛₜᵤᵥₓ"))

_ARG = r"(?:\{([^{}]*)\}|\s*([A-Za-z0-9]))"   # {group} or a single character


def _blackboard(ch: str) -> str:
    if ch in BLACKBOARD:
        return BLACKBOARD[ch]
    if "A" <= ch <= "Z":
        return chr(0x1D538 + ord(ch) - ord("A"))
    return ch


def _script(text: str, table: dict, mark: str) -> str:
    if text and all(c in table for c in text):
        return "".join(table[c] for c in text)
    return f"{mark}{text}" if len(text) == 1 else f"{mark}({text})"


def _command(g: re.Match) -> str:
    out = SYMBOLS.get(g.group(1), g.group(1))
    return f" {out} " if len(out) > 1 and out.isalpha() else out   # n\log n -> n log n


def _math(m: str) -> str:
    m = re.sub(r"\\mathbb" + _ARG, lambda g: "".join(_blackboard(c) for c in (g.group(1) or g.group(2))), m)
    m = re.sub(r"\\(?:mathcal|mathrm|mathbf|mathit|mathsf|mathfrak|text|textrm|textbf|textit|operatorname|mbox)\s*\{([^{}]*)\}",
               r"\1", m)
    m = re.sub(r"\\(?:left|right|big|Big|bigg|Bigg)\b\s*", "", m)
    m = re.sub(r"\\([A-Za-z]+|.)", _command, m)
    m = re.sub(r"\^" + _ARG, lambda g: _script(g.group(1) if g.group(1) is not None else g.group(2), SUP, "^"), m)
    m = re.sub(r"_" + _ARG, lambda g: _script(g.group(1) if g.group(1) is not None else g.group(2), SUB, "_"), m)
    return m.replace("{", "").replace("}", "")


def tidy(text: str) -> str:
    if not text or ("\\" not in text and "$" not in text and "--" not in text and "``" not in text):
        return text
    s = text.replace("\\{", "\x00").replace("\\}", "\x01")   # keep literal braces: \{0,1\}
    # accents: \'a  \'{a}  {\'a}  \c{c}  \v c
    s = re.sub(r"\{\\([`'\"^~=.])\s*([A-Za-z])\}", lambda g: g.group(2) + ACCENTS[g.group(1)], s)
    s = re.sub(r"\\([`'\"^~=.])\s*\{?([A-Za-z])\}?", lambda g: g.group(2) + ACCENTS[g.group(1)], s)
    s = re.sub(r"\\([uvHck])\s*\{([A-Za-z])\}", lambda g: g.group(2) + ACCENTS[g.group(1)], s)
    s = re.sub(r"\\([uvHck]) ([A-Za-z])", lambda g: g.group(2) + ACCENTS[g.group(1)], s)
    s = re.sub(r"\{?\\(ss|ae|AE|oe|aa|AA|o|O|l|L|i)\}?(?![A-Za-z])", lambda g: LETTERS[g.group(1)], s)
    # math: $...$ and \( ... \)
    s = re.sub(r"\$\$?(.+?)\$\$?", lambda g: _math(g.group(1)), s)
    s = re.sub(r"\\\((.+?)\\\)", lambda g: _math(g.group(1)), s)
    # text-mode leftovers
    s = s.replace("---", "—").replace("--", "–").replace("``", "“").replace("''", "”")
    s = re.sub(r"\\(?:emph|textit|textbf|textrm|texttt|textsc|mbox|text)\s*\{([^{}]*)\}", r"\1", s)
    s = re.sub(r"\\([A-Za-z]+|[&%$#_{}])", lambda g: SYMBOLS.get(g.group(1), g.group(1)), s)
    s = s.replace("{", "").replace("}", "").replace("\x00", "{").replace("\x01", "}")
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", s)).strip()
