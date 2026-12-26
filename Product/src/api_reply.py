import json

_ERROR = "invalid API reply"
_MAX_CHARS = 4000


def _fail():
    raise ValueError(_ERROR) from None


def _bad_constant(_value):
    raise ValueError(_ERROR)


def _is_nonneg_int(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _reject_error(obj):
    if "error" in obj and obj["error"] is not None:
        _fail()
    if obj.get("object") == "error":
        _fail()


def _identity(obj):
    ident = obj.get("id")
    model = obj.get("model")
    if not isinstance(ident, str) or not ident.strip():
        _fail()
    if not isinstance(model, str) or not model.strip():
        _fail()
    return ident, model


def _loads(text):
    try:
        return json.loads(text, parse_constant=_bad_constant)
    except Exception:
        _fail()


def _extract_usage(value):
    if value is None:
        return {}, None
    if not isinstance(value, dict):
        _fail()
    result = {}
    for key, source in (
        ("input", "prompt_tokens"),
        ("output", "completion_tokens"),
        ("tokens", "total_tokens"),
    ):
        number = value.get(source)
        if _is_nonneg_int(number):
            result[key] = number
    cost = value.get("cost_micros")
    actual = cost if _is_nonneg_int(cost) else None
    return result, actual


def _has_tool_signal(obj):
    return bool(obj.get("tool_calls") or obj.get("function_call"))


def _parse_json(text):
    obj = _loads(text)
    if not isinstance(obj, dict):
        _fail()
    _reject_error(obj)
    ident, model = _identity(obj)
    choices = obj.get("choices")
    if not isinstance(choices, list) or len(choices) != 1:
        _fail()
    choice = choices[0]
    if not isinstance(choice, dict):
        _fail()
    index = choice.get("index")
    if not isinstance(index, int) or isinstance(index, bool) or index != 0:
        _fail()
    if choice.get("finish_reason") != "stop":
        _fail()
    message = choice.get("message")
    if not isinstance(message, dict):
        _fail()
    if _has_tool_signal(message):
        _fail()
    role = message.get("role")
    if role is not None and role != "assistant":
        _fail()
    if message.get("refusal"):
        _fail()
    content = message.get("content")
    if not isinstance(content, str):
        _fail()
    if not content.strip() or len(content) > _MAX_CHARS:
        _fail()
    usage, actual = _extract_usage(obj.get("usage"))
    return {
        "output": content,
        "model": model,
        "receipt": ident,
        "usage": usage,
        "actual": actual,
    }


def _parse_stream(text):
    ident = None
    model = None
    parts = []
    finish_seen = False
    usage = {}
    actual = None
    usage_seen = False
    locked = False
    done_seen = False
    chunks = 0

    def handle(payload):
        nonlocal ident, model, finish_seen, usage, actual
        nonlocal usage_seen, locked, done_seen, chunks
        if payload.strip() == "[DONE]":
            if done_seen:
                _fail()
            done_seen = True
            return
        if done_seen:
            _fail()
        obj = _loads(payload)
        if not isinstance(obj, dict):
            _fail()
        _reject_error(obj)
        chunk_id, chunk_model = _identity(obj)
        if ident is None:
            ident = chunk_id
            model = chunk_model
        elif chunk_id != ident or chunk_model != model:
            _fail()
        if locked:
            _fail()
        chunks += 1
        choices = obj.get("choices")
        if not isinstance(choices, list) or len(choices) > 1:
            _fail()
        if len(choices) == 0:
            if not finish_seen or usage_seen:
                _fail()
            raw_usage = obj.get("usage")
            if not isinstance(raw_usage, dict):
                _fail()
            usage, actual = _extract_usage(raw_usage)
            usage_seen = True
            locked = True
            return
        choice = choices[0]
        if not isinstance(choice, dict):
            _fail()
        index = choice.get("index")
        if not isinstance(index, int) or isinstance(index, bool) or index != 0:
            _fail()
        if finish_seen:
            _fail()
        delta = choice.get("delta")
        if not isinstance(delta, dict):
            _fail()
        if _has_tool_signal(delta):
            _fail()
        role = delta.get("role")
        if role is not None and role != "assistant":
            _fail()
        if delta.get("refusal"):
            _fail()
        content = delta.get("content")
        if content is not None:
            if not isinstance(content, str):
                _fail()
            parts.append(content)
        finish_reason = choice.get("finish_reason")
        if finish_reason is not None:
            if finish_reason != "stop":
                _fail()
            finish_seen = True
        raw_usage = obj.get("usage")
        if raw_usage is not None:
            if not isinstance(raw_usage, dict) or not finish_seen or usage_seen:
                _fail()
            usage, actual = _extract_usage(raw_usage)
            usage_seen = True
            locked = True

    data_lines = []
    for line in text.splitlines():
        if line == "":
            if data_lines:
                handle("\n".join(data_lines))
                data_lines = []
            continue
        if line.startswith(":"):
            continue
        field, sep, value = line.partition(":")
        if sep and value.startswith(" "):
            value = value[1:]
        if field == "data":
            data_lines.append(value)
    if data_lines:
        handle("\n".join(data_lines))

    if not done_seen or not finish_seen or chunks == 0 or ident is None or model is None:
        _fail()
    output = "".join(parts)
    if not output.strip() or len(output) > _MAX_CHARS:
        _fail()
    return {
        "output": output,
        "model": model,
        "receipt": ident,
        "usage": usage,
        "actual": actual,
    }


def parse_reply(raw: bytes, stream: bool) -> dict:
    try:
        if not isinstance(raw, bytes) or not isinstance(stream, bool):
            _fail()
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            _fail()
        if stream:
            return _parse_stream(text)
        return _parse_json(text)
    except Exception:
        raise ValueError(_ERROR) from None
