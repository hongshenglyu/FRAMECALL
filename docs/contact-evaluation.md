# CONTACT 事件级评价

```powershell
node scripts/evaluate-contact.mjs docs/examples/contact-evaluation.synthetic.json
node --test scripts/tests/test-evaluate-contact.mjs
```

CLI 读取一个 JSON，向 stdout 输出 JSON，输入非法时退出码为 1。仓库示例为 [SYNTHETIC 合成夹具](examples/contact-evaluation.synthetic.json)。历史 `evaluate-predictions.mjs` 继续用于旧 `annotation.v1` 结果。

## 输入和来源

- 顶层 `schema` 为 `framecall.contact-evaluation.v1`。夹具用 `kind: SYNTHETIC`。正式包用 `ADJUDICATED`，必须填写 `protocol.frozenRef` 与显式 `protocol.toleranceMs`，每次评价同一 split 的单个方法。合成夹具默认 2000 毫秒。正式容差仍待开发试标核定。
- `matches` 每项包含唯一 `matchId`、`split`（DEVELOPMENT、VALIDATION、TEST）、`segments`、`truth`、`predictions`。正式包需填写 `coverageReviewRef`（全覆盖人工核查记录）和 `predictionRunRef`（已完成的预测运行记录）。每个有标注覆盖的段也要填写对应 `predictionRunRef`。全负场或零候选运行可分别有空 `truth` 或 `predictions`。记录引用由实验人员核实。
- 每个 `segment` 指定 `partId`、比赛内唯一 `segmentId`、连续性编号 `continuityId`、视频流 `timeBase`、源整数 PTS 范围 `[sourceStartPts, sourceEndPts)` 及起点 `matchStartMs`。换算公式为 `matchStartMs + (sourcePts - sourceStartPts) × timeBase × 1000`。先去除重叠，同一连续编号只用于原片证实可直接衔接的区间。实际断点使用不同编号。每段 `annotatedRanges` 为人工连续查阅的源 PTS 半开区间数组，可选 `invalidRanges` 标记无有效比赛画面的区间。其余为未覆盖。
- 源点统一写成 `{partId, segmentId, sourcePts}`。人工记录含 `id, sceneType, visibility, start, end`。正式记录的 `decision` 填 `source: LICENSED_REFEREE_ADJUDICATION`、不同自然人对应的脱敏 `annotatorId` 与 `reviewerId`、`recordRef`。只有争抢 `CONTEST` 中的 `VISIBLE_CONTACT` 可作为正例，必须记录 `firstContact`，且位于 `[start,end)` 内。其余记录分别用 `NO_VISIBLE_CONTACT`、`INSUFFICIENT_VIEW`、`OUT_OF_SCOPE`。裁判身份、资格及裁定需由项目方核实。
- 预测包含 `id`、`eventType: CONTACT`、`peak` 和可空的 `playableClipId`。对应可播片段在同场 `clips` 内声明唯一 `id`、已验证可播的 `mediaRef`、源 `start` 与排他 `end`。关联必须覆盖峰值。实际播放及帧区间由制包者核验。
- 候选转换可调用 `convertContactCandidates(run.methods.combined, {matchId, partId, segmentId, sourceSegmentId, timeBase})`。每次仅传已确认的原片段候选，`sourceSegmentId` 来自 P3 产物，`segmentId` 对应评价包。转换保留 `peakSourcePts`，默认无片段关联。上传裁切样片需先取得原片映射。人工裁定可按上述接口录入 JSON，P5 的试标导出保留作复核材料。

## 统计口径

先排除无效和未标注区域内的预测。同场、同一连续轴内，时间合格边只依据候选原始峰值与人工首次可见接触时刻的绝对差。拟议上限为 2000 毫秒，包含边界，待导师批准。四组主对照保留原预测 ID 与峰值。V1 每个实际过程使用按源分段限定的过程 ID、原始种子触发峰和实际窗口。播放入口与连续回看组只用于应用层统计。

