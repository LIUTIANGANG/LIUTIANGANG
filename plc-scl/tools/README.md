# 点表转博途变量表工具

把 Excel/CSV 点表一次性转成博途能直接导入的 PLC 变量表，省掉手工建标签。

## 为什么不是 PLCopen XML

PLCopen TC6 XML 描述的是**程序块**（POU / LD / FBD / ST），不包含变量表；博途导入 PLC 变量走的是 **xlsx** 或 **SIMATIC ML**。所以本工具输出这两种，不输出 PLCopen。

## 依赖

```bash
pip install openpyxl
```

Python 3.8+ 即可，其余用标准库。

## 用法

```bash
# 手工地址的点表
python tag_csv_to_tia.py tags_sample.csv -o out/tags --table Tags_Line1

# 地址全空，由脚本自动分配（从 M100 开始）
python tag_csv_to_tia.py tags_auto.csv -o out/auto --table Tags_Auto --start M=100

# 只出 xlsx
python tag_csv_to_tia.py tags_sample.csv -o out/tags --no-xml
```

参数：

| 参数 | 说明 |
|:--|:--|
| `-o/--out` | 输出文件名前缀，生成 `<前缀>.xlsx` 和 `<前缀>.xml` |
| `--table` | 变量表名称，最长 31 字符（xlsx 工作表名限制） |
| `--default-area` | 空地址落到哪个区：I / Q / M / E，默认 M |
| `--start` | 各区自动分配的起始字节，如 `I=10,Q=0,M=100` |
| `--no-xml` | 只生成 xlsx |

## 点表格式

CSV，UTF-8（带 BOM 也能读）。列名支持中英文，顺序无关：

```csv
名称,数据类型,地址,注释
Start_Btn,Bool,%I0.0,启动按钮 SB1
Motor1_Code,Int,%MW12,电机1 故障码
Line1_Speed,Real,,1号线速度设定
```

- 名称 / 数据类型 / 注释：必填（注释可空）
- 地址：可空。留空时自动分配，并跳过已被手工占用的地址
- 以 `#` 开头的名称视为注释行，跳过

支持的地址写法：`%I0.0` `%Q0.0` `%M10.0` `%MB5` `%MW12` `%MD14` `%IW64` `%QW64`

## 自动分配的规则

- Bool：按位依次占用，8 位用满进下一字节
- Byte/Char/SInt/USInt：1 字节
- Word/Int/S5Time/Date：2 字节
- DWord/DInt/Time/Real/ToD：4 字节
- LReal/LInt/LWord：8 字节，DTL：12 字节
- 非 Bool 类型强制字节对齐，前面用剩的位不会被回填

## 会报错的情况

| 情况 | 处理 |
|:--|:--|
| 变量名重复 | 报错 |
| 地址重叠 | 报错，指出冲突的两个变量 |
| Bool 没给位号（如 `%MW20`） | 报错 |
| 位号大于 7（如 `%M0.9`） | 报错 |
| 字节类型带位号（如 `%MW12.0`） | 报错 |
| 尺寸前缀与类型不符（`Real` 用 `%MW`） | 警告 |
| 未知数据类型 | 警告，按 2 字节处理 |
| 名称含空格等非法字符 | 警告 |

有错误时脚本仍然生成文件，但退出码为 2，方便接到 CI 或批处理里。

## 导入博途

1. 打开项目 → 选中 PLC → 「PLC 变量」→ 用户自定义变量表。
2. 右键 → **导入**，选择生成的 `.xlsx`。
3. 若提示表头不匹配，先用博途导出一次空变量表，对比 `Name / Path / Data type / Logical address / Comment` 这几列。
4. `.xml` 是 SIMATIC ML，供 TIA Openness 脚本导入；不同版本命名空间可能有差异，以你本机导出的样例为准。
