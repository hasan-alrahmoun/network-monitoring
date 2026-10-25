"""Multi-batch worker observations must not forge persisted identity continuity."""
import asyncio
from dataclasses import asdict, replace
import json
import secrets
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from pysnmp.proto import errind, rfc1902, rfc1905
from sqlalchemy import select

from network_monitoring.application.snmp import COLUMNS, UPTIME, SnmpConfig, SnmpStatus, requested_oids
from network_monitoring.infrastructure import snmp_collection_worker as worker
from network_monitoring.infrastructure.snmp_runtime import collection_result
from network_monitoring.infrastructure.persistence import models as m
from test_icmp_monitoring import db, apply as apply_icmp, snapshot
from test_snmp_monitoring import enable, apply as apply_snmp, current, success


def collected(monkeypatch, uptimes, *, failure=None, seconds_per_batch=.01):
    """Exercise actual decoding/aggregation/IPC validation, with deterministic PDUs.

    Only the installed HLAPI transport is replaced; no socket, real credential,
    sleeps, packet capture or agent timing is used as evidence.
    """
    import pysnmp.hlapi.v3arch.asyncio as api
    indices=tuple(range(1,8*(len(uptimes)-1)+2))
    batches=[indices[i:i+8] for i in range(0,len(indices),8)]
    config=SnmpConfig('127.0.0.1',secrets.token_urlsafe(24))
    engine=Mock();counts=dict(discovery=0,gets=0);clock=[0.0]
    monkeypatch.setattr(api,'SnmpEngine',lambda:engine)
    monkeypatch.setattr(api.UdpTransportTarget,'create',AsyncMock(return_value=object()))
    monkeypatch.setattr(api,'ObjectIdentity',lambda oid:oid)
    monkeypatch.setattr(api,'ObjectType',lambda identity:identity)
    # raising=False also permits running the reproducer on the reviewed source,
    # which did not yet check within-collection monotonic sampling time.
    monkeypatch.setattr(worker,'monotonic',lambda:clock[0],raising=False)

    async def next_cmd(engine,auth,target,context,*oids,**kwargs):
        position=counts['discovery'];counts['discovery']+=1
        expected=worker.INDEX_ROOT if position==0 else f'{worker.INDEX_ROOT}.{indices[position-1]}'
        assert oids==(expected,) and kwargs=={'lookupMib':False}
        if failure=='discovery-timeout' and position==4:
            return errind.requestTimedOut,0,0,[]
        if failure=='discovery-malformed' and position==4:
            return None,0,0,[(rfc1902.ObjectName(expected),rfc1902.Integer32(indices[position-1]))]
        if position==len(indices):
            return None,0,0,[(rfc1902.ObjectName(expected),rfc1905.EndOfMibView(''))]
        index=indices[position]
        return None,0,0,[(rfc1902.ObjectName(f'{worker.INDEX_ROOT}.{index}'),rfc1902.Integer32(index))]

    async def get_cmd(engine,auth,target,context,*oids,**kwargs):
        position=counts['gets'];counts['gets']+=1;clock[0]+=seconds_per_batch
        selected=replace(config,indices=batches[position])
        assert oids==tuple(requested_oids(selected)) and kwargs=={'lookupMib':False}
        if position==1:
            if failure=='get-timeout':return errind.requestTimedOut,0,0,[]
            if failure=='get-agent-error':return None,5,1,[]
            if failure=='get-auth-error':return None,16,1,[]
        observed=uptimes[position]
        value=rfc1905.NoSuchInstance('') if observed is None else rfc1902.TimeTicks(observed)
        bindings=[(rfc1902.ObjectName(UPTIME),value)]
        for index in batches[position]:
            values=(rfc1902.OctetString(f'interface-{index}'),rfc1902.Integer32(1),
                    rfc1902.Counter64(2**64-1),rfc1902.Counter64(0),rfc1902.Integer32(1))
            for (name,root),value in zip(COLUMNS.items(),values):
                if position==1 and failure=='get-malformed' and name=='ifHCInOctets':
                    value=rfc1902.Integer32(1)
                bindings.append((rfc1902.ObjectName(f'{root}.{index}'),value))
        return None,0,0,bindings

    monkeypatch.setattr(api,'next_cmd',next_cmd);monkeypatch.setattr(api,'get_cmd',get_cmd)
    result=asyncio.run(worker.collect(config))
    engine.close_dispatcher.assert_called_once()
    # Include the production JSON envelope normalization before persistence.
    result=collection_result(json.loads(json.dumps(asdict(result))),config)
    return SimpleNamespace(result=result,indices=indices,counts=counts)


def initial_history(db, indices):
    # Nontrivial ICMP state: DOWN, failure counter two, real transition and OPEN
    # alert. Accidental resets/resolution cannot hide behind an empty fixture.
    apply_icmp(db,'NO_RESPONSE');apply_icmp(db,'NO_RESPONSE');enable(db)
    icmp=snapshot(db)
    apply_snmp(db,success(indices=indices,uptime=10000))
    old=current(db)
    with db.engine.connect() as conn:
        collection=conn.scalar(select(m.snmp_collections.c.id))
        history=conn.execute(select(m.metrics).where(m.metrics.c.collection_id==collection)
            .order_by(m.metrics.c.id)).all()
    assert snapshot(db)==icmp
    return icmp,old,collection,history


