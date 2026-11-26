"""Content hashing: a stable SHA-256 of a text, used to detect changed knowledge documents and chunks."""
import hashlib


def content_hash(text: str) -> str:
    """Return the hex SHA-256 of a text (UTF-8)."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
