"""SQLAlchemy infrastructure records, not domain entities.

Times are UTC microseconds since Unix epoch; IPv4 is an unsigned 32-bit integer.
Counter64 is canonical decimal text to avoid SQLite's signed integer/float loss.
See docs/T07-data-model-migrations.md for decisions and source mapping.
"""

from sqlalchemy import (
    BigInteger, Boolean, CheckConstraint, Column, DDL, event, ForeignKey, ForeignKeyConstraint,
    Float, Index, Integer, LargeBinary, MetaData, Table, Text, UniqueConstraint, text,
)
from sqlalchemy.orm import registry, relationship

metadata = MetaData(naming_convention={
    "ix": "ix_%(table_name)s_%(column_0_name)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
})
mapper_registry = registry(metadata=metadata)


def pk():
    return Column("id", Integer, primary_key=True, autoincrement=True)


def fk(name, target, nullable=False):
    return Column(name, Integer, ForeignKey(target, ondelete="RESTRICT"), nullable=nullable)


def required(name, kind=Text):
    return Column(name, kind, nullable=False)


def boolean(name, default):
    return Column(name, Boolean(create_constraint=True, name=name), nullable=False,
                  server_default=text(str(int(default))))


def choice(name, values):
    return CheckConstraint(f"{name} IN ({', '.join(repr(v) for v in values)})", name=name)


def status(name):
    return choice(name, ("UNKNOWN", "UP", "DOWN"))


roles = Table("roles", metadata, pk(), required("name"), UniqueConstraint("name"),
              choice("name", ("Administrator", "Viewer")))
users = Table("users", metadata, pk(), required("username"), required("password_hash"),
              fk("role_id", "roles.id"), boolean("enabled", True), UniqueConstraint("username"))
devices = Table(
    "devices", metadata, pk(), required("name"), required("ipv4_address", BigInteger),
    Column("availability_status", Text, nullable=False, server_default="UNKNOWN"),
    boolean("monitoring_enabled", True), Column("deleted_at", BigInteger),
    status("availability_status"),
    CheckConstraint("typeof(ipv4_address) = 'integer' AND ipv4_address BETWEEN 0 AND 4294967295",
                    name="ipv4"), sqlite_autoincrement=True,
)
Index("uq_devices_active_ipv4", devices.c.ipv4_address, unique=True,
      sqlite_where=devices.c.deleted_at.is_(None))
configurations = Table(
    "monitoring_configurations", metadata,
    Column("device_id", Integer, ForeignKey("devices.id", ondelete="RESTRICT"), primary_key=True),
    boolean("icmp_enabled", True), boolean("snmp_enabled", False),
    required("icmp_interval_seconds", Integer), required("snmp_interval_seconds", Integer),
    Column("snmp_community_reference", Text),
    CheckConstraint("typeof(icmp_interval_seconds) = 'integer' AND typeof(snmp_interval_seconds) = 'integer' "
                    "AND icmp_interval_seconds > 0 AND snmp_interval_seconds > 0", name="intervals"),
)
icmp_checks = Table(
    "icmp_checks", metadata, pk(), fk("device_id", "devices.id"),
    required("checked_at", BigInteger), required("outcome"), Column("rtt_ms", Float),
    choice("outcome", ("SUCCESS", "NO_RESPONSE", "EXECUTION_ERROR")),
    CheckConstraint("(outcome = 'SUCCESS' AND rtt_ms IS NOT NULL AND typeof(rtt_ms) IN ('real', 'integer') "
                    "AND rtt_ms BETWEEN 0 AND 1.7976931348623157e308) OR "
                    "(outcome != 'SUCCESS' AND rtt_ms IS NULL)", name="rtt_outcome"),
)
snmp_collections = Table(
    "snmp_collections", metadata, pk(), fk("device_id", "devices.id"),
    required("collected_at", BigInteger), required("outcome"), Column("uptime_ticks", BigInteger),
    choice("outcome", ("SUCCESS", "REQUEST_TIMEOUT", "AUTH_ERROR", "AGENT_ERROR",
                       "MALFORMED_RESPONSE", "EXECUTION_ERROR")),
    UniqueConstraint("id", "device_id"),
    CheckConstraint("uptime_ticks IS NULL OR (typeof(uptime_ticks) = 'integer' AND uptime_ticks BETWEEN 0 AND 4294967295)", name="uptime"),
)
interfaces = Table(
    "network_interfaces", metadata, pk(), fk("device_id", "devices.id"),
    required("if_index", Integer), Column("description", Text), Column("retired_at", BigInteger),
    UniqueConstraint("id", "device_id"),
    CheckConstraint("typeof(if_index) = 'integer' AND if_index BETWEEN 1 AND 2147483647", name="if_index"),
    sqlite_autoincrement=True,
)
Index("uq_interfaces_current_index", interfaces.c.device_id, interfaces.c.if_index,
      unique=True, sqlite_where=interfaces.c.retired_at.is_(None))
