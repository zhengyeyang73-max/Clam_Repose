"""Clam Repose 入口：只负责调用 src.bootstrap.main()。

显示、输入等引擎相关事宜封装在 src/platform/ 内；
无头模式（``--headless``）全程不导入 pygame。
"""
from src.bootstrap import main

if __name__ == "__main__":
    raise SystemExit(main())
