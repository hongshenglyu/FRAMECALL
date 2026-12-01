# 本机 Windows 部署说明

## 必装环境

- JDK 17
- Maven 3.9+
- MySQL 8（最终演示配置）
- FFmpeg（后续真实切片、抽帧、结果视频生成）
- Python 3.11
- Node.js 20+ / npm

## 端口

- Vue 前端：`5173`
- Spring Boot 后端：`8080`
- Python AI 服务：`8001`

## 存储目录

默认所有上传、任务结果、标注文件保存在项目根目录的 `storage/` 下：

- `storage/uploads`: 原始上传视频
- `storage/tasks/task-{id}`: 单个分析任务的结果
- `storage/annotations`: 标注任务导入文件

## MySQL 配置

创建数据库：

```sql
CREATE DATABASE football_ref_assist CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
```

开发 H2 和 MySQL 交付各用独立数据库与存储根。用 MySQL 8 创建空库后，给独立应用账号授予该库的权限。Windows 工作区包含非 ASCII 字符时，可用空闲的 `subst` 盘符指向工作区，再从该盘符启动 MySQL 命令行工具和 Maven。

1. 按 [外置配置键名](../config/security-keys.example.properties) 给 Spring Boot 提供环境变量。连接样例为 `FRAMECALL_DATABASE_URL=jdbc:mysql://127.0.0.1:13306/football_ref_assist?sslMode=REQUIRED&serverTimezone=Asia/Shanghai`，端口改为实例实际端口。通过 `FRAMECALL_DB_USERNAME`、`FRAMECALL_DB_PASSWORD` 提供库账号。密码使用符合项目校验的独立随机值，长度至少为 32 个字符。设置 `SPRING_JPA_HIBERNATE_DDL_AUTO=update`、`SPRING_JPA_OPEN_IN_VIEW=false`，Hibernate 会初始化空库。若明确配置 JDBC 驱动，MySQL 使用 `com.mysql.cj.jdbc.Driver`。
2. `FRAMECALL_STORAGE_ROOT` 指向新建的绝对路径，FastAPI 的 `AI_STORAGE_ROOT` 指向同一目录。后端使用 `FRAMECALL_AI_SERVICE_URL=http://127.0.0.1:8001`、`FRAMECALL_CALLBACK_BASE_URL=http://127.0.0.1:8080`。FastAPI 通过 `AI_CALLBACK_BASE_URL` 使用相同回调地址，`AI_SERVICE_TOKEN` 与后端 `FRAMECALL_AI_SERVICE_TOKEN` 相同。
3. 使用已配置 CUDA 模型环境启动 FastAPI，在 `ai-service/` 运行对应环境的 `python -m uvicorn app.main:app --host 127.0.0.1 --port 8001`。在 `backend/` 从干净的构建目录执行 `mvn clean package`，运行 `java -jar target/assist-0.1.0.jar`。第一次空库启动时按 [首次管理员配置](../README.md#安全配置与首次管理员) 初始化，成功后关闭初始化开关再重启。上传上限按需通过 `SPRING_SERVLET_MULTIPART_MAX_FILE_SIZE` 和 `SPRING_SERVLET_MULTIPART_MAX_REQUEST_SIZE` 设置。
4. 在 `frontend/` 执行 `npm run dev -- --host 127.0.0.1`，打开 `http://127.0.0.1:5173`。登录后选择有授权的开发短片，点击上传并分析，等待真实 CONTACT 任务完成。播放候选、保存复核，重启后端后重新登录并打开原任务。工作台可下载选定任务结果版本的 PDF 和 JSON，JSON 包含候选及其复核记录。

可在同一个 MySQL 库中执行 `SELECT VERSION(), DATABASE();`，并查询 `analysis_task`、`dispute_event`、`review_record`，核对任务终态、候选及复核持久化。