metrics = Table(
    "interface_metrics", metadata, pk(), required("device_id", Integer),
    required("collection_id", Integer), required("interface_id", Integer),
    required("collected_at", BigInteger), Column("operational_status", Integer),
    Column("in_octets", Text), Column("out_octets", Text),
    Column("administrative_status", Integer),
    ForeignKeyConstraint(["collection_id", "device_id"], ["snmp_collections.id", "snmp_collections.device_id"], ondelete="RESTRICT"),
    ForeignKeyConstraint(["interface_id", "device_id"], ["network_interfaces.id", "network_interfaces.device_id"], ondelete="RESTRICT"),
    UniqueConstraint("collection_id", "interface_id"),
    CheckConstraint("operational_status IS NULL OR (typeof(operational_status) = 'integer' AND operational_status BETWEEN 1 AND 7)", name="operational_status"),
    CheckConstraint("administrative_status IS NULL OR (typeof(administrative_status) = 'integer' AND administrative_status IN (1,2,3))", name="administrative_status"),
)
for counter in ("in_octets", "out_octets"):
    metrics.append_constraint(CheckConstraint(
        f"{counter} IS NULL OR (typeof({counter}) = 'text' AND instr({counter}, char(0)) = 0 AND {counter} NOT GLOB '*[^0-9]*' AND "
        f"length({counter}) BETWEEN 1 AND 20 AND ({counter} = '0' OR substr({counter},1,1) != '0') "
        f"AND (length({counter}) < 20 OR {counter} <= '18446744073709551615'))", name=counter))
syslog_messages = Table(
    "syslog_messages", metadata, pk(), fk("device_id", "devices.id", nullable=True),
    required("received_at", BigInteger), required("source_address"), required("raw_message"),
    Column("severity", Integer), Column("facility", Integer), Column("hostname", Text),
    Column("message", Text),
    Column("parse_status", Text, nullable=False, server_default="UNKNOWN"),
    Column("raw_bytes", LargeBinary),
    choice("parse_status", ("SUCCESS", "FAILED", "UNKNOWN")),
    CheckConstraint("raw_bytes IS NULL OR (typeof(raw_bytes) = 'blob' AND length(raw_bytes) BETWEEN 1 AND 2048)", name="raw_bytes"),
    CheckConstraint("severity IS NULL OR (typeof(severity) = 'integer' AND severity BETWEEN 0 AND 7)", name="severity"),
    CheckConstraint("facility IS NULL OR (typeof(facility) = 'integer' AND facility BETWEEN 0 AND 23)", name="facility"),
)
transitions = Table(
    "status_transitions", metadata, pk(), fk("device_id", "devices.id"),
    required("occurred_at", BigInteger), required("previous_status"), required("new_status"),
    status("previous_status"), status("new_status"),
    CheckConstraint("previous_status != new_status", name="changed"),
    UniqueConstraint("id", "device_id", "new_status"),
)
alerts = Table(
    "alerts", metadata, pk(), fk("device_id", "devices.id"), required("transition_id", Integer),
    required("created_at", BigInteger), Column("acknowledged_at", BigInteger),
    Column("transition_status", Text, nullable=False, server_default="DOWN"),
    fk("acknowledged_by_id", "users.id", nullable=True), Column("resolved_at", BigInteger),
    Column("status", Text, nullable=False, server_default="OPEN"),
    choice("status", ("OPEN", "ACKNOWLEDGED", "RESOLVED")),
    CheckConstraint("transition_status = 'DOWN'", name="down_transition"),
    ForeignKeyConstraint(["transition_id", "device_id", "transition_status"],
                         ["status_transitions.id", "status_transitions.device_id", "status_transitions.new_status"], ondelete="RESTRICT"),
    UniqueConstraint("transition_id"),
    CheckConstraint("(acknowledged_at IS NULL AND acknowledged_by_id IS NULL) OR "
                    "(acknowledged_at IS NOT NULL AND acknowledged_by_id IS NOT NULL AND acknowledged_at >= created_at)", name="ack_pair"),
    CheckConstraint("(status = 'OPEN' AND acknowledged_at IS NULL AND resolved_at IS NULL) OR "
                    "(status = 'ACKNOWLEDGED' AND acknowledged_at IS NOT NULL AND resolved_at IS NULL) OR "
                    "(status = 'RESOLVED' AND resolved_at IS NOT NULL AND resolved_at >= created_at "
                    "AND (acknowledged_at IS NULL OR acknowledged_at <= resolved_at))", name="lifecycle"),
)
Index("uq_alerts_unresolved_device", alerts.c.device_id, unique=True,
      sqlite_where=alerts.c.resolved_at.is_(None))

