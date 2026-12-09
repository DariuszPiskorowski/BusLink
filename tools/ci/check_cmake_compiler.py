"""Check which C compiler CMake actually configured for a build tree.

With a toolchain file, CMAKE_C_COMPILER is not necessarily stored in CMakeCache.txt; the
authoritative record is CMakeFiles/<cmake version>/CMakeCCompiler.cmake, which contains
set(CMAKE_C_COMPILER "<path>") and set(CMAKE_C_COMPILER_ID "GNU").

Usage: python tools/ci/check_cmake_compiler.py BUILD_DIR --expect /usr/bin/arm-none-eabi-gcc [--id GNU]
Exits non-zero unless exactly one CMakeCCompiler.cmake exists and its compiler resolves
(realpath) to the same file as --expect.
"""
from __future__ import annotations

import argparse
import os
import pathlib
import re
import sys

SET_LINE = re.compile(r'^\s*set\(\s*(CMAKE_C_COMPILER(?:_ID|_VERSION)?)\s+"([^"]*)"\s*\)', re.M)


class CompilerError(Exception):
    pass


def configured_compiler(build_dir: pathlib.Path) -> dict[str, str]:
    files = sorted(build_dir.glob("CMakeFiles/*/CMakeCCompiler.cmake"))
    if len(files) != 1:
        raise CompilerError(f"expected exactly one CMakeFiles/*/CMakeCCompiler.cmake in {build_dir}, "
                            f"found {len(files)}")
    values = {name: value for name, value in SET_LINE.findall(files[0].read_text(encoding="utf-8"))}
    if not values.get("CMAKE_C_COMPILER"):
        raise CompilerError(f"{files[0]} does not set CMAKE_C_COMPILER")
    values["file"] = str(files[0])
    return values


def check(build_dir: pathlib.Path, expect: str, compiler_id: str | None) -> dict[str, str]:
    values = configured_compiler(build_dir)
    actual = os.path.realpath(values["CMAKE_C_COMPILER"])
    wanted = os.path.realpath(expect)
    if not os.path.isfile(actual):
        raise CompilerError(f"configured compiler {values['CMAKE_C_COMPILER']} does not exist")
    if actual != wanted:
        raise CompilerError(f"configured compiler {values['CMAKE_C_COMPILER']} ({actual}) != {expect} ({wanted})")
    if compiler_id and values.get("CMAKE_C_COMPILER_ID") != compiler_id:
        raise CompilerError(f"compiler id {values.get('CMAKE_C_COMPILER_ID')!r} != {compiler_id!r}")
    return values


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("build_dir", type=pathlib.Path)
    ap.add_argument("--expect", required=True, help="compiler path the build must use")
    ap.add_argument("--id", default="GNU", help="expected CMAKE_C_COMPILER_ID")
    args = ap.parse_args(argv)
    try:
        values = check(args.build_dir, args.expect, args.id)
    except CompilerError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    for key in ("file", "CMAKE_C_COMPILER", "CMAKE_C_COMPILER_ID", "CMAKE_C_COMPILER_VERSION"):
        print(f"{key}={values.get(key, '')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
