"""Locate the immutable training backgrounds for the three retained models."""
import hashlib
from pathlib import Path, PureWindowsPath

from .saved_shap import BackgroundReference
from .saved_shap_binding import strict_json


BACKGROUND_INVENTORY_SHA256 = 'd5e34ffa5ac1ca14b93f311816212423bae08cd382c9c93d4d65f8a87fb49e32'
BACKGROUND_DIRECTORY = '.fr24-26-real-acceptance-preparation-20261031-01'
BACKGROUND_KEYS = frozenset(('wdl-B', 'ou-B', 'goals-B'))
ORIGINAL_DEVELOPMENT_ROOT = PureWindowsPath(
    r'C:\Users\Admin\Documents\ChatGPT\fyp-fr4-favourites-dev-20261016-01'
)


def background_references(development_root):
    """Relocate pinned paths into this copy of the development tree."""
    root = Path(development_root).resolve()
    preparation = root / BACKGROUND_DIRECTORY
    raw = (preparation / 'backgrounds/inventory.json').read_bytes()
    if hashlib.sha256(raw).hexdigest() != BACKGROUND_INVENTORY_SHA256:
        raise ValueError('CLOUD_BACKGROUND_INVENTORY_CHANGED')
    references = {}
    selected = set()
    for entry in strict_json(raw)['composition_entries']:
        if entry['key'] not in BACKGROUND_KEYS:
            continue
        values = dict(entry['BackgroundReference'])
        for field in ('path', 'operands_path', 'roster_path'):
            relative = PureWindowsPath(values[field]).relative_to(ORIGINAL_DEVELOPMENT_ROOT)
            path = root.joinpath(*relative.parts).resolve()
            if not path.is_relative_to(preparation.resolve()):
                raise ValueError('CLOUD_BACKGROUND_PATH_INVALID')
            values[field] = path
        references[(entry['task'], entry['version_content_sha256'])] = BackgroundReference(**values)
        selected.add(entry['key'])
    if selected != BACKGROUND_KEYS or len(references) != 3:
        raise ValueError('CLOUD_BACKGROUND_SCOPE_INVALID')
    return references
