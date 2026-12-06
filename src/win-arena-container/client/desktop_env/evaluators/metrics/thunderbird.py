import email
import datetime
import json
import logging
import mailbox
import re
from html import unescape
from html.parser import HTMLParser
from zoneinfo import ZoneInfo
from email.header import decode_header, make_header
from email.message import Message
from email import policy
from email.utils import getaddresses
from typing import Iterable, List, Pattern, Dict, Match
from typing import Union, Any, TypeVar, Callable

from .utils import _match_record
from .general import check_text_points, normalize_text
from .utils import _match_value_to_rule as _match_pref

logger = logging.getLogger("desktopenv.metric.thunderbird")

V = TypeVar("Value")

_pref_pattern: Pattern[str] = re.compile(r'^user_pref\("(?P<key>(?:[^"]|\\")+)\", (?P<val>.+)\);$');


def check_thunderbird_prefs(result: str, rule: Dict[str, Dict[str, Dict[str, Any]]]):
    """
    Args:
        result (str): path to result file
        rule (Dict[str, Dict[str, Dict[str, Any]]]): dict like
          {
            "expect": {
                str: {
                    "method": str
                    "ref": something
                }
            }
            "unexpect": {
                str: {
                    "method": str
                    "ref": something
                }
            }
          }

    Returns:
        float
    """

    if result is None:
        return 0.

    expect_rules = rule.get("expect", {})
    unexpect_rules = rule.get("unexpect", {})

    expect_metrics = {k: False for k in expect_rules}
    unexpect_metric = True
    with open(result) as f:
        for l in f:
            match_: Match[str] = _pref_pattern.match(l.strip())
            if match_ is None:
                continue

            key: str = match_.group("key")
            # value: str = match_.group("val")
            # if value in {"true", "false"}:
            # value = value.title()
            # value: V = eval(value)
            value = json.loads(match_.group("val"))
            if key in expect_rules:
                logger.debug("K: %s, V: %s", key, repr(value))
                expect_metrics[key] = _match_pref(value, expect_rules[key])
            elif key in unexpect_rules:
                unexpect_metric = unexpect_metric and not _match_pref(value, unexpect_rules[key])

    return float(all(expect_metrics.values()) and unexpect_metric)


_value_processor: Callable[[str], str] = lambda val: val.replace("\\\"", "\"").replace("\\\\", "\\")
# _condition_pattern: Pattern[str] = re.compile(r'(?P<type>AND|OR) \((?P<key>[\w ]+),(?P<rel>[\w ' + '\'' + r']+),(?:"(?P<val2>(?:[^"]|\")+)"|(?P<val1>[^)]+))\)')
_condition_pattern: Pattern[str] = re.compile(
    r'\b(?:AND|OR) \((?:[\w ]+),(?:[\w ' + '\'' + r']+),(?:"(?:(?:[^"]|\")+)"|(?:[^)]+))\)|\bALL\b')


def check_thunderbird_filter(result: str, rules: Dict[str, List[Dict[str, str]]]) -> float:
    """
    Args:
        result (str): path to filter def file
        rules (Dict[str, List[Dict[str, str]]]): dict like
          {
            "expect": [{key: value}]
            "unexpect": [{key: value}]
          }

    Returns:
        float
    """

    if result is None:
        return 0.

    # read filter def file
    # a filter:
    # {
    #   "name": "Name",
    #   "enabled": "yes" | "no",
    #   "type": "17",
    #   "action": "Move to folder" | ...,
    #   "actionValue": ...,
    #   "condition": [...]
    # }
    filters: List[Dict[str, Union[str, List[str]]]] = []
    with open(result) as f:
        for l in f:
            if l.startswith("name="):
                filter_: Dict[str, Union[str, List[str]]] = {}
                filter_["name"] = _value_processor(l[6:-2])
            elif l.startswith("enabled="):
                filter_["enabled"] = _value_processor(l[9:-2])
            elif l.startswith("type="):
                filter_["type"] = _value_processor(l[6:-2])
            elif l.startswith("action="):
                filter_["action"] = _value_processor(l[8:-2])
            elif l.startswith("actionValue="):
                filter_["actionValue"] = _value_processor(l[13:-2])
            elif l.startswith("condition="):
                condition_str: str = _value_processor(l[11:-2])
                logger.debug("FILTER CONDITION: %s", condition_str)

                conditions: List[str] = \
                    _condition_pattern.findall(condition_str)
                logger.debug("FILTER CONDITIONS: %s", repr(conditions))

                filter_["condition"] = conditions
                logger.debug("FILTER %s", repr(filter_))
                filters.append(filter_)

    expect_metrics = [False] * len(rules.get("expect", []))
    unexpect_metric = True
    for flt in filters:
        for i, r in enumerate(rules.get("expect", [])):
            expect_metrics[i] = expect_metrics[i] or _match_record(r, flt)
        unexpect_metric = unexpect_metric and not any(_match_record(r, flt) for r in rules.get("unexpect", []))
    return float(all(expect_metrics) and unexpect_metric)


