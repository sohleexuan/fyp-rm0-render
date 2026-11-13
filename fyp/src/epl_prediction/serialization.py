"""Deterministic full-precision JSON; digests identify content, not authenticity."""
from dataclasses import fields, is_dataclass
from datetime import date, datetime
import hashlib
import json
import math

from .contracts import FeatureError, instant
from .errors import PredictionError


def to_primitive(value):
    if value is None or type(value) in (str, bool, int):
        return value
    if type(value) is float and math.isfinite(value):
        return value
    if type(value) is datetime:
        try:
            return instant(value).isoformat()
        except FeatureError:
            raise PredictionError('SERIALIZATION_ERROR') from None
    if type(value) is date:
        return value.isoformat()
    if is_dataclass(value) and not isinstance(value, type):
        return {field.name: to_primitive(getattr(value, field.name)) for field in fields(value)}
    if type(value) in (tuple, list):
        return [to_primitive(item) for item in value]
    if type(value) is dict and all(type(key) is str for key in value):
        return {key: to_primitive(item) for key, item in value.items()}
    raise PredictionError('SERIALIZATION_ERROR')


def to_json(value):
    """Return text only, without files, display rounding, or persistent IDs."""
    try:
        return json.dumps(to_primitive(value), allow_nan=False, ensure_ascii=False,
                          sort_keys=True, separators=(',', ':'))
    except (TypeError, ValueError, RecursionError):
        raise PredictionError('SERIALIZATION_ERROR') from None


def content_sha256(value):
    return hashlib.sha256(to_json(value).encode('utf-8')).hexdigest()
