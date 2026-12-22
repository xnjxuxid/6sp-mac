#!/usr/bin/env python3
"""Apply clean dual-boot partition targeting (unixnu/linux) to mainline UniXNU + UniXNU-sheng + ShengUfs.

Guarantees that macOS 27.3 on Xiaomi Pad 6S Pro (sheng, 8GB) reads/writes ONLY the dedicated
GPT partition (default: `unixnu`) and NEVER touches Android's `userdata` partition.
"""
import argparse
import re
from pathlib import Path


def replace_exact(path: Path, old: str, new: str, label: str) -> None:
    text = path.read_text(encoding="utf-8")
    if new in text:
        print(f"[skip] {label} already applied in {path.name}")
        return
    if old not in text:
        raise SystemExit(f"[ERROR] Anchor not found for {label} in {path}")
    count = text.count(old)
    if count != 1:
        raise SystemExit(f"[ERROR] Anchor matched {count} times (expected 1) for {label} in {path}")
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(text.replace(old, new, 1))
    print(f"[ok]   {label} -> {path.name}")


def patch_unixnu_core(core: Path) -> None:
    # 1. scripts/build-sheng-source-storage.py
    bss = core / "scripts/build-sheng-source-storage.py"
    replace_exact(
        bss,
        "    objects, inputs = [], {}\n    objcopy = tool('llvm-objcopy')\n    for source in sources:\n",
        (
            "    objects, inputs = [], {}\n"
            "    objcopy = tool('llvm-objcopy')\n"
            "    root_partition = os.environ.get('UNIXNU_SHENG_ROOT_PARTITION', 'userdata')\n"
            "    if root_partition not in ('userdata', 'unixnu', 'linux'):\n"
            "        parser.error('invalid ShengUfs root partition')\n"
            "    for source in sources:\n"
        ),
        "build-sheng-source-storage.py env read",
    )
    replace_exact(
        bss,
        "        command = build.compile_command(record, source, output, includes, flags)\n        if source == base:\n",
        (
            "        command = build.compile_command(record, source, output, includes, flags)\n"
            "        if root_partition != 'userdata' and source.name in ('NativeUfs.cpp', 'SourceStorage.cpp'):\n"
            "            command.append(f'-DUNIXNU_SHENG_ROOT_PARTITION=\"{root_partition}\"')\n"
            "        if source == base:\n"
        ),
        "build-sheng-source-storage.py define flag",
    )

    # 2. scripts/unixnu/kernel.py
    kpy = core / "scripts/unixnu/kernel.py"
    replace_exact(
        kpy,
        "    if not ctx.need_config().get('XNU_BUILD_ARCHIVES'):\n        return\n    env = dict(env, PATH=toolchain_path(env.get('PATH')), UNIXNU_DEVICE=str(ctx.device))\n",
        (
            "    if not ctx.need_config().get('XNU_BUILD_ARCHIVES'):\n"
            "        return\n"
            "    from .userdata import target_partition\n"
            "    env = dict(env, PATH=toolchain_path(env.get('PATH')), UNIXNU_DEVICE=str(ctx.device))\n"
            "    env['UNIXNU_SHENG_ROOT_PARTITION'] = target_partition(ctx)\n"
        ),
        "kernel.py propagate UNIXNU_SHENG_ROOT_PARTITION",
    )

    # 3. scripts/unixnu/userdata.py
    upy = core / "scripts/unixnu/userdata.py"
    replace_exact(
        upy,
        "import re\nimport struct\n",
        "import re\nimport runpy\nimport shlex\nimport struct\n",
        "userdata.py imports",
    )
    replace_exact(
        upy,
        "def paths(ctx):\n    out = ctx.work / 'userdata'\n    return out, out / 'userdata-root.img', out / 'userdata-root.json'\n",
        (
            "def target_partition(ctx):\n"
            "    name = ctx.board.get('userdata', {}).get('target_partition', 'userdata')\n"
            "    if name not in ('userdata', 'unixnu', 'linux'):\n"
            "        raise Error('[userdata] target_partition must be userdata, unixnu, or linux')\n"
            "    return name\n\n\n"
            "def paths(ctx):\n"
            "    out = ctx.work / 'userdata'\n"
            "    stem = 'userdata-root' if target_partition(ctx) == 'userdata' else 'unixnu-root'\n"
            "    return out, out / f'{stem}.img', out / f'{stem}.json'\n\n\n"
            "def dual_storage_bytes(ctx, root_bytes):\n"
            "    seed = ctx.option('data_ramdisk') or ctx.work / 'runtime/data.dbr'\n"
            "    seed_tools = runpy.run_path(str(ctx.root / 'scripts/seed-data-grow.py'))\n"
            "    try:\n"
            "        metadata, _ = seed_tools['packed_ramdisk'].inspect(seed)\n"
            "    except (OSError, ValueError) as error:\n"
            "        raise Error(f'{seed}: a valid macOS Data seed is required: {error}') from error\n"
            "    store = seed_tools['store_blocks'](metadata['bytes'] // 4096) * 4096\n"
            "    return root_bytes + store + seed_tools['GUARD_BLOCKS'] * 4096 + 1024 * MIB\n"
        ),
        "userdata.py target_partition and dual_storage_bytes",
    )
    replace_exact(
        upy,
        "    source = Ipsw(ctx)\n    capacity = (spec['last_lba'] - spec['first_lba'] + 1) * spec.get('lba_bytes', 4096)\n",
        (
            "    source = Ipsw(ctx)\n"
            "    partition = target_partition(ctx)\n"
            "    if partition != 'userdata':\n"
            "        capacity = spec.get('capacity_bytes')\n"
            "        if type(capacity) is not int or capacity <= 0 or capacity % MIB:\n"
            "            raise Error(f'[userdata] {partition} capacity_bytes must be positive and 1 MiB aligned')\n"
            "        log(f'{partition} partition capacity: {capacity} bytes')\n"
            "    else:\n"
            "        capacity = (spec['last_lba'] - spec['first_lba'] + 1) * spec.get('lba_bytes', 4096)\n"
        ),
        "userdata.py capacity_bytes check",
    )
    replace_exact(
        upy,
        "    if total > capacity:\n        raise Error('the image is larger than the userdata partition')\n",
        (
            "    if total > capacity:\n"
            "        raise Error(f'the image is larger than the {partition} partition')\n"
            "    required = total\n"
            "    if partition != 'userdata':\n"
            "        required = dual_storage_bytes(ctx, total)\n"
            "        if required > capacity:\n"
            "            raise Error(f'{partition} requires {required} bytes for root, Data and diagnostics, but only {capacity} are configured')\n"
            "        log(f'{partition}: root, Data and diagnostics require {required} bytes')\n"
        ),
        "userdata.py dual storage bounds check",
    )
    replace_exact(
        upy,
        "            'userdata_bytes': capacity, 'flash_command': f'fastboot flash userdata {image}',\n",
        (
            "            'target_partition': partition, 'userdata_bytes': capacity, 'storage_required_bytes': required,\n"
            "            'flash_command': f'fastboot flash {partition} {shlex.quote(str(image))}',\n"
        ),
        "userdata.py report target_partition",
    )