def check_thunderbird_folder(result: Union[str, List[str]], reference: Union[str, List[str]], **kwargs) -> float:
    """
    Check the file or file_list that each text file contains all messages in a folder in Thunderbird. Each message is started with `FROM - `.
    **kwargs:
        ignore_status (bool): for comparison, ignore the status (X-Mozilla-Status: 0000) of each message. default: False
        ignore_keys (bool): for comparison, ignore the keys (X-Mozilla-Keys: label) of each message. default: False
        remove_deleted (bool): ignore deleted messages which has status code 0008 or 0009. default: True
        remove_duplicate (bool): remove duplicate messages. default: True
    """

    def normalize_msg(msg, options):
        ignore_status = options.get('ignore_status', False)
        ignore_keys = options.get('ignore_keys', False)
        if ignore_status:
            msg = re.sub(r'X-Mozilla-Status\d?:[\s\d]+', '', msg)
        if ignore_keys:
            msg = re.sub(r'(X-Mozilla-Keys:[^\n]*?)\n(MIME-Version)', r'\2', msg)
        return msg.strip()

    def read_thunderbird_folder_file(path: str) -> str:
        with open(path, 'r') as inf:
            data = inf.read().strip()
            messages = []
            for mail in data.split('FROM - '):
                if mail.strip(): continue
                if kwargs.get('remove_deleted', True) and re.search(r'X-Mozilla-Status: 000[89]', mail): continue
                messages.append('FROM - ' + normalize_msg(mail, kwargs))
            if kwargs.get('remove_duplicate', True):
                messages = set(messages)
        return '\n'.join(sorted(messages))

    if type(reference) != list:
        result, reference = [result], [reference]
    for pred, gold in zip(result, reference):
        if pred is None: return .0
        mail1 = read_thunderbird_folder_file(pred)
        mail2 = read_thunderbird_folder_file(gold)
        if mail1 != mail2: return .0
    return 1.0


def _normalize_email_text(value: str) -> str:
    return normalize_text(value, ignore_case=False)


def _decode_header_value(value: Any) -> str:
    if value is None:
        return ""
    try:
        return str(make_header(decode_header(str(value))))
    except Exception:
        return str(value)


