import logging


class SpotNotFoundException(Exception):
    def __init__(self, user_id: str, logger: logging.Logger):
        super().__init__(f"No available parking spot found for user {user_id}")
        if logger:
            logger.error(
                "[PARKING] event=NO_SPOT_AVAILABLE | user_id=%s | reason=all_spots_occupied",
                user_id,
            )