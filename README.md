# FRAMECALL｜刻界

**基于 ByteTrack 的足球接触类犯规辅助复核系统设计与实现** · 本科毕业设计

FRAMECALL 帮助裁判在单机位足球录像中查找疑似身体接触的片段。裁判可以按争议时间定位原片，慢放核对双方轨迹，保存复核结论或补录遗漏事件。系统只提供候选，判罚由裁判决定。

[前端工作台](frontend/) · [后端服务](backend/) · [视频分析](ai-service/) · [实验与复算脚本](scripts/) · [研究历史](docs/experiments/RESEARCH_HISTORY.md)

## 从录像到复核

1. 在 Vue 3 工作台上传录像，Spring Boot 管理分析任务和复核记录，数据写入 MySQL。
2. FastAPI 分析服务用 YOLOv8l 检测球员，ByteTrack 连续跟踪。组合 A 根据双方距离、接近速度和相对运动变化生成候选，保留原片和对应时间。
3. 已知争议时间时直接定位原片。需要浏览时，可在全部候选和 V1 精选之间切换，查看轨迹与证据峰值。复核结果可导出为 JSON 或 PDF。

上传分析会在保存候选前识别小球迷转播右上角持续出现的「未开始」「中场」「完场」，按源视频时间戳排除相关时段，裁短跨界播放窗口。原片仍可完整定位。其他版式、遮挡和缺少记分牌时可能漏筛，不按固定分钟数推断开球或终场。此规则只用于系统业务，历史冻结实验保留原口径。

## 两场独立测试结果

六场录像均已完成标注裁定。三场用于开发，验证场 23A6 已完成整场推理，仅核验前三次争抢，未测全场精度。下表仅汇总测试场 0E06 和 3299 的 171 次可见接触，按事件合并计分。命中表示候选匹配了可见接触，不代表判罚正确。

| 方法 | 命中 | 查准率 | 查全率 | F1 | 去重观看占比 |
|---|---:|---:|---:|---:|---:|
| 距离基线 | 133 | 0.686% | 77.778% | 1.360% | 99.858% |
| 组合 A | 136 | 0.742% | 79.532% | 1.470% | 99.707% |
| A 去掉接近速度 | 131 | 0.696% | 76.608% | 1.379% | 99.853% |
| A 去掉相对速度变化 | 133 | 0.679% | 77.778% | 1.347% | 99.811% |
| V1 精选 | 12 | 7.547% | 7.018% | 7.273% | 6.540% |

组合 A 比距离基线多命中 3 次，但全部候选的播放窗口合并后仍覆盖接近整场录像。V1 将观看占比降至 6.540%，同时漏掉了 159 次接触，因此仅供快速浏览。观看占比按播放窗口并集计算，未测量裁判实际复核用时。工作台的五分钟速览未参与这五种方法的正式计分。

[逐场与合并指标 CSV](docs/experiments/V3.5-03-test-metrics.csv)（比例为 0 到 1，时长为毫秒） · [正式结果、复算记录及限制](docs/experiments/V3.5-03-正式评价与实验收口.md)

## 构建与运行条件

公开仓库提供源码、配置示例、评价脚本和实验汇总。录像、模型权重、私人数据库、凭据、人工回执和含身份信息的报告不随仓库分发。可以单独构建源码。恢复原演示任务或逐条复算还需要下文所列的授权数据。

在 Windows PowerShell 中进入项目根目录，准备 Node.js 22、npm、JDK 17、Maven 3.9 和 Python 3.11。以下命令安装依赖并构建前后端，需联网下载依赖。

```powershell
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
mvn.cmd -f backend/pom.xml -DskipTests package
```

在新环境准备真实分析服务时，使用 Python 3.11，参见 [AI 服务说明](ai-service/README.md)。

```powershell
py -3.11 -m venv ai-service/.venv-yolo
.\ai-service\.venv-yolo\Scripts\python.exe -m pip install -r ai-service/requirements-real-contact.txt -r ai-service/requirements-bytetrack.txt
```

新视频分析依赖兼容的 CUDA 环境和已登记的 YOLOv8l 权重，可用 `FRAMECALL_D2_WEIGHTS` 指向原文件。服务端配置名见[配置示例](config/security-keys.example.properties)。后端需要独立的 JWT 密钥、服务令牌、数据库连接及共享存储。FastAPI 的 `AI_SERVICE_TOKEN`、`AI_CALLBACK_BASE_URL`、`AI_STORAGE_ROOT` 须与后端对应值一致。真实值只放本机。首次初始化仅限空账户库，已有 74AA 库保持初始化关闭。

