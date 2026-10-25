"""Synthetic read-only loopback fixture, not real-device acceptance."""
import asyncio
from pyasn1.codec.ber import decoder, encoder
from pysnmp.proto import api, rfc1902, rfc1905


class Agent(asyncio.DatagramProtocol):
    def __init__(self, community, *, mode='normal'):
        self.community, self.mode = community, mode
        self.requests = []
        self.transport = None
        self.closed = None
        self.values = {
            '1.3.6.1.2.1.1.3.0': rfc1902.TimeTicks(10000),
            '1.3.6.1.2.1.2.2.1.1.2': rfc1902.Integer32(2),
            '1.3.6.1.2.1.2.2.1.2.2': rfc1902.OctetString('loopback-fixture'),
            '1.3.6.1.2.1.2.2.1.8.2': rfc1902.Integer32(1),
            '1.3.6.1.2.1.2.2.1.7.2': rfc1902.Integer32(1),
            '1.3.6.1.2.1.31.1.1.1.6.2': rfc1902.Counter64(2**64-1),
            '1.3.6.1.2.1.31.1.1.1.10.2': rfc1905.NoSuchInstance(''),
        }

    async def start(self):
        self.closed = asyncio.get_running_loop().create_future()
        self.transport, _ = await asyncio.get_running_loop().create_datagram_endpoint(
            lambda: self, local_addr=('127.0.0.1', 0))
        return self.transport.get_extra_info('sockname')[1]

    def connection_lost(self, error):
        if self.closed is not None and not self.closed.done():
            self.closed.set_result(None)

    async def close(self):
        if self.transport is not None:
            self.transport.close()
            await self.closed

    def datagram_received(self, payload, peer):
        protocol = api.PROTOCOL_MODULES[api.SNMP_VERSION_2C]
        message, rest = decoder.decode(payload, asn1Spec=protocol.Message())
        assert not rest
        pdu = protocol.apiMessage.get_pdu(message)
        bindings = protocol.apiPDU.get_varbinds(pdu)
        self.requests.append((pdu.tagSet, tuple(str(oid) for oid, _ in bindings)))
        if self.mode == 'silent' or str(protocol.apiMessage.get_community(message)) != self.community:
            return
        response = protocol.apiMessage.get_response(message)
        reply = protocol.apiMessage.get_pdu(response)
        if self.mode == 'denied':
            protocol.apiPDU.set_error_status(reply, 16)
        elif self.mode == 'agent-error':
            protocol.apiPDU.set_error_status(reply, 5)
        elif self.mode == 'too-big' and pdu.tagSet == protocol.GetRequestPDU.tagSet:
            protocol.apiPDU.set_error_status(reply, 1)
        else:
            values = []
            for oid, _ in bindings:
                text = str(oid)
                if pdu.tagSet == protocol.GetNextRequestPDU.tagSet:
                    after = sorted((tuple(map(int, key.split('.'))), key) for key in self.values
                        if tuple(map(int, key.split('.'))) > tuple(oid))
                    selected = after[0][1] if after else text
                    if self.mode == 'repeated':
                        selected = text
                    value = self.values.get(selected, rfc1905.EndOfMibView(''))
                    if self.mode == 'repeated':
                        value = rfc1902.Integer32(2)
                    values.append((selected, value))
                else:
                    value = self.values.get(text, rfc1905.NoSuchInstance(''))
                    if self.mode == 'bad-counter' and text.endswith('.6.2'):
                        value = rfc1902.Integer32(10)
                    values.append((text, value))
            protocol.apiPDU.set_varbinds(reply, values)
        self.transport.sendto(encoder.encode(response), peer)
