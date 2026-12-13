<template>
  <div class="detail-layout">
    <div class="event-visual">
      <header class="player-heading">
        <span><el-icon><VideoCamera /></el-icon>{{ useSourceVideo ? '原片回看' : isContact ? '片段回看' : '事件详情' }}</span>
        <span v-if="clipRange" class="window-time">当前 {{ timecode(positionMs) }}</span>
        <span v-else-if="playback?.window" class="window-time">
          {{ timecode(playback.window.startMs - mediaOrigin) }} – {{ timecode(playback.window.endMs - mediaOrigin) }}
        </span>
      </header>
      <template v-if="isContact">
        <video v-if="reviewVideoUrl" ref="player" :key="reviewVideoUrl" class="review-video" controls playsinline preload="metadata"
          @seeking="positionMs = $event.target.currentTime * 1000" @ratechange="halfSpeed = $event.target.playbackRate === 0.5"
          :src="reviewVideoUrl" @loadedmetadata="initialSeek" @timeupdate="limitPlayback" @error="mediaError = true" />
        <el-alert v-else title="本轮未提取此候选片段，原始候选及证据记录仍保留。" type="info" :closable="false" />
        <el-alert v-if="mediaError" title="视频资源无法播放，请核查文件和浏览器支持的格式。" type="error" :closable="false" />
        <div v-if="clipRange && !mediaError" class="clip-range">
          <span>{{ timecode(clipRange.start) }}</span>
          <div class="clip-track" :style="{ '--played': clipProgress + '%' }">
            <input type="range" aria-label="片段内定位" :aria-valuetext="timecode(positionMs)"
              :min="clipRange.start" :max="clipRange.end" :value="positionMs" step="10"
              @input="seek($event.target.valueAsNumber / 1000)" />
            <i v-if="clipRange.marker >= 0 && clipRange.marker <= 100" :style="{left: clipRange.marker + '%'}" />
          </div>
          <span>{{ timecode(clipRange.end) }}</span>
        </div>
        <div class="frame-toolbar playback-tools">
          <el-button v-if="!useSourceVideo" :disabled="!event.clipPath || mediaError" @click="seek(0)">片段起点</el-button>
          <el-button v-if="playback?.window" type="primary" :icon="VideoPlay" :disabled="!reviewVideoUrl || mediaError" @click="playWindow(playback.window)">播放本段</el-button>
          <el-button v-if="continuous && (continuous.endPts > playback.window.endPts || continuous.startPts < playback.window.startPts)"
            :icon="Connection" :disabled="!reviewVideoUrl || mediaError" @click="playWindow(continuous)">连看重叠片段</el-button>
          <el-button v-if="!isPilot" :icon="Aim" :disabled="!reviewVideoUrl || mediaError" @click="seek(peakSeconds)">
            {{ playback?.processes?.length ? '定位触发点' : '定位证据峰值' }}
          </el-button>
          <el-button :disabled="!reviewVideoUrl || mediaError" :class="{slow:halfSpeed}" @click="toggleSpeed">{{ halfSpeed ? '恢复原速' : '0.5 倍速' }}</el-button>
        </div>
        <p class="muted">{{ isPilot ? '预览帧和选材原因仅供参考，接触情况以人工标注为准。' : '接触线索仅供复核，犯规由裁判判断。定位点可能与首次接触时间不同。' }}</p>
        <div v-if="playback?.processes?.length" :key="playback.key" class="process-list">
          <strong>V1 过程 {{ playback.processes[0].id }}</strong> · {{ processLabel(playback.processes[0]) }}
          <details v-if="playback.processes.length > 1">
            <summary>同窗另有 {{ playback.processes.length - 1 }} 个精选过程</summary>
            <div v-for="process in playback.processes.slice(1)" :key="process.id">
              <strong>V1 过程 {{ process.id }}</strong> · {{ processLabel(process) }}
            </div>
          </details>
        </div>
        <el-select v-if="relatedEvents.length > 1" :model-value="event.id" @change="selectRelated" aria-label="同片段原始候选">
          <el-option v-for="related in relatedEvents" :key="related.id" :value="related.id" :label="related.externalId" />
        </el-select>
        <details v-if="isImagePath(event.keyframePath)">
          <summary>{{ isPilot ? '素材预览帧（不是接触标签）' : '候选峰值原始帧' }}</summary>
          <img class="keyframe" :src="fileUrl('event', event.id, 'keyframe')" alt="源视频候选峰值帧" />
        </details>
      </template>
      <img v-else-if="isImagePath(event.keyframePath)" class="keyframe" :src="fileUrl('event', event.id, 'keyframe')" />
      <div v-else class="keyframe keyframe-placeholder">无关键帧</div>
      <div v-if="!isContact" class="frame-toolbar">
        <el-button :icon="ArrowLeft">上一帧</el-button>
        <el-button :icon="VideoPlay">慢放</el-button>
        <el-button :icon="ArrowRight">下一帧</el-button>
      </div>
      <div class="evidence-summary">
        <div>
          <span>{{ clipRange ? (playback.processes.length ? '触发时间' : '定位时间') : isPilot ? '素材起点' : '时间点' }}</span>
          <strong>{{ clipRange ? timecode(peakSeconds * 1000) : formatTime(event.timestampMs) }}</strong>
        </div>
        <div>
          <span>涉事轨迹</span>
          <strong class="track-ids">{{ event.involvedTrackIds || '—' }}</strong>
        </div>
        <div v-if="!isPilot">
          <span>{{ isContact ? '复核优先级' : '置信度' }}</span>
          <strong>{{ confidenceText }}</strong>
        </div>
      </div>
      <ContactAnnotationForm v-if="isPilot" :event-id="event.id" :read-time="readPlaybackTime" :review-count="event.reviews?.length || 0" @seek="seek($event / 1000)" @revisions="annotationRevisions = $event" @saved="emit('reviewed')" />

      <details v-if="isContact" class="contact-quality">
        <summary>原始证据与时间来源</summary>
        <p class="muted">{{ event.externalId }} · {{ isPilot ? `${formatTime(contact.clip.firstSourceTimeMs)}—${formatTime(contact.clip.lastSourceTimeMs)}` : contact.candidate ? `源 PTS ${contact.candidate.peakSourcePts} · ${formatTime(contact.candidate.peakTimeMs)}` : formatTime(event.timestampMs) }}</p>
        <p class="muted source-reference">{{ contact.source?.relativePath }}<br />{{ contact.source?.matchId || contact.source?.localScopeId }} / {{ contact.source?.partId || '本次上传视频' }}</p>
        <p v-if="contact.source?.identityStatus === 'UNCONFIRMED_UPLOAD'" class="muted">正式比赛身份未确认；时间以本次上传视频为准。</p>
        <p v-for="process in playback?.processes" :key="process.id">
          V1 过程 {{ process.id }} · 原候选与轨迹段 {{ process.episodes.map(([id, index]) => `${id} / 第${index + 1}段`).join('、') }}
        </p>
      </details>
      <details v-if="isContact" class="contact-quality">
        <summary>轨迹与证据质量限制</summary>
        <p>图像平面近似；轨迹编号尚未核实到人。以下区间仅表示局部运动样本支持。</p>
        <p v-for="flag in contact.candidate?.qualityFlags || []" :key="flag">{{ qualityLabel(flag) }}</p>
        <p v-for="(episode,index) in contact.candidate?.pairEpisodes || []" :key="index">
          轨迹段 {{ index + 1 }} · {{ episode.pairTrackKeys.join(' / ') }} · {{ episode.supportFrames }} 帧
        </p>
        <p v-for="person in contact.candidate?.trackParticipants || []" :key="person.trackKey">
          {{ person.trackKey }}<br />
          {{ person.localMotionSupportRanges.length ? person.localMotionSupportRanges.map(r => `${formatTime(r.startTimeMs)}—${formatTime(r.endTimeMs)}`).join('；') : '没有可用连续运动区间' }}
        </p>
      </details>

      <details v-if="trackBoxes.length" class="contact-quality">
        <summary>轨迹框 · {{ trackBoxes.length }} 个目标</summary>
        <div class="track-box-list">
          <div v-for="box in trackBoxes" :key="box.trackId" class="track-box-row">
            <div>
              <strong>轨迹 {{ box.trackId }}</strong>
              <span>{{ labelForBox(box) }}</span>
            </div>
            <div>{{ boxText(box.box) }}</div>
            <el-progress :percentage="percent(box.confidence)" :show-text="false" />
          </div>
        </div>
      </details>
    </div>

    <div class="event-explain">
      <div class="event-heading">
        <div class="panel-title">裁判复核</div>
        <span class="review-state" :class="{ recorded: event.reviews?.length }">{{ event.reviews?.length ? '已复核' : '待复核' }}</span>
      </div>
      <p v-if="isPilot" class="muted">原始标注与裁判结论分别保存。先提交人工原始标注，再选择具体修订版本进行复核。</p>
      <el-form label-position="top">
        <el-form-item v-if="isPilot" label="被复核的原始标注版本">
          <el-select v-model="review.annotationRevisionId" placeholder="先选择已提交的原始标注" aria-label="被复核标注版本">
            <el-option v-for="row in submittedAnnotations" :key="row.id" :value="row.id" :label="`${row.annotationKey.slice(0,8)} / 第${row.revision}版 / ${row.annotator.displayName}`" />
          </el-select>
        </el-form-item>
        <el-form-item label="结论">
          <el-select v-model="review.result" placeholder="请选择复核结论" style="width: 100%">
            <template v-if="isContact">
              <el-option label="可见身体接触" value="VISIBLE_CONTACT" />
              <el-option label="未见身体接触" value="NO_VISIBLE_CONTACT" />
              <el-option label="画面不足以判断" value="INSUFFICIENT_VIEW" />
            </template>
            <template v-else>
              <el-option label="成立" value="CONFIRMED" />
              <el-option label="不成立" value="REJECTED" />
              <el-option label="无法判断" value="UNCERTAIN" />
            </template>
          </el-select>
        </el-form-item>
        <el-form-item label="原因">
          <el-select v-model="review.reasonCode" placeholder="请选择原因" style="width: 100%">
            <el-option label="身体接触明显" value="CONTACT_VISIBLE" />
            <el-option label="接触不足以判定" value="INSUFFICIENT_CONTACT" />
            <el-option v-if="!isContact" label="手臂区域接触球" value="UPPER_LIMB_CONTACT" />
            <el-option v-if="!isContact" label="位置关系需复核" value="POSITION_REVIEW" />
            <el-option v-if="isContact" label="未见接触／正常接近" value="NO_CONTACT_VISIBLE" />
            <el-option v-if="isContact" label="同人重复框" value="DUPLICATE_TRACKS" />
            <el-option v-if="isContact" label="轨迹身份混淆" value="TRACK_IDENTITY_AMBIGUOUS" />
            <el-option label="画面证据不足" value="INSUFFICIENT_EVIDENCE" />
          </el-select>
        </el-form-item>
        <el-form-item label="备注">
          <el-input v-model="review.note" type="textarea" :rows="3" placeholder="记录画面细节或判断依据（选填）" />
        </el-form-item>
        <el-button type="primary" class="save-review" :icon="Check" :loading="saving" :disabled="!review.result || !review.reasonCode || (isPilot && !review.annotationRevisionId)" @click="submitReview">保存复核结论</el-button>
      </el-form>
      <div v-if="event.reviews?.length" class="evidence-section">
        <div class="panel-title">已保存的复核记录</div>
        <p v-for="record in event.reviews" :key="record.id">
          第{{ record.revision }}版 · {{ resultLabel(record.result) }} · {{ record.reviewer }}
          <span v-if="isPilot"> · {{ record.differentAccountFromAnnotator ? '其他账号复核（身份待核实）' : '同账号自查' }}</span><br />{{ record.note }}
        </p>
      </div>
      <details class="contact-quality">
        <summary>{{ eventTypeLabel(event.eventType) }} · 证据指标</summary>
        <p class="muted">{{ event.summary }}</p>
        <el-tag :type="riskTag(event.riskLevel)" size="small">{{ riskLabel(event.riskLevel) }}</el-tag>
        <div class="metric-groups">
          <div v-for="group in metricGroups" :key="group.key" class="evidence-section">
            <div class="section-head">
              <span>{{ group.title }}</span>
              <el-tag size="small" :type="group.tagType">{{ group.metrics.length }}</el-tag>
            </div>
            <div v-for="metric in group.metrics" :key="metric.name" class="metric-card-row">
              <div class="metric-copy">
                <span>{{ metricLabel(metric.name) }}</span>
                <small v-if="metric.description">{{ metric.description }}</small>
                <small v-if="metric.value === null">{{ unavailableLabel(metric.unavailableReason) }}</small>
              </div>
              <div class="metric-value">
                <strong>{{ metricValue(metric) }}</strong>
                <el-progress
                  v-if="isScoreMetric(metric)"
                  :percentage="percent(metric.value)"
                  :show-text="false"
                  :stroke-width="7"
                />
              </div>
            </div>
          </div>
          <el-empty v-if="!metrics.length" description="暂无证据指标" :image-size="72" />
        </div>
      </details>
    </div>
  </div>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { ArrowLeft, ArrowRight, VideoPlay, VideoCamera, Aim, Connection, Check } from '@element-plus/icons-vue'
