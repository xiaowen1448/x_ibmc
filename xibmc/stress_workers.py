"""部署到目标主机的 GPU 压测与资源采样脚本。"""

GPU_WORKER = r'''#!/usr/bin/env python3
import argparse, ctypes, json, threading, time

p = argparse.ArgumentParser()
p.add_argument('--seconds', type=int, default=600)
p.add_argument('--memory-percent', type=int, default=90)
p.add_argument('--gpu-index', type=int, default=0)
a = p.parse_args()
cuda = ctypes.CDLL('libcuda.so.1')
ptr = ctypes.c_void_p
size_t = ctypes.c_size_t
cuda.cuInit.argtypes = [ctypes.c_uint]
cuda.cuDeviceGetCount.argtypes = [ctypes.POINTER(ctypes.c_int)]
cuda.cuDeviceGet.argtypes = [ctypes.POINTER(ctypes.c_int), ctypes.c_int]
cuda.cuDevicePrimaryCtxRetain.argtypes = [ctypes.POINTER(ptr), ctypes.c_int]
cuda.cuCtxSetCurrent.argtypes = [ptr]
cuda.cuMemGetInfo_v2.argtypes = [ctypes.POINTER(size_t), ctypes.POINTER(size_t), ctypes.c_int]
cuda.cuMemAlloc_v2.argtypes = [ctypes.POINTER(ptr), size_t]
cuda.cuMemFree_v2.argtypes = [ptr]
cuda.cuMemsetD8_v2.argtypes = [ptr, ctypes.c_ubyte, size_t]
cuda.cuMemcpyDtoH_v2.argtypes = [ptr, ptr, size_t]
cuda.cuCtxSynchronize.argtypes = []
cuda.cuDevicePrimaryCtxRelease.argtypes = [ctypes.c_int]

def check(code, op):
    if code != 0:
        raise RuntimeError('%s failed: %s' % (op, code))

check(cuda.cuInit(0), 'cuInit')
count = ctypes.c_int()
check(cuda.cuDeviceGetCount(ctypes.byref(count)), 'cuDeviceGetCount')
indexes = range(count.value) if a.gpu_index == 0 else [a.gpu_index - 1]
deadline = time.monotonic() + a.seconds
results = [None] * len(indexes)
lock = threading.Lock()

def worker(index):
    device = ctypes.c_int()
    context = ptr()
    allocation = ptr()
    total = size_t()
    free = size_t()
    requested = 0
    iterations = 0
    copied = 0
    error = None
    host = ctypes.create_string_buffer(64 * 1024 * 1024)
    try:
        check(cuda.cuDeviceGet(ctypes.byref(device), index), 'cuDeviceGet')
        check(cuda.cuDevicePrimaryCtxRetain(ctypes.byref(context), index), 'cuDevicePrimaryCtxRetain')
        check(cuda.cuCtxSetCurrent(context), 'cuCtxSetCurrent')
        check(cuda.cuMemGetInfo_v2(ctypes.byref(free), ctypes.byref(total), index), 'cuMemGetInfo_v2')
        requested = free.value * a.memory_percent // 100
        check(cuda.cuMemAlloc_v2(ctypes.byref(allocation), requested), 'cuMemAlloc_v2')
        while time.monotonic() < deadline:
            check(cuda.cuMemsetD8_v2(allocation, 0xA5, requested), 'cuMemsetD8_v2')
            check(cuda.cuCtxSynchronize(), 'cuCtxSynchronize')
            offset = (iterations * len(host)) % max(1, requested - len(host))
            check(cuda.cuMemcpyDtoH_v2(host, ptr(allocation.value + offset), len(host)), 'cuMemcpyDtoH_v2')
            check(cuda.cuCtxSynchronize(), 'cuCtxSynchronize')
            iterations += 1
            copied += len(host)
    except Exception as exc:
        error = str(exc)
    finally:
        if allocation.value:
            cuda.cuMemFree_v2(allocation)
        if context.value:
            cuda.cuDevicePrimaryCtxRelease(index)
        with lock:
            results[indexes.index(index)] = {'index': index, 'total_bytes': total.value,
                'free_before_bytes': free.value, 'allocated_bytes': requested,
                'iterations': iterations, 'copied_bytes': copied, 'error': error}

threads = [threading.Thread(target=worker, args=(i,)) for i in indexes]
for t in threads: t.start()
for t in threads: t.join()
print(json.dumps({'devices': results, 'seconds': a.seconds, 'memory_percent': a.memory_percent}))
raise SystemExit(1 if any(r is None or r['error'] for r in results) else 0)
'''

