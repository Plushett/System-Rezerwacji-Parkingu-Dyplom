ALTER TABLE public.reservations
    ADD COLUMN confirmation_email_requested boolean NOT NULL DEFAULT false,
    ADD COLUMN confirmation_email_sent boolean NOT NULL DEFAULT false;

NOTIFY pgrst, 'reload schema';
