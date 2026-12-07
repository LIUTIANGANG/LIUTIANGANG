# PLC SCL 程序库（S7-1200 / S7-1500）

面向 TIA Portal 的可复用 SCL 源码，按 **V16** 语法编写，覆盖：电机控制、模拟量处理、Modbus RTU 主站轮询、报警管理；配一个把点表转成变量表的小工具。

全部程序文件都是**外部源文件（.scl）**，导入博途后右键"从源生成块"即可得到 FB/UDT/OB，不需要手工敲块。

> 注意：本库按 V16 语法编写，**尚未在博途中实际编译验证**，导入后请先编译一次。

## 目录结构

```
plc-scl/
├── README.md
├── docs/
│   └── modbus-register-map.md      # 从站寄存器表样例
├── src/
│   ├── 01_UDT.scl                  # 4 个 PLC 数据类型
│   ├── 10_FB_Motor.scl             # 电机/接触器控制（含反馈监视、故障锁存、运行计时）
│   ├── 11_FB_AnalogScale.scl       # 模拟量线性标定（含断线/超量程判断）
│   ├── 12_FB_ModbusRTU_Poll.scl    # Modbus RTU 主站轮询（MB_COMM_LOAD + MB_MASTER）
│   ├── 13_FB_Alarm.scl             # 16 路报警管理（首出、确认、次数、时间戳）
│   ├── 14_FC_Util.scl              # 位拆分等工具函数
│   └── 30_OB1_Main.scl             # OB1 调用示例
└── tools/
    ├── tag_csv_to_tia.py           # 点表 CSV → 博途变量表（xlsx / SIMATIC ML）
    ├── tags_sample.csv             # 手工地址示例点表
    ├── tags_auto.csv               # 空地址、自动分配示例
    └── README.md                   # 工具用法
```

## 导入步骤（TIA Portal V16）

1. 打开项目，左侧项目树选中 **PLC_1 → 外部源文件**。
2. 右键 → **添加新的外部文件**，依次加入 `src/` 下所有 `.scl`（先加 `01_UDT.scl`）。
3. 右键 `01_UDT.scl` → **从源生成块**，把 4 个 UDT 生成到 PLC 数据类型里。
4. 再依次对 `10~14` 和 `30` 执行"从源生成块"；`30_OB1_Main.scl` 会生成 OB1，若已有 OB1 请改名后再生成。
5. 打开生成的 FB，检查一次编译（Ctrl+B），确认无红色报错后再调用。

> 生成后建议把 FB 编号改为项目规范，并在 FB 属性里设置"优化的块访问"。

变量表不用一块块建，用 `tools/tag_csv_to_tia.py` 从点表直接生成，见 `tools/README.md`。

## 功能块一览

### FB_Motor

| 参数 | 类型 | 说明 |
|:--|:--|:--|
| Start / Stop | Bool | 启动 / 停止，Stop 优先 |
| Feedback | Bool | 接触器辅助触点或变频器运行反馈 |
| Fault | Bool | 驱动器/热继故障（TRUE=故障） |
| Reset | Bool | 故障复位，故障源消失后才生效 |
| FeedbackTime | Time | 反馈监视时间，默认 `T#3S` |
| Cmd | Bool | 输出到接触器/变频器启动 |
| Running | Bool | 运行中且反馈正常 |
| FaultOut | Bool | 故障锁存输出 |
| FaultCode | Int | 0=正常 1=启动后无反馈 2=外部故障 |
| RunSeconds | DInt | 累计运行秒（需在 1s 周期 OB 中调用） |
| State | Int | 0=停止 1=启动中 2=运行 3=故障 |

### FB_AnalogScale

`Raw → EngValue` 线性标定。默认 `RawMin=0 / RawMax=27648`（4~20mA 对应 0~27648，S7 模拟量标准量程）。
- `WireBreak` 接模块诊断位或外部判断；`Raw=32767 / -32768` 自动判为超量程。
- `FaultCode`：1=断线或超量程，2=量程配置错误（`RawMax=RawMin`）。
- `Simulate=TRUE` 时输出 `EngMin` 并强制 `Valid`。

### FB_ModbusRTU_Poll

内部含 `MB_COMM_LOAD` + `MB_MASTER` 多实例，按 `Jobs[1..8]` 轮询，单次失败不影响后续作业。

| 参数 | 说明 |
|:--|:--|
| Enable | 使能轮询，首次使能时自动初始化端口 |
| HwPortId | 硬件标识符（设备组态 → RS485 接口 → 系统常数，常见 269） |
| Baud | 1200~115200，默认 19200 |
| Parity | 0=无 1=奇 2=偶，默认 2 |
| ResponseTime | 从站响应超时，默认 `T#1S` |
| CycleTime | 一轮轮询后的间隔，默认 `T#100MS` |
| Jobs（静态） | 作业表，在实例 DB 中直接编辑 |
| ErrorCount / LastStatus | 累计错误次数 / 最近一次 STATUS |

作业表 `UDT_MB_Job` 字段：`Enable`、`SlaveAddr`（1~247）、`Mode`（0=读保持寄存器，1=写单个寄存器，16=写多个）、`DataAddr`（如 40001）、`DataLen`（字数）。读到/写入的数据落在静态 `Buffer[1..8]`，每个作业最大 32 个字。

### FB_Alarm

16 路 Bool 输入 → 报警状态表：`Active`、`Ack`（确认）、`Count`（动作次数）、`TimeStamp`（动作时刻，由外部传 `NowTime := DTL`）。输出 `FirstOutNo` 为首出报警编号。

## 注意事项

- **本库按 V16 语法编写，但未在博途中实际编译验证**，导入后请先编译一次，个别符号（如 `MB_DB`、`PORT` 的赋值方式）可能需要按你的 CPU 固件微调。
- `FB_ModbusRTU_Poll` 的 `MB_DB := #InstMaster` 用的是多实例方式。若编译器提示类型不匹配，改成在 OB1 里用单实例 DB 调用 `MB_COMM_LOAD`，并把 `MB_DB` 指向该 `MB_MASTER` 单实例 DB。
- RS485 接线：A/B 不可反接，总线两端 120Ω 终端电阻，屏蔽层单端接地；波特率、校验、停止位必须与从站完全一致。
- `FB_Motor` 的 `RunSeconds` 依赖调用周期，若放在主循环 OB 里会计数偏快，建议放到 1s 循环中断 OB30。
- `FB_Motor` 的 `Cmd` 直接输出到接触器时，建议再串一个急停常闭触点（硬件回路），不要只靠程序停机。
