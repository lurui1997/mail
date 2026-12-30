"""Writes down once a second what memory the runner's builds use, until stopped."""
import os, re, sys, time
out = sys.argv[1]
slice_ = f"/sys/fs/cgroup/user.slice/user-{sys.argv[2]}.slice"
GIB = 1 << 30
def text(path):
    try:
        with open(path, errors="replace") as f: return f.read()
    except OSError: return ""
def info():
    return {k: int(v) * 1024 for k, v in re.findall(r"(\w+):\s+(\d+) kB", text("/proc/meminfo"))}
def compilers():
    for pid in filter(str.isdigit, os.listdir("/proc")):
        if text(f"/proc/{pid}/comm").strip() not in ("rustc", "clippy-driver", "ld.lld", "ld", "mold", "java"): continue
        s = dict(re.findall(r"(VmRSS|VmSwap):\s+(\d+) kB", text(f"/proc/{pid}/status")))
        args = text(f"/proc/{pid}/cmdline").split("\0")
        name = args[args.index("--crate-name") + 1] if "--crate-name" in args else text(f"/proc/{pid}/comm").strip()
        if "--test" in args: name += " (tests)"
        yield (int(s.get("VmRSS", 0)) + int(s.get("VmSwap", 0))) * 1024, name
STEP = sys.argv[1] + ".step"
peak = {}; start = time.time(); shown = 0
def higher(key, value, note=""):
    key = (text(STEP).strip() or "start") + " | " + key
    if value > peak.get(key, (0, 0, ""))[0]: peak[key] = (value, time.time() - start, note)
while True:
    m = info(); stat = dict(re.findall(r"^(\w+) (\d+)$", text(slice_ + "/memory.stat"), re.M))
    anon = int(stat.get("anon", 0)); swapped = int(text(slice_ + "/memory.swap.current") or 0)
    running = sorted(compilers(), reverse=True)
    used = m["SwapTotal"] - m["SwapFree"]
    higher("build's own memory, swapped pages too", anon + swapped, ", ".join(f"{n} {b / GIB:.1f}" for b, n in running[:4]))
    higher("swap in use", used); higher("machine used and swap", m["MemTotal"] - m["MemAvailable"] + used)
    for b, n in running: higher(f"one compiler: {n}", b)
    agent = sum(int(v) for p in filter(str.isdigit, os.listdir("/proc")) if text(f"/proc/{p}/comm").startswith(("Runner.", "hosted-compute"))
                for v in re.findall(r"VmSwap:\s+(\d+) kB", text(f"/proc/{p}/status")))
    higher("agent swapped out", agent * 1024)
    d = os.statvfs("/"); higher("disk in use", (d.f_blocks - d.f_bfree) * d.f_frsize, f"{d.f_bavail * d.f_frsize / GIB:.0f} free")
    full = re.search(r"full avg10=([\d.]+)", text("/proc/pressure/memory"))
    if time.time() - shown >= 15:
        shown = time.time()
        with open(out + ".log", "a") as f:
            f.write(f"{shown - start:6.0f}s available {m['MemAvailable'] / GIB:5.1f} build {anon / GIB:5.1f} + {swapped / GIB:5.1f} swapped, swap {used / GIB:5.1f} of {m['SwapTotal'] / GIB:4.1f}, stalled {full[1] if full else '?'}% | " + ", ".join(f"{n} {b / GIB:.1f}" for b, n in running[:3]) + "\n")
    with open(out + ".new", "w") as f:
        for k, (v, t, note) in sorted(peak.items(), key=lambda x: -x[1][0])[:60]: f.write(f"PEAK {v / GIB:6.2f} GiB at {t:5.0f}s  {k}  {note}\n")
    os.replace(out + ".new", out + ".peaks")
    time.sleep(1)
