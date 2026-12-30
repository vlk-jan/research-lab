"""Owner's terminal command to recover a broken lab.json without starting the app."""
import ctypes
import errno
import fcntl
import os
import shlex
import stat
import subprocess
import sys
import tempfile
import uuid

import project


def snapshot(path, folder=None):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            raise ValueError("Expected a regular file with no other links.")
        _metadata(fd)
        return f.read(), st.st_dev, st.st_ino, st.st_mtime_ns, st.st_ctime_ns, st.st_mode, st.st_uid, st.st_gid


def same_version(a, b):
    """An atomic exchange can change ctime, but not the contents, inode, mtime or mode."""
    return a[:4] + a[5:] == b[:4] + b[5:]


def _metadata(fd):
    """Fail closed on metadata we cannot reproduce, including inherited ACLs."""
    if sys.platform == "darwin":
        libc = ctypes.CDLL(None, use_errno=True)
        libc.acl_get_fd_np.restype = ctypes.c_void_p
        acl = libc.acl_get_fd_np(fd, 0x100)   # ACL_TYPE_EXTENDED
        if acl:
            libc.acl_free(ctypes.c_void_p(acl))
            raise ValueError("An access control list would not be preserved.")
        if ctypes.get_errno() != errno.ENOENT:
            raise ValueError("Cannot verify the access control list.")
        buf = ctypes.create_string_buffer(4096)
        n = libc.flistxattr(fd, buf, len(buf), 0)
        # macOS attaches provenance automatically to new files. It is managed by the OS.
        if n < 0 or set(buf.raw[:n].split(b"\0")) - {b"", b"com.apple.provenance"} or os.fstat(fd).st_flags:
            raise ValueError("Unsupported file attributes or flags.")
    elif sys.platform != "linux" or os.listxattr(fd):
        raise ValueError("Unsupported file attributes or access control list.")


def check_permissions(name, folder):
    """Only replace an ordinary writable file owned by the account running the Lab."""
    fd = os.open(name, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            raise ValueError("Expected a regular file with no other links.")
        if st.st_uid != os.geteuid() or st.st_mode & 0o7000 or st.st_mode & 0o600 != 0o600:
            raise ValueError("Expected a file the owner can read and write, with no special mode bits.")
        _metadata(fd)
        return st
    finally:
        os.close(fd)


def preserve_permissions(fd, original):
    """Preserve the exact owner, group and mode, or abandon the staged replacement."""
    if os.fstat(fd).st_gid != original.st_gid:
        os.fchown(fd, -1, original.st_gid)
    os.fchmod(fd, stat.S_IMODE(original.st_mode))
    st = os.fstat(fd)
    if (st.st_uid, st.st_gid, st.st_mode) != (original.st_uid, original.st_gid, original.st_mode):
        raise ValueError("Cannot preserve the owner, group and permissions.")
    _metadata(fd)


def exchange(folder, name, other_folder, other_name):
    """Atomically swap both names, keeping the displaced inode even if an editor just saved."""
    libc = ctypes.CDLL(None, use_errno=True)
    swap = getattr(libc, "renameatx_np" if sys.platform == "darwin" else "renameat2", None)
    if not swap or sys.platform not in ("darwin", "linux"):
        raise OSError(errno.ENOTSUP, "Atomic file exchange is unavailable")
    # Darwin RENAME_SWAP and Linux RENAME_EXCHANGE both use bit 1.
    if swap(folder, os.fsencode(name), other_folder, os.fsencode(other_name), 2) != 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))


def _private_folder(path):
    if project.inside(path, project.ROOT) or project.inside(path, project.LAB):
        raise ValueError("Choose a TMPDIR outside the project.")
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        st = os.fstat(fd)
        if st.st_uid != os.geteuid() or stat.S_IMODE(st.st_mode) != 0o700:
            raise ValueError("Expected a private temporary directory.")
        _metadata(fd)
        return fd
    except Exception:
        os.close(fd)
        raise


def recovery_folder(folder):
    """The owner can recover even a late write via an editor's still-open descriptor."""
    path = tempfile.mkdtemp(prefix="lab-recovery-")
    try:
        fd = _private_folder(path)
        if os.fstat(fd).st_dev != os.fstat(folder).st_dev:
            os.close(fd)
            raise ValueError("Choose a TMPDIR outside the project on the same filesystem as the Lab.")
        return path, fd
    except Exception:
        os.rmdir(path)
        raise


