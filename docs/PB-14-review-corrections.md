# PB-14 backend review corrections

This working-tree follow-up is based on `397fbc404240611aae72d90894605cff76402b9f`.

Syslog lists and SNMP sample and collection histories now seek by timestamp and
ID at the cursor timestamp. When that seek returns fewer than the page plus one
lookahead row, a second indexed query seeks strictly past the cursor timestamp to
the original window endpoint. Both queries inherit the original filters and run
under the same authorized read snapshot and work guard. A deleted cursor row is
still a valid boundary. Requests without a cursor use one inclusive range query.

The UTF-16 projection observation reproduced in isolation. Alembic can migrate a
file initialized with UTF-16LE or UTF-16BE. Revision 0002 already requires a
64-character hexadecimal session digest to occupy exactly 64 bytes in SQLite.
Both UTF-16 encodings use 128 bytes, so the normal session repository cannot
create an authenticated session in either. The migrated encoding regression
checks all three encodings. The existing UTF-8 projection, malformed-data
handling, authentication schema, and database gates remain in effect.

The baseline suites and performance measurements apply to their original
snapshots. Sustained performance acceptance remains deferred. T08 and deployment
qualifications still apply.
