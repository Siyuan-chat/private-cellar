CREATE TABLE cabinet(id TEXT PRIMARY KEY, capacity INTEGER NOT NULL CHECK(capacity>0));
CREATE TABLE release(id TEXT PRIMARY KEY, wine TEXT NOT NULL, vintage TEXT NOT NULL,
                     UNIQUE(wine,vintage));
CREATE TABLE bottle(id TEXT PRIMARY KEY, release_id TEXT NOT NULL REFERENCES release,
 state TEXT NOT NULL CHECK(state IN ('sealed','opened','finished')),
 slot INTEGER UNIQUE CHECK(slot>0), version INTEGER NOT NULL CHECK(version>0),
 CHECK(state!='finished' OR slot IS NULL));
CREATE TABLE receipt(principal TEXT, key TEXT, digest TEXT NOT NULL, result TEXT NOT NULL,
 command_id TEXT UNIQUE NOT NULL, snapshot INTEGER UNIQUE NOT NULL, PRIMARY KEY(principal,key));
CREATE TABLE event(sequence INTEGER PRIMARY KEY, event_id TEXT UNIQUE NOT NULL,
 command_id TEXT NOT NULL REFERENCES receipt(command_id) DEFERRABLE INITIALLY DEFERRED,
 bottle_id TEXT REFERENCES bottle, kind TEXT NOT NULL, recorded_at TEXT NOT NULL,
 actor TEXT NOT NULL, payload_version INTEGER NOT NULL, payload TEXT NOT NULL);
CREATE TRIGGER immutable_update BEFORE UPDATE ON event BEGIN SELECT RAISE(ABORT,'immutable'); END;
CREATE TRIGGER immutable_delete BEFORE DELETE ON event BEGIN SELECT RAISE(ABORT,'immutable'); END;
PRAGMA user_version=1;