METRICS_WORKER = r'''#!/usr/bin/env python3
import json, os, re, shutil, subprocess, time

def read_cpu():
    with open('/proc/stat') as f:
        values = [int(x) for x in f.readline().split()[1:9]]
    return values

def read_disk():
    read_sectors = write_sectors = 0
    with open('/proc/diskstats') as f:
        for line in f:
            parts = line.split()
            if len(parts) >= 10:
                read_sectors += int(parts[5])
                write_sectors += int(parts[9])
    return read_sectors * 512, write_sectors * 512

first = read_cpu()
first_idle = first[3] + first[4]
time.sleep(0.15)
second = read_cpu()
total = sum(second) - sum(first)
cpu = 0 if total <= 0 else max(0, min(100, round((1 - (second[3] + second[4] - first_idle) / total) * 100, 1)))
mem = {}
with open('/proc/meminfo') as f:
    for line in f:
        key, value = line.split(':', 1)
        mem[key] = int(value.split()[0]) * 1024
disk_first = read_disk()
time.sleep(0.2)
disk_second = read_disk()
disk_elapsed = 0.2
disk_read_speed = max(0, (disk_second[0] - disk_first[0]) / disk_elapsed)
disk_write_speed = max(0, (disk_second[1] - disk_first[1]) / disk_elapsed)
gpus = []
nvidia = shutil.which('nvidia-smi')
if nvidia:
    try:
        out = subprocess.check_output([nvidia, '--query-gpu=index,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw', '--format=csv,noheader,nounits'], timeout=3, text=True)
        for line in out.splitlines():
            parts = [x.strip() for x in line.split(',')]
            if len(parts) >= 5:
                gpus.append({'index': int(parts[0]), 'utilization': float(parts[1]), 'memory_used_mb': float(parts[2]), 'memory_total_mb': float(parts[3]), 'temperature_c': float(parts[4]), 'power_draw_w': float(parts[5]) if len(parts) > 5 and parts[5] else 0})
    except Exception:
        pass
if not gpus and shutil.which('ixsmi'):
    try:
        out = subprocess.check_output(['ixsmi'], timeout=3, text=True, stderr=subprocess.STDOUT)
        pattern = r'\|\s*(\d+)\s+Iluvatar[^\n]*\n\|[^|]*?(\d+)C[^|]*\|\s*(\d+)MiB / (\d+)MiB\s*\|\s*(\d+)%'
        for index, temp, used, total_mb, util in re.findall(pattern, out):
            gpus.append({'index': int(index), 'utilization': float(util), 'memory_used_mb': float(used), 'memory_total_mb': float(total_mb), 'temperature_c': float(temp)})
    except Exception:
        pass
print(json.dumps({'timestamp': time.time(), 'cpu_percent': cpu,
    'memory_total_bytes': mem.get('MemTotal', 0), 'memory_used_bytes': mem.get('MemTotal', 0) - mem.get('MemAvailable', 0),
    'memory_available_bytes': mem.get('MemAvailable', 0), 'gpus': gpus,
    'disk_read_bytes_sec': round(disk_read_speed, 2), 'disk_write_bytes_sec': round(disk_write_speed, 2)}))
'''

STRESS_WORKER = r'''#!/usr/bin/env python3
import argparse, ctypes, json, os, threading, time

p = argparse.ArgumentParser()
p.add_argument('--kind', choices=['cpu', 'memory'], required=True)
p.add_argument('--seconds', type=int, default=600)
p.add_argument('--percent', type=int, default=99)
p.add_argument('--workers', type=int, default=0)
a = p.parse_args()
deadline = time.monotonic() + a.seconds

if a.kind == 'cpu':
    workers = a.workers or (os.cpu_count() or 1)
    duty = max(0.01, min(1.0, a.percent / 100.0))
    counters = [0] * workers
    errors = []
    def worker(index):
        try:
            while time.monotonic() < deadline:
                busy_end = time.monotonic() + 0.05 * duty
                while time.monotonic() < busy_end:
                    counters[index] += 1
                if duty < 1.0:
                    time.sleep(0.05 * (1.0 - duty))
        except Exception as exc:
            errors.append(str(exc))
    threads = [threading.Thread(target=worker, args=(i,)) for i in range(workers)]
    for t in threads: t.start()
    for t in threads: t.join()
    print(json.dumps({'kind': 'cpu', 'workers': workers, 'iterations': sum(counters), 'errors': errors, 'duration_sec': a.seconds}))
else:
    mem = {}
    with open('/proc/meminfo') as f:
        for line in f:
            key, value = line.split(':', 1)
            mem[key] = int(value.split()[0]) * 1024
    available = mem.get('MemAvailable', mem.get('MemTotal', 0))
    target = min(int(available * a.percent / 100), max(0, available - 6 * 1024 * 1024 * 1024))
    block_size = 32 * 1024 * 1024
    blocks = []
    allocated = 0
    libc = ctypes.CDLL(None)
    libc.memset.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_size_t]
    while allocated < target and time.monotonic() < deadline:
        try:
            block = bytearray(min(block_size, target - allocated))
            libc.memset(ctypes.addressof(ctypes.c_char.from_buffer(block)), 0x5A, len(block))
            blocks.append(block)
            allocated += len(block)
        except MemoryError:
            break
    while time.monotonic() < deadline:
        for block in blocks:
            libc.memset(ctypes.addressof(ctypes.c_char.from_buffer(block)), 0xA5, len(block))
        time.sleep(1)
    rss = int(open('/proc/self/statm').read().split()[1]) * os.sysconf('SC_PAGE_SIZE')
    print(json.dumps({'kind': 'memory', 'target_bytes': target, 'allocated_bytes': allocated, 'rss_bytes': rss, 'duration_sec': a.seconds}))
'''
