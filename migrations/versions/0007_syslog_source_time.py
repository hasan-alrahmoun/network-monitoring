"""Bound source-address/time Syslog reads without rebuilding historical rows."""
from alembic import op

revision = '0007'
down_revision = '0006'
branch_labels = None
depends_on = None


def upgrade():
    op.create_index('ix_syslog_messages_source_time', 'syslog_messages',
                    ['source_address', 'received_at'], unique=False)


def downgrade():
    op.drop_index('ix_syslog_messages_source_time', table_name='syslog_messages')
