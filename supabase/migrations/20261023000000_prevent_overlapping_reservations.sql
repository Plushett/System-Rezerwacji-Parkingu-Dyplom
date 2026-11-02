CREATE EXTENSION IF NOT EXISTS btree_gist;

ALTER TABLE public.reservations
    ADD CONSTRAINT reservations_no_user_overlap
    EXCLUDE USING gist (
        (COALESCE(NULLIF(lower(user_email), ''), user_id)) WITH =,
        tstzrange(start_time::timestamptz, end_time::timestamptz, '[)') WITH &&
    )
    WHERE (status = 'active' AND user_id IS NOT NULL);

ALTER TABLE public.reservations
    ADD CONSTRAINT reservations_no_spot_overlap
    EXCLUDE USING gist (
        spot_id WITH =,
        tstzrange(start_time::timestamptz, end_time::timestamptz, '[)') WITH &&
    )
    WHERE (status = 'active' AND spot_id IS NOT NULL);