# SQLite affinity alone does not enforce storage class.
devices.append_constraint(CheckConstraint("deleted_at IS NULL OR typeof(deleted_at) = 'integer'", name="deleted_at_storage"))
icmp_checks.append_constraint(CheckConstraint("checked_at IS NULL OR typeof(checked_at) = 'integer'", name="checked_at_storage"))
snmp_collections.append_constraint(CheckConstraint("collected_at IS NULL OR typeof(collected_at) = 'integer'", name="collected_at_storage"))
interfaces.append_constraint(CheckConstraint("retired_at IS NULL OR typeof(retired_at) = 'integer'", name="retired_at_storage"))
metrics.append_constraint(CheckConstraint("collected_at IS NULL OR typeof(collected_at) = 'integer'", name="collected_at_storage"))
syslog_messages.append_constraint(CheckConstraint("received_at IS NULL OR typeof(received_at) = 'integer'", name="received_at_storage"))
transitions.append_constraint(CheckConstraint("occurred_at IS NULL OR typeof(occurred_at) = 'integer'", name="occurred_at_storage"))
alerts.append_constraint(CheckConstraint("created_at IS NULL OR typeof(created_at) = 'integer'", name="created_at_storage"))
alerts.append_constraint(CheckConstraint("acknowledged_at IS NULL OR typeof(acknowledged_at) = 'integer'", name="acknowledged_at_storage"))
alerts.append_constraint(CheckConstraint("resolved_at IS NULL OR typeof(resolved_at) = 'integer'", name="resolved_at_storage"))
users.append_constraint(CheckConstraint("typeof(enabled) = 'integer'", name="enabled_storage"))
devices.append_constraint(CheckConstraint("typeof(monitoring_enabled) = 'integer'", name="monitoring_enabled_storage"))
configurations.append_constraint(CheckConstraint("typeof(icmp_enabled) = 'integer'", name="icmp_enabled_storage"))
configurations.append_constraint(CheckConstraint("typeof(snmp_enabled) = 'integer'", name="snmp_enabled_storage"))

# DR-08 concerns an update's previous state and cannot be a row CHECK.
event.listen(alerts, "after_create", DDL("""
CREATE TRIGGER alerts_resolved_terminal
BEFORE UPDATE ON alerts
WHEN OLD.status = 'RESOLVED' AND
 (NEW.status IS NOT OLD.status OR NEW.resolved_at IS NOT OLD.resolved_at OR
  NEW.acknowledged_at IS NOT OLD.acknowledged_at OR
  NEW.acknowledged_by_id IS NOT OLD.acknowledged_by_id)
BEGIN SELECT RAISE(ABORT, 'Cannot modify resolved alert lifecycle'); END
"""))
for table, timestamp in ((icmp_checks, "checked_at"), (snmp_collections, "collected_at"),
                         (metrics, "collected_at"), (syslog_messages, "received_at"),
                         (transitions, "occurred_at"), (alerts, "created_at")):
    Index(f"ix_{table.name}_device_time", table.c.device_id, table.c[timestamp])
Index("ix_syslog_messages_received_at", syslog_messages.c.received_at)
Index("ix_syslog_messages_source_time", syslog_messages.c.source_address, syslog_messages.c.received_at)
Index("ix_interface_metrics_interface_time", metrics.c.interface_id, metrics.c.collected_at)


