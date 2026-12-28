import logging
from logging.handlers import RotatingFileHandler
from backend.config import settings

MAX_BYTES = 5 * 1024 * 1024  # 5 MB per file
BACKUP_COUNT = 5

LOG_FORMAT = "%(asctime)s | %(levelname)s | %(name)s | %(message)s"

_initialized = False


def _make_logger(name: str, filename: str, level: int = logging.INFO) -> logging.Logger:
    logger = logging.getLogger(name)
    logger.setLevel(level)
    logger.propagate = False
    if logger.handlers:
        return logger

    log_path = settings.resolved_log_dir / filename
    handler = RotatingFileHandler(
        str(log_path),
        maxBytes=MAX_BYTES,
        backupCount=BACKUP_COUNT,
        encoding="utf-8",
    )
    handler.setFormatter(logging.Formatter(LOG_FORMAT))
    logger.addHandler(handler)
    return logger


def setup_logging() -> None:
    global _initialized
    if _initialized:
        return

    logging.basicConfig(level=logging.INFO, format=LOG_FORMAT)
    _make_logger("gridbot.orders", "orders.log")
    _make_logger("gridbot.fills", "fills.log")
    _make_logger("gridbot.errors", "errors.log", level=logging.WARNING)
    _make_logger("gridbot.pnl", "pnl.log")
    _make_logger("gridbot.connection", "connection.log")
    _initialized = True


orders_log = logging.getLogger("gridbot.orders")
fills_log = logging.getLogger("gridbot.fills")
errors_log = logging.getLogger("gridbot.errors")
pnl_log = logging.getLogger("gridbot.pnl")
conn_log = logging.getLogger("gridbot.connection")
