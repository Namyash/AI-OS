-- 0004_message_state: an answer can be stopped by the person, or break off. What was written until then stays, and says so.
ALTER TABLE messages ADD COLUMN state TEXT NOT NULL DEFAULT 'complete' CHECK (state IN ('complete', 'stopped', 'failed'));
