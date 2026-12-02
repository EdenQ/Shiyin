CREATE INDEX speaker_tags_meeting ON speaker_tags(meeting_id);
CREATE TABLE ma_meeting_edit_retranscribe (
  meeting_id    INTEGER PRIMARY KEY REFERENCES meeting_edits(meeting_id) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED,
  snapshot_json TEXT NOT NULL
);
CREATE TABLE ma_meeting_edit_tags (
  meeting_id INTEGER PRIMARY KEY REFERENCES meeting_edits(meeting_id) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED,
  tags_json  TEXT NOT NULL
);
CREATE TABLE ma_retranscribe_pending (
  meeting_id  INTEGER PRIMARY KEY REFERENCES meetings(id) ON DELETE CASCADE,
  fingerprint TEXT NOT NULL,
  payload     TEXT NOT NULL,
  created_at  TEXT NOT NULL
);
CREATE TABLE ma_retranscribe_suggestion (
  meeting_id  INTEGER NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
  speaker_idx INTEGER NOT NULL,
  name        TEXT NOT NULL,
  fingerprint TEXT NOT NULL,
  created_at  TEXT NOT NULL, speaker_hash TEXT,
  PRIMARY KEY (meeting_id, speaker_idx)
);
CREATE TABLE ma_voiceprint_pending (
  meeting_id  INTEGER NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
  speaker_idx INTEGER NOT NULL,
  source      TEXT NOT NULL,
  warned      INTEGER NOT NULL DEFAULT 0,
  recorded_at TEXT NOT NULL,
  PRIMARY KEY (meeting_id, speaker_idx)
);
CREATE TABLE ma_voiceprint_source (
  voiceprint_id INTEGER PRIMARY KEY REFERENCES voiceprints(id) ON DELETE CASCADE,
  source        TEXT NOT NULL,
  warned        INTEGER NOT NULL DEFAULT 0,
  recorded_at   TEXT NOT NULL
);
CREATE TABLE speaker_tags (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  meeting_id INTEGER NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
  start      REAL NOT NULL,
  end        REAL NOT NULL,
  name       TEXT NOT NULL,
  kind       TEXT NOT NULL,
  created_at TEXT NOT NULL
);