def edit(data):
    editor = shlex.split(os.environ.get("EDITOR", ""))
    if not editor:
        raise ValueError("Set EDITOR to an editor that waits until you finish.")
    with tempfile.TemporaryDirectory(prefix="lab-repair-") as tmp:
        os.close(_private_folder(tmp))
        path = os.path.join(tmp, "lab.json")
        with open(path, "xb") as f:
            os.fchmod(f.fileno(), 0o600)
            f.write(data)
        env = {k: v for k, v in os.environ.items() if k != "METACENTRUM_API_KEY"}
        if subprocess.run([*editor, path], cwd=tmp, env=env).returncode:
            raise ValueError("The editor did not finish successfully.")
        return snapshot(path)[0]


def _check_pending(folder):
    try:
        os.stat("state/settings.pending", dir_fd=folder, follow_symlinks=False)
    except FileNotFoundError:
        return
    raise ValueError("Check both files against state/settings.pending before editing.")


def mark_pending(state, path):
    # Publish only a complete pointer. A failed write must never block all future starts.
    name = ".settings-" + uuid.uuid4().hex
    fd = os.open(name, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=state)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            print(path, file=f)
            f.flush()
            os.fsync(f.fileno())
        os.link(name, project.PENDING, src_dir_fd=state, dst_dir_fd=state)
    finally:
        try:
            os.unlink(name, dir_fd=state)
        except OSError:
            pass  # The published marker must still be handled by its caller.


def run():
    if not project.writable(project.CONFIG):
        raise ValueError("Unsafe lab.json path.")
    folder = os.open(project.LAB, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        _check_pending(folder)
        before = snapshot("lab.json", folder)
        original = check_permissions("lab.json", folder)
        data = edit(before[0])
        _, problems = project.parse_config(data)
        if problems:
            raise ValueError("\n".join(problems))
        path, recovery = recovery_folder(folder)
        staged = state = None
        marked = False
        try:
            fd = os.open("lab.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=recovery)
            with os.fdopen(fd, "wb") as f:
                staged = os.fstat(fd)
                f.write(data)
                f.flush()
                preserve_permissions(fd, original)
                os.fsync(fd)
            # Settings uses the same lock. Never hold it through the interactive edit.
            fcntl.flock(folder, fcntl.LOCK_EX | fcntl.LOCK_NB)
            _check_pending(folder)
            if not os.path.samestat(os.stat(project.LAB), os.fstat(folder)) or snapshot("lab.json", folder) != before:
                raise ValueError("The original changed during editing. Run lab repair again.")
            try:
                os.mkdir("state", 0o700, dir_fd=folder)
            except FileExistsError:
                pass
            state = os.open("state", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=folder)
            mark_pending(state, path)
            marked = True
            exchange(folder, "lab.json", recovery, "lab.json")
            print("Replaced lab.json. Previous file retained at", os.path.join(path, "lab.json"), flush=True)
            try:
                unchanged = same_version(before, snapshot("lab.json", recovery))
            except (OSError, ValueError):
                unchanged = False
            if not unchanged:
                raise SystemExit("Another save raced the replacement. Check the retained file before removing state/settings.pending.")
            os.unlink(project.PENDING, dir_fd=state)
        except BaseException as exc:
            # A signal can arrive between the kernel swap and Python resuming. Never
            # delete the displaced file on the strength of a flag set after exchange.
            try:
                current = os.stat("lab.json", dir_fd=recovery, follow_symlinks=False)
            except OSError:
                current = None
            # A signal can also arrive after linking the marker, before mark_pending returns.
            if state is not None and not marked:
                _check_pending(folder)
            if staged and current and os.path.samestat(staged, current):
                if marked:
                    os.unlink(project.PENDING, dir_fd=state)
                os.unlink("lab.json", dir_fd=recovery)
                os.rmdir(path)
            elif not isinstance(exc, SystemExit):
                raise SystemExit(f"Check lab.json and the recovery folder {path}. The exchange may have completed.") from exc
            raise
        finally:
            if state is not None:
                os.close(state)
            os.close(recovery)
    finally:
        os.close(folder)
