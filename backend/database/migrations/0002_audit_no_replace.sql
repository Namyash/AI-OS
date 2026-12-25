-- 0002_audit_no_replace: close a way around the append-only audit log.
-- INSERT OR REPLACE deletes the row it conflicts with, and SQLite runs no delete trigger for that deletion unless the
-- connection has PRAGMA recursive_triggers on. migrate.connect sets it, but the audit log must not depend on who connects.
CREATE TRIGGER security_events_no_replace BEFORE INSERT ON security_events
WHEN EXISTS (SELECT 1 FROM security_events WHERE id = new.id OR event_hash = new.event_hash)
BEGIN
    SELECT RAISE(ABORT, 'security_events is append-only');
END;

-- In the trigger above, a row whose id SQLite is about to choose has new.id = -1. A stored row with that id would make
-- every later event look like a replacement and block the log, so ids start at 1.
CREATE TRIGGER security_events_id_positive AFTER INSERT ON security_events WHEN new.id < 1
BEGIN
    SELECT RAISE(ABORT, 'security_events ids start at 1');
END;