## 本机启动 74AA

<details>
<summary>在已有授权环境中启动 74AA 开发场演示</summary>

74AA 为开发场。在 Windows PowerShell 中进入项目根目录。已启动时直接打开 [工作台](http://127.0.0.1:5173)，无需重复启动。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\start-74aa.ps1
```

[启动脚本](scripts/start-74aa.ps1) 默认复用原工作区。若源码与运行环境分开，设置 `FRAMECALL_MYSQL_RUNTIME` 指向含 `env.json` 的私有配置目录，并用 `-RuntimeRoot` 指向含 Python 环境和工具的工作区。按实际目录替换示例路径。

```powershell
$env:FRAMECALL_MYSQL_RUNTIME = 'D:\FRAMECALL\private'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\start-74aa.ps1 -RuntimeRoot 'D:\FRAMECALL'
```

- 启动入口读取私有配置，复用 MySQL 8.4 的 `framecall_v29_mysql` 库（127.0.0.1 端口 13306）。程序和数据目录位于实体盘 `A:\FRAMECALL\mysql` 下的 `mysql-8.4.13-winx64` 和 `db`。数据库停机时脚本直接启动现有实例，无需虚拟盘。如迁移数据库，可用 `-MySqlRoot` 指向含这两个目录的英文路径。原工作区的旧数据库目录只作备份，勿同时启动。脚本不初始化库、不创建账户。
- 三个任务的原片、剪辑和关键帧统一由后端从 `F:\FRAMECALL-v35-03\storage` 读取。请保持 F 盘连接。若迁移媒体，需同时核对库内绝对路径及 `-StorageRoot`。请勿使用演示重置脚本。
- 浏览器入口为 `http://127.0.0.1:5173`，后端端口 8080，AI [健康检查](http://127.0.0.1:8001/health)。若端口被占用，先确认原服务是否在运行。启动日志在 `storage/logs/74aa/`。使用已有授权账户，口令保留在私有环境。
- 入口复用 JDK 17、已构建的 `backend/target/assist-0.1.0.jar`、Node.js 与 `frontend/node_modules`、原工作区的 `ai-service/.venv-yolo`。查看已保存任务无需重新推理。

### 演示步骤

1. 登录后在比赛库搜索 74AA，选择任务 3 的「进入复核」，保留「当前结果」。比赛时段内有 A 候选 7,011 条、V1 精选 96 个过程。相同播放窗口合并后分别有 6,965 和 89 个入口。
2. 争议时间起点填 187 秒，点「定位原片」。清除时间查询，在「全部候选」首段（03:06.09）点「播放本段」。视频下方的短进度条可在本段内定位，点「0.5 倍速」可慢放，再点「恢复原速」。列表可输入页码跳转，方向键移动焦点，回车选中。
3. 点「定位证据峰值」回看普通候选。切换「V1 精选」，选择首段（03:18.24），点「定位触发点」并查看双方轨迹和关联候选。精选保留原过程编号，首个可见编号为 25。
4. 现场演示时选未复核候选，按实际观察填写结论和原因，备注标明演示，点击「保存复核结论」。刷新、重开同一任务和候选，核对备注。演示记录不进入正式评价。
5. 展开「导出报告」，选择「导出 JSON 数据」或「导出 PDF 报告」。整场 PDF 含数千页，建议搜索演示备注定位。导出文件只在授权环境保存。

</details>

<details>
<summary>使用冻结数据复算两场测试结果</summary>

工程收尾基线 `ae2b871`，正式评价冻结代码 `83fb24a`。[合并入口](scripts/score-frozen-tests.mjs) 调用[原评价器](scripts/evaluate-contact.mjs)。在有权访问本机两份核对包、五法输入和真实回执的环境运行，采用 Node.js 22 或更新版本。以下命令从原工作区根目录执行，在不同源码目录下运行时，将 `$receipts` 指回原工作区对应目录。

```powershell
$root = 'F:/FRAMECALL-v35-03/formal'
$receipts = 'storage/experiments/v35-03/referee-receipts'
$out = Join-Path $root ("recheck-" + (Get-Date -Format yyyyMMdd-HHmmss) + ".json")
node scripts/score-frozen-tests.mjs $root "$receipts/0E06-participant-e219ad1f71f6.json" "$receipts/3299-participant-feadcd044a32.json" $out
if ($LASTEXITCODE -ne 0) { throw '复算失败' }
Get-FileHash -Algorithm SHA256 -LiteralPath $out
```

复算不调用 GPU，不改变冻结包。可在上方正式结果文档中查阅同机复算哈希。

</details>
