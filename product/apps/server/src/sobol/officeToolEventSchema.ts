// All three unique keys can cause SQLite REPLACE to evict an older event.
// Protect rows emitted before this migration even when recursive_triggers is off.
const collides = `
  EXISTS (SELECT 1 FROM orchestration_events e WHERE e.event_id=NEW.event_id AND e.aggregate_kind='sobol-managed-tool')
  OR EXISTS (SELECT 1 FROM orchestration_events e WHERE e.sequence=NEW.sequence AND e.aggregate_kind='sobol-managed-tool')
  OR (NEW.aggregate_kind='sobol-managed-tool' AND EXISTS (SELECT 1 FROM orchestration_events e
    WHERE e.aggregate_kind=NEW.aggregate_kind AND e.stream_id=NEW.stream_id AND e.stream_version=NEW.stream_version))`;
export const officeToolEventSchema = [
  `CREATE TRIGGER sobol_tool_event_no_delete BEFORE DELETE ON orchestration_events
   WHEN OLD.aggregate_kind='sobol-managed-tool' BEGIN SELECT RAISE(ABORT,'immutable managed tool receipt'); END`,
  `CREATE TRIGGER sobol_tool_event_no_replace BEFORE INSERT ON orchestration_events
   WHEN ${collides} BEGIN SELECT RAISE(ABORT,'immutable managed tool receipt'); END`,
  `CREATE TRIGGER sobol_tool_event_no_update BEFORE UPDATE ON orchestration_events
   WHEN OLD.aggregate_kind='sobol-managed-tool' OR NEW.aggregate_kind='sobol-managed-tool' OR ${collides}
   BEGIN SELECT RAISE(ABORT,'immutable managed tool receipt'); END`,
] as const;
