"""Preview or explicitly apply local-only crops to ONE existing review.

python pipeline/recrop_review.py --slug 001_Example --pdf /absolute/paper.pdf
Add --preview-dir /tmp/new-preview to retain images; add --apply to publish.
With --apply, use --no-backup to skip saving permanent copies. --partial
leaves any figures that could not be extracted in place.
Only existing figN.png/webp files and the inline image payload can change.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import unicodedata
from urllib.parse import unquote
import uuid

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
FIGURE = re.compile(r"fig([1-9][0-9]*)\.(png|webp)")
PAYLOAD = "_figs_inline.js"
MAX_FILE = 64 * 1024 * 1024


def _checked(root, path, *, missing=False):
    """Refuse symlinks, including directory components beneath our fixed root."""
    relative = path.relative_to(root)
    current = root
    for part in relative.parts:
        current /= part
        try:
            mode = current.lstat().st_mode
        except FileNotFoundError:
            if missing:
                continue
            raise ValueError("필수 파일 또는 폴더가 없습니다.") from None
        if stat.S_ISLNK(mode):
            raise ValueError("심볼릭 링크 경로는 변경하지 않습니다.")
    return path


def _read(root, path, *, optional=False):
    _checked(root, path, missing=optional)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        if optional:
            return None
        raise ValueError("필수 파일이 없습니다.") from None
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_FILE:
            raise ValueError("일반 파일이 아니거나 파일이 너무 큽니다.")
        return stream.read(MAX_FILE + 1)


def _words(text):
    return re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", text).casefold())


def _identity(pdf, text, review):
    import fitz
    try:
        document = fitz.open(pdf)
    except fitz.FileDataError:
        raise ValueError("원본 파일을 PDF 형식으로 읽을 수 없습니다.") from None
    with document:
        if not document.is_pdf:
            raise ValueError("원본 파일이 PDF 형식이 아닙니다. 논문 PDF를 지정하세요.")
        if document.needs_pass or not len(document):
            raise ValueError("PDF 내용을 읽을 수 없습니다.")
        first = document[0].get_text()
    source = set(word for word in _words(first) if len(word) >= 3)
    local = set(_words(text[:40000]))
    title = re.search(r"^#\s+(.+)$", review, re.M)
    title_words = set(_words(title[1])) if title else set()
    first_words = set(_words(first))
    if (len(source) < 20 or len(source & local) / len(source) < 0.85
            or len(title_words) < 2
            or len(title_words & first_words) / len(title_words) < 0.8):
        raise ValueError("PDF 첫 페이지가 기존 text.md 및 리뷰 제목과 일치하지 않아 중단했습니다.")


def _extract(pdf, stage):
    from run_update_force import extract_figures
    # Read actual files afterwards: the return value omits figures 6–20.
    extract_figures(str(pdf), str(stage), validate_with_gemini=False)


def _payload(stage, html):
    from review_to_html import write_figure_payload
    write_figure_payload(str(stage), html)


@contextmanager
def _locks(root, paper):
    """Same lock inodes/order as local_review, without following lock symlinks."""
    import fcntl
    descriptors = []
    try:
        for path, operation in (
            (paper.parent / ".corpus-operation.flock", fcntl.LOCK_SH),
            (paper.parent / f".{paper.name}.local-review.lock", fcntl.LOCK_EX),
        ):
            _checked(root, path, missing=True)
            fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
            descriptors.append(fd)
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError("잠금 파일이 일반 파일이 아닙니다.")
            try:
                fcntl.flock(fd, operation | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError("현재 리뷰 또는 코퍼스 작업이 진행 중입니다. 완료 후 다시 시도하세요.") from None
        if (paper / ".corpus-reservation.json").exists():
            raise ValueError("아직 등록 중인 리뷰는 변경하지 않습니다.")
        yield
    finally:
        for fd in reversed(descriptors):
            os.close(fd)


def _atomic(root, path, data, mode=0o600, *, mtime_ns=None):
    _checked(root, path, missing=True)
    fd, name = tempfile.mkstemp(prefix=".recrop-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fchmod(stream.fileno(), mode)
            if mtime_ns is not None:
                os.utime(stream.fileno(), ns=(os.fstat(stream.fileno()).st_atime_ns, mtime_ns))
            os.fsync(stream.fileno())
        _checked(root, path, missing=True)
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def _backup(root, paper, observed, changes):
    parent = root / ".cache" / "review-recrop" / paper.name
    _checked(root, parent, missing=True)
    parent.mkdir(parents=True, exist_ok=True)
    folder = parent / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + uuid.uuid4().hex[:12])
    folder.mkdir(mode=0o700)
    for relative in changes:
        if observed[relative] is not None:
            destination = folder / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(observed[relative])
    (folder / "manifest.json").write_text(json.dumps({
        "slug": paper.name,
        "files": {name: {"before": hashlib.sha256(observed[name]).hexdigest() if observed[name] is not None else None,
                         "after": hashlib.sha256(data).hexdigest() if data is not None else None}
                  for name, data in changes.items()},
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    return str(folder)


def _apply(root, paper, observed, changes, mtimes, *, backup=True):
    with _locks(root, paper):
        for relative, original in observed.items():
            if _read(root, paper / relative, optional=original is None) != original:
                raise ValueError("미리보기 중 원본이 바뀌었습니다. 다시 실행하세요.")
        # Rollback uses the original bytes in observed even when saving a
        # separate backup was explicitly disabled.
        metadata = {}
        for relative in changes:
            if observed[relative] is not None:
                target = paper / relative
                info = target.stat(follow_symlinks=False)
                metadata[relative] = info
        backup_dir = _backup(root, paper, observed, changes) if backup else None
        attempted = []
        try:
            for relative, data in changes.items():
                target = paper / relative
                if _read(root, target, optional=observed[relative] is None) != observed[relative]:
                    raise ValueError("적용 중 원본이 바뀌었습니다. 다시 실행하세요.")
                attempted.append(relative)
                if data is None:
                    _checked(root, target)
                    target.unlink()
                else:
                    mode = stat.S_IMODE(metadata[relative].st_mode) if relative in metadata else 0o600
                    _atomic(root, target, data, mode,
                            mtime_ns=mtimes.get(relative))
        except BaseException:
            for relative in reversed(attempted):
                target = paper / relative
                original = observed[relative]
                if original is None:
                    _checked(root, target, missing=True)
                    target.unlink(missing_ok=True)
                else:
                    info = metadata[relative]
                    # A failed atomic write may not have replaced the inode.
                    # Retrying that write would block earlier restores.
                    if target.exists() and os.path.samestat(target.lstat(), info):
                        continue
                    _atomic(root, target, original, stat.S_IMODE(info.st_mode))
                    os.utime(target, ns=(info.st_atime_ns, info.st_mtime_ns), follow_symlinks=False)
            raise
        return backup_dir


def recrop(slug, pdf, *, figures=None, apply=False, preview_dir=None, root=ROOT,
           backup=True, partial=False):
    """The root override is for isolated tests; CLI always uses this checkout."""
    from PIL import Image
    root = Path(root).resolve(strict=True)
    if (not isinstance(slug, str) or not re.fullmatch(r"[0-9]+_[^/\\\x00]+", slug)
            or any(character in slug for character in ("\n", "\r"))):
        raise ValueError("전체 리뷰 슬러그를 정확히 지정하세요.")
    paper = _checked(root, root / "docs" / "papers" / slug)
    folder = _checked(root, paper / "figures")
    pdf = Path(pdf).expanduser()
    if not pdf.is_absolute() or pdf.is_symlink() or not pdf.is_file():
        raise ValueError("실제 PDF 일반 파일의 절대 경로가 필요합니다.")
    pdf = pdf.resolve(strict=True)
    pdf_stamp = (pdf.stat().st_size, pdf.stat().st_mtime_ns)
    observed = {name: _read(root, paper / name) for name in ("review.md", "text.md", "index.html")}
    _identity(pdf, observed["text.md"].decode("utf-8"), observed["review.md"].decode("utf-8"))
    html = observed["index.html"].decode("utf-8")
    observed[PAYLOAD] = _read(root, paper / PAYLOAD, optional=True)
    names = sorted(path.name for path in folder.iterdir() if FIGURE.fullmatch(path.name))
    selected = set(figures) if figures is not None else {int(FIGURE.fullmatch(name)[1]) for name in names}
    if not selected or any(type(number) is not int or number < 1 for number in selected):
        raise ValueError("재크롭할 기존 그림 번호를 지정하세요.")
    if selected - {int(FIGURE.fullmatch(name)[1]) for name in names}:
        raise ValueError("요청한 그림 번호가 기존 리뷰 폴더에 없습니다.")
    names = [name for name in names if int(FIGURE.fullmatch(name)[1]) in selected]
    # All inline-image inputs must be safe, including manually named assets.
    refs = {unquote(src) for src in re.findall(r'<img[^>]+src="(figures/[^"]+)"', html)}
    for relative in refs | {"figures/" + name for name in names}:
        if len(Path(relative).parts) != 2 or Path(relative).parent != Path("figures") or "\\" in relative:
            raise ValueError("HTML 그림 참조에 안전하지 않은 경로가 있습니다.")
        observed[relative] = _read(root, paper / relative)
    preview = None
    if preview_dir is not None:
        preview = Path(preview_dir).expanduser().absolute()
        if preview.exists() or preview.is_symlink() or preview.resolve().is_relative_to(root):
            raise ValueError("미리보기는 저장소 밖의 새 폴더를 지정하세요.")
        if not preview.parent.is_dir():
            raise ValueError("미리보기 상위 폴더가 없습니다.")
    with tempfile.TemporaryDirectory(prefix="paper-recrop-") as temporary:
        stage = Path(temporary)
        extracted = stage / "extracted"
        extracted.mkdir()
        _extract(pdf, extracted)
        if pdf_stamp != (pdf.stat().st_size, pdf.stat().st_mtime_ns):
            raise ValueError("추출 중 PDF가 바뀌었습니다. 다시 실행하세요.")
        publish = stage / "publish"
        (publish / "figures").mkdir(parents=True)
        for relative in refs:
            (publish / relative).write_bytes(observed[relative])
        changes, dimensions, missing = {}, {}, []
        for name in names:
            number, extension = FIGURE.fullmatch(name).groups()
            source = extracted / "figures" / f"fig{number}.png"
            _checked(stage, source, missing=partial)
            if partial and not source.exists():
                missing.append(name)
                continue
            with Image.open(source) as image:
                image.load()
                if min(image.size) < 16 or image.width * image.height > 80_000_000:
                    raise ValueError("새 그림의 크기가 유효하지 않습니다.")
                dimensions[name] = list(image.size)
                destination = publish / "figures" / name
                image.save(destination, "PNG" if extension == "png" else "WEBP", **({"quality": 90} if extension == "webp" else {}))
            relative = "figures/" + name
            data = destination.read_bytes()
            if data != observed[relative]:
                changes[relative] = data
        # The inline payload's cache key includes each referenced image's
        # mtime. Match the final files, including any unselected manual assets.
        for relative in refs - changes.keys():
            info = (paper / relative).stat(follow_symlinks=False)
            os.utime(publish / relative, ns=(info.st_atime_ns, info.st_mtime_ns))
        mtimes = {}
        if dimensions:
            _payload(publish, html)
            mtimes = {name: (publish / name).stat().st_mtime_ns for name in changes}
            payload = (publish / PAYLOAD).read_bytes() if (publish / PAYLOAD).exists() else None
            if (changes or refs) and payload != observed[PAYLOAD]:
                changes[PAYLOAD] = payload
        if preview is not None:
            preview.mkdir(mode=0o700)
            for name in dimensions:
                (preview / name).write_bytes((publish / "figures" / name).read_bytes())
        if pdf.is_symlink() or pdf_stamp != (pdf.stat().st_size, pdf.stat().st_mtime_ns):
            raise ValueError("미리보기 중 PDF가 바뀌었습니다. 다시 실행하세요.")
        backup_dir = _apply(root, paper, observed, changes, mtimes, backup=backup) if apply and changes else None
    return {"status": "applied" if apply and changes else "unchanged" if apply else "preview",
            "slug": slug, "figures": dimensions, "changed": list(changes),
            "preview_dir": str(preview) if preview else None, "backup": backup_dir,
            **({"missing": missing} if partial else {})}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--slug", required=True)
    parser.add_argument("--pdf", required=True)
    parser.add_argument("--figures", help="기존 그림 번호, 예: 1,5,6 (기본: 모두)")
    parser.add_argument("--preview-dir", help="저장소 밖의 새 미리보기 폴더")
    parser.add_argument("--apply", action="store_true", help="기존 그림에 적용 (기본 백업)")
    parser.add_argument("--no-backup", dest="backup", action="store_false", help="기존 파일을 별도로 저장하지 않음")
    parser.add_argument("--partial", action="store_true", help="추출되지 않은 그림은 원본을 유지")
    args = parser.parse_args()
    try:
        figures = [int(number) for number in args.figures.split(",")] if args.figures is not None else None
        result = recrop(args.slug, args.pdf, figures=figures, apply=args.apply, preview_dir=args.preview_dir,
                        backup=args.backup, partial=args.partial)
    except (ValueError, OSError) as exc:
        parser.exit(1, f"재크롭 중단: {exc}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    from _env_guard import force_py312
    force_py312()
    main()
