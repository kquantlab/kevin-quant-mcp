"""Windows resource admission and child supervision; no client-set thresholds."""
import ctypes
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
import s6_reader

MIB=1024**2
MAX_BATCHES=3
LAB_TIMEOUT=3600
LEGACY_TIMEOUT=1800
WAIT=300
FLAGS=getattr(subprocess,"CREATE_NO_WINDOW",0)|getattr(subprocess,"BELOW_NORMAL_PRIORITY_CLASS",0)
LIMITS=dict(cpu_start_pct=95,ram_start_mib=2048,disk_start_mib=5120,
            ram_stop_mib=1024,disk_stop_mib=2048,wait_seconds=WAIT,monitor_seconds=3)

class GuardError(RuntimeError):
    pass

class Memory(ctypes.Structure):
    _fields_=[("size",ctypes.c_uint32),("load",ctypes.c_uint32)]+[
        (n,ctypes.c_uint64) for n in ("total","available","page","free_page","virtual","free_virtual","extended")]

def cpu_ticks():
    idle,kernel,user=(ctypes.c_uint64() for _ in range(3))
    if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle),ctypes.byref(kernel),ctypes.byref(user)):
        raise GuardError("RESOURCE_PROBE_FAILED")
    return idle.value,kernel.value+user.value

def measure(cpu=True,extra=None):
    try:
        pct=None
        if cpu:
            i,t=cpu_ticks()
            time.sleep(.3)
            j,u=cpu_ticks()
            if u<=t:raise GuardError("RESOURCE_PROBE_FAILED")
            pct=round(max(0,min(100,100*(1-(j-i)/(u-t)))),2)
        mem=Memory()
        mem.size=ctypes.sizeof(mem)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)):
            raise GuardError("RESOURCE_PROBE_FAILED")
        paths=[s6_reader.DB.parents[1],Path(tempfile.gettempdir())]
        if extra:paths.append(extra)
        free=min(shutil.disk_usage(p).free for p in paths)
        return dict(cpu_pct=pct,ram_available_mib=mem.available//MIB,ram_total_mib=mem.total//MIB,
                    disk_min_free_mib=free//MIB)
    except (OSError,AttributeError) as exc:
        raise GuardError("RESOURCE_PROBE_FAILED") from exc

def reason(m,running=False):
    if m["disk_min_free_mib"]<LIMITS["disk_stop_mib" if running else "disk_start_mib"]:return "DISK_LOW"
    if m["ram_available_mib"]<LIMITS["ram_stop_mib" if running else "ram_start_mib"]:return "RAM_LOW"
    if not running and m["cpu_pct"]>=LIMITS["cpu_start_pct"]:return "CPU_BUSY"
    return None

def status():
    try:
        m=measure()
        why=reason(m)
        return dict(**m,ready=not why,reason=why,thresholds=LIMITS,child_priority="below_normal")
    except GuardError:
        return dict(ready=False,reason="RESOURCE_PROBE_FAILED",thresholds=LIMITS)

def stopping():
    flag=os.environ.get("KEVIN_STOP")
    return bool(flag and Path(flag).exists())

def admit(cancel,notice=None,extra=None):
    end=time.monotonic()+WAIT
    while True:
        if cancel.is_set() or stopping():raise InterruptedError()
        why=reason(measure(extra=extra))
        if not why:return
        if notice:notice(why)
        if time.monotonic()>=end:raise GuardError(why)
        cancel.wait(2)

def supervise(proc,cancel,timeout,extra=None):
    deadline=time.monotonic()+timeout
    next_check=0
    try:
        while proc.poll() is None:
            if cancel.wait(.25) or stopping():raise InterruptedError()
            now=time.monotonic()
            if now>=deadline:raise TimeoutError()
            if now>=next_check:
                why=reason(measure(False,extra),True)
                if why:raise GuardError(why)
                next_check=now+LIMITS["monitor_seconds"]
        if proc.returncode:raise RuntimeError("engine")
    except BaseException:
        if proc.poll() is None:proc.kill()
        proc.wait()
        raise
