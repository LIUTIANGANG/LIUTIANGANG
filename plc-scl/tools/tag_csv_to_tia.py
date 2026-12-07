#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
点表 CSV → 博途（TIA Portal）PLC 变量表

输出两种格式：
  1) *.xlsx  —— 博途中「PLC 变量」标签页右键「导入」，直接可用（推荐，最稳）
  2) *.xml   —— SIMATIC ML（Openness 风格），供 TIA Openness 脚本或项目导入使用

关于格式的说明：PLCopen TC6 XML 只描述程序块（POU / LD / FBD / ST），
无法直接导入变量表；变量表导入走的是 xlsx 或 SIMATIC ML，所以这里不生成 PLCopen。

功能：
  * 地址支持 %I0.0 / %Q0.0 / %M10.0 / %MB5 / %MW12 / %MD14 / %IW64 / %QW64
  * 地址留空时自动分配，并跳过已被手工占用的地址
  * 校验：重名、类型非法、地址重叠、Bool 缺位号、尺寸前缀与类型不符、名称非法字符
  * 终端输出分配报告

用法：
  python tag_csv_to_tia.py tags_sample.csv -o out/tags
  python tag_csv_to_tia.py tags_sample.csv -o out/tags --table "Tags_Line1"
  python tag_csv_to_tia.py tags_auto.csv -o out/auto --default-area M --start M=100