def patch_sheng_ufs(ufs: Path) -> None:
    rl = ufs / "RootLayout.h"
    replace_exact(
        rl,
        "// Shared production parser. Requires hostRead4k, SHA256, diagnostics and C memory primitives.\n",
        (
            "// Shared production parser. Requires hostRead4k, SHA256, diagnostics and C memory primitives.\n"
            "#ifndef UNIXNU_SHENG_ROOT_PARTITION\n"
            "#define UNIXNU_SHENG_ROOT_PARTITION \"userdata\"\n"
            "#endif\n"
            "static constexpr char kRootPartitionName[] = UNIXNU_SHENG_ROOT_PARTITION;\n"
        ),
        "RootLayout.h macro",
    )
    replace_exact(
        rl,
        "  static const char wanted[] = \"userdata\";\n",
        "  // target partition name comes from kRootPartitionName\n",
        "RootLayout.h remove hardcoded wanted",
    )
    replace_exact(
        rl,
        "    for (unsigned c = 0; c < sizeof (wanted); c++) {\n      if (entry[56 + 2 * c] != static_cast<uint8_t> (wanted[c]) || entry[57 + 2 * c] != 0) {\n",
        "    for (unsigned c = 0; c < sizeof (kRootPartitionName); c++) {\n      if (entry[56 + 2 * c] != static_cast<uint8_t> (kRootPartitionName[c]) || entry[57 + 2 * c] != 0) {\n",
        "RootLayout.h match kRootPartitionName",
    )
    replace_exact(
        rl,
        "        *why = \"duplicate userdata partition\";\n",
        "        *why = \"duplicate \" UNIXNU_SHENG_ROOT_PARTITION \" partition\";\n",
        "RootLayout.h duplicate msg",
    )
    replace_exact(
        rl,
        "    *why = \"no userdata partition\";\n",
        "    *why = \"no \" UNIXNU_SHENG_ROOT_PARTITION \" partition\";\n",
        "RootLayout.h missing msg",
    )
    replace_exact(
        rl,
        "    *why = \"userdata first block read\";\n",
        "    *why = UNIXNU_SHENG_ROOT_PARTITION \" first block read\";\n",
        "RootLayout.h first block msg",
    )

    nufs = ufs / "NativeUfs.cpp"
    replace_exact(
        nufs,
        "\"UFS LUN 0 userdata window, read-only\"",
        "\"UFS LUN 0 \" UNIXNU_SHENG_ROOT_PARTITION \" window, read-only\"",
        "NativeUfs.cpp description",
    )
    replace_exact(
        nufs,
        "    IOLog (\"NativeUfs: no valid root manifest in userdata (status %u, magic %08x %08x)\\n\",",
        "    IOLog (\"NativeUfs: no valid root manifest in \" UNIXNU_SHENG_ROOT_PARTITION \" (status %u, magic %08x %08x)\\n\",",
        "NativeUfs.cpp manifest log",
    )


