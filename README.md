# FRAMECALL｜刻界

《基于 ByteTrack 的足球接触类犯规辅助复核系统设计与实现》

系统面向单机位足球录像的赛后复核。Vue 3 工作台连接 Spring Boot 和 MySQL，FastAPI 使用 YOLOv8l、ByteTrack 与运动特征生成接触候选。裁判按争议时间回看原片，按需保存判断。系统不自动判罚。

## 交付状态

工程收尾基线 `ae2b871`，正式评价冻结代码 `83fb24a`。六场已裁定，三场开发，23A6 仅完成整场推理及前三次争抢的有限验收，全场精度未测。0E06 和 3299 已完成全部主体核对及五法计分。74AA 是已完成的开发场演示任务，与独立测试分开。

| 两场测试，171 次可见接触 | 命中 | 查准率 | 查全率 | F1 | 去重观看占比 |
|---|---:|---:|---:|---:|---:|
| 距离基线 | 133 | 0.686% | 77.778% | 1.360% | 99.858% |
| 组合 A | 136 | 0.742% | 79.532% | 1.470% | 99.707% |
| V1 精选 | 12 | 7.547% | 7.018% | 7.273% | 6.540% |

A 适合查找原始证据，全量回看仍接近整场。V1 遗漏较多。五分钟速览是可选播放方式，未参加正式五法计分。观看占比按窗口并集计算，实际复核用时未测。

## 本机启动 74AA

