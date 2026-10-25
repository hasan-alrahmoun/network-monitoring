"""Independent durable SNMP claims and inventory continuity; frozen additive DDL."""
from alembic import op
revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None

def upgrade():
    op.execute("\nCREATE TABLE snmp_monitoring_state (\n\tdevice_id INTEGER NOT NULL, \n\tgeneration BIGINT DEFAULT '0' NOT NULL, \n\tissued_seq BIGINT DEFAULT '0' NOT NULL, \n\tapplied_seq BIGINT DEFAULT '0' NOT NULL, \n\tclaim_owner TEXT, \n\tnext_due_at BIGINT DEFAULT '0' NOT NULL, \n\tlast_checked_at BIGINT, \n\tlast_applied_at BIGINT, \n\tinventory_valid BOOLEAN DEFAULT '0' NOT NULL, \n\tlast_uptime BIGINT, \n\tCONSTRAINT pk_snmp_monitoring_state PRIMARY KEY (device_id), \n\tCONSTRAINT ck_snmp_monitoring_state_progress CHECK (typeof(generation)='integer' AND generation>=0 AND typeof(issued_seq)='integer' AND issued_seq>=0 AND typeof(applied_seq)='integer' AND applied_seq BETWEEN 0 AND issued_seq), \n\tCONSTRAINT ck_snmp_monitoring_state_owner CHECK (claim_owner IS NULL OR (typeof(claim_owner)='text' AND length(claim_owner)=32 AND claim_owner NOT GLOB '*[^0-9a-f]*')), \n\tCONSTRAINT ck_snmp_monitoring_state_times CHECK (typeof(next_due_at)='integer' AND next_due_at>=0 AND (last_checked_at IS NULL OR (typeof(last_checked_at)='integer' AND last_checked_at>=0)) AND (last_applied_at IS NULL OR (typeof(last_applied_at)='integer' AND last_applied_at>=last_checked_at))), \n\tCONSTRAINT ck_snmp_monitoring_state_inventory CHECK (typeof(inventory_valid)='integer' AND inventory_valid IN (0,1)), \n\tCONSTRAINT ck_snmp_monitoring_state_uptime CHECK (last_uptime IS NULL OR (typeof(last_uptime)='integer' AND last_uptime BETWEEN 0 AND 4294967295)), \n\tCONSTRAINT fk_snmp_monitoring_state_device_id_devices FOREIGN KEY(device_id) REFERENCES devices (id) ON DELETE RESTRICT\n)\n\n")
    op.execute('CREATE INDEX ix_snmp_monitoring_state_next_due_at ON snmp_monitoring_state (next_due_at)')
    op.execute('INSERT INTO snmp_monitoring_state(device_id) SELECT id FROM devices')
    op.execute('CREATE TRIGGER IF NOT EXISTS snmp_state_device_insert AFTER INSERT ON devices\nBEGIN INSERT INTO snmp_monitoring_state(device_id) VALUES(NEW.id); END')
    op.execute('CREATE TRIGGER IF NOT EXISTS snmp_state_device_update\nAFTER UPDATE OF ipv4_address,monitoring_enabled,deleted_at ON devices\nWHEN NEW.ipv4_address IS NOT OLD.ipv4_address OR NEW.monitoring_enabled IS NOT OLD.monitoring_enabled OR NEW.deleted_at IS NOT OLD.deleted_at\nBEGIN UPDATE snmp_monitoring_state SET generation=generation+1,next_due_at=0,inventory_valid=0 WHERE device_id=NEW.id; END')
    op.execute('CREATE TRIGGER IF NOT EXISTS snmp_state_config_insert AFTER INSERT ON monitoring_configurations\nBEGIN UPDATE snmp_monitoring_state SET generation=generation+1,next_due_at=0,inventory_valid=0 WHERE device_id=NEW.device_id; END')
    op.execute('CREATE TRIGGER IF NOT EXISTS snmp_state_config_update AFTER UPDATE ON monitoring_configurations\nWHEN NEW.icmp_enabled IS NOT OLD.icmp_enabled OR NEW.snmp_enabled IS NOT OLD.snmp_enabled\nOR NEW.icmp_interval_seconds IS NOT OLD.icmp_interval_seconds OR NEW.snmp_interval_seconds IS NOT OLD.snmp_interval_seconds\nOR NEW.snmp_community_reference IS NOT OLD.snmp_community_reference\nBEGIN UPDATE snmp_monitoring_state SET generation=generation+1,next_due_at=0,inventory_valid=0 WHERE device_id=NEW.device_id; END')
    op.execute('CREATE TRIGGER IF NOT EXISTS snmp_state_config_delete AFTER DELETE ON monitoring_configurations\nBEGIN UPDATE snmp_monitoring_state SET generation=generation+1,next_due_at=0,inventory_valid=0 WHERE device_id=OLD.device_id; END')

def downgrade():
    op.execute('DROP TRIGGER snmp_state_config_delete')
    op.execute('DROP TRIGGER snmp_state_config_update')
    op.execute('DROP TRIGGER snmp_state_config_insert')
    op.execute('DROP TRIGGER snmp_state_device_update')
    op.execute('DROP TRIGGER snmp_state_device_insert')
    op.drop_table('snmp_monitoring_state')