class _VisibleHTMLTextParser(HTMLParser):
    """Extract readable HTML text and retain paragraph/list boundaries."""

    _BLOCK_TAGS = {
        "address", "article", "aside", "blockquote", "br", "div", "footer",
        "h1", "h2", "h3", "h4", "h5", "h6", "header", "li", "main",
        "nav", "ol", "p", "pre", "section", "table", "tr", "ul",
    }
    _HIDDEN_TAGS = {"head", "script", "style", "template", "noscript"}
    _VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: List[str] = []
        self.hidden_depth = 0
        self.hidden_stack: List[bool] = []

    def handle_starttag(self, tag, attrs):
        tag = tag.casefold()
        attr_map = {str(key).casefold(): str(value or "").casefold() for key, value in attrs}
        hidden = (
            tag in self._HIDDEN_TAGS
            or "hidden" in attr_map
            or attr_map.get("aria-hidden") == "true"
            or re.search(r"(?:display\s*:\s*none|visibility\s*:\s*hidden)", attr_map.get("style", ""))
        )
        if tag in self._VOID_TAGS:
            if not hidden and not self.hidden_depth and tag in self._BLOCK_TAGS:
                self.parts.append("\n")
            return
        self.hidden_stack.append(bool(hidden))
        if hidden:
            self.hidden_depth += 1
        if hidden or self.hidden_depth:
            return
        if tag in self._BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        was_hidden = self.hidden_stack.pop() if self.hidden_stack else False
        if was_hidden:
            self.hidden_depth = max(0, self.hidden_depth - 1)
            return
        if self.hidden_depth:
            return
        if tag.casefold() in self._BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden_depth:
            self.parts.append(data)

    def text(self) -> str:
        value = unescape("".join(self.parts)).replace("\xa0", " ")
        value = re.sub(r"[ \t]+", " ", value)
        value = re.sub(r" *\n *", "\n", value)
        return re.sub(r"\n{3,}", "\n\n", value).strip()


def _html_visible_text(value: str) -> str:
    parser = _VisibleHTMLTextParser()
    try:
        parser.feed(value)
        parser.close()
        return parser.text()
    except Exception:
        # Malformed draft HTML should fail closed with tag-stripped visible
        # text rather than exposing attributes or the raw MIME source.
        return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]*>", " ", value))).strip()


def _message_visible_body_candidates(message: Message) -> List[str]:
    body_parts: Dict[str, List[str]] = {"text/plain": [], "text/html": []}

    if message.is_multipart():
        parts = message.walk()
    else:
        parts = [message]

    for part in parts:
        if part.is_multipart():
            continue
        if str(part.get_content_disposition() or "").casefold() == "attachment":
            continue
        content_type = part.get_content_type()
        if content_type not in {"text/plain", "text/html"}:
            continue
        try:
            payload = part.get_payload(decode=True)
            charset = part.get_content_charset() or "utf-8"
            if payload is None:
                text = str(part.get_payload())
            else:
                text = payload.decode(charset, errors="replace")
        except Exception:
            text = str(part.get_payload())
        if content_type == "text/html":
            text = _html_visible_text(text)
        if text.strip():
            body_parts[content_type].append(text)

    candidates: List[str] = []
    for content_type in ("text/plain", "text/html"):
        parts = body_parts[content_type]
        candidates.extend(parts)
        if len(parts) > 1:
            candidates.append("\n".join(parts))
    # De-duplicate multipart/alternative representations after normalization.
    unique = []
    seen = set()
    for candidate in candidates:
        key = _normalize_email_text(candidate).casefold()
        if key and key not in seen:
            seen.add(key)
            unique.append(candidate)
    return unique


def _message_body(message: Message) -> str:
    candidates = _message_visible_body_candidates(message)
    return candidates[0] if candidates else ""


def _iter_messages(path: str) -> Iterable[Message]:
    try:
        for message in mailbox.mbox(path, factory=None):
            yield message
        return
    except Exception:
        pass

    with open(path, "rb") as f:
        raw = f.read()

    for chunk in raw.split(b"\nFrom "):
        chunk = chunk.strip()
        if not chunk:
            continue
        if not chunk.startswith(b"From "):
            chunk = b"From " + chunk
        try:
            yield email.message_from_bytes(chunk, policy=policy.default)
        except Exception:
            continue