每场在 `participantReview` 填真实复核记录引用 `recordRef`，并在 `pairs` 为每条时间合格边填写 `{truthId, predictionId, decision}`。人工确认双方及同次争抢一致填 `SAME_PAIR_AND_CONTEST`。确认不同填 `DIFFERENT`。实际核查后因遮挡或身份不清仍难确认填 `MATCH_UNCERTAIN`。空缺和历史 `UNRESOLVED` 停止正式计分。旧口径见 [联合审查前的协议](https://github.com/hongshenglyu/FRAMECALL/blob/8a6d5293f5897c94d1b3d5da559636e834eae6b3/docs/contact-evaluation.md)。仅合成夹具允许省略人工表来单测时间逻辑。无时间合格边时可交空数组。

评价器在合格边上先最大化一对一配对数，再最小化首次接触与峰值的总绝对时差。残量图允许重新分配已选边，支持同时争抢的交叉匹配；相同输入的结果确定。逐场结果保留人工记录引用。

未匹配的有效接触计 FN。未匹配预测若落在已裁定的画面不足或范围外区间，单列其原因，其余计 FP（包括无接触争抢）。输出逐场及微平均的 TP、FP、FN、Precision、Recall、F1，零分母为 JSON null。逐记录保留源点、比赛时间、配对和误差。

保守主结果 `micro` 只接纳确认一致的边。`optimisticMicro` 让确认一致和已核存疑的边共同重新参与同一算法，两组共用真值、候选及有效覆盖。存疑边数及涉及的真值和预测数见 `uncertain`。困难负样本单列实际裁定为 `NO_VISIBLE_CONTACT` 的 `CONTEST` 总数、时间区间被未匹配正式 FP 峰值落入的争抢数，以及去重峰值数。这些预测已包含在主 FP 中。

## 按人工事件准备主体核对

每个方法使用同一批已裁定真值和有效区间，顶层填 `method`。四组主对照可在各场的 `evidenceFiles` 填既有评分 JSONL 路径，用原峰值与支持证据对齐候选。V1 可调用 `convertV1ContactProcess` 输出单个真实过程的预测及窗口。原片定位需保留 `segments[].mediaStartPts`，可从现有帧索引的 `rawFirst` 读取。

```powershell
node scripts/prepare-contact-review.mjs A.json baseline.json without-closing.json without-change.json V1.json > review-material.json
node scripts/apply-contact-review.mjs A.json contact-review-progress.json > A-reviewed.json
node scripts/evaluate-contact.mjs A-reviewed.json
```

打开 [本机核对页](../scripts/match-annotation/contact-review.html)，载入材料、选择人工事件与方法，载入对应原片并定位原始峰值。可叠加真实缓存中的位置与 Track ID。记录真实参与者、观察到的轨迹有效区间和前后换号。证据充足时可另存 `NO_VALID_TRACK` 及理由，该记录保留供复核。相同证据经过人工确认才可将同一判断逐项用于其他方法。导出复核进度可重新载入，正式制包存档原始进度及证据。

## 复核覆盖与观看时长

`clips` 表示已交付的可播放窗口。每项 `kind` 为 `MP4`（默认）或 `SOURCE`（原视频按指定起止定位）。候选的 `playableClipId` 可引用任一类型。只有原视频入口、没有起止的回看不计为已交付窗口。缺少 `clips` 时 `reviewMedia` 为 null，明确交付为空则传 `[]`。

命中事件的关联窗口覆盖人工起止才算完整，缺窗口计入命中分母。输出完整数、占命中比、占全部正例比，并分别记 MP4 与原片完整数。按连续源区间，以已检查覆盖扣除无效画面作为评价时长。实际窗口裁入该范围后取并集，分列两种媒介及合并去重的时长和占比。合并占比不能直接相加。该占比衡量需观看的素材长度，实际复核用时需单独计时。

## 整场原片推理与轨迹复算

在项目根目录，用户暂停标注且显卡与内存空闲时运行。输出目录应是一个新实验目录。

```powershell
& ai-service/.venv-yolo/Scripts/python.exe -B scripts/real-contact-match.py --match-id E2026-74AA541E7B --event-root 'F:/2026年吉林外国语大学足球联赛' --out storage/experiments/full-74AA
& ai-service/.venv-yolo/Scripts/python.exe -B scripts/real-contact-match.py --match-id E2026-74AA541E7B --out storage/experiments/full-74AA --stage score
```

入口遵守整场清单的原片范围和 P002/P003 去重接缝。每个原始文件连续解码一次，按行写检测和轨迹。I/O 批次无跟踪重置或候选截断。原片或真实 PTS 断点另分跟踪作用域；跨物理文件的轨迹身份不拼接，已对齐的文件在评价映射仍可共享连续编号。保存检测、轨迹、分段映射、固定参数及完成标记。再次运行 `--stage score` 从轨迹复算距离基线、组合、去接近速度、去相对速度变化四组，使用独立输出目录。

各组 JSONL 每行含 `candidate` 原始证据、`prediction` 峰值和 `window` 原片回看窗口。核验实际可回看后，把选定组的 `prediction` 和实际交付的 `window` 分别纳入正式评价的 `predictions` 和 `clips`。交付 MP4 时改用实际编码覆盖的源时间及媒体引用。若有真实源断点，按 `segments.json` 调整真值点和人工覆盖的段归属。完整推理的完成标记、人工裁定、标注覆盖和冻结协议引用均需在正式评价前核对。
