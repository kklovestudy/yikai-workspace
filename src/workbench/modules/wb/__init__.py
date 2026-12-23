"""财务工作台（wb）并入投研工作台：入库、计算和结果表都在这里完成，网页按钮触发。

- core/：财务工作台的程序，和原程序口径不同的几处见现状说明 6.3，paths.py 改成由外面传入文件夹；
- run.py：在单独的进程里运行 core；
- files.py：副本、备份、替换和恢复；
- pipeline.py：任务“更新财务数据”（fin.update）和“从数据库生成财务结果”（fin.build）；
- watch.py：发现手上换了新的 finance.duckdb 时自动生成。
"""