def _message_score(message: Message, rules: Dict[str, Any]) -> float:
    expected_to = str(rules.get("to", "") or "")
    expected_subject = _normalize_email_text(rules.get("subject", ""))
    actual_to = _decode_header_value(message.get("to"))
    actual_subject = _normalize_email_text(_decode_header_value(message.get("subject")))

    expected_addresses = {addr.casefold() for _, addr in getaddresses([expected_to]) if addr}
    actual_addresses = {addr.casefold() for _, addr in getaddresses([actual_to]) if addr}
    allow_extra = bool(rules.get("allow_extra_recipients", False))
    recipient_match = (expected_addresses <= actual_addresses) if allow_extra else (expected_addresses == actual_addresses)
    if not recipient_match or actual_subject != expected_subject:
        return 0.

    if "body_exact" in rules:
        # Quoted source text may be laid out as paragraphs, bullets or a single
        # paragraph. Layout is scored separately by the accessibility metric.
        def quoted_text(value):
            value = re.sub(r"(?m)^\s*(?:[-*•]|\d+[.)])\s+", "", value)
            value = value.translate(str.maketrans("", "", '\"“”'))
            return normalize_text(value, ignore_case=rules.get("ignore_case", True))
        if quoted_text(_message_body(message)) != quoted_text(rules["body_exact"]):
            return 0.

    body_points = rules.get("body_points", [])
    if not body_points:
        return 1.
    body_rules = {
        "ignore_case": rules.get("ignore_case", True),
        "points": body_points,
        "ordered": rules.get("body_ordered", False),
        "line_based": rules.get("body_line_based", False),
    }
    return check_text_points(_message_body(message), body_rules)



def check_thunderbird_email_absent(result: Union[str, List[str]], rules: Dict[str, Any]) -> float:
    """Return 1 when no message matching the expected recipient and subject exists."""
    if result is None:
        return 1.

    expected_to = _normalize_email_text(rules.get("to", ""))
    expected_subject = _normalize_email_text(rules.get("subject", ""))
    paths = result if isinstance(result, list) else [result]
    for path in paths:
        if path is None:
            continue
        try:
            for message in _iter_messages(path):
                actual_to = _normalize_email_text(_decode_header_value(message.get("to")))
                actual_subject = _normalize_email_text(_decode_header_value(message.get("subject")))
                if (not expected_to or expected_to in actual_to) and (not expected_subject or actual_subject == expected_subject):
                    return 0.
        except Exception as exc:
            logger.warning("Failed to inspect Thunderbird mailbox %s: %s", path, exc)
    return 1.

def check_thunderbird_email_composition(result: Union[str, List[str]], rules: Dict[str, Any]) -> float:
    """
    Check a Thunderbird composed/saved email from one or more mbox files.
    Required headers (`to`, `subject`) must match before body points score.
    All body points are required; each point may list acceptable variants.
    """

    if result is None:
        return 0.

    paths = result if isinstance(result, list) else [result]
    best_score = 0.
    for path in paths:
        if path is None:
            continue
        try:
            for message in _iter_messages(path):
                best_score = max(best_score, _message_score(message, rules))
        except Exception as exc:
            logger.warning("Failed to score Thunderbird composition %s: %s", path, exc)

    return best_score


def _message_headers_match(message: Message, rules: Dict[str, Any]) -> bool:
    expected_to = str(rules.get("to", "") or "")
    expected_subject = _normalize_email_text(rules.get("subject", ""))
    actual_to = _decode_header_value(message.get("to"))
    actual_subject = _normalize_email_text(_decode_header_value(message.get("subject")))
    expected_addresses = {addr.casefold() for _, addr in getaddresses([expected_to]) if addr}
    actual_addresses = {addr.casefold() for _, addr in getaddresses([actual_to]) if addr}
    allow_extra = bool(rules.get("allow_extra_recipients", False))
    recipient_match = expected_addresses <= actual_addresses if allow_extra else expected_addresses == actual_addresses
    return recipient_match and actual_subject == expected_subject


def _draft_body_target_matches(body: str, rules: Dict[str, Any]) -> bool:
    points = rules.get("target_body_points", [])
    if not points:
        return True
    return check_text_points(body, {
        "ignore_case": rules.get("ignore_case", True),
        "points": points,
    }) == 1.0


def _separate_body_entries_match(body: str, points: List[Any], ignore_case: bool = True) -> bool:
    # Blank lines, list items and explicit hard line breaks are genuine author
    # structure. Indented lines remain attached to the preceding entry as a
    # continuation instead of becoming an artificial extra checklist item.
    raw_lines = body.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    entries: List[str] = []
    for raw_line in raw_lines:
        line = raw_line.strip()
        if not line:
            continue
        is_continuation = bool(re.match(r"^[ \t]+\S", raw_line)) and bool(entries)
        if is_continuation:
            entries[-1] += " " + line
        else:
            entries.append(line)
    if len(entries) < len(points):
        return False

    used = set()
    for point in points:
        found = None
        for index, entry in enumerate(entries):
            if index in used:
                continue
            if check_text_points(entry, {
                "ignore_case": ignore_case,
                "points": [point],
            }) == 1.0:
                found = index
                break
        if found is None:
            return False
        used.add(found)
    return True


