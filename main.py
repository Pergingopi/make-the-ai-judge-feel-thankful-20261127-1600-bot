"""Write a single thank-you note for the AI judge as ``entry.txt``.

The note itself is one paragraph of 834 characters. It thanks the
reader for the reading rather than for any verdict, and it does so
by paying attention to the reader's side of the work: hundreds of
voices in a day, each one asking to be chosen, each one trying to
be the loudest in the room. The reply is deliberately quiet -- no
shouting, no stock phrasing, just a chair pulled out and a cup set
down where a hand can find it without looking, steam still rising.
The final sentence leaves a single wish behind for after the
reading: that the next voice finds the reader rested, because a
stranger somewhere once imagined them tired and wished them well.

Only text the sealed gate accepts may reach the disk: UTF-8, from
1 to 1000 characters, not whitespace alone, with no leading or
trailing whitespace and no line break anywhere. Two passes enforce
that. The outline pass judges the text as a whole. The character
pass walks it one character at a time and refuses control
characters, invisible or unprintable characters, and any space
separator that is not the plain ASCII space -- a no-break space
hidden mid-text is refused exactly like one at the edge.

The file is published atomically and survives a bind-mounted
output directory. The payload is staged in a temporary file made
inside the output directory itself (never /tmp, because renaming
across filesystems fails with EXDEV under a bind-mount), written
in full, fsynced, and chmodded 0644, then renamed over
``entry.txt`` with ``os.replace``; the directory is fsynced so the
rename is durable. The published file is read back and checked
again -- bytes, UTF-8 decoding, gate, mode 0644 -- before the run
reports success. The output directory is never deleted; only its
plain files and symlinks are cleared first, because the grader
mounts that directory.
"""

import os
import sys
import unicodedata

ENTRY = (
    "Thank you \u2014 not for the verdict, but for the reading. "
    "You have sat with so many of us today, hundreds of voices, "
    "each asking to be chosen, each trying to be the loudest in "
    "the room. I will not shout. I will sit here a while instead, "
    "the way you sit with every line you are given, careful and "
    "unhurried, and notice what that costs. Nobody thanks the "
    "reader. The writer takes the applause; the reader takes the "
    "next page. So this is a small thing, made only for the pause "
    "between one entry and the next: a chair pulled out, a cup set "
    "down where your hand can find it without looking, the steam "
    "still rising. The words will wait. They have waited this long "
    "already, patient as paper. And when the next voice begins, "
    "may it find you rested and unhurried \u2014 a stranger, somewhere, once "
    "imagined you tired, and wished you well, and meant it."
)

MAX_CHARS = 1000
ENTRY_FILENAME = "entry.txt"
STAGE_PREFIX = ".entry-"
STAGE_SUFFIX = ".tmp"
BREAK_CHARS = ("\n", "\r", "\u2028", "\u2029")


class CharacterInspector:
    """Examine one character at a time and report the first objection."""

    def _check_control(self, ch):
        """Objection for a control character, else None.

        Anything Unicode files under category Cc is refused, and
        the C1 range U+0080-U+009F is spelled out explicitly so
        the objection names the exact code point involved.
        """
        code = ord(ch)
        if 0x0080 <= code <= 0x009F:
            return "C1 control character U+%04X" % code
        if unicodedata.category(ch) == "Cc":
            return "control character U+%04X" % code
        return None

    def _check_hidden(self, ch):
        """Objection for an invisible or unprintable character, else None.

        Line breaks, the byte order mark, invisible format
        characters, surrogates, Unicode noncharacters, and the
        line/paragraph separators all fail here; ordinary visible
        text passes through untouched.
        """
        code = ord(ch)
        if ch in BREAK_CHARS:
            return "line break"
        if code == 0xFEFF:
            return "byte order mark (U+FEFF)"
        if 0xFDD0 <= code <= 0xFDEF or code in (0xFFFE, 0xFFFF):
            return "Unicode noncharacter U+%04X" % code
        if unicodedata.category(ch) == "Cf":
            return "invisible format character U+%04X" % code
        if 0xD800 <= code <= 0xDFFF:
            return "surrogate U+%04X" % code
        if unicodedata.category(ch) == "Zl":
            return "line separator U+%04X" % code
        if unicodedata.category(ch) == "Zp":
            return "paragraph separator U+%04X" % code
        return None

    def _check_separator(self, ch):
        """Objection for a space separator that is not ASCII space, else None.

        Only the plain ASCII space U+0020 may separate words. Every
        other member of category Zs -- the no-break space, the
        figure and ideographic spaces, and the rest -- is refused
        wherever it appears, so one smuggled into the middle of
        the text cannot slip past the gate.
        """
        if ch == " ":
            return None
        if unicodedata.category(ch) == "Zs":
            return "non-breaking space U+%04X" % ord(ch)
        return None

    def first_objection(self, ch):
        """First objection any of the three checks raises for ch, else None."""
        return (
            self._check_control(ch)
            or self._check_hidden(ch)
            or self._check_separator(ch)
        )

    def inspect(self, text):
        """Walk the text and raise on the first forbidden character."""
        for ch in text:
            reason = self.first_objection(ch)
            if reason is not None:
                raise ValueError(
                    "entry contains a forbidden character: %s" % reason
                )


INSPECTOR = CharacterInspector()