import { api, fileUrl } from '../api/client'
import ContactAnnotationForm from './ContactAnnotationForm.vue'

const props = defineProps({
  event: { type: Object, required: true }, relatedEvents: { type: Array, default: () => [] },
  sourceVideoId: Number, playback: Object, continuous: Object
})
const emit = defineEmits(['reviewed', 'select-event'])
const player = ref(null)
const positionMs = ref(0), halfSpeed = ref(false)
defineExpose({ pauseVideo: () => player.value?.pause() })
function processLabel(process) {
  return '原始时间戳 ' + process.seed.pts + ' · 双方轨迹 ' + process.seed.pair.map(k => k.split(':T').at(-1)).join(' / ')
}
const mediaError = ref(false)
const saving = ref(false)
const isContact = computed(() => props.event.eventType === 'CONTACT')
const contact = computed(() => JSON.parse(props.event.contactMetadataJson || '{}'))
const isPilot = computed(() => Boolean(contact.value.pilotSample))
const useSourceVideo = computed(() => !props.event.clipPath && props.sourceVideoId
  && contact.value.source?.timeline === 'UPLOADED_FILE_PTS'
  && (contact.value.manual || Number.isFinite(contact.value.candidate?.peakTimeMs)))
const reviewVideoUrl = computed(() => props.event.clipPath ? fileUrl('event', props.event.id, 'clip')
  : useSourceVideo.value ? fileUrl('video', props.sourceVideoId) : null)
