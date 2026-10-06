import logging
import os
from pathlib import Path


def configure_logging(log_path: str, level=logging.DEBUG, logger_name="manual_logger"):
    """
    Logging configuration function that sets up a logger to write logs to a specified file with a given logging level.
    """
    if not os.path.exists(log_path):
        os.makedirs(os.path.dirname(log_path), exist_ok=True)
        with open(log_path, "w"):
            pass  # Create the file if it doesn't exist
    logger = logging.getLogger(logger_name)
    logger.setLevel(level)
    handler = logging.FileHandler(Path(log_path))
    formatter = logging.Formatter("%(asctime)s - %(levelname)s - %(message)s")
    handler.setFormatter(formatter)
    logger.handlers.clear()  # Usuwa stare handlery, by nie dublować logów
    logger.addHandler(handler)
    logger.propagate = False
    return logger