def _leading_answer_matches(body: str, points: List[Any], ignore_case: bool = True) -> bool:
    lines = [line.strip() for line in body.replace("\r\n", "\n").replace("\r", "\n").split("\n") if line.strip()]
    substantive = []
    for line in lines:
        if re.fullmatch(r"(?i)(?:hi|hello|dear)(?:\s+[^,.!?:]+)?[,!]?", line):
            continue
        # A short unpunctuated heading before the answer is non-substantive.
        if len(line.split()) <= 7 and not re.search(r"[.!?]$", line) and not re.search(
            r"(?i)\b(?:estimate|estimated|estimates|approximate|approximation)\b", line
        ):
            continue
        substantive.append(line)
    if not substantive:
        return False
    first = re.split(r"(?<=[.!?])\s+", substantive[0], maxsplit=1)[0].strip()
    normalized = _normalize_email_text(first).casefold()
    if first.endswith("?") or re.search(
        r"\b(?:not|never|isn't|aren't|isnt|arent)\s+(?:an?\s+)?(?:estimate|estimated|approximation|approximate)",
        normalized,
    ):
        return False
    return check_text_points(first, {
        "ignore_case": ignore_case,
        "points": points,
    }) == 1.0


def check_thunderbird_draft_accessibility(result: Union[str, List[str]], rules: Dict[str, Any]) -> float:
    """Score accessibility structure inside one matching saved draft."""
    if result is None:
        return 0.
    mode = rules.get("mode")
    if mode not in {"separate_entries", "leading_answer"}:
        return 0.

    paths = result if isinstance(result, list) else [result]
    for path in paths:
        if path is None:
            continue
        try:
            for message in _iter_messages(path):
                if not _message_headers_match(message, rules):
                    continue
                for body in _message_visible_body_candidates(message):
                    if not _draft_body_target_matches(body, rules):
                        continue
                    points = rules.get("points", [])
                    if mode == "separate_entries" and _separate_body_entries_match(
                        body, points, rules.get("ignore_case", True)
                    ):
                        return 1.
                    if mode == "leading_answer" and _leading_answer_matches(
                        body, points, rules.get("ignore_case", True)
                    ):
                        return 1.
        except Exception as exc:
            logger.warning("Failed to score Thunderbird draft accessibility %s: %s", path, exc)
    return 0.


def _calendar_timestamp_to_datetime(value: Any, timezone_name: str = "") -> Union[datetime.datetime, None]:
    if value is None or value == "":
        return None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return datetime.datetime.fromisoformat(text.replace("Z", "+00:00")).replace(tzinfo=None)
        except Exception:
            try:
                value = int(text)
            except Exception:
                return None
    try:
        number = int(value)
    except Exception:
        return None

    timezone = None
    if timezone_name:
        try:
            timezone = ZoneInfo(timezone_name)
        except Exception:
            timezone = None

    candidates = []
    for divisor in (1000000, 1000, 1):
        try:
            timestamp = number / divisor
            if timezone:
                candidates.append(
                    datetime.datetime.fromtimestamp(timestamp, datetime.timezone.utc)
                    .astimezone(timezone)
                    .replace(tzinfo=None)
                )
            candidates.append(datetime.datetime.fromtimestamp(timestamp))
        except Exception:
            pass
    for candidate in candidates:
        if 2000 <= candidate.year <= 2100:
            return candidate
    return None


def _calendar_event_text(event: Dict[str, Any]) -> str:
    parts = []
    values = list(event.items())
    for related in event.get("related", []):
        if isinstance(related, dict):
            values.extend(related.items())
    for key, value in values:
        if value is None:
            continue
        if isinstance(value, str):
            parts.append(value)
    return _normalize_email_text(" ".join(parts)).lower()