// Round up the source PTS so browser seek quantization does not show the preceding frame.
const mediaOrigin = computed(() => contact.value.source?.mediaOriginMs || 0)
const peakSeconds = computed(() => {
  if (!useSourceVideo.value) return contact.value.clipPeakTimeMs / 1000
  const process = props.playback?.processes?.[0]
  if (process) {
    const [n,d] = props.playback.window.timeBase.split('/').map(Number)
    return (Math.ceil(process.seed.pts*n/d*1000)-mediaOrigin.value)/1000
  }
  return (Math.ceil(contact.value.candidate?.peakTimeMs ?? props.event.timestampMs)-mediaOrigin.value)/1000
})
const clipRange = computed(() => {
  const w = props.playback?.window
  if (!useSourceVideo.value || !w || w.endMs <= w.startMs) return null
  const start = w.startMs - mediaOrigin.value, end = w.endMs - mediaOrigin.value
  return { start, end, marker: 100 * (peakSeconds.value * 1000 - start) / (end - start) }
})
const clipProgress = computed(() => {
  const {start, end} = clipRange.value
  return Math.min(100, Math.max(0, (positionMs.value - start) * 100 / (end - start)))
})
const annotationRevisions = ref([])
const currentUser = JSON.parse(localStorage.getItem('user') || 'null')
const submittedAnnotations = computed(() => annotationRevisions.value.filter(r => r.recordType === 'HUMAN' && r.status === 'SUBMITTED'))

