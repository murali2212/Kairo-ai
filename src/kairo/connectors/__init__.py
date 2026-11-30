"""Data source connectors for Deep Research."""

from kairo.connectors._stubs import (
    Attachment,
    BaseConnector,
    Document,
    SyncStatus,
)
from kairo.connectors.store import KnowledgeStore

__all__ = ["Attachment", "BaseConnector", "Document", "KnowledgeStore", "SyncStatus"]

# Auto-register built-in connectors
import kairo.connectors.obsidian  # noqa: F401

try:
    import kairo.connectors.gmail  # noqa: F401
except ImportError:
    pass

try:
    import kairo.connectors.gmail_imap  # noqa: F401
except ImportError:
    pass

try:
    import kairo.connectors.gdrive  # noqa: F401
except ImportError:
    pass  # httpx may not be installed

try:
    import kairo.connectors.notion  # noqa: F401
except ImportError:
    pass

try:
    import kairo.connectors.granola  # noqa: F401
except ImportError:
    pass

try:
    import kairo.connectors.gcontacts  # noqa: F401
except ImportError:
    pass

try:
    import kairo.connectors.imessage  # noqa: F401
except ImportError:
    pass

try:
    import kairo.connectors.apple_notes  # noqa: F401
except ImportError:
    pass

try:
    import kairo.connectors.apple_music  # noqa: F401
except ImportError:
    pass

try:
    import kairo.connectors.apple_contacts  # noqa: F401
except ImportError:
    pass

try:
    import kairo.connectors.apple_calendar  # noqa: F401
except ImportError:
    pass

try:
    import kairo.connectors.slack_connector  # noqa: F401
except ImportError:
    pass

try:
    import kairo.connectors.outlook  # noqa: F401
except ImportError:
    pass

try:
    import kairo.connectors.imap  # noqa: F401
except ImportError:
    pass

try:
    import kairo.connectors.gcalendar  # noqa: F401
except ImportError:
    pass

try:
    import kairo.connectors.dropbox  # noqa: F401
except ImportError:
    pass  # httpx may not be installed

try:
    import kairo.connectors.whatsapp  # noqa: F401
except ImportError:
    pass

try:
    import kairo.connectors.oura  # noqa: F401
except ImportError:
    pass

try:
    import kairo.connectors.apple_health  # noqa: F401
except ImportError:
    pass

try:
    import kairo.connectors.strava  # noqa: F401
except ImportError:
    pass

try:
    import kairo.connectors.spotify  # noqa: F401
except ImportError:
    pass

try:
    import kairo.connectors.google_tasks  # noqa: F401
except ImportError:
    pass

try:
    import kairo.connectors.weather  # noqa: F401
except ImportError:
    pass

try:
    import kairo.connectors.github_notifications  # noqa: F401
except ImportError:
    pass

try:
    import kairo.connectors.hackernews  # noqa: F401
except ImportError:
    pass

try:
    import kairo.connectors.news_rss  # noqa: F401
except ImportError:
    pass