CASES=[
    pytest.param((None,10000),SnmpStatus.SUCCESS,None,False,id='missing-first'),
    pytest.param((10000,None),SnmpStatus.SUCCESS,None,False,id='missing-last'),
    pytest.param((None,None),SnmpStatus.SUCCESS,None,False,id='missing-all'),
    pytest.param((10000,10000),SnmpStatus.SUCCESS,10000,True,id='consistent-equal'),
    pytest.param((10000,10001),SnmpStatus.SUCCESS,10001,True,id='consistent-increasing'),
    pytest.param((10001,10000),SnmpStatus.EXECUTION_ERROR,None,False,id='decreasing'),
    pytest.param((1,10000),SnmpStatus.EXECUTION_ERROR,None,False,id='inconsistent-increase'),
    pytest.param((10001,None,10000),SnmpStatus.EXECUTION_ERROR,None,False,id='decrease-across-missing'),
    pytest.param((2**32-10,5),SnmpStatus.EXECUTION_ERROR,None,False,id='wrap'),
]


@pytest.mark.parametrize('uptimes,status,uptime,reuse',CASES)
def test_multibatch_uptime_controls_actual_persisted_identity(db,monkeypatch,uptimes,status,uptime,reuse):
    observed=collected(monkeypatch,uptimes)
    icmp,old,collection,history=initial_history(db,observed.indices)
    old_ids={row['id'] for row in old}
    apply_snmp(db,observed.result)
    active_ids={row['id'] for row in current(db)}
    with db.engine.connect() as conn:
        latest=conn.execute(select(m.snmp_collections).order_by(m.snmp_collections.c.id.desc())).mappings().first()
        new_metrics=conn.execute(select(m.metrics).where(m.metrics.c.collection_id==latest['id'])).mappings().all()
        assert conn.execute(select(m.metrics).where(m.metrics.c.collection_id==collection)
            .order_by(m.metrics.c.id)).all()==history
    # Assertions follow persistence so the reviewed source demonstrates the
    # real history-merge defect, not just an incorrect intermediate value.
    if status==SnmpStatus.SUCCESS:
        if reuse:assert active_ids==old_ids
        else:assert active_ids.isdisjoint(old_ids),(observed.result.status,observed.result.uptime_ticks)
        assert {row['interface_id'] for row in new_metrics}==active_ids
        assert all(row['in_octets']=='18446744073709551615' and row['out_octets']=='0' for row in new_metrics)
    else:
        assert active_ids==old_ids and not new_metrics
        assert all(row['retired_at'] is None for row in current(db))
    assert observed.result.status==status and observed.result.uptime_ticks==uptime
    assert latest['outcome']==status.value and latest['uptime_ticks']==uptime
    assert snapshot(db)==icmp
    if status==SnmpStatus.SUCCESS and uptime is None:
        assert observed.result.unsupported.count(UPTIME)==1
    elif status==SnmpStatus.SUCCESS:
        assert UPTIME not in observed.result.unsupported

    # An uncertain/failed collection also fences the next known inventory.
    if not reuse:
        apply_snmp(db,success(indices=observed.indices,uptime=10000))
        known_ids={row['id'] for row in current(db)}
        assert known_ids.isdisjoint(active_ids | old_ids)
        apply_snmp(db,success(indices=observed.indices,uptime=10001))
        assert {row['id'] for row in current(db)}==known_ids
        assert snapshot(db)==icmp
    with db.engine.connect() as conn:
        assert conn.execute(select(m.metrics).where(m.metrics.c.collection_id==collection)
            .order_by(m.metrics.c.id)).all()==history


@pytest.mark.parametrize('failure,status',[
    ('discovery-timeout',SnmpStatus.REQUEST_TIMEOUT),('discovery-malformed',SnmpStatus.MALFORMED_RESPONSE),
    ('get-timeout',SnmpStatus.REQUEST_TIMEOUT),('get-agent-error',SnmpStatus.AGENT_ERROR),
    ('get-auth-error',SnmpStatus.AUTH_ERROR),('get-malformed',SnmpStatus.MALFORMED_RESPONSE),
])
def test_partial_discovery_or_later_batch_failure_preserves_active_inventory(db,monkeypatch,failure,status):
    observed=collected(monkeypatch,(10000,10000),failure=failure)
    icmp,old,collection,history=initial_history(db,observed.indices)
    apply_snmp(db,observed.result)
    assert observed.result.status==status and not observed.result.interfaces
    assert current(db)==old and snapshot(db)==icmp
    with db.engine.connect() as conn:
        assert conn.execute(select(m.metrics).order_by(m.metrics.c.id)).all()==history
        latest=conn.execute(select(m.snmp_collections).order_by(m.snmp_collections.c.id.desc())).mappings().first()
        assert latest['outcome']==status.value and latest['uptime_ticks'] is None
        assert conn.scalar(select(m.snmp_monitoring_state.c.inventory_valid)) is False


def test_monotonic_progress_over_a_longer_get_window_is_not_inconsistency(monkeypatch):
    observed=collected(monkeypatch,(10000,10400),seconds_per_batch=3)
    assert observed.result.status==SnmpStatus.SUCCESS and observed.result.uptime_ticks==10400
