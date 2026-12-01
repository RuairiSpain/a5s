"""Hide secrets before data is drawn."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qsl, urlsplit, urlunsplit

HIDDEN = "[redacted]"
_SECRET_KEY = re.compile(
    r"(api[-_]?key$|^keys?$|primarykey|secondarykey|accountkey|subscriptionkey|"
    r"clientsecret|^secret$|password|connectionstring|sas(token|url|uri)$|"
    r"accesstoken|refreshtoken|^authorization$|x-functions-key|instrumentationkey|"
    r"^secrettext$|^hint$|^protectedsettings$|^commandtoexecute$|^customdata$|^userdata$|"
    r"sharedkey|authorizationkey|radiusserversecret|^servicekey$|endpointkey$)",
    re.IGNORECASE,
)
# Everything inside these blocks is hidden, apart from descriptive fields.
_SECRET_BLOCK = re.compile(r"^(credentials|httpheaders|protectedsettings)$", re.IGNORECASE)
# These are secret blocks only when they hold more fields. A "query" string is KQL.
_SECRET_MAP = re.compile(r"^(header|query)$", re.IGNORECASE)
# Environment variables whose value is hidden because of their name.
_SECRET_ENV = re.compile(r"key|secret|password|pwd|token|connection|credential|sas", re.IGNORECASE)
# Connection strings. The last form skips quoted values, so XML attributes are
# left to the caller that understands them.
_SECRET_TEXT = re.compile(
    r"(?:AccountKey|SharedAccessSignature|SharedAccessKey)=|"
    r";\s*(?:password|pwd)\s*=|"
    r"(?:^|\s)(?:password|pwd)=(?![\"'])",
    re.IGNORECASE,
)
# A map of environment variable names to values, as agent definitions use.
_ENV_MAP = re.compile(r"^environment_?variables$", re.IGNORECASE)
_SAFE_IN_BLOCK = {"type", "authtype", "authenticationtype", "clientid", "identity"}
_SECRET_QUERY = {"sig", "code", "key", "api-key", "apikey", "subscription-key", "token"}


def _redact_url(value: str) -> str:
    if not value.lower().startswith(("http://", "https://")) or "?" not in value:
        return value
    parts = urlsplit(value)
    pairs = parse_qsl(parts.query, keep_blank_values=True)
    if not any(k.lower() in _SECRET_QUERY for k, _ in pairs):
        return value
    query = "&".join(f"{k}={HIDDEN if k.lower() in _SECRET_QUERY else v}" for k, v in pairs)
    return urlunsplit(parts._replace(query=query))


def redact(value: Any, _in_block: bool = False) -> Any:
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            name = str(key)
            in_block = _in_block or bool(_SECRET_BLOCK.match(name))
            if isinstance(item, (dict, list)) and _SECRET_MAP.match(name):
                in_block = True
            if isinstance(item, dict) and _ENV_MAP.match(name):
                result[key] = {
                    k: HIDDEN if v and _SECRET_ENV.search(str(k)) else redact(v, in_block)
                    for k, v in item.items()
                }
                continue
            if isinstance(item, (dict, list)):
                result[key] = redact(item, in_block)
            elif item in (None, "") or isinstance(item, bool):
                result[key] = item
            elif _SECRET_KEY.search(name) or (in_block and name.lower() not in _SAFE_IN_BLOCK):
                result[key] = HIDDEN
            else:
                result[key] = redact(item, in_block)
        label = value.get("name")
        if "value" in result and isinstance(label, str) and _SECRET_ENV.search(label):
            if isinstance(value.get("value"), str) and value["value"]:
                result["value"] = HIDDEN
        return result
    if isinstance(value, list):
        return [redact(item, _in_block) for item in value]
    if isinstance(value, str):
        if _in_block:
            return HIDDEN
        if _SECRET_TEXT.search(value):
            return HIDDEN
        return _redact_url(value)
    return value
