import logging
import warnings

# pydcs' generierte Waffendaten erzeugen unter Python 3.12+ harmlose SyntaxWarnings.
warnings.filterwarnings("ignore", category=SyntaxWarning, module=r"dcs\..*")


class _QuietLiveries(logging.Filter):
    """pydcs meldet jede kaputte Lackierungsdatei mit vollem Traceback; das verstopft nur das Log."""

    def filter(self, record: logging.LogRecord) -> bool:
        return "livery" not in str(record.msg).lower()


logging.getLogger().addFilter(_QuietLiveries())

from .server import main  # noqa: E402

__all__ = ["main"]