class Role:
    pass


class User:
    pass


class Device:
    pass


class MonitoringConfiguration:
    pass


class ICMPCheck:
    pass


class SNMPCollection:
    pass


class NetworkInterface:
    pass


class InterfaceMetric:
    pass


class SyslogMessage:
    pass


class StatusTransition:
    pass


class Alert:
    pass


mapper_registry.map_imperatively(Role, roles)
mapper_registry.map_imperatively(User, users, properties={"role": relationship(Role)})
mapper_registry.map_imperatively(Device, devices, properties={
    "configuration": relationship(MonitoringConfiguration, uselist=False, passive_deletes="all"),
})
for model, table in ((MonitoringConfiguration, configurations), (ICMPCheck, icmp_checks),
                     (SNMPCollection, snmp_collections), (NetworkInterface, interfaces),
                     (SyslogMessage, syslog_messages), (StatusTransition, transitions)):
    mapper_registry.map_imperatively(model, table)
mapper_registry.map_imperatively(InterfaceMetric, metrics, properties={
    "interface": relationship(NetworkInterface, viewonly=True),
    "collection": relationship(SNMPCollection, viewonly=True),
})
mapper_registry.map_imperatively(Alert, alerts, properties={
    "transition": relationship(StatusTransition, viewonly=True),
    "acknowledged_by": relationship(User),
})


# T08 P2: persistence only; no transport tokens or authentication flows.
auth_sessions = Table(
    "auth_sessions", metadata,
    Column("token_digest", Text, primary_key=True, nullable=False),
    fk("user_id", "users.id"),
    required("created_at_us", BigInteger),
    required("last_seen_at_us", BigInteger),
    required("absolute_expires_at_us", BigInteger),
    Column("revoked_at_us", BigInteger),
    CheckConstraint("typeof(token_digest) = 'text' AND length(token_digest) = 64 "
                    "AND length(CAST(token_digest AS BLOB)) = 64 "
                    "AND token_digest NOT GLOB '*[^0-9a-f]*'", name="digest"),
    CheckConstraint("typeof(user_id) = 'integer'", name="user_storage"),
    CheckConstraint("typeof(created_at_us) = 'integer' AND created_at_us BETWEEN 0 AND 9223371993654775807", name="created"),
    CheckConstraint("typeof(last_seen_at_us) = 'integer' AND last_seen_at_us >= created_at_us "
                    "AND last_seen_at_us < absolute_expires_at_us", name="activity"),
    CheckConstraint("typeof(absolute_expires_at_us) = 'integer' "
                    "AND absolute_expires_at_us = created_at_us + 43200000000", name="expiry"),
    CheckConstraint("revoked_at_us IS NULL OR (typeof(revoked_at_us) = 'integer' "
                    "AND revoked_at_us >= created_at_us)", name="revocation"),
)
for column in ("user_id", "absolute_expires_at_us", "last_seen_at_us", "revoked_at_us"):
    Index(f"ix_auth_sessions_{column}", auth_sessions.c[column])
event.listen(auth_sessions, "after_create", DDL("""
CREATE TRIGGER auth_sessions_update_guard
BEFORE UPDATE ON auth_sessions
WHEN NEW.token_digest IS NOT OLD.token_digest OR NEW.user_id IS NOT OLD.user_id
 OR NEW.created_at_us IS NOT OLD.created_at_us
 OR NEW.absolute_expires_at_us IS NOT OLD.absolute_expires_at_us
 OR NEW.last_seen_at_us < OLD.last_seen_at_us
 OR (OLD.revoked_at_us IS NOT NULL AND
     (NEW.revoked_at_us IS NOT OLD.revoked_at_us OR NEW.last_seen_at_us IS NOT OLD.last_seen_at_us))
BEGIN SELECT RAISE(ABORT, 'Invalid session update'); END
"""))