const review = reactive({
  result: 'UNCERTAIN',
  reasonCode: 'INSUFFICIENT_EVIDENCE',
  note: '', annotationRevisionId: null
})

const metrics = computed(() => {
  try {
    const parsed = JSON.parse(props.event.evidenceJson || '[]')
    return Array.isArray(parsed) ? parsed : []
  } catch {
    return []
  }
})

const trackBoxes = computed(() => {
  try {
    const parsed = JSON.parse(props.event.trackBoxesJson || '[]')
    return Array.isArray(parsed) ? parsed : []
  } catch {
    return []
  }
})

const confidenceText = computed(() => {
  if (props.event.confidence === undefined || props.event.confidence === null) return '-'
  if (isContact.value) return Number(props.event.confidence).toFixed(3)
  return `${(Number(props.event.confidence) * 100).toFixed(1)}%`
})

const metricGroups = computed(() => {
  const groups = [
    { key: 'rule', title: '轨迹规则证据', tagType: 'primary', names: ['min_distance', 'proximity', 'relative_velocity_delta', 'closing_speed', 'contact_window'], metrics: [] },
    { key: 'pose', title: '局部姿态证据', tagType: 'success', names: ['pose_anomaly', 'box_overlap_ratio', 'limb_extension', 'body_axis_delta'], metrics: [] },
    { key: 'other', title: '其他候选线索', tagType: 'info', names: [], metrics: [] }
  ]

  for (const metric of metrics.value) {
    const target = groups.find((group) => group.names.includes(metric.name)) || groups[2]
    target.metrics.push(metric)
  }
  return groups.filter((group) => group.metrics.length)
})

