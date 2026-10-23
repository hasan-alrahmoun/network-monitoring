"""Add session persistence; frozen independently of runtime metadata."""
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""CREATE TABLE auth_sessions (
	token_digest TEXT NOT NULL,
	user_id INTEGER NOT NULL,
	created_at_us BIGINT NOT NULL,
	last_seen_at_us BIGINT NOT NULL,
	absolute_expires_at_us BIGINT NOT NULL,
	revoked_at_us BIGINT,
	CONSTRAINT pk_auth_sessions PRIMARY KEY (token_digest),
	CONSTRAINT ck_auth_sessions_digest CHECK (typeof(token_digest) = 'text' AND length(token_digest) = 64 AND length(CAST(token_digest AS BLOB)) = 64 AND token_digest NOT GLOB '*[^0-9a-f]*'),
	CONSTRAINT ck_auth_sessions_user_storage CHECK (typeof(user_id) = 'integer'),
	CONSTRAINT ck_auth_sessions_created CHECK (typeof(created_at_us) = 'integer' AND created_at_us BETWEEN 0 AND 9223371993654775807),
	CONSTRAINT ck_auth_sessions_activity CHECK (typeof(last_seen_at_us) = 'integer' AND last_seen_at_us >= created_at_us AND last_seen_at_us < absolute_expires_at_us),
	CONSTRAINT ck_auth_sessions_expiry CHECK (typeof(absolute_expires_at_us) = 'integer' AND absolute_expires_at_us = created_at_us + 43200000000),
	CONSTRAINT ck_auth_sessions_revocation CHECK (revoked_at_us IS NULL OR (typeof(revoked_at_us) = 'integer' AND revoked_at_us >= created_at_us)),
	CONSTRAINT fk_auth_sessions_user_id_users FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE RESTRICT
)
""")
    op.execute("""CREATE INDEX ix_auth_sessions_absolute_expires_at_us ON auth_sessions (absolute_expires_at_us)
""")
    op.execute("""CREATE INDEX ix_auth_sessions_last_seen_at_us ON auth_sessions (last_seen_at_us)
""")
    op.execute("""CREATE INDEX ix_auth_sessions_revoked_at_us ON auth_sessions (revoked_at_us)
""")
    op.execute("""CREATE INDEX ix_auth_sessions_user_id ON auth_sessions (user_id)
""")
    op.execute("""CREATE TRIGGER auth_sessions_update_guard
BEFORE UPDATE ON auth_sessions
WHEN NEW.token_digest IS NOT OLD.token_digest OR NEW.user_id IS NOT OLD.user_id
 OR NEW.created_at_us IS NOT OLD.created_at_us
 OR NEW.absolute_expires_at_us IS NOT OLD.absolute_expires_at_us
 OR NEW.last_seen_at_us < OLD.last_seen_at_us
 OR (OLD.revoked_at_us IS NOT NULL AND
     (NEW.revoked_at_us IS NOT OLD.revoked_at_us OR NEW.last_seen_at_us IS NOT OLD.last_seen_at_us))
BEGIN SELECT RAISE(ABORT, 'Invalid session update'); END
""")


def downgrade():
    op.execute("DROP TRIGGER auth_sessions_update_guard")
    op.drop_table("auth_sessions")