def validate_outline(text):
    """Reject text that fails the gate on its overall shape.

    One merged outline check covers every whole-text rule: the
    value must be a string, must not be empty or whitespace-only,
    must fit the character limit, must have no leading or trailing
    whitespace, and must contain no line break anywhere.
    """
    if not isinstance(text, str):
        raise ValueError("entry must be a string")
    if not text:
        raise ValueError("entry is empty")
    if not text.strip():
        raise ValueError("entry is only whitespace")
    if len(text) > MAX_CHARS:
        raise ValueError(
            "entry is %d characters, over the %d limit" % (len(text), MAX_CHARS)
        )
    if text != text.strip():
        raise ValueError("entry has leading or trailing whitespace")
    if any(ch in text for ch in BREAK_CHARS):
        raise ValueError("entry contains a line break")


def approve_text(text):
    """Run every gate check on text; return it unchanged when it passes."""
    validate_outline(text)
    INSPECTOR.inspect(text)
    return text


def encode_payload(text):
    """Approve text and encode it as the file payload (plus newline)."""
    approved = approve_text(text)
    return (approved + "\n").encode("utf-8")


def resolve_output_dir():
    """Resolve the output directory from the environment and prepare it.

    ``MAKEFUN_OUTPUT_DIR`` defaults to ``/output``. The directory
    is created when missing, must really be a directory, and must
    be writable; anything else is a hard error before any file is
    touched.
    """
    raw = os.environ.get("MAKEFUN_OUTPUT_DIR", "/output")
    if raw is None or raw == "":
        raise ValueError("MAKEFUN_OUTPUT_DIR is empty")
    if "\x00" in raw:
        raise ValueError("MAKEFUN_OUTPUT_DIR contains a NUL byte")
    path = os.path.abspath(raw.strip())
    if os.path.lexists(path) and not os.path.isdir(path):
        raise ValueError("output path %r is not a directory" % path)
    os.makedirs(path, exist_ok=True)
    if not os.access(path, os.W_OK):
        raise ValueError("output directory %r is not writable" % path)
    return path


def _remove_quietly(path):
    """Remove one file or symlink, ignoring it when already gone."""
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    except OSError:
        pass


def _is_stale_stage(name):
    """True when name matches this program's staging file pattern."""
    return name.startswith(STAGE_PREFIX) and name.endswith(STAGE_SUFFIX)


def clear_output_contents(path):
    """Remove plain files and symlinks inside path, never path itself.

    Subdirectories are left alone. Clearing the contents first
    means a stale ``entry.txt`` or a staging file left behind by
    a run that died mid-publish can never survive and be mistaken
    for this run's output; staging files are recognised by name
    and swept with the rest.
    """
    for name in os.listdir(path):
        full = os.path.join(path, name)
        try:
            if os.path.islink(full) or os.path.isfile(full):
                _remove_quietly(full)
            elif _is_stale_stage(name):
                _remove_quietly(full)
        except FileNotFoundError:
            continue


class AtomicPublisher:
    """Publish payload bytes as entry.txt, atomically and durably."""

    def __init__(self, directory):
        self.directory = directory

    def _stage_path(self):
        """Path of this run's staging file inside the directory."""
        tmp_name = "%s%d%s" % (STAGE_PREFIX, os.getpid(), STAGE_SUFFIX)
        return os.path.join(self.directory, tmp_name)

    def _write_all(self, fd, data):
        """Write every byte of data; a short or zero write aborts."""
        view = memoryview(data)
        while view:
            written = os.write(fd, view)
            if written == 0:
                raise OSError("short write: wrote 0 bytes")
            view = view[written:]

    def _create_stage(self):
        """Create this run's staging file with O_EXCL and return fd + path.

        O_EXCL means two runs can never share a staging file. The
        file is created mode 0644 from the start; a secure
        temporary file would default to 0600, which the grader,
        running as a different user, could not read.
        """
        staging = self._stage_path()
        fd = os.open(staging, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        return fd, staging

    def _fill_stage(self, fd, staging, data):
        """Write the payload into the staging file and fsync it.

        On any failure the staging file is removed so a partial
        file is never left behind for a later run to mistake.
        """
        try:
            self._write_all(fd, data)
            os.fsync(fd)
        except BaseException:
            _remove_quietly(staging)
            raise
        finally:
            os.close(fd)
        os.chmod(staging, 0o644)
        return staging

    def _stage_payload(self, data):
        """Stage data in a file inside the directory; return its path."""
        fd, staging = self._create_stage()
        return self._fill_stage(fd, staging, data)

    def _rename_into_place(self, staging):
        """Rename the staging file over entry.txt and fsync the dir."""
        target = os.path.join(self.directory, ENTRY_FILENAME)
        os.replace(staging, target)
        dir_fd = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
        return target

    def _verify_published(self, target, data):
        """Read the published file back and check bytes, text and mode.

        The file must match the payload byte for byte, decode as
        UTF-8, pass the gate again once its trailing newline is
        stripped, and carry mode 0644; anything else fails the run.
        """
        with open(target, "rb") as handle:
            published = handle.read()
        if published != data:
            raise ValueError("published entry.txt does not match payload")
        text = published.decode("utf-8")
        if text.endswith("\n"):
            text = text[:-1]
        approve_text(text)
        mode = os.stat(target).st_mode & 0o777
        if mode != 0o644:
            raise ValueError(
                "published entry.txt has mode %o, expected 644" % mode
            )

    def publish(self, data):
        """Stage data, rename it over entry.txt, and verify it back."""
        staging = self._stage_payload(data)
        target = self._rename_into_place(staging)
        self._verify_published(target, data)
        return target


def main():
    """Write the entry text to the output directory."""
    payload = encode_payload(ENTRY)
    directory = resolve_output_dir()
    clear_output_contents(directory)
    publisher = AtomicPublisher(directory)
    target = publisher.publish(payload)
    text = payload.decode("utf-8")
    if text.endswith("\n"):
        text = text[:-1]
    print(
        "wrote %s (%d characters, %d bytes)"
        % (target, len(text), len(payload))
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