watch(
  () => props.event,
  () => {
    const latest = isPilot.value ? props.event.reviews?.find(r => r.reviewerId === currentUser?.id) : props.event.reviews?.[0]
    review.result = latest?.result || (isContact.value ? null : 'UNCERTAIN')
    review.reasonCode = latest?.reasonCode || (isPilot.value ? '' : 'INSUFFICIENT_EVIDENCE')
    review.note = latest?.note || ''
    review.annotationRevisionId = latest?.annotationRevisionId || null
  }, { immediate: true }
)
watch(() => props.event.id, () => { annotationRevisions.value = [] })
watch(reviewVideoUrl, () => { mediaError.value = false; halfSpeed.value = false })
watch(() => props.playback?.key, initialSeek)

async function submitReview() {
  saving.value = true
  try {
    await api.post(`/events/${props.event.id}/review`, review)
    ElMessage.success('复核记录已保存')
    emit('reviewed')
  } catch {
    ElMessage.error('保存失败，复核结论尚未提交')
  } finally { saving.value = false }
}

let playbackEnd = null
function seek(seconds) {
  if (player.value?.readyState && Number.isFinite(seconds)) { playbackEnd = null; player.value.pause(); player.value.currentTime = Math.max(0,seconds) }
}
function initialSeek() {
  if (useSourceVideo.value) seek(props.playback?.window ? (props.playback.window.startMs-mediaOrigin.value)/1000 : peakSeconds.value)
}
function playWindow(window) {
  if (!player.value?.readyState) return
  player.value.currentTime = Math.max(0,(window.startMs-mediaOrigin.value)/1000)
  playbackEnd = (window.endMs-mediaOrigin.value)/1000
  playVideo()
}
function limitPlayback() {
  if (player.value) positionMs.value = player.value.currentTime * 1000
  if (player.value && playbackEnd != null && player.value.currentTime >= playbackEnd) {
    // timeupdate may arrive after the exclusive end of a short review window.
    seek(playbackEnd - 0.001)
  }
}
function readPlaybackTime() { return player.value && player.value.readyState >= 2 && !player.value.seeking && !mediaError.value ? player.value.currentTime * 1000 : null }
function playVideo() {
  player.value.play().catch(error => {
    // Switching clips can interrupt a pending play request.
    if (error.name !== 'AbortError') mediaError.value = true
  })
}
function toggleSpeed() {
  const video = player.value
  if (!video) return
  video.playbackRate = halfSpeed.value ? 1 : 0.5
  if (video.playbackRate === 0.5 && video.paused) {
    const range = clipRange.value
    if (range && video.currentTime * 1000 >= range.start && video.currentTime * 1000 < range.end) playbackEnd = range.end / 1000
    playVideo()
  }
}
function selectRelated(id) { emit('select-event', props.relatedEvents.find(e => e.id === id)) }
function resultLabel(value) { return { VISIBLE_CONTACT: '可见身体接触', NO_VISIBLE_CONTACT: '未见身体接触', INSUFFICIENT_VIEW: '画面不足以判断', CONFIRMED: '成立', REJECTED: '不成立', UNCERTAIN: '无法判断' }[value] || value }
function qualityLabel(value) {
  return { TRACK_IDENTITY_UNVERIFIED: '轨迹身份未经人工验证', IMAGE_PLANE_APPROXIMATION: '图像平面尺度近似',
    LOW_CONFIDENCE_FOR_MOTION: '检测置信度不足，运动特征受限', OBSERVATION_GAP: '轨迹存在缺测',
    POSSIBLE_DUPLICATE_PERSON_TRACKS: '疑似同人重复轨迹', SUSPECTED_ID_OR_POSITION_JUMP: '疑似编号或位置跳变',
    SHARED_ANCHOR_EVENT_MERGE_NOT_IDENTITY_STITCH: '共享轨迹的邻近证据已合并，未拼接人物身份',
    EVIDENCE_GAPS_NOT_INTERPOLATED: '缺失的证据未补插', PERSPECTIVE_SCALE_MISMATCH: '两人图像尺度差异较大',
    FILTER_DETECTION_DISAGREEMENT: '跟踪框与检测框偏差较大', SMALL_BOX: '远处小目标', SCALE_JUMP: '框尺度突变' }[value] || value
}
function unavailableLabel(reason = '') {
  if (reason.startsWith('QUALITY_BLOCKED:')) return reason.slice(16).split(',').map(qualityLabel).join('；')
  return { INSUFFICIENT_CONTIGUOUS_SAMPLES: '连续轨迹样本不足', INSUFFICIENT_VELOCITY_CHANGE_WINDOW: '速度变化前后窗口不足',
    INSUFFICIENT_BEFORE_AFTER_SPAN: '前后窗口时间跨度不足', COINCIDENT_REPRESENTATIVE_POINTS: '代表点重合，接近方向不可计算' }[reason] || reason
}

