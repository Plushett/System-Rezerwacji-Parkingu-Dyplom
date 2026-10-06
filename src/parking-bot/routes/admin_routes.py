from datetime import date, datetime, time, timedelta

from config.settings import PL_TZ, TEMPLATE_PATH
from flask import Blueprint, redirect, render_template, request, url_for, jsonify
from services.calendar_service import CalendarService

admin_bp = Blueprint("admin", __name__)


def create_admin_blueprint(calendar_service: CalendarService):
    @admin_bp.route('/api/availability')
    def availability():
        user_id = request.args.get('user_id')
        date_str = request.args.get('date')  # format YYYY-MM-DD
        start_hour = request.args.get('start_hour', '08')
        end_hour = request.args.get('end_hour', '16')

        if not user_id or not date_str:
            return jsonify({'error': 'Brak user_id lub date'}), 400

        try:
            calendar_service._get_calendar_service(user_id)
        except PermissionError:
            return jsonify({'error': 'Brak autoryzacji'}), 403

        day = date.fromisoformat(date_str)
        time_start = time(int(start_hour))
        time_end = time(int(end_hour))

        free_spots = calendar_service.list_available_spots(
            user_id=user_id,
            date=day,
            time_start=time_start,
            time_end=time_end,
        )
        free_ids = {spot["id"] for spot in free_spots}

        all_spots = calendar_service.list_parking_spots()
        spots_with_status = [
            {**spot, "occupied": spot["id"] not in free_ids}
            for spot in all_spots
        ]
        return jsonify(spots_with_status)

    @admin_bp.route('/api/spots')
    def get_spots():
        config = calendar_service._load_parking_config()
        return jsonify(config.get('spots', []))

    @admin_bp.route('/api/events')
    def get_events():
        user_id = request.args.get('user_id')
        if not user_id:
            return jsonify({'error': 'Brak user_id'}), 400

        reservations = calendar_service.get_admin_events(user_id)
        for r in reservations:
            r.pop('raw_datetime', None)  # nie jest JSON-serializable
        return jsonify(reservations)

    @admin_bp.route('/api/book', methods=['POST'])
    def book():
        user_id = request.args.get('user_id')
        if not user_id:
            return jsonify({'error': 'Brak user_id'}), 400

        data = request.get_json()
        if not data:
            return jsonify({'error': 'Brak danych'}), 400

        employee_name = data.get('employee_name')
        spot_id       = data.get('spot_id')
        start_time    = data.get('start_time')
        end_time      = data.get('end_time')

        if not all([employee_name, spot_id, start_time]):
            return jsonify({'error': 'Brakuje wymaganych pól'}), 400

        if not end_time:
            start_dt = datetime.fromisoformat(start_time)
            end_time = (start_dt + timedelta(hours=8)).isoformat()

        # Dodaj strefę czasową jeśli brak
        if not start_time.endswith('+00:00') and '+' not in start_time[10:]:
            start_time = datetime.fromisoformat(start_time).replace(tzinfo=PL_TZ)
        if not end_time.endswith('+00:00') and '+' not in end_time[10:]:
            end_time = datetime.fromisoformat(end_time).replace(tzinfo=PL_TZ)

        service = calendar_service._get_calendar_service(user_id)
        if not service:
            return jsonify({'error': f'Użytkownik {user_id} nie ma tokenu'}), 403
        
        print(start_time, end_time, user_id, employee_name, spot_id)

        try:
            event = calendar_service.create_reservation(
                user_id=user_id,
                start=start_time,
                end=end_time,
                attendees=(employee_name, "empty_test@test.com"),
                spot = spot_id,
                source="Reception"
            )
            return jsonify({'status': 'ok', 'event_id': event.get('id')})
        except Exception as e:
            return jsonify({'error': str(e)}), 500

    @admin_bp.route('/api/delete/<event_id>', methods=['DELETE'])
    def delete_event(event_id):
        user_id = request.args.get('user_id')
        if not user_id:
            return jsonify({'error': 'Brak user_id'}), 400

        success = calendar_service.cancel_reservation(
            user_id=user_id,
            event_id=event_id
        )
        if success:
            return jsonify({'status': 'ok'})
        return jsonify({'error': 'Nie udało się usunąć'}), 500

    return admin_bp