在 Windows PowerShell 中进入项目根目录。已启动时直接打开 [工作台](http://127.0.0.1:5173)，无需重复启动。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\start-74aa.ps1
```

**使用精简交付目录时**，在该目录的 `FRAMECALL` 根目录运行下方命令，借用原工作区的私有运行环境。按本机真实路径设置变量。两种启动方式任选一种。

```powershell
$runtime = Join-Path ([Environment]::GetFolderPath('Desktop')) '毕业设计'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\start-74aa.ps1 -RuntimeRoot $runtime
```

- 启动入口读取原工作区 `.codex-work/v29-mysql/env.json`，复用 MySQL 8.4 的 `framecall_v29_mysql` 库（127.0.0.1 端口 13306）。程序和数据目录位于实体盘 `A:\FRAMECALL\mysql` 下的 `mysql-8.4.13-winx64` 和 `db`。数据库停机时脚本直接启动现有实例，无需虚拟盘。如迁移数据库，可用 `-MySqlRoot` 指向含这两个目录的英文路径。原工作区的旧数据库目录只作备份，勿同时启动。脚本不初始化库、不创建账户。
- 三个任务的原片、剪辑和关键帧统一由后端从 `F:\FRAMECALL-v35-03\storage` 读取。请保持 F 盘连接。若迁移媒体，需同时核对库内绝对路径及 `-StorageRoot`。请勿使用演示重置脚本。
- 浏览器入口为 `http://127.0.0.1:5173`，后端端口 8080，AI [健康检查](http://127.0.0.1:8001/health)。若端口被占用，先确认原服务是否在运行。启动日志在 `storage/logs/74aa/`。使用已有授权账户，口令保留在私有环境。
- 入口复用 JDK 17、已构建的 `backend/target/assist-0.1.0.jar`、Node.js 与 `frontend/node_modules`、原工作区的 `ai-service/.venv-yolo`。查看已保存任务无需重新推理。

## 演示步骤

1. 登录后在比赛库搜索 74AA，选择任务 3 的「进入复核」，保留「当前结果」。比赛时段内有 A 候选 7,011 条、V1 精选 96 个过程。相同播放窗口合并后分别有 6,965 和 89 个入口。
2. 争议时间起点填 187 秒，点「定位原片」。清除时间查询，在「全部候选」首段（03:06.09）点「播放本段」。视频下方的短进度条可在本段内定位，点「0.5 倍速」可慢放，再点「恢复原速」。列表可输入页码跳转，方向键移动焦点，回车选中。
3. 点「定位证据峰值」回看普通候选。切换「V1 精选」，选择首段（03:18.24），点「定位触发点」并查看双方轨迹和关联候选。精选保留原过程编号，首个可见编号为 25。
4. 现场演示时选未复核候选，按实际观察填写结论和原因，备注标明演示，点击「保存复核结论」。刷新、重开同一任务和候选，核对备注。原来两条赛前演示记录已离线归档。演示记录不进入正式评价。
5. 展开「导出报告」，选择「导出 JSON 数据」或「导出 PDF 报告」。整场 PDF 含数千页，建议搜索演示备注定位。导出文件只在授权环境保存。

真实上传分析会在保存候选前识别小球迷转播右上角持续出现的「未开始」「中场」「完场」，按源视频时间戳排除相关时段，裁短跨界播放窗口。原片仍可完整定位。其他版式、遮挡和缺少记分牌时可能漏筛，不按固定分钟数推断开球或终场。此规则只用于系统业务，历史冻结实验保留原口径。

## 正式评价与复算

- [五法逐场与合并指标 CSV](docs/experiments/V3.5-03-test-metrics.csv) 可直接查阅。比例列按 0 到 1 保存，时长单位为毫秒。
- [正式结果及限制](docs/experiments/V3.5-03-正式评价与实验收口.md#2026-12-12-两场正式测试结算) · [播放入口与连看组](docs/experiments/V3.5-03-正式评价与实验收口.md#两场测试的播放入口与连看组) · [冻结评价口径](docs/contact-evaluation.md)
- [合并入口](scripts/score-frozen-tests.mjs) 调用[原评价器](scripts/evaluate-contact.mjs)。在有权访问本机两份核对包、五法输入和真实回执的环境运行，采用 Node.js 22 或更新版本。以下命令从原工作区根目录执行，精简目录下将 `$receipts` 指回原工作区对应目录。

```powershell
$root = 'F:/FRAMECALL-v35-03/formal'
$receipts = 'storage/experiments/v35-03/referee-receipts'
$out = Join-Path $root ("recheck-" + (Get-Date -Format yyyyMMdd-HHmmss) + ".json")
node scripts/score-frozen-tests.mjs $root "$receipts/0E06-participant-e219ad1f71f6.json" "$receipts/3299-participant-feadcd044a32.json" $out
if ($LASTEXITCODE -ne 0) { throw '复算失败' }
Get-FileHash -Algorithm SHA256 -LiteralPath $out
```

同机哈希与明细留存位置见[复算记录](docs/experiments/V3.5-03-正式评价与实验收口.md#复算与留存)。复算不调用 GPU，不改变冻结包。

## 源码与环境准备

原工作区已准备好依赖。仅在新解压的源码目录缺少构建产物时执行下列命令。需要 Node.js、npm、JDK 17 和 Maven 3.9。构建过程可能需要网络。

```powershell
npm.cmd --prefix frontend ci
mvn.cmd -f backend/pom.xml -DskipTests package
```

在新环境准备真实分析服务时，使用 Python 3.11，参见 [AI 服务说明](ai-service/README.md)。

```powershell
py -3.11 -m venv ai-service/.venv-yolo
.\ai-service\.venv-yolo\Scripts\python.exe -m pip install -r ai-service/requirements-real-contact.txt -r ai-service/requirements-bytetrack.txt
```

新视频分析依赖兼容的 CUDA 环境和已登记的 YOLOv8l 权重，可用 `FRAMECALL_D2_WEIGHTS` 指向原文件。服务端配置名见[配置示例](config/security-keys.example.properties)。后端需要独立的 JWT 密钥、服务令牌、数据库连接及共享存储。FastAPI 的 `AI_SERVICE_TOKEN`、`AI_CALLBACK_BASE_URL`、`AI_STORAGE_ROOT` 须与后端对应值一致。真实值只放本机。首次初始化仅限空账户库，已有 74AA 库保持初始化关闭。

源码包不分发录像、模型、私人数据库、凭据、人工回执或带身份的导出报告。仅凭源码不能恢复任务 3 或复算私有逐条结果。完整研究历史保留在[项目仓库](https://github.com/hongshenglyu/FRAMECALL/tree/dev/real-ai-pipeline/docs/experiments)。
