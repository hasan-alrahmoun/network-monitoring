"""Supported single-worker, loopback, raw-peer server launcher."""
import argparse
import os
from ipaddress import ip_address

import uvicorn

from network_monitoring.infrastructure.security.config import SecuritySettings
from network_monitoring.application.monitoring import MonitoringSettings
from network_monitoring.application.snmp_monitoring import SnmpSettings
from network_monitoring.infrastructure.syslog_runtime import SyslogSettings
from network_monitoring.main import create_app, RAW_PEER_CONTRACT


class RawPeerConfig(uvicorn.Config):
    def load(self):
        if self.proxy_headers is not False or self.workers != 1:
            raise RuntimeError('invalid_server_security_configuration')
        if self.is_ssl or self.uds or self.fd is not None or not ip_address(self.host).is_loopback:
            raise RuntimeError('unsupported_backend_transport')
        super().load()


def build_config(*, port=8000, proxy_headers=False):
    if proxy_headers is not False:
        raise RuntimeError('proxy_rewriting_forbidden')
    settings = SecuritySettings.from_environment(os.environ)
    app = create_app(settings=settings, transport_contract=RAW_PEER_CONTRACT,
                     monitoring_settings=MonitoringSettings.from_environment(os.environ),
                     snmp_settings=SnmpSettings.from_environment(os.environ),
                     syslog_settings=SyslogSettings.from_environment(os.environ))
    return RawPeerConfig(app, host=settings.bind_address, port=port, workers=1,
                         proxy_headers=False, access_log=False, log_level='info')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--no-proxy-headers', action='store_true', required=True)
    parser.add_argument('--port', type=int, default=8000)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error('invalid port')
    uvicorn.Server(build_config(port=args.port)).run()


if __name__ == '__main__':
    main()
