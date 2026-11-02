ALTER TABLE public.reservations
    DROP CONSTRAINT IF EXISTS reservations_no_user_overlap;

ALTER TABLE public.reservations
    ADD CONSTRAINT reservations_no_user_overlap
    EXCLUDE USING gist (
        (COALESCE(NULLIF(lower(user_email), ''), user_id)) WITH =,
        tstzrange(start_time::timestamptz, end_time::timestamptz, '[)') WITH &&
    )
    WHERE (
        status = 'active'
        AND user_id IS NOT NULL
        AND is_guest IS NOT TRUE
    );