function timecode(ms) {
  const ticks = Math.max(0, Math.round(ms / 10))
  const minutes = String(Math.floor(ticks / 6000)).padStart(2, '0')
  const seconds = String(Math.floor(ticks / 100) % 60).padStart(2, '0')
  return `${minutes}:${seconds}.${String(ticks % 100).padStart(2, '0')}`
}

function formatTime(ms) {
  return `${(Number(ms || 0) / 1000).toFixed(isContact.value ? 3 : 2)} 秒`
}

function isImagePath(path = '') {
  return /\.(png|jpe?g|webp|gif)$/i.test(path)
}

function percent(value) {
  const numeric = Number(value || 0)
  const normalized = numeric <= 1 ? numeric * 100 : numeric
  return Math.max(0, Math.min(100, Math.round(normalized)))
}

function isScoreMetric(metric) {
  return metric.value !== null && metric.unit === 'score'
}

function metricValue(metric) {
  if (metric.value === null || metric.value === undefined) return '不可计算'
  const value = Number(metric.value)
  const display = Number.isFinite(value) ? Number(value.toFixed(3)).toString() : metric.value
  const unit = { score: '分', px: '像素', s: '秒', ms: '毫秒' }[metric.unit] || metric.unit
  return `${display}${unit ? ` ${unit}` : ''}`
}

function metricLabel(name) {
  return {
    min_distance: '最小距离',
    proximity: '接近程度',
    relative_velocity_delta: '相对速度突变',
    closing_speed: '闭合速度',
    contact_window: '接触窗口',
    pose_anomaly: '姿态异常',
    box_overlap_ratio: '局部重叠',
    limb_extension: '肢体伸展',
    body_axis_delta: '身体轴线差',
    ball_upper_limb_distance: '球到上肢距离',
    ball_direction_change: '球路变化',
    line_margin: '越位线边距',
    calibration_confidence: '标定可信度'
  }[name] || name
}

function eventTypeLabel(type) {
  return {
    FOUL: '犯规候选',
    HANDBALL: '手球候选',
    OFFSIDE: '越位候选',
    CONTACT: '身体接触候选'
  }[type] || type
}

function riskLabel(risk) {
  return {
    HIGH: '高风险',
    MEDIUM: '中风险',
    LOW: '低风险',
    UNCERTAIN: '不确定'
  }[risk] || risk
}

function riskTag(risk) {
  if (risk === 'HIGH') return 'danger'
  if (risk === 'MEDIUM') return 'warning'
  if (risk === 'LOW') return 'success'
  return 'info'
}

function labelForBox(box) {
  const label = box.label === 'player' ? '球员' : box.label || '目标'
  return box.team ? `${label} / ${box.team}` : label
}

