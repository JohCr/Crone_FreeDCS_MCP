import warnings

# pydcs' generierte Waffendaten erzeugen unter Python 3.12+ harmlose SyntaxWarnings.
warnings.filterwarnings("ignore", category=SyntaxWarning, module=r"dcs\..*")

from .server import main  # noqa: E402

__all__ = ["main"]
