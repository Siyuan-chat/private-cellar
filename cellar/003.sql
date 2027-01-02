CREATE TABLE tasting_session(id TEXT PRIMARY KEY NOT NULL, day TEXT NOT NULL, title TEXT NOT NULL, version INTEGER NOT NULL CHECK(version>0));
CREATE TABLE observation(id TEXT PRIMARY KEY NOT NULL, session TEXT NOT NULL REFERENCES tasting_session ON DELETE CASCADE, bottle TEXT NOT NULL REFERENCES bottle, fields TEXT NOT NULL);
CREATE TABLE tasting_photo(observation TEXT PRIMARY KEY NOT NULL REFERENCES observation ON DELETE CASCADE, digest TEXT NOT NULL, mime TEXT NOT NULL, data BLOB NOT NULL);
CREATE TABLE tasting_record(id TEXT PRIMARY KEY NOT NULL REFERENCES operation_record, actor TEXT NOT NULL, request_key TEXT NOT NULL, digest TEXT NOT NULL, UNIQUE(actor,request_key));
PRAGMA user_version=3;
