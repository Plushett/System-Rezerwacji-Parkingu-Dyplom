ALTER TABLE public.reservations
    ADD COLUMN reminder_status text NOT NULL DEFAULT 'pending'
        CHECK (reminder_status IN ('pending', 'sending', 'sent', 'skipped')),
    ADD COLUMN reminder_claimed_at timestamptz,
    ADD COLUMN reminder_sent_at timestamptz;

CREATE INDEX reservations_pending_reminders_idx
    ON public.reservations (start_time)
    WHERE status = 'active' AND reminder_status = 'pending';
