"""Model settings (config/rotation_model.json) and the model registry entry they form."""
from functools import lru_cache
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CONFIG = ROOT / "config" / "rotation_model.json"


def _clean(value):
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items() if not k.startswith("_")}
    return value


@lru_cache(maxsize=1)
def model():
    """The model settings, without the explanatory `_note` keys. Cached: restart to change the model."""
    return _clean(json.loads(CONFIG.read_text(encoding="utf-8")))


def fingerprint(settings=None):
    """A short hash of the exact settings: two snapshots with different settings never share one."""
    text = json.dumps(settings or model(), sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def version(settings=None):
    """Model name + a hash of the settings and of the price kernel's version: returns computed under another
    kernel are another model, so a snapshot made before it is never served as current."""
    from market_pulse.price_kernel import VERSION as PRICES
    settings = settings or model()
    return f"{settings['model_version']}+{fingerprint({**settings, '_price_kernel': PRICES})}"
