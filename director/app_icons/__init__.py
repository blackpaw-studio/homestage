"""App icons for the Now Playing card: an upload per app, else an iTunes lookup, else none.

Icons are keyed by bundle id. A bundle id names files on disk, so only ids matching
BUNDLE_ID are ever turned into a path or a request.
"""

from __future__ import annotations

import re

# Apple's bundle ids are letters, digits, hyphens and dots, at most 155 characters; MRP app ids
# can carry underscores too. A leading alphanumeric rules out "", "." and "..".
BUNDLE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,154}$")


# An HA media player without a bundle id is keyed `ha.<object_id>`: its icon is an upload or none.
HA_PLAYER_PREFIX = "ha."


def valid_bundle_id(bundle_id: object) -> bool:
    return isinstance(bundle_id, str) and BUNDLE_ID.fullmatch(bundle_id) is not None


def upload_only(bundle_id: str) -> bool:
    """A synthetic HA player key: never looked up on iTunes."""
    return bundle_id.startswith(HA_PLAYER_PREFIX)