function boxText(box = []) {
  if (!Array.isArray(box) || box.length < 4) return '-'
  return box.map((value) => Math.round(Number(value))).join(', ')
}
</script>

<style scoped>
.detail-layout { display: grid; grid-template-columns: minmax(0, 1fr) 304px; gap: 16px; align-items: start; min-width: 0; }
.event-visual, .event-explain {
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: var(--radius);
  padding: 16px;
  min-width: 0;
  overflow-wrap: anywhere;
}
.event-visual { padding-top: 0; }
.player-heading, .event-heading { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
.player-heading { padding: 14px 0; font-weight: 600; font-size: 15px; }
.player-heading span:first-child { display: flex; align-items: center; gap: 8px; }
.player-heading .el-icon { color: var(--accent); font-size: 18px; }
.window-time { color: var(--muted); font-size: 13px; font-weight: 500; }
.review-video { display: block; width: calc(100% + 32px); max-width: none; margin-inline: -16px; aspect-ratio: 16 / 9; background: #080a0f; }
.clip-range { display: flex; align-items: center; gap: 12px; font: 13px/1.4 Consolas, monospace; color: var(--muted); padding-top: 7px; }
.clip-track { position: relative; flex: 1; min-width: 0; margin-inline: 8px; }
.clip-track input { display: block; cursor: ew-resize; width: calc(100% + 16px); margin: 0 -8px; height: 28px; accent-color: var(--accent); }
.clip-track input::-webkit-slider-runnable-track { height: 5px; border-radius: 4px; background: linear-gradient(to right, var(--accent) var(--played), var(--line) var(--played)); }
.clip-track input::-webkit-slider-thumb { margin-top: -5px; }
.clip-track input:focus-visible { outline: 2px solid var(--accent); border-radius: 5px; }
.clip-track i { position: absolute; pointer-events: none; top: 1px; transform: translateX(-50%); border: 4px solid transparent; border-top: 5px solid var(--positive); }
.clip-range + .playback-tools { margin-top: 5px; }
.playback-tools { margin-top: 14px; }
.playback-tools :deep(.el-button) { margin: 0; padding-inline: 11px; min-height: 35px; }
.playback-tools .slow { color: var(--accent); background: var(--wash); border-color: var(--accent); }
.event-visual > .muted { margin: 10px 0; }
.process-list { margin-block: 10px; font-size: 13px; line-height: 1.8; color: var(--muted); }
.process-list strong { color: var(--ink); }
.track-ids { max-height: 4.5em; line-height: 1.5; overflow: auto; }
.contact-quality { margin-top: 14px; border-top: 1px solid var(--line); padding-top: 12px; font-size: 13px; line-height: 1.6; color: var(--muted); }
summary { cursor: pointer; color: var(--ink); font-weight: 500; }
summary:hover { color: var(--accent); }
.event-heading { margin-bottom: 20px; }
.event-heading .panel-title { margin-bottom: 0; font-size: 16px; }
.review-state { color: var(--muted); font-size: 13px; display: inline-flex; align-items: center; gap: 6px; }
.review-state::before { content: ''; width: 6px; height: 6px; border-radius: 50%; background: currentColor; }
.review-state.recorded { color: var(--positive); }
.evidence-summary { padding-block: 12px; gap: 0; background: var(--raised); border-radius: 8px; }
.evidence-summary > div { padding: 0 12px; background: none; border: none; border-radius: 0; }
.evidence-summary > div + div { border-left: 1px solid var(--line); }
.save-review { width: 100%; min-height: 38px; }
.event-explain :deep(.el-form-item) { margin-bottom: 16px; }
.event-explain .metric-card-row { grid-template-columns: minmax(0, 1fr) auto; }
.event-explain .metric-value { max-width: 96px; }
.event-explain .evidence-section p { font-size: 13px; line-height: 1.7; white-space: pre-wrap; }
@media (max-width: 1150px) {
  .detail-layout { grid-template-columns: minmax(0, 1fr); }
}
@media (max-width: 760px) {
  .player-heading { padding-block: 11px; }
  .clip-range { font-size: 12px; gap: 7px; }
  .playback-tools { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .playback-tools :deep(.el-button) { padding-inline: 4px; font-size: 13px; height: 38px; }
  .evidence-summary > div { padding-inline: 7px; }
  .evidence-summary strong { font-size: 13px; }
}
</style>
