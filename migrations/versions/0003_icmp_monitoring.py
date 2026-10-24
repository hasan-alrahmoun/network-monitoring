"""Durable ICMP claims, counters and configuration fencing; frozen DDL."""
from alembic import op
revision='0003'
down_revision='0002'
branch_labels=None
depends_on=None

def upgrade():
    op.execute("CREATE TABLE icmp_monitoring_state (\n\tdevice_id INTEGER NOT NULL, \n\tgeneration BIGINT DEFAULT '0' NOT NULL, \n\tconsecutive_failures INTEGER DEFAULT '0' NOT NULL, \n\tissued_seq BIGINT DEFAULT '0' NOT NULL, \n\tapplied_seq BIGINT DEFAULT '0' NOT NULL, \n\tclaim_owner TEXT, \n\tnext_due_at BIGINT DEFAULT '0' NOT NULL, \n\tlast_checked_at BIGINT, \n\tlast_applied_at BIGINT, \n\tCONSTRAINT pk_icmp_monitoring_state PRIMARY KEY (device_id), \n\tCONSTRAINT ck_icmp_monitoring_state_progress CHECK (typeof(generation)='integer' AND generation>=0 AND typeof(issued_seq)='integer' AND issued_seq>=0 AND typeof(applied_seq)='integer' AND applied_seq BETWEEN 0 AND issued_seq), \n\tCONSTRAINT ck_icmp_monitoring_state_failures CHECK (typeof(consecutive_failures)='integer' AND consecutive_failures BETWEEN 0 AND 2), \n\tCONSTRAINT ck_icmp_monitoring_state_owner CHECK (claim_owner IS NULL OR (typeof(claim_owner)='text' AND length(claim_owner)=32 AND claim_owner NOT GLOB '*[^0-9a-f]*')), \n\tCONSTRAINT ck_icmp_monitoring_state_times CHECK (typeof(next_due_at)='integer' AND next_due_at>=0 AND (last_checked_at IS NULL OR (typeof(last_checked_at)='integer' AND last_checked_at>=0)) AND (last_applied_at IS NULL OR (typeof(last_applied_at)='integer' AND last_applied_at>=last_checked_at))), \n\tCONSTRAINT fk_icmp_monitoring_state_device_id_devices FOREIGN KEY(device_id) REFERENCES devices (id) ON DELETE RESTRICT\n)")
    op.execute('CREATE INDEX ix_icmp_monitoring_state_next_due_at ON icmp_monitoring_state (next_due_at)')
    op.execute("INSERT INTO icmp_monitoring_state(device_id,consecutive_failures,last_checked_at,last_applied_at)\nSELECT d.id,CASE WHEN d.availability_status='DOWN' THEN 2 ELSE 0 END,\n(SELECT max(checked_at) FROM icmp_checks WHERE device_id=d.id),\n(SELECT max(stamp) FROM (SELECT checked_at AS stamp FROM icmp_checks WHERE device_id=d.id\nUNION ALL SELECT occurred_at AS stamp FROM status_transitions WHERE device_id=d.id)) FROM devices d")
    op.execute('CREATE TRIGGER IF NOT EXISTS icmp_state_device_insert AFTER INSERT ON devices\nBEGIN INSERT INTO icmp_monitoring_state(device_id) VALUES(NEW.id); END')
    op.execute('CREATE TRIGGER IF NOT EXISTS icmp_state_device_update\nAFTER UPDATE OF ipv4_address,monitoring_enabled,deleted_at ON devices\nWHEN NEW.ipv4_address IS NOT OLD.ipv4_address OR NEW.monitoring_enabled IS NOT OLD.monitoring_enabled OR NEW.deleted_at IS NOT OLD.deleted_at\nBEGIN UPDATE icmp_monitoring_state SET generation=generation+1,next_due_at=0,\nconsecutive_failures=CASE WHEN NEW.ipv4_address IS NOT OLD.ipv4_address OR (OLD.monitoring_enabled=0 AND NEW.monitoring_enabled=1)\nTHEN 0 ELSE consecutive_failures END WHERE device_id=NEW.id; END')
    op.execute('CREATE TRIGGER IF NOT EXISTS icmp_state_config_insert AFTER INSERT ON monitoring_configurations\nBEGIN UPDATE icmp_monitoring_state SET generation=generation+1,next_due_at=0,consecutive_failures=0 WHERE device_id=NEW.device_id; END')
    op.execute('CREATE TRIGGER IF NOT EXISTS icmp_state_config_update AFTER UPDATE ON monitoring_configurations\nWHEN NEW.icmp_enabled IS NOT OLD.icmp_enabled OR NEW.snmp_enabled IS NOT OLD.snmp_enabled\nOR NEW.icmp_interval_seconds IS NOT OLD.icmp_interval_seconds OR NEW.snmp_interval_seconds IS NOT OLD.snmp_interval_seconds\nOR NEW.snmp_community_reference IS NOT OLD.snmp_community_reference\nBEGIN UPDATE icmp_monitoring_state SET generation=generation+1,next_due_at=0,\nconsecutive_failures=CASE WHEN OLD.icmp_enabled=0 AND NEW.icmp_enabled=1 THEN 0 ELSE consecutive_failures END\nWHERE device_id=NEW.device_id; END')
    op.execute('CREATE TRIGGER IF NOT EXISTS icmp_state_config_delete AFTER DELETE ON monitoring_configurations\nBEGIN UPDATE icmp_monitoring_state SET generation=generation+1,next_due_at=0 WHERE device_id=OLD.device_id; END')

def downgrade():
    op.execute('DROP TRIGGER icmp_state_config_delete')
    op.execute('DROP TRIGGER icmp_state_config_update')
    op.execute('DROP TRIGGER icmp_state_config_insert')
    op.execute('DROP TRIGGER icmp_state_device_update')
    op.execute('DROP TRIGGER icmp_state_device_insert')
    op.drop_table('icmp_monitoring_state')
