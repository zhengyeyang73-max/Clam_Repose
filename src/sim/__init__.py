"""模拟层：游戏规则与世界数据。

规则
----
- 纯 Python + numpy。**禁止 import pygame、pgzero，也禁止 import render / scenes / platform。**
- 导入本包时不初始化任何引擎设施（QA 的 ST-01 会检查"导入后没有创建显示"）。
- 只以 tick 计时，不读墙钟；随机数只来自带种子的随机源（ADR-002）。
"""
