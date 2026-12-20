"""Source adapters for B2 ingestion (metadata + subtitle fast path).

The adapters are pure/offline: callers may pass a pre-fetched metadata dict
(``info.json`` shape) and the adapter normalizes it into a deterministic
``SourceDescriptor``. No network request is made here.
"""

from .adapters import (
    BilibiliAdapter,
    GenericUrlAdapter,
    LocalFileAdapter,
    SourceAdapter,
    SourceAdapterRegistry,
    YouTubeAdapter,
    default_registry,
    resolve_source,
)
from .models import SourceDescriptor, SubtitleTrack
from .service import resolve_and_store_source, store_source_descriptor

__all__ = [
    "BilibiliAdapter",
    "GenericUrlAdapter",
    "LocalFileAdapter",
    "SourceAdapter",
    "SourceAdapterRegistry",
    "SourceDescriptor",
    "SubtitleTrack",
    "YouTubeAdapter",
    "default_registry",
    "resolve_and_store_source",
    "resolve_source",
    "store_source_descriptor",
]