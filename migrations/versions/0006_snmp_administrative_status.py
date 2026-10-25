"""PB-11 ifAdminStatus samples; legacy values remain NULL without backfill."""
from alembic import op

revision = '0006'
down_revision = '0005'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE interface_metrics ADD COLUMN administrative_status INTEGER "
               "CONSTRAINT ck_interface_metrics_administrative_status CHECK "
               "(administrative_status IS NULL OR (typeof(administrative_status) = 'integer' "
               "AND administrative_status IN (1,2,3)))")


def downgrade():
    op.execute('ALTER TABLE interface_metrics DROP COLUMN administrative_status')
