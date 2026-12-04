# FRAMECALL 研究历史索引

本索引按实验所回答的问题编排。原报告保留参数、数据口径、限制和复现方法。开发集初标及技术自查的证据层级见各报告，正式裁判评价另循[评价协议](../contact-evaluation.md)。工程验收和人工标注流程见[项目日志](../PROJECT_LOG.md)。

|阶段|适合引用的研究证据|记录与提交|
|---|---|---|
|真实管线与评价基础|真实轨迹上的三指标、证据峰与候选片段；从源录像进入人工复核。独立裁定的事件评价入口单独实现。|[候选实现](../ai/p3-real-contact-candidates-20261110.md)、[复核系统](../ai/p4-real-contact-review-20261111.md)、[12e4eea](https://github.com/hongshenglyu/FRAMECALL/commit/12e4eead8093678a20e574377117465961974bc8)、[2168706](https://github.com/hongshenglyu/FRAMECALL/commit/2168706c261763549ebbf2de82692241255745aa)|
|V2.9 开发基线|三场真实缓存、源 PTS、距离基线及两项消融；区分时间邻近和身体接触主体；A 共 26,118 个组合候选。|[开发集专项审查](V2.9-开发集专项审查.md)、[核心算法审查](V2.9-核心接触候选算法审查.md)、[3a13d68](https://github.com/hongshenglyu/FRAMECALL/commit/3a13d68a30f0956ef2b7e71c05826b1027e787ad)、[e2f1338](https://github.com/hongshenglyu/FRAMECALL/commit/e2f13384918293626b4046cb1e41976621a074bc)|
|V2.9 A/B|按配对支持、共动与短断轨重组候选。相同窗口下，三场等权观看占比从 99.44% 到 96.23%。|[A/B 逐场对照](V2.9-开发集候选AB对照.md)、[395eef4](https://github.com/hongshenglyu/FRAMECALL/commit/395eef4ef2ee492e9fe9101cbfc271301a99d31e)|
|V3.0 11A、11B|短窗定位暴露远景缺球和鞋等误框。对 A 候选追加球区约束，并保留未知，连续段观看时长几乎未降。|[足球定位诊断](V3.0-11A-足球检测与动态争球区域专项审查.md)、[A/C 对照](V3.0-11B-开发集足球上下文AC对照.md)、[d60d3d4](https://github.com/hongshenglyu/FRAMECALL/commit/d60d3d456485c2141885913034cfeccb71924f8e)、[09c3685](https://github.com/hongshenglyu/FRAMECALL/commit/09c3685bfe60fcce27b7407aee6040ec0cab2f40)|
|V3.0 11C|生成后提高得分门槛或限制复核预算，会同时丢失初标邻峰及完整覆盖。|[成本曲线](V3.0-11C-三指标评分与复核预算.html)、[逐场预算表](V3.0-11C-复核预算.csv)、[47684e1](https://github.com/hongshenglyu/FRAMECALL/commit/47684e15ce2386d1dafec89fbcdfb770fcf8f903)|
|V3.1 球驱动区间|比较人工区域草案、自动球区、专用权重。135 秒实验揭示将未知也交给人工后的实际成本。|[区域生成](V3.1-01-球驱动候选重新设计.md)、[检测与恢复](V3.1-02-专用足球定位与争抢区域.md)、[结果表](V3.1-02-results.csv)、[461e20c](https://github.com/hongshenglyu/FRAMECALL/commit/461e20cd0ae235cc8cf2d2cc8737c73d5f458903)、[f3a5c1a](https://github.com/hongshenglyu/FRAMECALL/commit/f3a5c1abba27e1a661968d842b503537a87f3220)|
|V3.2 双人争球|8 处可比争抢中仅 1 处同时具备可信球位与正确双方。两例准确球位对照进一步分辨轨迹断块、佐证时机和主体转移。|[关系结果](V3.2-01-双人争抢关系建立.md)、[案例表](V3.2-01-cases.csv)、[真球对照](V3.2-01B-准确球位诊断.md)、[对照数据](V3.2-01B-results.jsonl)、[e9ff171](https://github.com/hongshenglyu/FRAMECALL/commit/e9ff1712ff49e838ffdc113e4f7191d59e776a3b)、[f10ff79](https://github.com/hongshenglyu/FRAMECALL/commit/f10ff794e6825ff450219e3c30ccb49c62c410ec)|
|V3.3-01 人物交互过程|转为先分析人物。相同原片窗口下，13.5 分钟内入口从 1,466 到 396，完整覆盖的可见接触初标从 11/20 到 4/20。|[实验与失败案例](V3.3-01-人物交互过程筛选.md)、[逐段对照](V3.3-01-对照.csv)、[配置](../../config/contact-interaction.dev.json)、[eeb28a0](https://github.com/hongshenglyu/FRAMECALL/commit/eeb28a01c376e332c8bf99d3acd103f619deca4d)|
|V3.3-01B 球队归属辅助|Lab 原型与连续轨迹投票出现异队错分和守门员误判。T 的优先级调整与 R 的短时例外均没有改善观看或人工初标覆盖。|[实验报告](V3.3-01B-球队归属辅助.md)、[逐区间对照](V3.3-01B-对照.csv)、[核查汇总](V3.3-01B-核查.json)、[a797590](https://github.com/hongshenglyu/FRAMECALL/commit/a797590623b34d92f5a2c4e4f57d569908cfe8fb)|
|MDE-01A 三指标离线诊断|五个历史组合文件逐字节重放一致。15,008 个双缺峰中 12,016 个受连续历史门槛阻断，同块 ±400 ms 仅 580 个可取速度变化。32 个初标过程提供逐帧主体核查材料。|[报告](MDE-01A-法医诊断报告.md)、[五层统计](MDE-01A-五层统计.csv)、[阻断原因](MDE-01A-缺失原因汇总.csv)、[邻域速度](MDE-01A-邻域速度汇总.csv)、[48b10f4](https://github.com/hongshenglyu/FRAMECALL/commit/48b10f427cc6fcb121e821ac4f058415c0580f43)|
|MDE-01A-2 主体与区分度终检|32 条真人主体核查及 19 条附近配对判断。相对距离基线，810 秒内 A 少 123 个入口，去重观看少 0.99 秒。|[终检报告](MDE-01A-2-主体与区分度终检报告.md)、[脱敏汇总](MDE-01A-2-脱敏汇总.csv)|
|V3.4-01 人物检测短片快检|四组模型与 FP16 控制组在同一 1,109 帧完成 CUDA 推理。固定 96 个主体参考帧，首批 18 帧待人工独立框选。|[实测、匹配口径与复现](V3.4-01-人物检测选型.md)|
|V3.4-01C 首批主体质量|同一 18 帧有效双主体分母为 13，D0 / D1 / D2 / D3 匹配 7 / 11 / 12 / 13。前后帧与锚点分列，区分缺框、合并与定位偏差。|[对照报告](V3.4-01-人物检测选型.md)、[脱敏逐事件表](V3.4-01C-逐事件检出.csv)|
|V3.4-01D 连续检测与固定跟踪|同源 810 秒下四组双主体轨迹匹配 6/7/12/9（分母 13）。A 入口变化明显，四组去重观看均超过 808 秒。|[阶段报告](V3.4-01D-连续感知与固定跟踪对照.md)、[分段汇总](V3.4-01D-分段汇总.csv)、[初标对照](V3.4-01D-初标对照.csv)|
|V3.4-02A 定点跟踪与过程诊断|D2 主要缺口集中于一次镜头变化后的未确认建轨。D2 重放 A 的 1,390 入口及 808.833 秒观看；纯支持并集 501.378 秒，说明扩窗空间和完整性约束并存。5 条同帧核实竞争对全在原距离门槛外。|[跟踪归因与过程级诊断](V3.4-02A-跟踪归因与过程级候选诊断.md)|
|V3.4-02B-1 扩窗与候选组织|W2 仅少看 1.176 秒，完整可见接触由 11/20 到 9/20。同轨分组减 1 个媒体入口，时长不变。0.50 队列保留 508 条、已核同主体 2/4。|[综合报告](V3.4-02B-1-自适应扩窗与候选组织.md)、[逐事件对照](V3.4-02B-1-逐事件对照.csv)|
|V3.4-03A 争议区间复核准备|验证缓存时空查询和原候选保留，设计三组可用性对照。五场存有覆盖声明，第六场缺本机初标。|[准备报告](V3.4-03A-重点区域与争议区间复核准备.md)|
