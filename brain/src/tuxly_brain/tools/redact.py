"""Hides secrets in text before a model sees it.

This is a safety net that knows common shapes of secrets. It can't recognise every one, so the
first protection is still not to run commands that print them.
"""

import re

HIDDEN = "[hidden]"

# Names that announce a secret, also as part of a longer one such as WIFI_PASSWORD.
_NAMES = (
    r"pass(?:word|wd|phrase|code)|pwd|psk|secret|token|api[_-]?key|access[_-]?key|"
    r"private[_-]?key|credentials?|authorization"
)

_RULES: list[tuple[re.Pattern[str], str]] = [
    # A private key, up to the end of the text if it was cut off.
    (
        re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*-----|\Z)", re.S),
        HIDDEN,
    ),
    # Authorization: Bearer abc
    (re.compile(r"\b(bearer|basic)(\s+)[A-Za-z0-9+/=._~-]{8,}", re.I), rf"\1\2{HIDDEN}"),
    # https://name:password@host
    (re.compile(r"(://[^\s/:@]{0,200}:)[^\s/@]{1,500}(?=@)"), rf"\1{HIDDEN}"),
    # password=abc, "token": "abc", --api-key abc
    (
        re.compile(
            rf"((?:{_NAMES})[\w-]{{0,40}}[\"']?\s{{0,5}}[:=]\s{{0,5}})"
            rf"(?!\[hidden\]|(?:bearer|basic)\s)(\"[^\"\n]*\"|'[^'\n]*'|[^\s,;&\"']+)",
            re.I,
        ),
        rf"\1{HIDDEN}",
    ),
    (
        re.compile(rf"((?<![\w-])--?[\w-]{{0,40}}(?:{_NAMES})\s+)(?!\[hidden\])[^\s-]\S*", re.I),
        rf"\1{HIDDEN}",
    ),
    # Keys that well-known services mark with a prefix.
    (
        re.compile(
            r"\b(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{16,}|github_pat_\w{16,}|"
            r"glpat-[\w-]{16,}|xox[a-z]-[\w-]{10,}|AKIA[A-Z0-9]{12,}|AIza[\w-]{30,}|"
            r"npm_[A-Za-z0-9]{20,}|hf_[A-Za-z0-9]{20,}|"
            r"eyJ[\w-]{8,}\.[\w-]{8,}(?:\.[\w-]*)?)"
        ),
        HIDDEN,
    ),
    # Long runs that mix capitals, small letters and digits. Hashes in hex don't, and stay.
    (
        re.compile(
            r"(?<![A-Za-z0-9])(?=[A-Z0-9]*[a-z])(?=[a-z0-9]*[A-Z])(?=[A-Za-z]*[0-9])"
            r"[A-Za-z0-9]{32,}"
        ),
        HIDDEN,
    ),
    # systemd says to treat the machine ID as confidential.
    (re.compile(r"(Machine ID:\s*)[0-9a-f]{32}", re.I), rf"\1{HIDDEN}"),
]


def redact(text: str) -> str:
    for pattern, replacement in _RULES:
        text = pattern.sub(replacement, text)
    return text