# T11 durable claims and state. Existing history/alert tables and guards stay intact.
icmp_monitoring_state = Table(
    'icmp_monitoring_state', metadata,
    Column('device_id', Integer, ForeignKey('devices.id', ondelete='RESTRICT'), primary_key=True),
    Column('generation', BigInteger, nullable=False, server_default='0'),
    Column('consecutive_failures', Integer, nullable=False, server_default='0'),
    Column('issued_seq', BigInteger, nullable=False, server_default='0'),
    Column('applied_seq', BigInteger, nullable=False, server_default='0'),
    Column('claim_owner', Text),
    Column('next_due_at', BigInteger, nullable=False, server_default='0'),
    Column('last_checked_at', BigInteger),
    Column('last_applied_at', BigInteger),
    CheckConstraint("typeof(generation)='integer' AND generation>=0 AND typeof(issued_seq)='integer' AND issued_seq>=0 "
        "AND typeof(applied_seq)='integer' AND applied_seq BETWEEN 0 AND issued_seq", name='progress'),
    CheckConstraint("typeof(consecutive_failures)='integer' AND consecutive_failures BETWEEN 0 AND 2", name='failures'),
    CheckConstraint("claim_owner IS NULL OR (typeof(claim_owner)='text' AND length(claim_owner)=32 "
                    "AND claim_owner NOT GLOB '*[^0-9a-f]*')", name='owner'),
    CheckConstraint("typeof(next_due_at)='integer' AND next_due_at>=0 "
        "AND (last_checked_at IS NULL OR (typeof(last_checked_at)='integer' AND last_checked_at>=0)) "
        "AND (last_applied_at IS NULL OR (typeof(last_applied_at)='integer' AND last_applied_at>=last_checked_at))", name='times'),
)
Index('ix_icmp_monitoring_state_next_due_at',icmp_monitoring_state.c.next_due_at)

ICMP_TRIGGERS = {
    'icmp_state_device_insert': """CREATE TRIGGER IF NOT EXISTS icmp_state_device_insert AFTER INSERT ON devices
BEGIN INSERT INTO icmp_monitoring_state(device_id) VALUES(NEW.id); END""",
    'icmp_state_device_update': """CREATE TRIGGER IF NOT EXISTS icmp_state_device_update
AFTER UPDATE OF ipv4_address,monitoring_enabled,deleted_at ON devices
WHEN NEW.ipv4_address IS NOT OLD.ipv4_address OR NEW.monitoring_enabled IS NOT OLD.monitoring_enabled OR NEW.deleted_at IS NOT OLD.deleted_at
BEGIN UPDATE icmp_monitoring_state SET generation=generation+1,next_due_at=0,
consecutive_failures=CASE WHEN NEW.ipv4_address IS NOT OLD.ipv4_address OR (OLD.monitoring_enabled=0 AND NEW.monitoring_enabled=1)
THEN 0 ELSE consecutive_failures END WHERE device_id=NEW.id; END""",
    'icmp_state_config_insert': """CREATE TRIGGER IF NOT EXISTS icmp_state_config_insert AFTER INSERT ON monitoring_configurations
BEGIN UPDATE icmp_monitoring_state SET generation=generation+1,next_due_at=0,consecutive_failures=0 WHERE device_id=NEW.device_id; END""",
    'icmp_state_config_update': """CREATE TRIGGER IF NOT EXISTS icmp_state_config_update AFTER UPDATE ON monitoring_configurations
WHEN NEW.icmp_enabled IS NOT OLD.icmp_enabled OR NEW.snmp_enabled IS NOT OLD.snmp_enabled
OR NEW.icmp_interval_seconds IS NOT OLD.icmp_interval_seconds OR NEW.snmp_interval_seconds IS NOT OLD.snmp_interval_seconds
OR NEW.snmp_community_reference IS NOT OLD.snmp_community_reference
BEGIN UPDATE icmp_monitoring_state SET generation=generation+1,next_due_at=0,
consecutive_failures=CASE WHEN OLD.icmp_enabled=0 AND NEW.icmp_enabled=1 THEN 0 ELSE consecutive_failures END
WHERE device_id=NEW.device_id; END""",
    'icmp_state_config_delete': """CREATE TRIGGER IF NOT EXISTS icmp_state_config_delete AFTER DELETE ON monitoring_configurations
BEGIN UPDATE icmp_monitoring_state SET generation=generation+1,next_due_at=0 WHERE device_id=OLD.device_id; END""",
}
for _trigger in ICMP_TRIGGERS.values():
    event.listen(metadata,'after_create',DDL(_trigger))

