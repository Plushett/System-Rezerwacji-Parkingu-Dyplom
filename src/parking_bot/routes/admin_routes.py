from datetime import date, datetime, time, timedelta

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse

from config.settings import PL_TZ
#from services.calendar_service import CalendarService
from services.reservation_service import ReservationService


router = APIRouter()


def _service(request: Request, reservation_service: ReservationService | None) -> ReservationService:
    if reservation_service is not None:
        return reservation_service
    return request.app.state.reservation_service


def create_admin_router(reservation_service: ReservationService | None = None) -> APIRouter:
    @router.get("/api/availability")
    async def availability(
        request: Request,
        user_id: str | None = Query(default=None),
        date_str: str | None = Query(alias="date", default=None),
        start_hour: str = Query(default="08"),
        end_hour: str = Query(default="16"),
    ):
        service = _service(request, reservation_service)
        if not user_id or not date_str:
            return JSONResponse({"error": "Brak user_id lub date"}, status_code=400)

        try:
            service._get_reservation_service(user_id) #get_calendar_service(user_id)
        except PermissionError:
            return JSONResponse({"error": "Brak autoryzacji"}, status_code=403)

        day = date.fromisoformat(date_str)
        free_spots = service.list_available_spots(
            user_id=user_id,
            date=day,
            time_start=time(int(start_hour)),
            time_end=time(int(end_hour)),
        )
        free_ids = {spot["id"] for spot in free_spots}
        spots_with_status = [
            {**spot, "occupied": spot["id"] not in free_ids}
            for spot in service.list_parking_spots()
        ]
        return JSONResponse(spots_with_status)

    @router.get("/api/spots")
    async def get_spots(request: Request):
        service = _service(request, reservation_service)
        config = service._load_parking_config()
        return JSONResponse(config.get("spots", []))

    @router.get("/api/events")
    async def get_events(
        request: Request,
        user_id: str | None = Query(default=None),
    ):
        service = _service(request, reservation_service)
        if not user_id:
            return JSONResponse({"error": "Brak user_id"}, status_code=400)

        reservations = service.get_admin_events(user_id)
        for reservation in reservations:
            reservation.pop("raw_datetime", None)
        return JSONResponse(reservations)

    @router.post("/api/book")
    async def book(request: Request, user_id: str | None = Query(default=None)):
        service = _service(request, reservation_service)
        if not user_id:
            return JSONResponse({"error": "Brak user_id"}, status_code=400)

        data = await request.json()
        if not data:
            return JSONResponse({"error": "Brak danych"}, status_code=400)

        employee_name = data.get("employee_name")
        spot_id = data.get("spot_id")
        start_time = data.get("start_time")
        end_time = data.get("end_time")
        if not all([employee_name, spot_id, start_time]):
            return JSONResponse({"error": "Brakuje wymaganych pól"}, status_code=400)

        if not end_time:
            start_dt = datetime.fromisoformat(start_time)
            end_time = (start_dt + timedelta(hours=8)).isoformat()

        if not start_time.endswith("+00:00") and "+" not in start_time[10:]:
            start_time = datetime.fromisoformat(start_time).replace(tzinfo=PL_TZ)
        if not end_time.endswith("+00:00") and "+" not in end_time[10:]:
            end_time = datetime.fromisoformat(end_time).replace(tzinfo=PL_TZ)

        try:
            event = service.create_reservation(
                user_id=user_id,
                start=start_time,
                end=end_time,
                attendees=(employee_name, "empty_test@test.com"),
                spot=spot_id,
                source="Reception",
            )
            return JSONResponse({"status": "ok", "event_id": event.get("id")})
        except Exception as error:
            return JSONResponse({"error": str(error)}, status_code=500)

    @router.delete("/api/delete/{event_id}")
    async def delete_event(
        request: Request,
        event_id: str,
        user_id: str | None = Query(default=None),
    ):
        service = _service(request, reservation_service)
        if not user_id:
            return JSONResponse({"error": "Brak user_id"}, status_code=400)

        success = service.cancel_reservation(user_id=user_id, event_id=event_id)
        if success:
            return JSONResponse({"status": "ok"})
        return JSONResponse({"error": "Nie udało się usunąć"}, status_code=500)

    return router