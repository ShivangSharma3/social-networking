"""Share a lazy storage client across requests."""

from collections.abc import Callable
from functools import lru_cache

from botocore.exceptions import BotoCoreError

from app.core.exceptions import ProcessingUnavailable
from app.storage import build_store
from app.storage.base import PictureStore


@lru_cache(maxsize=1)
def picture_store() -> PictureStore:
    try:
        return build_store()
    except (ValueError, OSError, BotoCoreError):
        raise ProcessingUnavailable() from None


def store_factory() -> Callable[[], PictureStore]:
    """Resolve credentials and storage only after the account check succeeds."""
    return picture_store