# PB-11: independent claims and a conservative inventory continuity watermark.
snmp_monitoring_state = Table(
    'snmp_monitoring_state', metadata,
    Column('device_id', Integer, ForeignKey('devices.id', ondelete='RESTRICT'), primary_key=True),
    Column('generation', BigInteger, nullable=False, server_default='0'),
    Column('issued_seq', BigInteger, nullable=False, server_default='0'),
    Column('applied_seq', BigInteger, nullable=False, server_default='0'),
    Column('claim_owner', Text),
    Column('next_due_at', BigInteger, nullable=False, server_default='0'),
    Column('last_checked_at', BigInteger),
    Column('last_applied_at', BigInteger),
    Column('inventory_valid', Boolean, nullable=False, server_default='0'),
    Column('last_uptime', BigInteger),
    CheckConstraint("typeof(generation)='integer' AND generation>=0 AND typeof(issued_seq)='integer' AND issued_seq>=0 "
        "AND typeof(applied_seq)='integer' AND applied_seq BETWEEN 0 AND issued_seq", name='progress'),
    CheckConstraint("claim_owner IS NULL OR (typeof(claim_owner)='text' AND length(claim_owner)=32 "
                    "AND claim_owner NOT GLOB '*[^0-9a-f]*')", name='owner'),
    CheckConstraint("typeof(next_due_at)='integer' AND next_due_at>=0 "
        "AND (last_checked_at IS NULL OR (typeof(last_checked_at)='integer' AND last_checked_at>=0)) "
        "AND (last_applied_at IS NULL OR (typeof(last_applied_at)='integer' AND last_applied_at>=last_checked_at))", name='times'),
    CheckConstraint("typeof(inventory_valid)='integer' AND inventory_valid IN (0,1)", name='inventory'),
    CheckConstraint("last_uptime IS NULL OR (typeof(last_uptime)='integer' AND last_uptime BETWEEN 0 AND 4294967295)", name='uptime'),
)
Index('ix_snmp_monitoring_state_next_due_at', snmp_monitoring_state.c.next_due_at)
SNMP_TRIGGERS = {
    'snmp_state_device_insert': """CREATE TRIGGER IF NOT EXISTS snmp_state_device_insert AFTER INSERT ON devices
BEGIN INSERT INTO snmp_monitoring_state(device_id) VALUES(NEW.id); END""",
    'snmp_state_device_update': """CREATE TRIGGER IF NOT EXISTS snmp_state_device_update
AFTER UPDATE OF ipv4_address,monitoring_enabled,deleted_at ON devices
WHEN NEW.ipv4_address IS NOT OLD.ipv4_address OR NEW.monitoring_enabled IS NOT OLD.monitoring_enabled OR NEW.deleted_at IS NOT OLD.deleted_at
BEGIN UPDATE snmp_monitoring_state SET generation=generation+1,next_due_at=0,inventory_valid=0 WHERE device_id=NEW.id; END""",
    'snmp_state_config_insert': """CREATE TRIGGER IF NOT EXISTS snmp_state_config_insert AFTER INSERT ON monitoring_configurations
BEGIN UPDATE snmp_monitoring_state SET generation=generation+1,next_due_at=0,inventory_valid=0 WHERE device_id=NEW.device_id; END""",
    'snmp_state_config_update': """CREATE TRIGGER IF NOT EXISTS snmp_state_config_update AFTER UPDATE ON monitoring_configurations
WHEN NEW.icmp_enabled IS NOT OLD.icmp_enabled OR NEW.snmp_enabled IS NOT OLD.snmp_enabled
OR NEW.icmp_interval_seconds IS NOT OLD.icmp_interval_seconds OR NEW.snmp_interval_seconds IS NOT OLD.snmp_interval_seconds
OR NEW.snmp_community_reference IS NOT OLD.snmp_community_reference
BEGIN UPDATE snmp_monitoring_state SET generation=generation+1,next_due_at=0,inventory_valid=0 WHERE device_id=NEW.device_id; END""",
    'snmp_state_config_delete': """CREATE TRIGGER IF NOT EXISTS snmp_state_config_delete AFTER DELETE ON monitoring_configurations
BEGIN UPDATE snmp_monitoring_state SET generation=generation+1,next_due_at=0,inventory_valid=0 WHERE device_id=OLD.device_id; END""",
}
for _trigger in SNMP_TRIGGERS.values():
    event.listen(metadata, 'after_create', DDL(_trigger))
