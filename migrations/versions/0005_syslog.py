"""PB-12 fidelity and explicit parse outcome; legacy content is not reparsed."""
from alembic import op

revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE syslog_messages ADD COLUMN parse_status TEXT NOT NULL DEFAULT 'UNKNOWN' "
               "CONSTRAINT ck_syslog_messages_parse_status CHECK (parse_status IN ('SUCCESS', 'FAILED', 'UNKNOWN'))")
    op.execute("ALTER TABLE syslog_messages ADD COLUMN raw_bytes BLOB "
               "CONSTRAINT ck_syslog_messages_raw_bytes CHECK (raw_bytes IS NULL OR "
               "(typeof(raw_bytes) = 'blob' AND length(raw_bytes) BETWEEN 1 AND 2048))")


def downgrade():
    op.execute('ALTER TABLE syslog_messages DROP COLUMN raw_bytes')
    op.execute('ALTER TABLE syslog_messages DROP COLUMN parse_status')
