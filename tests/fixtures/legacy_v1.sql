PRAGMA user_version=1;
CREATE TABLE tracks (id INTEGER PRIMARY KEY,path TEXT NOT NULL UNIQUE,title TEXT NOT NULL,
artist TEXT NOT NULL,album_artist TEXT NOT NULL,album TEXT NOT NULL,genre TEXT NOT NULL,
codec TEXT NOT NULL,filetype TEXT NOT NULL,mbid TEXT NOT NULL,lyrics TEXT NOT NULL,
art_path TEXT NOT NULL,tags TEXT NOT NULL,year INTEGER NOT NULL DEFAULT 0,
track_no INTEGER NOT NULL DEFAULT 0,disc_no INTEGER NOT NULL DEFAULT 0,bitrate INTEGER NOT NULL DEFAULT 0,
sample_rate INTEGER NOT NULL DEFAULT 0,channels INTEGER NOT NULL DEFAULT 0,duration_ms INTEGER NOT NULL DEFAULT 0,
size INTEGER NOT NULL DEFAULT 0,mtime INTEGER NOT NULL DEFAULT 0,liked INTEGER NOT NULL DEFAULT 0,
starred INTEGER NOT NULL DEFAULT 0,available INTEGER NOT NULL DEFAULT 1,play_count INTEGER NOT NULL DEFAULT 0,
last_played INTEGER NOT NULL DEFAULT 0,added INTEGER NOT NULL DEFAULT (strftime('%s','now')));
CREATE TABLE playlists(id INTEGER PRIMARY KEY,name TEXT NOT NULL UNIQUE);
CREATE TABLE playlist_tracks(playlist_id INTEGER NOT NULL REFERENCES playlists(id) ON DELETE CASCADE,
track_id INTEGER NOT NULL REFERENCES tracks(id) ON DELETE CASCADE,position INTEGER NOT NULL,PRIMARY KEY(playlist_id,track_id));
CREATE TABLE queue(position INTEGER PRIMARY KEY,track_id INTEGER NOT NULL REFERENCES tracks(id) ON DELETE CASCADE);
CREATE TABLE state(key TEXT PRIMARY KEY,value INTEGER NOT NULL);
CREATE TABLE usage(key TEXT PRIMARY KEY,value INTEGER NOT NULL);
INSERT INTO tracks (id,path,title,artist,album_artist,album,genre,codec,filetype,mbid,lyrics,art_path,tags,
duration_ms,liked,starred,play_count,added) VALUES
(42,'/music/song.flac','Before the rewrite','Björk','Björk','Original album','Electronic','FLAC','FLAC','','Local lyrics','','{}',200000,1,1,7,123456);
INSERT INTO playlists VALUES(5,'My existing favorites');
INSERT INTO playlist_tracks VALUES(5,42,0);
INSERT INTO queue VALUES(0,42);
INSERT INTO queue VALUES(1,42);
INSERT INTO state VALUES('queue_index',1);
INSERT INTO usage VALUES('launches',9);