def patch_sheng_device(device: Path, partition: str, capacity_bytes: int, data_gib: int) -> None:
    ss = device / "package/SourceStorage.cpp"
    replace_exact(
        ss,
        "#include \"BootTime.h\"\n",
        (
            "#include \"BootTime.h\"\n\n"
            "#ifndef UNIXNU_SHENG_ROOT_PARTITION\n"
            "#define UNIXNU_SHENG_ROOT_PARTITION \"userdata\"\n"
            "#endif\n"
        ),
        "SourceStorage.cpp macro",
    )
    replace_exact(
        ss,
        "  if (!native_ufs_part_find(\"userdata\", &lun, &part, &partBlocks)) { printf(\"ufsbench: no userdata\\n\"); return; }\n",
        "  if (!native_ufs_part_find(UNIXNU_SHENG_ROOT_PARTITION, &lun, &part, &partBlocks)) { printf(\"ufsbench: no \" UNIXNU_SHENG_ROOT_PARTITION \"\\n\"); return; }\n",
        "SourceStorage.cpp ufsbench lookup",
    )
    replace_exact(
        ss,
        "  printf(\"ufsbench userdata lun=%u first=%llu blocks=%llu region=%llu+%llu\\n\",",
        "  printf(\"ufsbench \" UNIXNU_SHENG_ROOT_PARTITION \" lun=%u first=%llu blocks=%llu region=%llu+%llu\\n\",",
        "SourceStorage.cpp ufsbench log",
    )

    bt = device / "board.toml"
    text = bt.read_text(encoding="utf-8")
    # Update macOS data_gib
    new_text, n = re.subn(
        r'(\["os_overrides"\."macos-27\.3-26C5035r"\."payload"\."runtime"\][\s\S]*?\n)"data_gib"\s*=\s*\d+',
        rf'\g<1>"data_gib" = {data_gib}',
        text,
        count=1,
    )
    if n != 1:
        raise SystemExit("[ERROR] Could not update macOS data_gib in board.toml")
    # Ensure max_image_bytes fits 192 MiB boot_a / boot_b (201326592 bytes)
    new_text = re.sub(
        r'("max_image_bytes"\s*=\s*)\d+',
        r'\g<1>201326592',
        new_text,
    )
    # Append/replace dual-boot userdata override for macOS
    block = (
        '\n["os_overrides"."macos-27.3-26C5035r"."userdata"]\n'
        f'"target_partition" = "{partition}"\n'
        f'"capacity_bytes" = {capacity_bytes}\n'
    )
    if '["os_overrides"."macos-27.3-26C5035r"."userdata"]' in new_text:
        new_text = re.sub(
            r'\n?\["os_overrides"\."macos-27\.3-26C5035r"\."userdata"\][\s\S]*$',
            block,
            new_text,
        )
    else:
        new_text = new_text.rstrip() + "\n" + block
    with bt.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(new_text)
    print(f"[ok]   board.toml -> target_partition={partition}, capacity_bytes={capacity_bytes}, data_gib={data_gib}")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--core", type=Path, required=True)
    p.add_argument("--device", type=Path, required=True)
    p.add_argument("--ufs", type=Path, required=True)
    p.add_argument("--partition", choices=["unixnu", "linux"], default="unixnu")
    p.add_argument("--capacity-bytes", type=int, required=True)
    p.add_argument("--data-gib", type=int, required=True)
    args = p.parse_args()

    patch_unixnu_core(args.core)
    patch_sheng_ufs(args.ufs)
    patch_sheng_device(args.device, args.partition, args.capacity_bytes, args.data_gib)
    print("ALL DUAL-BOOT PATCHES APPLIED SUCCESSFULLY.")


if __name__ == "__main__":
    main()
