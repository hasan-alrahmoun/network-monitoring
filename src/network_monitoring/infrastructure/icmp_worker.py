"""Private process boundary: only safe outcome/RTT leave the native adapter."""
import ctypes
import json
import os
import signal
import sys
from threading import Thread

from network_monitoring.application.icmp import ProbeResult,ProbeStatus
from network_monitoring.application.monitoring import safe_result
from network_monitoring.infrastructure.icmp import platform_adapter


def bind_parent(parent):
    if sys.platform=='linux':
        libc=ctypes.CDLL(None,use_errno=True)
        if libc.prctl(1,signal.SIGKILL,0,0,0)!=0 or os.getppid()!=parent:
            raise RuntimeError('parent_watch_unavailable')
    elif sys.platform=='win32':
        from ctypes import wintypes
        kernel=ctypes.WinDLL('kernel32',use_last_error=True)
        kernel.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD]
        kernel.OpenProcess.restype=wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes=[wintypes.HANDLE,wintypes.DWORD]
        kernel.WaitForSingleObject.restype=wintypes.DWORD
        handle=kernel.OpenProcess(0x00100000,False,parent)
        if not handle:raise RuntimeError('parent_watch_unavailable')
        def watch():
            kernel.WaitForSingleObject(handle,0xFFFFFFFF)
            os._exit(126)
        Thread(target=watch,daemon=True,name='icmp-parent-watch').start()
    else:raise RuntimeError('unsupported_monitoring_platform')


def main():
    result=ProbeResult(ProbeStatus.EXECUTION_ERROR)
    try:
        bind_parent(int(sys.argv[3]))
        result=safe_result(platform_adapter().probe(sys.argv[1],float(sys.argv[2])))
    except Exception:pass
    print(json.dumps(dict(status=result.status.value,rtt_ms=result.rtt_ms)),flush=True)


if __name__=='__main__':main()