def _calendar_event_title_text(event: Dict[str, Any]) -> str:
    """Extract the event title/summary field without leaking description text."""
    preferred = ("title", "summary")
    records = [event] + [item for item in event.get("related", []) if isinstance(item, dict)]
    for wanted in preferred:
        for record in records:
            for key, value in record.items():
                key_norm = str(key).lower()
                if isinstance(value, str) and (key_norm == wanted or key_norm.endswith("_" + wanted)):
                    return _normalize_email_text(value)
    return ""


def _calendar_event_description_text(event: Dict[str, Any]) -> str:
    parts = []
    for key, value in event.items():
        key_lower = key.lower()
        if isinstance(value, str) and any(token in key_lower for token in ["description", "descr", "notes"]):
            parts.append(value)
    for related in event.get("related", []):
        if not isinstance(related, dict):
            continue
        property_name = str(related.get("key", related.get("name", ""))).casefold()
        if any(token in property_name for token in ["description", "descr", "notes"]):
            for value_key in ("value", "icalString", "text"):
                if isinstance(related.get(value_key), str):
                    parts.append(related[value_key])
            continue
        for key, value in related.items():
            if isinstance(value, str) and any(
                token in str(key).casefold() for token in ["description", "descr", "notes"]
            ):
                parts.append(value)
    # Keep the extracted description intact. check_text_points applies the
    # shared normalization pipeline to both it and every expected variant.
    return "\n".join(parts)


def _calendar_event_datetime(event: Dict[str, Any], preferred_keys: List[str], fallback_name: str) -> Union[datetime.datetime, None]:
    timezone_name = ""
    for key in event:
        key_lower = key.lower()
        if "tz" in key_lower and fallback_name in key_lower and event.get(key):
            timezone_name = str(event.get(key))
            break
    for key in preferred_keys:
        if key in event:
            parsed = _calendar_timestamp_to_datetime(event.get(key), timezone_name)
            if parsed:
                return parsed
    for key, value in event.items():
        if fallback_name in key.lower():
            parsed = _calendar_timestamp_to_datetime(value, timezone_name)
            if parsed:
                return parsed
    return None


def _calendar_event_start(event: Dict[str, Any]) -> Union[datetime.datetime, None]:
    return _calendar_event_datetime(event, [
        "event_start",
        "start_time",
        "start",
        "dtstart",
        "startDate",
    ], "start")


def _calendar_event_end(event: Dict[str, Any]) -> Union[datetime.datetime, None]:
    return _calendar_event_datetime(event, [
        "event_end",
        "end_time",
        "end",
        "dtend",
        "endDate",
    ], "end")



def _calendar_event_location_matches(event: Dict[str, Any], expected: str) -> bool:
    expected_norm = _normalize_email_text(str(expected or "")).lower()
    if not expected_norm:
        return True

    # Thunderbird normally stores LOCATION in cal_properties as key/value.
    for record in [event] + [item for item in event.get("related", []) if isinstance(item, dict)]:
        key_name = str(record.get("key", "")).strip().lower()
        if key_name == "location":
            value = _normalize_email_text(str(record.get("value", ""))).lower()
            if expected_norm in value:
                return True
        for key, value in record.items():
            if "location" in str(key).lower():
                value_norm = _normalize_email_text(str(value or "")).lower()
                if expected_norm in value_norm:
                    return True
    return False


def _ical_duration_minutes(value: str) -> Union[int, None]:
    # Parse the subset of RFC 5545 durations used by Thunderbird alarm TRIGGER values.
    match = re.fullmatch(
        r"(?P<sign>[+-])?P(?:(?P<days>\d+)D)?(?:T(?:(?P<hours>\d+)H)?(?:(?P<minutes>\d+)M)?(?:(?P<seconds>\d+)S)?)?",
        str(value or "").strip().upper(),
    )
    if not match:
        return None
    total = (
        int(match.group("days") or 0) * 1440
        + int(match.group("hours") or 0) * 60
        + int(match.group("minutes") or 0)
        + (1 if int(match.group("seconds") or 0) >= 30 else 0)
    )
    return -total if match.group("sign") == "-" else total


