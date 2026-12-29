"""Linux-only proof before reading the personal Projects credential."""
import ctypes
import mmap
import os
from pathlib import Path
import re
import resource
import stat

from mvp_rate_limits import Credential


class NotReady(ValueError):
    pass


def check(ok, reason):
    if not ok:
        raise NotReady(reason)


def _magic(fd):
    # statfs.f_type is the first native long. Reserve more than struct statfs.
    buf = (ctypes.c_long * 64)()
    check(ctypes.CDLL(None).fstatfs(fd, ctypes.byref(buf)) == 0, "filesystem")
    return buf[0] & 0xffffffff


def _mount(fd):
    entry, = [x.split()[1] for x in Path(f"/proc/self/fdinfo/{fd}").read_text().splitlines()
              if x.startswith("mnt_id:")]
    return entry


def _swap_active():
    # Do not accept an LXCFS substitute, a masked file or a separate bind mount.
    proc = os.open("/proc", os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        with open("/proc/swaps", "rb") as f:
            check(_magic(f.fileno()) == 0x9fa0 and _mount(f.fileno()) == _mount(proc), "proc-visibility")
            lines = f.read(65537).splitlines()
            check(lines and lines[0].split() == [b"Filename",b"Type",b"Size",b"Used",b"Priority"], "swap-table")
            return len(lines) > 1
    finally:
        os.close(proc)


def _domain():
    membership, = [line[4:] for line in Path("/proc/self/cgroup").read_text().splitlines()
                   if line.startswith("0::/")]
    check(".." not in membership.split("/") and not membership.startswith("/"), "cgroup-path")
    base = Path("/sys/fs/cgroup")
    group = base / membership
    check(group.resolve(strict=True) == group, "cgroup-path")
    fd = os.open(group, os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        check(_magic(fd) == 0x63677270, "cgroup-v2")
        def read(key):
            h = os.open(key, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=fd)
            with os.fdopen(h) as f:
                check(_magic(h) == 0x63677270 and _mount(h) == _mount(fd), "cgroup-mount")
                return f.read(1048576).strip()
        check(read("cgroup.type") == "domain" and str(os.getpid()) in read("cgroup.procs").splitlines(),
              "cgroup-membership")
        check(read("memory.swap.max") == "0", "swap-limit")
        st = os.fstat(fd)
        return st.st_dev, st.st_ino
    finally:
        os.close(fd)


def _lock_memory(lib):
    # MCL_CURRENT | MCL_FUTURE. The test page is allocated AFTER the call.
    check(lib.mlockall(3) == 0, "memlock")
    with mmap.mmap(-1, mmap.PAGESIZE, flags=mmap.MAP_PRIVATE | mmap.MAP_ANONYMOUS) as page:
        page[0] = 1
        pointer = ctypes.addressof(ctypes.c_char.from_buffer(page))
        found = False
        with open("/proc/self/smaps") as maps:
            for line in maps:
                word = line.split()[0]
                if "-" in word and not word.endswith(":"):
                    start, end = word.split("-")
                    found = int(start,16) <= pointer < int(end,16)
                elif found and word == "Locked:":
                    check(int(line.split()[1]) > 0, "future-unlocked")
                    return
    raise NotReady("missing-lock-proof")


PROFILE = "rust_direct_credential_profile"
# Linux superblock types: ext, XFS, Btrfs, ZFS and F2FS. No unknown/remote FS.
_LOCAL = frozenset((0xef53, 0x58465342, 0x9123683e, 0x2fc12fc1, 0xf2f52010))


def profile(config):
    value = config.get(PROFILE, "strict")
    check(type(value) is str and value in ("strict", "standard"), "invalid-profile")
    if PROFILE in config:
        check("rust_worker_repository_id" not in config and
              (("rust_direct_repository_id" in config) != ("rust_decision_repository_id" in config)),
              "profile-owner")
        if value == "standard":
            path = config.get("project_token_path")
            check(isinstance(path,str) and os.path.isabs(path), "source-path")
            check(not any(os.path.realpath(path) == os.path.realpath(config[k])
                          for k in ("state_path","app_key_path","webhook_secret_path","deployment_state_path")
                          if k in config), "credential-alias")
    return value


def _disable_dumps():
    lib = ctypes.CDLL(None)
    resource.setrlimit(resource.RLIMIT_CORE, (0,0))
    check(resource.getrlimit(resource.RLIMIT_CORE) == (0,0), "core-limit")
    check(lib.prctl(4,0,0,0,0) == 0 and lib.prctl(3,0,0,0,0) == 0, "dumpable")
    return lib


def _protect(active, filesystem, options):
    check(filesystem in ("tmpfs","ramfs"), "non-ram-source")
    if active:
        check(filesystem == "ramfs" or "noswap" in options, "swappable-source")
        domain = _domain()
    lib = _disable_dumps()
    if active:
        _lock_memory(lib)
        check(_domain() == domain, "domain-changed")
    check(_swap_active() == active, "swap-changed")
    return "locked-domain" if active else "kernel-no-swap"


def _proof(fd):
    st = os.fstat(fd)
    check(stat.S_ISREG(st.st_mode) and st.st_uid == os.geteuid() and st.st_nlink == 1
          and stat.S_IMODE(st.st_mode) in (0o400,0o600) and 4 < st.st_size <= 4096, "source-metadata")
    mid = _mount(fd)
    line, = [x for x in Path("/proc/self/mountinfo").read_text().splitlines() if x.split()[0] == mid]
    fs, _, opts = line.split(" - ",1)[1].split()
    check((fs,_magic(fd)) in (("tmpfs",0x01021994),("ramfs",0x858458f6)), "non-ram-source")
    return _protect(_swap_active(),fs,opts.split(","))


def _standard_fd(path):
    # Pin each component. Never traverse a symlink or open a device for data.
    parts = os.fspath(path).split("/")
    check(len(parts) >= 3 and parts[0] == "" and
          all(x not in ("", ".", "..") and x.isprintable() for x in parts[1:]), "source-path")
    flags = os.O_PATH | os.O_CLOEXEC | os.O_NOFOLLOW
    parent = os.open("/", flags | os.O_DIRECTORY)
    try:
        for index, name in enumerate(parts[1:-1], 1):
            child = os.open(name, flags | os.O_DIRECTORY, dir_fd=parent)
            os.close(parent)
            parent = child
            st = os.fstat(parent)
            # A root-owned sticky ancestor such as /tmp may contain a private
            # directory. It is never acceptable as the immediate parent.
            sticky = index < len(parts)-2 and st.st_uid == 0 and st.st_mode & stat.S_ISVTX
            check(st.st_uid in (0,os.geteuid()) and (not st.st_mode & 0o022 or sticky),
                  "unsafe-parent")
        return os.open(parts[-1], flags, dir_fd=parent)
    finally:
        os.close(parent)


def _standard(path, probe):
    _disable_dumps()
    fd = _standard_fd(path)
    try:
        st = os.fstat(fd)
        check(stat.S_ISREG(st.st_mode) and stat.S_IMODE(st.st_mode) == 0o600
              and st.st_uid == os.geteuid() and st.st_nlink == 1 and 40 <= st.st_size <= 42,
              "source-metadata")
        check(_magic(fd) in _LOCAL, "unsupported-local-filesystem")
        with open(f"/proc/self/fd/{fd}", "rb", buffering=0) as stream:
            check(os.path.samestat(st,os.fstat(stream.fileno())), "source-changed")
            raw = stream.read(43)
            end = os.fstat(fd)
            check(len(raw) == st.st_size and st.st_ctime_ns == end.st_ctime_ns
                  and end.st_nlink == 1, "source-changed")
            check(re.fullmatch(rb"ghp_[A-Za-z0-9]{36}(?:\r?\n)?", raw), "token-format")
            return "standard-local" if probe else Credential(raw[:40].decode("ascii"), "project-pat")
    finally:
        os.close(fd)


def _open(path, probe, mode):
    check(type(mode) is str and mode in ("strict","standard"), "invalid-profile")
    if mode == "standard":
        return _standard(path,probe)
    # O_PATH inspects metadata without opening a device or reading any bytes.
    check(os.path.isabs(path) and os.path.realpath(path) == str(path), "source-path")
    fd = os.open(path, os.O_PATH | os.O_CLOEXEC | os.O_NOFOLLOW)
    try:
        mode = _proof(fd)
        original = os.fstat(fd)
        with open(f"/proc/self/fd/{fd}", "rb", buffering=0) as stream:
            check(os.path.samestat(original,os.fstat(stream.fileno())), "source-changed")
            if probe:
                return mode
            data = stream.read(4097)
            current = os.fstat(fd)
            check(len(data) == original.st_size and current.st_ctime_ns == original.st_ctime_ns,
                  "source-changed")
            value = data.decode("ascii").strip()
            check(value.startswith("ghp_") and len(value)>4 and value.isprintable() and " " not in value,
                  "token-format")
            return Credential(value,"project-pat")
    finally:
        os.close(fd)


def archive_token(config, reader):
    path = config["project_token_path"]
    mode = profile(config)
    if "rust_direct_repository_id" in config or config.get("_protected_archive_store") is not None:
        return memory_token(path,mode)
    check(PROFILE not in config, "unguarded-fallback")
    return reader(path).decode("utf-8").strip()


def readiness(path, mode="strict"):
    return _open(path,True,mode)


def memory_token(path, mode="strict"):
    return _open(path,False,mode)
