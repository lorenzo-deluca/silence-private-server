import logging

from helpers.logger import setup_logger


def test_console_follows_configured_log_level():
    logger = setup_logger({"LogToFile": False, "LogLevel": logging.WARNING, "Timezone": "UTC"})
    try:
        console = [h for h in logger.handlers if type(h) is logging.StreamHandler]
        assert console[-1].level == logging.WARNING
    finally:
        logger.handlers.clear()
