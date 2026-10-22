"""Initial T07 schema, frozen independently of runtime metadata."""
from alembic import op
import sqlalchemy as sa


revision = '0001'
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    # Frozen schema: this revision never imports live ORM metadata.
    op.create_table('devices',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('ipv4_address', sa.BigInteger(), nullable=False),
    sa.Column('availability_status', sa.Text(), server_default='UNKNOWN', nullable=False),
    sa.Column('monitoring_enabled', sa.Boolean(create_constraint=True, name='monitoring_enabled'), server_default=sa.text('1'), nullable=False),
    sa.Column('deleted_at', sa.BigInteger(), nullable=True),
    sa.CheckConstraint("availability_status IN ('UNKNOWN', 'UP', 'DOWN')", name=op.f('ck_devices_availability_status')),
    sa.CheckConstraint("typeof(ipv4_address) = 'integer' AND ipv4_address BETWEEN 0 AND 4294967295", name=op.f('ck_devices_ipv4')),
    sa.CheckConstraint("deleted_at IS NULL OR typeof(deleted_at) = 'integer'", name=op.f('ck_devices_deleted_at_storage')),
    sa.CheckConstraint("typeof(monitoring_enabled) = 'integer'", name=op.f('ck_devices_monitoring_enabled_storage')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_devices')),
    sqlite_autoincrement=True
    )
    op.create_index('uq_devices_active_ipv4', 'devices', ['ipv4_address'], unique=True, sqlite_where=sa.text('deleted_at IS NULL'))
    op.create_table('roles',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.CheckConstraint("name IN ('Administrator', 'Viewer')", name=op.f('ck_roles_name')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_roles')),
    sa.UniqueConstraint('name', name=op.f('uq_roles_name'))
    )
    op.create_table('icmp_checks',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('device_id', sa.Integer(), nullable=False),
    sa.Column('checked_at', sa.BigInteger(), nullable=False),
    sa.Column('outcome', sa.Text(), nullable=False),
    sa.Column('rtt_ms', sa.Float(), nullable=True),
    sa.CheckConstraint("(outcome = 'SUCCESS' AND rtt_ms IS NOT NULL AND typeof(rtt_ms) IN ('real', 'integer') AND rtt_ms BETWEEN 0 AND 1.7976931348623157e308) OR (outcome != 'SUCCESS' AND rtt_ms IS NULL)", name=op.f('ck_icmp_checks_rtt_outcome')),
    sa.CheckConstraint("outcome IN ('SUCCESS', 'NO_RESPONSE', 'EXECUTION_ERROR')", name=op.f('ck_icmp_checks_outcome')),
    sa.ForeignKeyConstraint(['device_id'], ['devices.id'], name=op.f('fk_icmp_checks_device_id_devices'), ondelete='RESTRICT'),
    sa.CheckConstraint("checked_at IS NULL OR typeof(checked_at) = 'integer'", name=op.f('ck_icmp_checks_checked_at_storage')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_icmp_checks'))
    )
    op.create_index('ix_icmp_checks_device_time', 'icmp_checks', ['device_id', 'checked_at'], unique=False)
    op.create_table('monitoring_configurations',
    sa.Column('device_id', sa.Integer(), nullable=False),
    sa.Column('icmp_enabled', sa.Boolean(create_constraint=True, name='icmp_enabled'), server_default=sa.text('1'), nullable=False),
    sa.Column('snmp_enabled', sa.Boolean(create_constraint=True, name='snmp_enabled'), server_default=sa.text('0'), nullable=False),
    sa.Column('icmp_interval_seconds', sa.Integer(), nullable=False),
    sa.Column('snmp_interval_seconds', sa.Integer(), nullable=False),
    sa.Column('snmp_community_reference', sa.Text(), nullable=True),
    sa.CheckConstraint("typeof(icmp_interval_seconds) = 'integer' AND typeof(snmp_interval_seconds) = 'integer' AND icmp_interval_seconds > 0 AND snmp_interval_seconds > 0", name=op.f('ck_monitoring_configurations_intervals')),
    sa.ForeignKeyConstraint(['device_id'], ['devices.id'], name=op.f('fk_monitoring_configurations_device_id_devices'), ondelete='RESTRICT'),
    sa.CheckConstraint("typeof(icmp_enabled) = 'integer'", name=op.f('ck_monitoring_configurations_icmp_enabled_storage')),
    sa.CheckConstraint("typeof(snmp_enabled) = 'integer'", name=op.f('ck_monitoring_configurations_snmp_enabled_storage')),
    sa.PrimaryKeyConstraint('device_id', name=op.f('pk_monitoring_configurations'))
    )
    op.create_table('network_interfaces',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('device_id', sa.Integer(), nullable=False),
    sa.Column('if_index', sa.Integer(), nullable=False),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('retired_at', sa.BigInteger(), nullable=True),
    sa.CheckConstraint("typeof(if_index) = 'integer' AND if_index BETWEEN 1 AND 2147483647", name=op.f('ck_network_interfaces_if_index')),
    sa.ForeignKeyConstraint(['device_id'], ['devices.id'], name=op.f('fk_network_interfaces_device_id_devices'), ondelete='RESTRICT'),
    sa.CheckConstraint("retired_at IS NULL OR typeof(retired_at) = 'integer'", name=op.f('ck_network_interfaces_retired_at_storage')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_network_interfaces')),
    sa.UniqueConstraint('id', 'device_id', name=op.f('uq_network_interfaces_id')),
    sqlite_autoincrement=True
    )
    op.create_index('uq_interfaces_current_index', 'network_interfaces', ['device_id', 'if_index'], unique=True, sqlite_where=sa.text('retired_at IS NULL'))
    op.create_table('snmp_collections',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('device_id', sa.Integer(), nullable=False),
    sa.Column('collected_at', sa.BigInteger(), nullable=False),
    sa.Column('outcome', sa.Text(), nullable=False),
    sa.Column('uptime_ticks', sa.BigInteger(), nullable=True),
    sa.CheckConstraint("outcome IN ('SUCCESS', 'REQUEST_TIMEOUT', 'AUTH_ERROR', 'AGENT_ERROR', 'MALFORMED_RESPONSE', 'EXECUTION_ERROR')", name=op.f('ck_snmp_collections_outcome')),
    sa.CheckConstraint("uptime_ticks IS NULL OR (typeof(uptime_ticks) = 'integer' AND uptime_ticks BETWEEN 0 AND 4294967295)", name=op.f('ck_snmp_collections_uptime')),
    sa.ForeignKeyConstraint(['device_id'], ['devices.id'], name=op.f('fk_snmp_collections_device_id_devices'), ondelete='RESTRICT'),
    sa.CheckConstraint("collected_at IS NULL OR typeof(collected_at) = 'integer'", name=op.f('ck_snmp_collections_collected_at_storage')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_snmp_collections')),
    sa.UniqueConstraint('id', 'device_id', name=op.f('uq_snmp_collections_id'))
    )
    op.create_index('ix_snmp_collections_device_time', 'snmp_collections', ['device_id', 'collected_at'], unique=False)
    op.create_table('status_transitions',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('device_id', sa.Integer(), nullable=False),
    sa.Column('occurred_at', sa.BigInteger(), nullable=False),
    sa.Column('previous_status', sa.Text(), nullable=False),
    sa.Column('new_status', sa.Text(), nullable=False),
    sa.CheckConstraint("new_status IN ('UNKNOWN', 'UP', 'DOWN')", name=op.f('ck_status_transitions_new_status')),
    sa.CheckConstraint("previous_status IN ('UNKNOWN', 'UP', 'DOWN')", name=op.f('ck_status_transitions_previous_status')),
    sa.CheckConstraint('previous_status != new_status', name=op.f('ck_status_transitions_changed')),
    sa.ForeignKeyConstraint(['device_id'], ['devices.id'], name=op.f('fk_status_transitions_device_id_devices'), ondelete='RESTRICT'),
    sa.CheckConstraint("occurred_at IS NULL OR typeof(occurred_at) = 'integer'", name=op.f('ck_status_transitions_occurred_at_storage')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_status_transitions')),
    sa.UniqueConstraint('id', 'device_id', 'new_status', name=op.f('uq_status_transitions_id'))
    )
    op.create_index('ix_status_transitions_device_time', 'status_transitions', ['device_id', 'occurred_at'], unique=False)
    op.create_table('syslog_messages',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('device_id', sa.Integer(), nullable=True),
    sa.Column('received_at', sa.BigInteger(), nullable=False),
    sa.Column('source_address', sa.Text(), nullable=False),
    sa.Column('raw_message', sa.Text(), nullable=False),
    sa.Column('severity', sa.Integer(), nullable=True),
    sa.Column('facility', sa.Integer(), nullable=True),
    sa.Column('hostname', sa.Text(), nullable=True),
    sa.Column('message', sa.Text(), nullable=True),
    sa.CheckConstraint("facility IS NULL OR (typeof(facility) = 'integer' AND facility BETWEEN 0 AND 23)", name=op.f('ck_syslog_messages_facility')),
    sa.CheckConstraint("severity IS NULL OR (typeof(severity) = 'integer' AND severity BETWEEN 0 AND 7)", name=op.f('ck_syslog_messages_severity')),
    sa.ForeignKeyConstraint(['device_id'], ['devices.id'], name=op.f('fk_syslog_messages_device_id_devices'), ondelete='RESTRICT'),
    sa.CheckConstraint("received_at IS NULL OR typeof(received_at) = 'integer'", name=op.f('ck_syslog_messages_received_at_storage')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_syslog_messages'))
    )
    op.create_index('ix_syslog_messages_device_time', 'syslog_messages', ['device_id', 'received_at'], unique=False)
    op.create_index('ix_syslog_messages_received_at', 'syslog_messages', ['received_at'], unique=False)
    op.create_table('users',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('username', sa.Text(), nullable=False),
    sa.Column('password_hash', sa.Text(), nullable=False),
    sa.Column('role_id', sa.Integer(), nullable=False),
    sa.Column('enabled', sa.Boolean(create_constraint=True, name='enabled'), server_default=sa.text('1'), nullable=False),
    sa.ForeignKeyConstraint(['role_id'], ['roles.id'], name=op.f('fk_users_role_id_roles'), ondelete='RESTRICT'),
    sa.CheckConstraint("typeof(enabled) = 'integer'", name=op.f('ck_users_enabled_storage')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_users')),
    sa.UniqueConstraint('username', name=op.f('uq_users_username'))
    )
    op.create_table('alerts',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('device_id', sa.Integer(), nullable=False),
    sa.Column('transition_id', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.BigInteger(), nullable=False),
    sa.Column('transition_status', sa.Text(), server_default='DOWN', nullable=False),
    sa.Column('acknowledged_at', sa.BigInteger(), nullable=True),
    sa.Column('acknowledged_by_id', sa.Integer(), nullable=True),
    sa.Column('resolved_at', sa.BigInteger(), nullable=True),
    sa.Column('status', sa.Text(), server_default='OPEN', nullable=False),
    sa.CheckConstraint("(status = 'OPEN' AND acknowledged_at IS NULL AND resolved_at IS NULL) OR (status = 'ACKNOWLEDGED' AND acknowledged_at IS NOT NULL AND resolved_at IS NULL) OR (status = 'RESOLVED' AND resolved_at IS NOT NULL AND resolved_at >= created_at AND (acknowledged_at IS NULL OR acknowledged_at <= resolved_at))", name=op.f('ck_alerts_lifecycle')),
    sa.CheckConstraint("status IN ('OPEN', 'ACKNOWLEDGED', 'RESOLVED')", name=op.f('ck_alerts_status')),
    sa.CheckConstraint('(acknowledged_at IS NULL AND acknowledged_by_id IS NULL) OR (acknowledged_at IS NOT NULL AND acknowledged_by_id IS NOT NULL AND acknowledged_at >= created_at)', name=op.f('ck_alerts_ack_pair')),
    sa.ForeignKeyConstraint(['acknowledged_by_id'], ['users.id'], name=op.f('fk_alerts_acknowledged_by_id_users'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['device_id'], ['devices.id'], name=op.f('fk_alerts_device_id_devices'), ondelete='RESTRICT'),
    sa.CheckConstraint("transition_status = 'DOWN'", name=op.f('ck_alerts_down_transition')),
    sa.ForeignKeyConstraint(['transition_id', 'device_id', 'transition_status'], ['status_transitions.id', 'status_transitions.device_id', 'status_transitions.new_status'], name=op.f('fk_alerts_transition_id_status_transitions'), ondelete='RESTRICT'),
    sa.CheckConstraint("created_at IS NULL OR typeof(created_at) = 'integer'", name=op.f('ck_alerts_created_at_storage')),
    sa.CheckConstraint("acknowledged_at IS NULL OR typeof(acknowledged_at) = 'integer'", name=op.f('ck_alerts_acknowledged_at_storage')),
    sa.CheckConstraint("resolved_at IS NULL OR typeof(resolved_at) = 'integer'", name=op.f('ck_alerts_resolved_at_storage')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_alerts')),
    sa.UniqueConstraint('transition_id', name=op.f('uq_alerts_transition_id'))
    )
    op.create_index('ix_alerts_device_time', 'alerts', ['device_id', 'created_at'], unique=False)
    op.create_index('uq_alerts_unresolved_device', 'alerts', ['device_id'], unique=True, sqlite_where=sa.text('resolved_at IS NULL'))
    op.execute("""
        CREATE TRIGGER alerts_resolved_terminal
        BEFORE UPDATE ON alerts
        WHEN OLD.status = 'RESOLVED' AND
         (NEW.status IS NOT OLD.status OR NEW.resolved_at IS NOT OLD.resolved_at OR
          NEW.acknowledged_at IS NOT OLD.acknowledged_at OR
          NEW.acknowledged_by_id IS NOT OLD.acknowledged_by_id)
        BEGIN SELECT RAISE(ABORT, 'Cannot modify resolved alert lifecycle'); END
    """)
    op.create_table('interface_metrics',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('device_id', sa.Integer(), nullable=False),
    sa.Column('collection_id', sa.Integer(), nullable=False),
    sa.Column('interface_id', sa.Integer(), nullable=False),
    sa.Column('collected_at', sa.BigInteger(), nullable=False),
    sa.Column('operational_status', sa.Integer(), nullable=True),
    sa.Column('in_octets', sa.Text(), nullable=True),
    sa.Column('out_octets', sa.Text(), nullable=True),
    sa.CheckConstraint("in_octets IS NULL OR (typeof(in_octets) = 'text' AND instr(in_octets, char(0)) = 0 AND in_octets NOT GLOB '*[^0-9]*' AND length(in_octets) BETWEEN 1 AND 20 AND (in_octets = '0' OR substr(in_octets,1,1) != '0') AND (length(in_octets) < 20 OR in_octets <= '18446744073709551615'))", name=op.f('ck_interface_metrics_in_octets')),
    sa.CheckConstraint("out_octets IS NULL OR (typeof(out_octets) = 'text' AND instr(out_octets, char(0)) = 0 AND out_octets NOT GLOB '*[^0-9]*' AND length(out_octets) BETWEEN 1 AND 20 AND (out_octets = '0' OR substr(out_octets,1,1) != '0') AND (length(out_octets) < 20 OR out_octets <= '18446744073709551615'))", name=op.f('ck_interface_metrics_out_octets')),
    sa.CheckConstraint("operational_status IS NULL OR (typeof(operational_status) = 'integer' AND operational_status BETWEEN 1 AND 7)", name=op.f('ck_interface_metrics_operational_status')),
    sa.ForeignKeyConstraint(['collection_id', 'device_id'], ['snmp_collections.id', 'snmp_collections.device_id'], name=op.f('fk_interface_metrics_collection_id_snmp_collections'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['interface_id', 'device_id'], ['network_interfaces.id', 'network_interfaces.device_id'], name=op.f('fk_interface_metrics_interface_id_network_interfaces'), ondelete='RESTRICT'),
    sa.CheckConstraint("collected_at IS NULL OR typeof(collected_at) = 'integer'", name=op.f('ck_interface_metrics_collected_at_storage')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_interface_metrics')),
    sa.UniqueConstraint('collection_id', 'interface_id', name=op.f('uq_interface_metrics_collection_id'))
    )
    op.create_index('ix_interface_metrics_device_time', 'interface_metrics', ['device_id', 'collected_at'], unique=False)
    op.create_index('ix_interface_metrics_interface_time', 'interface_metrics', ['interface_id', 'collected_at'], unique=False)


def downgrade():
    # Dropping alerts also drops its acknowledgement guard trigger.
    op.drop_index('ix_interface_metrics_interface_time', table_name='interface_metrics')
    op.drop_index('ix_interface_metrics_device_time', table_name='interface_metrics')
    op.drop_table('interface_metrics')
    op.drop_index('uq_alerts_unresolved_device', table_name='alerts', sqlite_where=sa.text('resolved_at IS NULL'))
    op.drop_index('ix_alerts_device_time', table_name='alerts')
    op.drop_table('alerts')
    op.drop_table('users')
    op.drop_index('ix_syslog_messages_received_at', table_name='syslog_messages')
    op.drop_index('ix_syslog_messages_device_time', table_name='syslog_messages')
    op.drop_table('syslog_messages')
    op.drop_index('ix_status_transitions_device_time', table_name='status_transitions')
    op.drop_table('status_transitions')
    op.drop_index('ix_snmp_collections_device_time', table_name='snmp_collections')
    op.drop_table('snmp_collections')
    op.drop_index('uq_interfaces_current_index', table_name='network_interfaces', sqlite_where=sa.text('retired_at IS NULL'))
    op.drop_table('network_interfaces')
    op.drop_table('monitoring_configurations')
    op.drop_index('ix_icmp_checks_device_time', table_name='icmp_checks')
    op.drop_table('icmp_checks')
    op.drop_table('roles')
    op.drop_index('uq_devices_active_ipv4', table_name='devices', sqlite_where=sa.text('deleted_at IS NULL'))
    op.drop_table('devices')