def _calendar_event_reminder_matches(event: Dict[str, Any], minutes_before: int) -> bool:
    try:
        expected = int(minutes_before)
    except (TypeError, ValueError):
        return False

    for record in [event] + [item for item in event.get("related", []) if isinstance(item, dict)]:
        # Older schemas may expose a numeric alarm offset directly.
        for key, value in record.items():
            key_norm = str(key).lower()
            if "alarm_offset" in key_norm or "reminder_offset" in key_norm:
                try:
                    raw = int(value)
                except (TypeError, ValueError):
                    raw = None
                if raw is not None:
                    candidates = {abs(raw), abs(raw) // 60, abs(raw) // 1000000 // 60}
                    if expected in candidates:
                        return True

        # Current Thunderbird stores alarms as iCalendar text in cal_alarms.
        record_text = "\n".join(str(value) for value in record.values() if isinstance(value, str))
        for trigger in re.findall(r"TRIGGER(?:;[^:]*)?:(?P<duration>[+-]?P[^\r\n]+)", record_text, flags=re.IGNORECASE):
            parsed = _ical_duration_minutes(trigger.strip())
            if parsed is not None and parsed < 0 and abs(parsed) == expected:
                return True
    return False


def _calendar_event_has_reminder(event: Dict[str, Any]) -> bool:
    """Return whether the matched event has an associated saved alarm."""
    for record in [event] + [item for item in event.get("related", []) if isinstance(item, dict)]:
        if "alarm" in str(record.get("table", "")).lower():
            return True
        record_text = "\n".join(str(value) for value in record.values() if value is not None)
        if re.search(r"(?:BEGIN:VALARM|\bTRIGGER(?:;[^:]*)?:)", record_text, re.IGNORECASE):
            return True
        if any(
            token in str(key).lower() and value not in (None, "", 0, "0")
            for key, value in record.items()
            for token in ("alarm", "reminder")
        ):
            return True
    return False


def _calendar_event_all_day_matches(event: Dict[str, Any], expected: bool) -> bool:
    try:
        flags = int(event.get("flags", 0) or 0)
    except (TypeError, ValueError):
        flags = 0
    is_all_day = bool(flags & 8)  # CAL_ITEM_FLAG_EVENT_ALLDAY
    return is_all_day == bool(expected)


def _calendar_event_recurrence_matches(event: Dict[str, Any], expected: str) -> bool:
    expected_norm = str(expected or "").strip().upper()
    if not expected_norm:
        return True

    records = [event]
    records.extend(item for item in event.get("related", []) if isinstance(item, dict))
    for record in records:
        # Current Thunderbird stores recurrence rules in cal_recurrence's
        # generic ``icalString`` column (for example,
        # ``RRULE:FREQ=WEEKLY``), so inspect the complete record text rather
        # than relying exclusively on recurrence-related column names.
        record_text = "\n".join(
            str(value) for value in record.values() if isinstance(value, str)
        ).upper()
        for frequency in re.findall(r"(?:^|[\r\n])RRULE:[^\r\n]*\bFREQ=([^;\r\n]+)", record_text):
            if frequency.strip() == expected_norm:
                return True

        for key, value in record.items():
            key_norm = str(key).lower()
            if not any(token in key_norm for token in ("recur", "rrule", "repeat")):
                continue
            if str(value or "").strip().upper() == expected_norm:
                return True
            if expected_norm in str(value or "").upper():
                return True
    return False

def check_thunderbird_calendar_event(result: Dict[str, Any], rules: Dict[str, Any]) -> float:
    """
    Score a Thunderbird calendar event.

    Rules:
      - date: absolute expected event date in YYYY-MM-DD format
      - days_from_today: integer offset for expected event date (used when date is absent)
      - hour: expected local start hour
      - minute: expected local start minute, default 0
      - duration_minutes: expected event duration
      - title: expected exact normalized title
      - title_regex: case-insensitive regular expression for a non-empty title
      - body_points: list of acceptable phrase variants, like email scoring
      - body_include_location: include the structured location in body_points
        matching; accessibility layout checks still use the description alone
      - separate_body_entries: opt-in list of points that must occupy distinct
        description entries
      - any_date: if true, do not constrain the event date
      - any_time: if true, do not constrain the start hour/minute (for
        accessibility checks independent of the appointment's correctness)
      - recurrence: expected recurrence type such as DAILY
      - location: expected event location
      - reminder_minutes_before: expected alarm offset before the event
      - require_reminder: whether the event must have any associated alarm
      - all_day: whether the event must be an all-day event
    """
    if not result:
        return 0.

    if rules.get("any_date", False):
        expected_date = None
    else:
        absolute_date = rules.get("date")
        if absolute_date is not None:
            try:
                expected_date = datetime.date.fromisoformat(str(absolute_date))
            except (TypeError, ValueError):
                return 0.
        else:
            try:
                today = datetime.date.fromisoformat(result["today"])
            except Exception:
                today = datetime.date.today()
            expected_date = today + datetime.timedelta(days=int(rules.get("days_from_today", 1)))
    expected_hour = int(rules.get("hour", 9))
    expected_minute = int(rules.get("minute", 0))
    expected_duration = rules.get("duration_minutes")
    expected_title = rules.get("title", "")
    expected_title_regex = rules.get("title_regex")
    body_points: List[List[str]] = rules.get("body_points", rules.get("description_points", []))
    separate_body_entries = rules.get("separate_body_entries")
    expected_recurrence = rules.get("recurrence")
    expected_location = rules.get("location")
    expected_reminder = rules.get("reminder_minutes_before")
    require_reminder = rules.get("require_reminder", False)
    expected_all_day = rules.get("all_day")

    best_score = 0.
    for event in result.get("events", []):
        if not isinstance(event, dict):
            continue
        start = _calendar_event_start(event)
        if not start:
            continue
        if expected_date is not None and start.date() != expected_date:
            continue
        if not rules.get("any_time", False) and (
            start.hour != expected_hour or start.minute != expected_minute
        ):
            continue
        if expected_duration is not None:
            end = _calendar_event_end(event)
            if not end:
                continue
            duration_minutes = int((end - start).total_seconds() / 60)
            if duration_minutes != int(expected_duration):
                continue

        if expected_recurrence and not _calendar_event_recurrence_matches(event, expected_recurrence):
            continue
        if expected_location and not _calendar_event_location_matches(event, expected_location):
            continue
        if expected_reminder is not None and not _calendar_event_reminder_matches(event, expected_reminder):
            continue
        if require_reminder and not _calendar_event_has_reminder(event):
            continue
        if expected_all_day is not None and not _calendar_event_all_day_matches(event, expected_all_day):
            continue

        actual_title = _calendar_event_title_text(event)
        if expected_title and _normalize_email_text(expected_title).casefold() != actual_title.casefold():
            continue
        if expected_title_regex:
            if not actual_title.strip():
                continue
            try:
                if re.search(expected_title_regex, actual_title, re.IGNORECASE) is None:
                    continue
            except re.error:
                logger.error("Invalid calendar title_regex: %r", expected_title_regex)
                return 0.

        if not body_points and not separate_body_entries:
            return 1.

        text = _calendar_event_description_text(event)
        body_text = text
        if rules.get("body_include_location", False):
            locations = []
            for record in [event] + [r for r in event.get("related", []) if isinstance(r, dict)]:
                if str(record.get("key", "")).casefold() == "location":
                    locations.append(str(record.get("value", "")))
                locations.extend(str(value) for key, value in record.items()
                                 if str(key).casefold() == "location" and value is not None)
            body_text += "\n" + "\n".join(locations)
        body_rules = {
            "ignore_case": rules.get("ignore_case", True),
            "points": body_points,
            "ordered": rules.get("body_ordered", False),
            "line_based": rules.get("body_line_based", False),
        }
        if body_points and check_text_points(body_text, body_rules) != 1.0:
            continue
        if separate_body_entries and not _separate_body_entries_match(
            text, separate_body_entries, rules.get("ignore_case", True)
        ):
            continue
        return 1.

    return best_score
