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

先排除无效和未标注区域内的预测。对同场、同一连续轴、容差内的可见接触与有效候选，正式包须提供人工核对的双方参与者及争抢过程关系。在每场的 `participantReview` 填真实复核记录引用 `recordRef`，并在 `pairs` 为每条时间合格边填写 `{truthId, predictionId, decision}`。双方和过程均一致用 `SAME_PAIR_AND_CONTEST`，已确认不同用 `DIFFERENT`，无法辨认用 `UNRESOLVED`。时间邻近、同一区域和共享一个跟踪 ID 均不足以自动填表。没有时间合格边时可交空数组。存在未核或存疑的合格边时，入口返回待复核错误并停止正式计分，保留原事件与分母。仅合成夹具允许省略该表来单测时间逻辑。

评价器在合格边上先最大化一对一配对数，再最小化首次接触与峰值的总绝对时差。残量图允许重新分配已选边，支持同时争抢的交叉匹配；相同输入的结果确定。逐场结果保留人工记录引用。

未匹配的有效接触计 FN。未匹配预测若落在已裁定的画面不足或范围外区间，单列其原因，其余计 FP（包括无接触争抢）。输出逐场及微平均的 TP、FP、FN、Precision、Recall、F1，零分母为 JSON null。逐记录保留源点、比赛时间、配对和误差。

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
