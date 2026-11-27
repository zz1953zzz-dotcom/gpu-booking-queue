# PostgreSQL 数据库交付

- `schema.sql`：52 张业务/认证/框架表、约束、索引和序列的结构。
- `gpu_reservation_demo.sql`：结构和虚构演示数据快照。导出日期见 `export-verification.json`；包含 3 个演示账号的密码哈希，不含有效登录会话、不含本机数据库密码。
- `export-verification.json`：实际导出 SHA256、PostgreSQL 版本及临时库恢复后的行数。

默认运行不依赖导入此快照。双击根目录 `02-start-demo.cmd` 会初始化本项目独立实例、执行 Django 迁移，并生成本机演示密码及相对于启动日期的预约。

## 手动还原 SQL

在自己安装的 PostgreSQL 17 中，**新建一个空数据库**，再导入；不要将快照导入已有业务库。示例中的角色名和端口改成自己的安装值：

```powershell
createdb -h 127.0.0.1 -p 5432 -U postgres gpu_course_import_v2
psql -h 127.0.0.1 -p 5432 -U postgres -d gpu_course_import_v2 -v ON_ERROR_STOP=1 -f .\database\gpu_reservation_demo.sql
```

仅需要空结构时，将上面的文件换成 `schema.sql`，两份文件二选一，不能先导结构再导完整快照。导出使用 `--no-owner --no-privileges`，对象归执行导入的角色所有。演示预约是导出时的固定日期，不代表导入日仍有有效预约；用默认启动器可得到动态日期的演示数据。

## 重新导出

先启动本项目的演示系统，保持服务运行，再双击 `03-export-database.cmd`。导出器只连接本项目 `.local/postgres-data`，导出当前持久演示库；创建唯一 `gpu_restore_check_...` 数据库验证，完成后删除该临时库。导出会更新本目录的 SQL 和报告，不清空演示库。

导出器验证源库和还原库的设备、服务器、账号、预约数量相同，登录会话数量为 0。后续自己增加设备后再次导出，数量可以变化，以新报告为准。