"""
from __future__ import annotations

import argparse
import csv
import re
import sys
from pathlib import Path
from xml.sax.saxutils import escape

# 数据类型 -> (字节数, 是否位类型)
TYPE_SIZE = {
    "bool": (0, True),
    "byte": (1, False),
    "char": (1, False),
    "sint": (1, False),
    "usint": (1, False),
    "word": (2, False),
    "int": (2, False),
    "s5time": (2, False),
    "date": (2, False),
    "dword": (4, False),
    "dint": (4, False),
    "time": (4, False),
    "real": (4, False),
    "tod": (4, False),
    "time_of_day": (4, False),
    "lreal": (8, False),
    "lint": (8, False),
    "ulint": (8, False),
    "lword": (8, False),
    "dtl": (12, False),
}

# 尺寸前缀对应的字节数
LETTER_SIZE = {"B": 1, "W": 2, "D": 4}

# 博途导出变量表的标准表头，保持原样最不容易出错
XLSX_HEADER = [
    "Name", "Path", "Data type", "Logical address", "Comment",
    "Hmi Visible", "Hmi Accessible", "Hmi Writeable",
    "Typeobject ID", "Version ID",
]

ADDR_RE = re.compile(r"^%([IQME])([BWD])?(\d+)(?:\.([0-7]))?$", re.IGNORECASE)
ADDR_BIT_LOOSE = re.compile(r"^%([IQME])[BWD]?(\d+)\.(\d+)$", re.IGNORECASE)
NAME_RE = re.compile(r"^[A-Za-z_\u4e00-\u9fa5][A-Za-z0-9_\u4e00-\u9fa5]*$")


class Tag:
    __slots__ = ("name", "dtype", "raw_address", "comment",
                 "area", "letter", "byte", "bit", "size", "is_bit", "invalid")

    def __init__(self, name: str, dtype: str, address: str, comment: str):
        self.name = name
        self.dtype = dtype
        self.raw_address = address
        self.comment = comment
        self.area = ""
        self.letter = ""
        self.byte = 0
        self.bit = 0
        self.size, self.is_bit = TYPE_SIZE.get(dtype.strip().lower(), (2, False))
        self.invalid = False

    @property
    def start_bit(self) -> int:
        return self.byte * 8 + self.bit

    @property
    def length_bits(self) -> int:
        return 1 if self.is_bit else self.size * 8


def norm_key(k: str) -> str:
    return re.sub(r"[\s_]+", "", (k or "").strip().lower())


HEADER_ALIASES = {
    "name": {"name", "tagname", "名称", "变量名", "符号", "符号名"},
    "dtype": {"datatype", "type", "数据类型", "类型"},
    "address": {"address", "logicaladdress", "地址", "绝对地址", "逻辑地址", "地址区"},
    "comment": {"comment", "description", "注释", "说明", "描述"},
}


def pick(row: dict, field: str) -> str:
    for raw_key, raw_val in row.items():
        if norm_key(raw_key) in HEADER_ALIASES[field]:
            return (raw_val or "").strip()
    return ""


def load_csv(path: Path) -> list[Tag]:
    tags: list[Tag] = []
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            name = pick(row, "name")
            if not name or name.startswith("#"):
                continue
            tags.append(Tag(name, pick(row, "dtype") or "Bool",
                            pick(row, "address"), pick(row, "comment")))
    return tags


class Allocator:
    """在指定区域里找第一个空闲位置，自动对齐 S7 的地址规则"""

    def __init__(self, starts: dict[str, int]):
        self.starts = dict(starts)
        self.used: dict[str, list[tuple[int, int]]] = {a: [] for a in starts}

    def reserve(self, area: str, start_bit: int, end_bit: int) -> None:
        self.used.setdefault(area, []).append((start_bit, end_bit))

    def _free(self, area: str, start_bit: int, length_bits: int) -> bool:
        end = start_bit + length_bits
        for s, e in self.used.get(area, []):
            if start_bit < e and s < end:
                return False
        return True

    def allocate(self, area: str, size: int, is_bit: bool) -> tuple[int, int]:
        pos = self.starts.get(area, 0) * 8
        length = 1 if is_bit else size * 8
        limit = 8192 * 8  # 上限保护，防止死循环
        while pos < limit:
            if not is_bit and pos % 8 != 0:
                pos = (pos // 8 + 1) * 8
                continue
            if self._free(area, pos, length):
                self.reserve(area, pos, pos + length)
                return pos // 8, pos % 8
            pos += 1 if is_bit else 8
        raise RuntimeError(f"{area} 区地址耗尽")


def parse_address(text: str) -> tuple[str, str, int, int, bool] | None:
    m = ADDR_RE.match(text.strip())
    if not m:
        return None
    area = m.group(1).upper()
    letter = (m.group(2) or "").upper()
    byte = int(m.group(3))
    bit = int(m.group(4)) if m.group(4) is not None else 0
    has_bit = m.group(4) is not None
    return area, letter, byte, bit, has_bit


def resolve(tags: list[Tag], starts: dict[str, int], default_area: str) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warns: list[str] = []
    alloc = Allocator(starts)

    # 第一遍：解析手工地址并入占用表
    for t in tags:
        if t.dtype.strip().lower() not in TYPE_SIZE:
            warns.append(f"[{t.name}] 未知数据类型 {t.dtype}，按 2 字节处理，请确认")
        if not NAME_RE.match(t.name):
            warns.append(f"[{t.name}] 名称含空格或非法字符，博途可能拒绝")
        if not t.raw_address:
            continue
        parsed = parse_address(t.raw_address)
        if parsed is None:
            loose = ADDR_BIT_LOOSE.match(t.raw_address.strip())
            if loose and int(loose.group(3)) > 7:
                errors.append(f"[{t.name}] 位号只能是 0~7：{t.raw_address}")
            else:
                errors.append(f"[{t.name}] 地址格式错误：{t.raw_address}"
                              f"（支持 %I0.0 / %M10.0 / %MB5 / %MW12 / %MD14）")
            t.invalid = True
            continue
        area, letter, byte, bit, has_bit = parsed
        if area not in starts:
            errors.append(f"[{t.name}] 不支持的地址区 {area}")
            t.invalid = True
            continue
        t.area, t.letter, t.byte, t.bit = area, letter, byte, bit

        if t.is_bit and not has_bit:
            errors.append(f"[{t.name}] Bool 必须给到位号，如 %M10.0（当前 {t.raw_address}）")
            t.invalid = True
            t.area = ""
            continue
        if not t.is_bit and has_bit:
            errors.append(f"[{t.name}] {t.dtype} 是字节类型，不能带位号：{t.raw_address}")
            t.invalid = True
            t.area = ""
            continue
        if letter and letter in LETTER_SIZE and not t.is_bit:
            if LETTER_SIZE[letter] != t.size:
                warns.append(f"[{t.name}] 地址前缀 %{area}{letter} 表示 "
                             f"{LETTER_SIZE[letter]} 字节，与类型 {t.dtype}（{t.size} 字节）不符")
        if t.is_bit and letter in LETTER_SIZE:
            warns.append(f"[{t.name}] Bool 通常写作 %{area}{byte}.{bit}，"
                         f"当前写法 %{area}{letter}{byte}.{bit} 也能识别")
        alloc.reserve(area, t.start_bit, t.start_bit + t.length_bits)

    # 第二遍：给空地址分配（出错的行不分配，保持原样）
    for t in tags:
        if t.area or t.invalid:
            continue
        area = default_area
        t.area = area
        t.byte, t.bit = alloc.allocate(area, t.size, t.is_bit)
        t.letter = "" if t.is_bit else {1: "B", 2: "W", 4: "D"}.get(t.size, "D")

    # 重叠检查（全部地址）
    spans = sorted(((t.area, t.start_bit, t.start_bit + t.length_bits, t.name)
                    for t in tags if t.area), key=lambda x: (x[0], x[1]))
    for prev, nxt in zip(spans, spans[1:]):
        if prev[0] == nxt[0] and nxt[1] < prev[2]:
            errors.append(f"地址重叠：{prev[3]} 与 {nxt[3]} 在 %{nxt[0]} 区冲突")

    # 重名检查
    seen: dict[str, int] = {}
    for t in tags:
        seen[t.name] = seen.get(t.name, 0) + 1
    for name, n in seen.items():
        if n > 1:
            errors.append(f"变量名重复：{name}（出现 {n} 次）")

    return errors, warns


def fmt_address(t: Tag) -> str:
    if not t.area:
        return t.raw_address or "—"
    if t.is_bit:
        return f"%{t.area}{t.letter}{t.byte}.{t.bit}"
    return f"%{t.area}{t.letter}{t.byte}"


def write_xlsx(tags: list[Tag], out: Path, table: str) -> None:
    try:
        from openpyxl import Workbook
    except ImportError:
        sys.exit("缺少 openpyxl：pip install openpyxl")

    wb = Workbook()
    ws = wb.active
    ws.title = (table or "Tags")[:31]
    ws.append(XLSX_HEADER)
    for t in tags:
        ws.append([t.name, "", t.dtype, fmt_address(t), t.comment,
                   "TRUE", "TRUE", "TRUE", "", ""])
    for idx, w in enumerate([28, 6, 14, 16, 48, 12, 14, 13, 14, 11], start=1):
        ws.column_dimensions[ws.cell(row=1, column=idx).column_letter].width = w
    ws.freeze_panes = "A2"
    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out)


def write_simatic_ml(tags: list[Tag], out: Path, table: str) -> None:
    lines = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<Document xmlns="http://www.siemens.com/automation/Openness/SW/Tags/1.0">',
        '  <SW.Tags.PlcTagTable ID="0">',
        '    <AttributeList>',
        f'      <Name>{escape(table)}</Name>',
        '    </AttributeList>',
        '    <ObjectList>',
    ]
    for i, t in enumerate(tags, start=1):
        lines += [
            f'      <SW.Tags.PlcTag ID="{i}">',
            '        <AttributeList>',
            f'          <Name>{escape(t.name)}</Name>',
            f'          <DataTypeName>{escape(t.dtype)}</DataTypeName>',
            f'          <LogicalAddress>{fmt_address(t)}</LogicalAddress>',
        ]
        if t.comment:
            lines += [
                '          <Comment>',
                '            <MultiLanguageText Lang="zh-CN">'
                f'{escape(t.comment)}</MultiLanguageText>',
                '          </Comment>',
            ]
        lines += ['        </AttributeList>', '      </SW.Tags.PlcTag>']
    lines += [
        '    </ObjectList>',
        '  </SW.Tags.PlcTagTable>',
        '</Document>',
        '',
    ]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description="点表 CSV 转博途 PLC 变量表")
    ap.add_argument("csv_file", help="点表 CSV（列：名称,数据类型,地址,注释；地址可留空）")
    ap.add_argument("-o", "--out", default="out/tags", help="输出文件名前缀，默认 out/tags")
    ap.add_argument("--table", default="Tags_Auto", help="生成的变量表名称")
    ap.add_argument("--default-area", default="M", choices=["I", "Q", "M", "E"],
                    help="未填地址的变量落到哪个区，默认 M")
    ap.add_argument("--start", default="I=0,Q=0,M=0,E=0",
                    help="各区域自动分配起始字节，如 I=10,Q=0,M=100")
    ap.add_argument("--no-xml", action="store_true", help="只生成 xlsx")
    args = ap.parse_args()

    src = Path(args.csv_file)
    if not src.exists():
        sys.exit(f"找不到文件：{src}")

    starts = {"I": 0, "Q": 0, "M": 0, "E": 0}
    for part in args.start.split(","):
        if not part.strip():
            continue
        k, _, v = part.partition("=")
        k = k.strip().upper()
        if k in starts and v.strip():
            starts[k] = int(v)

    tags = load_csv(src)
    if not tags:
        sys.exit("点表为空")

    errors, warns = resolve(tags, starts, args.default_area.upper())

    prefix = Path(args.out)
    xlsx_path = prefix.with_suffix(".xlsx")
    xml_path = prefix.with_suffix(".xml")
    write_xlsx(tags, xlsx_path, args.table)
    if not args.no_xml:
        write_simatic_ml(tags, xml_path, args.table)

    width = max(len(t.name) for t in tags) + 2
    print(f"{'变量名'.ljust(width)} {'类型':<10} {'地址':<14} 注释")
    print("-" * (width + 46))
    for t in tags:
        print(f"{t.name.ljust(width)} {t.dtype:<10} {fmt_address(t):<14} {t.comment}")

    print(f"\n共 {len(tags)} 个变量")
    if warns:
        print("\n警告：")
        for w in warns:
            print("  ! " + w)
    if errors:
        print("\n错误：")
        for e in errors:
            print("  x " + e)
        print("\n输出文件已生成，但存在错误，请修正后重新生成。")
        return 2

    print(f"\n已生成：\n  {xlsx_path}")
    if not args.no_xml:
        print(f"  {xml_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
