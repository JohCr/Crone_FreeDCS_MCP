import logging
import warnings

# pydcs' generated weapon data triggers harmless SyntaxWarnings on Python 3.12+.
warnings.filterwarnings("ignore", category=SyntaxWarning, module=r"dcs\..*")


class _QuietLiveries(logging.Filter):
    """pydcs logs every broken livery file with a full traceback; that only clutters the log."""

    def filter(self, record: logging.LogRecord) -> bool:
        return "livery" not in str(record.msg).lower()


logging.getLogger().addFilter(_QuietLiveries())

from .server import main  # noqa: E402

__all__ = ["main"]
