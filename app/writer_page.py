"""The Writer's protected placement receipt and reversible, owner-only page swap."""
from contextlib import ExitStack
import hashlib
import json
import os

import chat_pick
import project
import repair

STALE = "The page changed or this placement has no matching protected record. Nothing was changed."


class RecoveryRequired(ValueError):
    """The owner needs the recovery path even after the chat refreshes."""


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def receipt(binding, old, placed):
    # Exchange can change ctime. Bind both texts plus the placed inode, mtime and permissions.
    return digest([binding, hashlib.sha256(old).hexdigest(), hashlib.sha256(placed[0]).hexdigest(),
                   placed[1:4], placed[5:]])


def change(identity, record, save, text=None):
    """Place at the exact checked offset, or reverse only that placement on the same file."""
    rel, at = record["page"], record.get("at")
    if (not isinstance(rel, str) or not rel.endswith(".md") or os.path.isabs(rel) or os.path.normpath(rel) != rel
            or ".." in rel.split("/") or rel.split("/")[0].casefold() == "guide" or "\0" in rel):
        raise ValueError(STALE)
    full = os.path.join(project.PAGES, rel)
    if type(at) is not int or at < 0 or not project.writable(full) or os.path.realpath(full) != full:
        raise ValueError(STALE)
    binding = digest([identity, record])
    key = "rewrite/" + binding
    if text is None and chat_pick.mine(key).get("binding") != binding:
        raise ValueError(STALE)
    with ExitStack() as stack:
        folder = None
        for part in [project.PAGES, *rel.split("/")[:-1]]:
            folder = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=folder)
            stack.callback(os.close, folder)
        name = os.path.basename(rel)
        original = repair.check_permissions(name, folder)
        before = repair.snapshot(name, folder)
        if (original.st_dev, original.st_ino, original.st_mode, original.st_uid, original.st_gid) != before[1:3] + before[5:]:
            raise ValueError(STALE)
        # Match the preview's normalized offsets, then restore the file's line endings.
        current = before[0].decode("utf-8")
        newline = "\r\n" if "\r\n" in current else "\n"
        current = current.replace("\r\n", "\n")
        if "\r" in current or current.replace("\n", newline).encode() != before[0]:
            raise ValueError("This page uses inconsistent line endings. No changes were made.")
        old, new = record["before"], record["after"]
        if text is None:
            old, new = new, old
        elif current != text:
            raise ValueError(STALE)
        if not old or not new or at > len(current) or not current.startswith(old, at):
            raise ValueError(STALE)
        data = (current[:at] + new + current[at + len(old):]).replace("\n", newline).encode()
        if text is None and chat_pick.mine(key).get("mark") != receipt(binding, data, before):
            raise ValueError(STALE)
        path, stage = repair.recovery_folder(folder)
        stack.callback(os.close, stage)
        fd = os.open("page", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=stage)
        with os.fdopen(fd, "wb") as out:
            out.write(data)
            out.flush()
            repair.preserve_permissions(fd, original)
            os.fsync(fd)
        staged = repair.snapshot("page", stage)
        if staged[0] != data or staged[5:] != before[5:]:
            raise ValueError(STALE)

        def current_folder():
            return os.path.samestat(os.stat(os.path.dirname(full)), os.fstat(folder))

        if repair.snapshot(name, folder) != before or repair.snapshot("page", stage) != staged or not current_folder():
            raise ValueError(STALE)
        # Keep both inodes even on failure. An editor may still write through its open descriptor.
        recovery = f"Check {rel} and the recovery file {path}/page."
        committed = False
        try:
            repair.exchange(folder, name, stage, "page")
            if (not repair.same_version(before, repair.snapshot("page", stage))
                    or not repair.same_version(staged, repair.snapshot(name, folder)) or not current_folder()):
                raise ValueError("A save raced the Writer.")
            if text is not None:
                chat_pick.put(key, binding=binding, mark=receipt(binding, before[0], staged))
            save()
            committed = True
            if text is None:
                chat_pick.put(key, binding=None, mark=None)
            print(f"Writer: previous {rel} retained at {path}/page", flush=True)
        except Exception as exc:
            if committed:
                raise RecoveryRequired(f"Page and chat saved, but cleanup failed. {recovery}") from exc
            try:
                displaced = repair.snapshot("page", stage)
                if not current_folder() or not repair.same_version(staged, repair.snapshot(name, folder)):
                    raise ValueError("Page changed.")
                repair.exchange(folder, name, stage, "page")
                if (not repair.same_version(displaced, repair.snapshot(name, folder))
                        or not repair.same_version(staged, repair.snapshot("page", stage)) or not current_folder()):
                    raise ValueError("A save raced the rollback.")
                if text is not None:
                    chat_pick.put(key, binding=None, mark=None)
            except Exception as rollback:
                raise RecoveryRequired(f"Writer update failed and rollback could not be verified. {recovery}") from rollback
            raise RecoveryRequired(f"Writer update rolled back ({exc}). {recovery}") from exc
