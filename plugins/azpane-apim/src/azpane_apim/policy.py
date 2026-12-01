"""Hide secrets typed into policy XML, and spot AI gateway policies."""

from __future__ import annotations

import re

from azpane.redact import redact

HIDDEN = "(hidden)"
SECRET_NAME = re.compile(r"auth|key|token|secret|password|cookie|sig", re.I)
NAMED_VALUE = re.compile(r"^\s*(?:(?:Bearer|Basic)\s+)?\{\{[^{}]+\}\}\s*$")
# a <set-header> or <set-query-parameter> element that has a body
NAMED_BLOCK = re.compile(
    r'(<(set-header|set-query-parameter)\b[^>]*?\bname\s*=\s*"([^"]*)"[^>]*?(?<!/)>)'
    r"(.*?)(</\2\s*>)",
    re.S,
)
VALUE = re.compile(r"(<value>)(.*?)(</value>)", re.S)
ELEMENT = re.compile(r"(<(key|client-secret|password|secret)(?:\s[^>]*)?(?<!/)>)([^<]+)(</\2>)")
ATTRIBUTE = re.compile(
    r'(\b(?:password|client-secret|secret|sas-token|connection-string)\s*=\s*")([^"]*)(")', re.I
)
VARIABLE = re.compile(r'(<set-variable\b[^>]*?\bname="([^"]*)"[^>]*?\bvalue=")([^"]*)(")')
TOKEN = re.compile(r"eyJ[\w-]{10,}\.[\w-]+\.[\w-]+|\b[0-9a-fA-F]{32,}\b")
URL_SECRET = re.compile(
    r"([?&](?:amp;)?(?:sig|code|key|api-key|apikey|subscription-key|token)=)"
    r"(?!\{\{)[^&\"'<>\s]+",
    re.I,
)
LITERAL = re.compile(r'"((?:[^"\\]|\\.)*)"|&quot;(.*?)&quot;', re.S)

GATEWAY = {
    "Token limit": ("llm-token-limit", "azure-openai-token-limit"),
    "Token metrics": ("llm-emit-token-metric", "azure-openai-emit-token-metric"),
    "Semantic cache": (
        "llm-semantic-cache-lookup",
        "azure-openai-semantic-cache-lookup",
    ),
    "Content safety": ("llm-content-safety",),
}


def safe(value: str) -> bool:
    """A reference to a named value, or an expression with only short literals."""
    if not value.strip() or NAMED_VALUE.match(value):
        return True
    if value.strip().startswith(("@(", "@{")):
        return all(len(a or b) < 20 for a, b in LITERAL.findall(value))
    return False


def scrub(xml: str) -> str:
    def block(match: re.Match) -> str:
        if not SECRET_NAME.search(match[3]):
            return match[0]
        body = VALUE.sub(lambda v: v[0] if safe(v[2]) else f"{v[1]}{HIDDEN}{v[3]}", match[4])
        return f"{match[1]}{body}{match[5]}"

    def attribute(match: re.Match) -> str:
        return match[0] if safe(match[2]) else f"{match[1]}{HIDDEN}{match[3]}"

    def element(match: re.Match) -> str:
        return match[0] if safe(match[3]) else f"{match[1]}{HIDDEN}{match[4]}"

    def variable(match: re.Match) -> str:
        if not SECRET_NAME.search(match[2]) or safe(match[3]):
            return match[0]
        return f"{match[1]}{HIDDEN}{match[4]}"

    xml = NAMED_BLOCK.sub(block, xml)
    xml = ELEMENT.sub(element, xml)
    xml = ATTRIBUTE.sub(attribute, xml)
    xml = VARIABLE.sub(variable, xml)
    xml = TOKEN.sub(HIDDEN, xml)
    xml = URL_SECRET.sub(lambda m: f"{m[1]}{HIDDEN}", xml)
    # storage connection strings, line by line
    return "\n".join(redact(line) for line in xml.splitlines())


def gateway_features(xml: str) -> dict[str, bool]:
    live = re.sub(r"<!--.*?-->", "", xml, flags=re.S)
    return {
        label: any(re.search(rf"<{tag}[\s/>]", live) for tag in tags)
        for label, tags in GATEWAY.items()
    }
