"""Decode one bounded receipt without extracting untrusted artifact paths."""

import io
import json
import stat
import sys
import zipfile

MAX_ARCHIVE = 1024 * 1024
MAX_RECEIPT = 65536


def decode(data, member):
    if member not in {
        "admission.json",
        "publication.json",
        "deployment-outcome.json",
    } or len(data) > MAX_ARCHIVE:
        raise ValueError("Invalid receipt artifact.")
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        items = archive.infolist()
        if len(items) != 1 or items[0].filename != member:
            raise ValueError("Unexpected artifact contents.")
        info = items[0]
        mode = info.external_attr >> 16
        if (
            info.is_dir()
            or stat.S_ISLNK(mode)
            or info.flag_bits & 1
            or info.file_size > MAX_RECEIPT
            or info.compress_size > MAX_ARCHIVE
        ):
            raise ValueError("Invalid receipt member.")

        def unique(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError("Duplicate receipt field.")
                result[key] = value
            return result

        def invalid_constant(_value):
            raise ValueError("Invalid JSON constant.")

        result = json.loads(
            archive.read(info), object_pairs_hook=unique, parse_constant=invalid_constant
        )
        if not isinstance(result, dict):
            raise TypeError("Receipt must be an object.")
        return result


def main():
    if len(sys.argv) != 2:
        raise ValueError("A receipt member is required.")
    data = sys.stdin.buffer.read(MAX_ARCHIVE + 1)
    print(json.dumps(decode(data, sys.argv[1]), separators=(",", ":"), allow_nan=False))


if __name__ == "__main__":
    main()
