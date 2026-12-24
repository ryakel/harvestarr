// Runs inside a disposable Seerr. Its own setup needs a Plex or Jellyfin account, so the people and
// requests that a test needs go straight into its database.
const sqlite = require('/app/node_modules/sqlite3');
const db = new sqlite.Database('/app/config/db/db.sqlite3');
const run = (sql) => (error) => {
  if (error) {
    console.error(sql, error.message);
    process.exit(1);
  }
};
const exec = (sql) => db.run(sql, run(sql));
db.serialize(() => {
  exec(`INSERT INTO user (id, email, username, permissions, avatar, userType) VALUES
    (1, 'admin@example.com', 'admin', 2, '', 2),
    (2, 'robin@example.com', NULL, 32, '', 2)`);
  // Back to the Future, asked for twice; Casablanca, in 4K; Firefly; Nosferatu, turned down.
  exec(`INSERT INTO media (id, mediaType, tmdbId, tvdbId, status, status4k) VALUES
    (1, 'movie', 105, NULL, 3, 1),
    (2, 'movie', 289, NULL, 5, 3),
    (3, 'tv', 1437, 78874, 4, 1),
    (4, 'movie', 653, NULL, 1, 1)`);
  exec(`INSERT INTO media_request (id, status, type, mediaId, requestedById, is4k, createdAt) VALUES
    (1, 2, 'movie', 1, 1, 0, '2026-03-01 10:00:00'),
    (2, 1, 'movie', 1, 2, 0, '2026-03-02 10:00:00'),
    (3, 2, 'movie', 2, 1, 1, '2026-03-03 10:00:00'),
    (4, 2, 'tv', 3, 2, 0, '2026-03-04 10:00:00'),
    (5, 3, 'movie', 4, 2, 0, '2026-03-05 10:00:00')`);
  exec(`INSERT INTO season_request (seasonNumber, status, requestId) VALUES (1, 2, 4)`);
});
db.close();
