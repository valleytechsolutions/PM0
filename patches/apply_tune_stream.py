#!/usr/bin/env python3
"""Forward upstream HF tune value updates to its embedded Python stream callback.

The selected PM0 client already owns the device. Its Python console_stream API
can reuse that connection, but upstream print_progress() writes value samples
directly to stdout. Apply this exact checked source change before compiling so
theremin.py receives each sample without opening a competing client process.
"""

from pathlib import Path
import hashlib
import sys


TUNE_SOURCE = Path("client/src/ui.c")
PM3_HEADER = Path("client/include/pm3.h")
# v4.23346 (dc0110c29d320e04b37ea436ee2924901407ae72) predates the
# embedded output callback. Keep this reviewed stable source unmodified.
STABLE_UI_SHA256 = "9a5404730a14280f719f5ea18d1a7f38f80d51123173d236fd6210312842c909"
STABLE_PM3_HEADER_SHA256 = "2d829b5501c0da780aade79e409afd96dc603d39f64f192c9b953d40ca7da7f6"
ORIGINAL_VALUE_CASE = '''        case STYLE_VALUE: {
            printf("[" _YELLOW_("=")"] %"PRIu64" mV / %2u V / %2u Vmax   \\r", count, (uint32_t)(count / 1000), (uint32_t)(max / 1000));
            break;
        }
'''
STREAM_VALUE_CASE = '''        case STYLE_VALUE: {
            printf("[" _YELLOW_("=")"] %"PRIu64" mV / %2u V / %2u Vmax   \\r", count, (uint32_t)(count / 1000), (uint32_t)(max / 1000));
            // PM0: expose value samples to embedded console_stream scripts.
            char sample[96];
            snprintf(sample, sizeof(sample), "[=] %"PRIu64" mV / %2u V / %2u Vmax",
                     count, (uint32_t)(count / 1000), (uint32_t)(max / 1000));
            pthread_mutex_lock(&g_print_lock);
            output_cb_emit(sample, false, true);
            pthread_mutex_unlock(&g_print_lock);
            break;
        }
'''


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def apply(source_root: Path) -> Path | None:
    path = Path(source_root) / TUNE_SOURCE
    original = path.read_text(encoding="utf-8")
    header = Path(source_root) / PM3_HEADER
    if (original.count(ORIGINAL_VALUE_CASE) != 1
            or "pthread_mutex_t g_print_lock" not in original):
        raise RuntimeError("Upstream HF tuning output changed; review PM0 stream adaptation")
    if "static void output_cb_emit(" not in original:
        if (header.is_file() and _sha256(path) == STABLE_UI_SHA256
                and _sha256(header) == STABLE_PM3_HEADER_SHA256
                and "pm3_console_stream" not in header.read_text(encoding="utf-8")):
            return None
        raise RuntimeError("Upstream HF tuning output changed; review PM0 stream adaptation")
    if not header.is_file() or "pm3_console_stream" not in header.read_text(encoding="utf-8"):
        raise RuntimeError("Upstream embedded stream API changed; review PM0 stream adaptation")
    path.write_text(original.replace(ORIGINAL_VALUE_CASE, STREAM_VALUE_CASE, 1), encoding="utf-8")
    return path


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("Usage: apply_tune_stream.py <upstream-checkout>", file=sys.stderr)
        return 2
    try:
        result = apply(Path(argv[1]))
        print(result if result is not None else
              "Reviewed stable upstream has no embedded stream API; retaining upstream HF tune output")
        return 0
    except (OSError, RuntimeError) as exc:
        print(f"PM0 tune stream not applied: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
