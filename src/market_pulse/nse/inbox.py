"""Validate EOD files placed in the project inbox and archive original bytes."""
from fnmatch import fnmatchcase
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

from . import download, load_raw, settings as S


def archive(body, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    first = target
    suffix = "".join(target.suffixes)
    stem = target.name.removesuffix(suffix)
    revision = 0
    while target.exists():
        if target.read_bytes() == body:
            return target
        revision += 1
        tag = "_corrected" if revision == 1 else f"_corrected_{revision}"
        target = first.with_name(stem + tag + suffix)
    with NamedTemporaryFile(dir=target.parent, suffix=".part", delete=False) as staged:
        staged.write(body)
        path = Path(staged.name)
    try:
        path.rename(target)
    finally:
        path.unlink(missing_ok=True)
    return target


def stage_delivery(body, day):
    src = next(source for source in download.SOURCES if source.key == "delivery")
    return archive(body, download.target_for(src, day))


def collect():
    """Read recognized files in the top level only. Keep the supplied files in place."""
    failures = []
    for file in sorted(S.path("inbox").iterdir()):
        if not file.is_file() or file.is_symlink():
            continue
        name = file.name
        if re.search(r"(?:bulk|block).*deal", name, flags=re.I) and file.suffix.lower() == ".csv":
            try:
                _, day = load_raw.read_deals(file)
                archive(file.read_bytes(), S.path("source_daily") / "bulk_block_deals" / f"{day:%Y-%m}" / name)
            except (OSError, ValueError, TypeError, load_raw.LoadError) as exc:
                failures.append(f"{name}: {exc}")
            continue
        for source in download.SOURCES:
            _, pattern, name_date, _, _ = load_raw.SOURCES[source.key]
            canonical = re.sub(r"_corrected(?:_\d+)?", "", name, flags=re.I)
            if not fnmatchcase(canonical.lower(), pattern.lower()):
                continue
            try:
                day = name_date(canonical)
                if day > S.today_ist():
                    raise ValueError("The report date is in the future.")
                target = download.target_for(source, day)
                if target.name.lower() != canonical.lower():
                    raise ValueError("Keep the original NSE filename.")
                body = file.read_bytes()
                source.check(body, day, download.previous_trading_day(day))
                saved = archive(body, target)
                S.progress(f"  Inbox {file.name}: {saved.name} is ready to load")
            except (OSError, ValueError, TypeError, download.CheckFailed) as exc:
                failures.append(f"{name}: {exc}")
            break
    return failures
