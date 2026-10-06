import logging


class OccupiedSpotException(Exception):
    def __init__(self, logger: logging.Logger, spot_id: str, start: str, end: str):
        self.spot_id = spot_id
        self.start = start
        self.end = end
        super().__init__(f"Spot {spot_id} is already occupied between {start} and {end}")
        if logger:
            logger.error(
                "[PARKING] event=SPOT_OCCUPIED | spot_id=%s | start=%s | end=%s | reason=race_condition",
                spot_id,
                start,
                end,
            )