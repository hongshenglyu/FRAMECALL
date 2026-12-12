<template>
  <div class="workspace-grid">
    <section class="panel">
      <div class="panel-title">上传争议视频</div>
      <el-form label-position="top">
        <el-form-item label="标题">
          <el-input v-model="upload.title" />
        </el-form-item>
        <el-form-item label="赛事">
          <el-input v-model="upload.competition" />
        </el-form-item>
        <el-form-item label="队伍">
          <el-input v-model="upload.teams" placeholder="A队 vs B队" />
        </el-form-item>
        <el-form-item label="灵敏度">
          <el-select v-model="upload.sensitivity" style="width: 100%">
            <el-option label="高召回" value="HIGH_RECALL" />
            <el-option label="均衡" value="BALANCED" />
            <el-option label="低误报" value="LOW_FALSE_POSITIVE" />
          </el-select>
        </el-form-item>
        <el-form-item label="分析模式">
          <el-select v-model="upload.analysisMode"><el-option label="真实接触候选（CUDA）" value="REAL_CONTACT" /><el-option label="历史模拟演示" value="MOCK" /></el-select>
        </el-form-item>
        <el-form-item label="视频文件">
          <input type="file" accept="video/*" @change="onFile" />
        </el-form-item>
        <el-button type="primary" :loading="uploading" @click="submitUpload">上传并分析</el-button>
      </el-form>

      <el-divider />
      <div class="panel-title">导入真实候选／试标素材</div>
      <p class="muted">选择包含bundle.json与MP4的提取结果目录，复用已有真实分析成果。</p>
      <input type="file" webkitdirectory multiple @change="onBundleFiles" aria-label="真实候选包目录" />
      <el-button :loading="importing" :disabled="!bundleFiles.length" @click="importBundle">导入并复核</el-button>

      <el-divider />
      <div class="panel-title">分析任务</div>
      <el-checkbox v-model="includeArchived" @change="loadTasks">显示归档任务</el-checkbox>
      <div class="task-list">
        <div
          v-for="task in tasks"
          :key="task.id"
          class="task-row"
          :class="{ active: selectedTask?.id === task.id }"
          @click="selectTask(task.id)"
        >
          <div class="task-row-title">{{ task.videoTitle }}</div>
          <el-progress :percentage="task.progressPercent" :status="progressStatus(task.status)" />
          <div class="muted">{{ task.archivedAt ? '已归档' : task.status }} / {{ task.stage }}</div>
          <div v-if="task.errorMessage" class="task-error">{{ task.errorMessage }}</div>
        </div>
      </div>
    </section>

    <section class="panel">
      <template v-if="selectedTask">
        <div style="display: flex; justify-content: space-between; gap: 10px; margin-bottom: 14px">
          <div>
            <div class="panel-title">{{ selectedTask.videoTitle }}</div>
            <div class="muted">任务 {{ selectedTask.id }} / {{ selectedTask.status }} / {{ selectedTask.progressPercent }}%</div>
          </div>
          <div>
            <el-button @click="loadTasks">刷新</el-button>
            <el-button @click="cancelTask" :disabled="!canCancel">取消</el-button>
            <el-button v-if="!selectedTask.archivedAt && selectedTask.status === 'FAILED'" type="warning" @click="retryTask">重试</el-button>
            <el-button v-if="selectedTask.archivedAt" @click="restoreTask">恢复归档</el-button>
            <el-button v-else @click="archiveTask" :disabled="!canArchive">归档</el-button>
            <el-button type="primary" @click="downloadReport('pdf')" :disabled="!canExportReport">导出PDF</el-button>
            <el-button @click="downloadReport('json')" :disabled="!canExportReport">导出JSON</el-button>
          </div>
        </div>

        <el-alert
          v-if="selectedTask.errorMessage"
          :title="selectedTask.errorMessage"
          type="error"
          :closable="false"
          show-icon
          style="margin-bottom: 16px"
        />

        <el-select v-model="eventSelection" :disabled="Boolean(selectedTask.archivedAt)" @change="refreshSelectedTask" aria-label="结果版本">
          <el-option label="当前结果" value="current" />
          <el-option label="全部历史" value="all" />
          <el-option label="旧版未归属记录（LEGACY）" value="legacy" />
          <el-option v-for="attempt in selectedTask.attempts || []" :key="attempt.id" :label="`${attempt.status} / ${attempt.id}`" :value="`attempt:${attempt.id}`" />
        </el-select>
        <div class="muted">{{ selectedTask.archivedAt ? '归档保留历史与媒体；恢复后可继续查看。' : selectedTask.eventSelection }}</div>
        <template v-if="isPilotTask">
          <p class="muted">试标素材{{ pilotSummary.samples || selectedTask.events.length }}段 · 人工已提交{{ pilotSummary.humanAnnotatedSamples || 0 }}段 · 待标注{{ pilotSummary.unlabeledSamples ?? selectedTask.events.length }}段；不将选材线索或联调记录作为真值。</p>
          <el-button @click="exportPilot">导出试标记录JSON</el-button>
          <div v-if="currentUser?.role === 'ADMIN'" class="frame-toolbar">
            <el-select v-model="reviewerId" placeholder="分配另一位裁判的账号" clearable aria-label="分配复核裁判">
              <el-option v-for="user in referees" :key="user.id" :value="user.id" :label="`${user.displayName} / ${user.username}`" />
            </el-select>
            <el-button :loading="assigning" @click="assignReviewer">保存裁判分配</el-button>
          </div>
          <p class="muted">由另一位真实裁判使用本人账号复核。同账号记录属于自查；不同账号也不能代替裁判身份与资质确认。</p>
        </template>
        <template v-else-if="isContactTask">
          <template v-if="isUpload">
            <p>只需复核有争议的片段。接触线索不代表犯规，无需逐条处理。</p>
            <div class="frame-toolbar">
              <label>争议时间起点（秒） <el-input-number v-model="queryStart" :min="0" /></label>
              <label>终点（秒，可空） <el-input-number v-model="queryEnd" :min="queryStart || 0" /></label>
              <el-button type="primary" @click="locateSource">定位原片</el-button>
              <el-button @click="queryStart = queryEnd = undefined">清除时间查询</el-button>
            </div>
          </template>
          <p class="muted">原 A 候选 {{ originalCount }} 条 · V1 精选过程 {{ v1Count }} 条。播放入口可共享，证据独立保留。</p>
          <el-radio-group v-model="queueMode">
            <el-radio-button label="A">原 A 完整候选库</el-radio-button>
            <el-radio-button v-if="hasV1" label="V1">V1 精选</el-radio-button>
            <el-radio-button v-if="isUpload" label="QUICK">5 分钟速览</el-radio-button>
          </el-radio-group>
          <p v-if="queueMode === 'V1'" class="muted">可选复核线索。遗漏查找请使用原 A 和原片。</p>
          <p v-if="queueMode === 'QUICK'" class="muted">
            {{ queueRows.length }} 段 · 素材约 {{ previewSeconds }} 秒。按原 A 评分挑选不重叠片段，按时间连播。可能遗漏接触，请结合原片核查。
          </p>
          <div v-if="queueMode === 'QUICK'" class="frame-toolbar">
            <el-button v-if="!previewRow" :disabled="!queueRows.length" @click="startPreview">从头连播</el-button>
            <el-button v-else @click="openPreviewRow">查看第 {{ previewIndex + 1 }} / {{ queueRows.length }} 段证据</el-button>
          </div>
          <video v-if="isUpload && sourceOpen" ref="sourcePlayer" class="review-video" controls preload="metadata"
            :src="fileUrl('video', selectedTask.videoId)" @loadedmetadata="seekSource" @timeupdate="advancePreview" />
          <el-button v-if="sourceOpen && isUpload" @click="captureManual">用原片当前时间补录</el-button>
        </template>
        <div class="event-grid">
          <div v-for="row in displayedEvents" :key="row.key" class="event-card" :class="{ active: selectedKey === row.key }" @click="selectRow(row)">
            <img v-if="isImagePath(row.event.keyframePath)" :src="fileUrl('event', row.event.id, 'keyframe')" />
            <div v-else-if="!row.window && !isUpload" class="event-card-placeholder">无关键帧</div>
            <div class="event-card-body">
              <el-tag :type="riskTag(row.event.riskLevel)">{{ isPilotTask ? '试标素材' : row.event.externalId.startsWith('MANUAL-') ? '人工补录' : row.event.eventType === 'CONTACT' ? '接触候选' : `${row.event.eventType} / ${row.event.riskLevel}` }}</el-tag>
              <div style="margin-top: 8px; font-weight: 700">{{ row.window ? `${formatTime(row.window.startMs - row.origin)}–${formatTime(row.window.endMs - row.origin)}` : formatTime(row.event.timestampMs) }}</div>
              <div v-if="!row.window" class="muted">{{ row.event.summary }}</div>
              <div v-if="isPilotTask" class="muted">{{ row.event.externalId }}</div>
              <div v-if="row.event.involvedTrackIds" class="muted">轨迹 {{ row.event.involvedTrackIds }}</div>
              <div v-if="row.processes.length || row.linked.length > 1" class="muted">{{ row.processes.length || row.linked.length }} 条证据</div>
              <div v-if="eventSelection !== 'current'" class="muted">{{ row.event.attemptAssociation }} / {{ row.event.attemptId || 'LEGACY' }}</div>
            </div>
          </div>
        </div>
        <el-pagination v-if="queueRows.length > pageSize" v-model:current-page="page" :page-size="pageSize"
          :total="queueRows.length" layout="prev, pager, next, total" />

        <el-divider />
        <EventDetail v-if="selectedEvent" ref="detail" :event="selectedEvent" :related-events="relatedEvents"
          :playback="selectedRow" :continuous="continuous"
          :source-video-id="selectedTask.videoId" @select-event="selectEvent" @reviewed="refreshSelectedTask" />
        <ManualEventForm v-if="!selectedTask.archivedAt && (!isContactTask || isUpload)" :task-id="selectedTask.id"
          :contact="isContactTask" :position-ms="manualPosition" @created="manualCreated" />
      </template>
      <el-empty v-else description="请选择或上传一个分析任务" />
    </section>
  </div>
</template>

<script setup>
import { computed, nextTick, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { api, fileUrl } from '../api/client'
import EventDetail from '../components/EventDetail.vue'
import ManualEventForm from '../components/ManualEventForm.vue'
import { reviewQueue, continuousWindow } from '../reviewQueue'

const tasks = ref([])
const selectedTask = ref(null)
const canExportReport = computed(() => selectedTask.value && !selectedTask.value.archivedAt
  && (selectedTask.value.events?.length || selectedTask.value.status === 'SUCCEEDED'))
const selectedEvent = ref(null)
const uploading = ref(false)
const file = ref(null)
const includeArchived = ref(false)
const eventSelection = ref('current')
const bundleFiles = ref([])
const importing = ref(false)
const queueMode = ref('A'), selectedKey = ref(null), page = ref(1), pageSize = 36
const queryStart = ref(), queryEnd = ref(), sourcePlayer = ref(), sourceOpen = ref(false), manualPosition = ref()
const isPilotTask = computed(() => selectedTask.value?.stage === 'CONTACT_PILOT_IMPORTED')
const pilotSummary = ref({})
const currentUser = JSON.parse(localStorage.getItem('user') || 'null')
const referees = ref([]), reviewerId = ref(null), assigning = ref(false)
const isContactTask = computed(() => isPilotTask.value || selectedTask.value?.stage === 'REAL_CONTACT_IMPORTED' || selectedTask.value?.analysisMode === 'REAL_CONTACT')
const isUpload = computed(() => !isPilotTask.value && selectedTask.value?.analysisMode === 'REAL_CONTACT' && selectedTask.value?.stage !== 'REAL_CONTACT_IMPORTED')
const events = computed(() => selectedTask.value?.events || [])
const originalCount = computed(() => events.value.filter(e => !e.externalId.startsWith('MANUAL-')).length)
const hasV1 = computed(() => events.value.some(e => 'v1Processes' in JSON.parse(e.contactMetadataJson || '{}')))
const v1Count = computed(() => events.value.reduce((count,e) => count + (JSON.parse(e.contactMetadataJson || '{}').v1Processes?.length || 0), 0))
const queueRows = computed(() => isContactTask.value && !isPilotTask.value ? reviewQueue(events.value, queueMode.value,
  [queryStart.value == null ? null : queryStart.value * 1000, queryEnd.value == null ? null : queryEnd.value * 1000])
  : events.value.map(event => ({ key: `event:${event.id}`, event, processes: [], linked: [event] })))
const displayedEvents = computed(() => queueRows.value.slice((page.value-1)*pageSize,page.value*pageSize))
const previewIndex = ref(-1), detail = ref()
const previewRow = computed(() => queueRows.value[previewIndex.value])
const previewSeconds = computed(() => Math.round(queueRows.value.reduce((sum, {window: w}) => sum + w.endMs - w.startMs, 0) / 1000))
watch(queueRows, stopPreview)
const selectedRow = computed(() => queueRows.value.find(row => row.key === selectedKey.value))
const continuous = computed(() => continuousWindow(queueRows.value,selectedRow.value))
const relatedEvents = computed(() => selectedRow.value?.linked || [])
watch([queueMode,queryStart,queryEnd],() => {
  page.value = 1
  if (!selectedRow.value) queueRows.value[0] ? selectRow(queueRows.value[0]) : (selectedEvent.value = null)
})
let timer = null

const upload = reactive({
  title: '争议片段测试',
  competition: '校园足球赛',
  teams: '蓝队 vs 红队',
  analysisMode: 'REAL_CONTACT',
  sensitivity: 'BALANCED'
})

const canCancel = computed(() => !selectedTask.value?.archivedAt && ['PENDING', 'RUNNING'].includes(selectedTask.value?.status))
const canArchive = computed(() => !['RUNNING', 'CANCEL_REQUESTED'].includes(selectedTask.value?.status) && !(selectedTask.value?.attempts || []).some(a => a.active))

function onFile(event) {
  file.value = event.target.files?.[0] || null
}

function onBundleFiles(event) { bundleFiles.value = [...event.target.files] }
async function importBundle() {
  importing.value = true
  try {
    const manifest = bundleFiles.value.find(f => f.name === 'bundle.json')
    if (!manifest) throw new Error('请选择含bundle.json的目录')
    const bundle = JSON.parse(await manifest.text())
    const body = new FormData()
    body.append('manifest', manifest)
    for (const media of bundle.media) {
      const file = bundleFiles.value.find(f => f.name === media.file)
      if (!file) throw new Error(`缺少视频或关键帧：${media.file}`)
      body.append('media', file, file.name)
    }
    const { data } = await api.post('/videos/contact-import', body)
    ElMessage.success('真实候选和媒体已导入，待人工复核')
    await loadTasks(); await selectTask(data.task.id)
  } catch (error) { ElMessage.error(error.response?.data?.message || error.message || '导入失败') }
  finally { importing.value = false }
}

async function submitUpload() {
  if (!file.value) {
    ElMessage.warning('请先选择视频文件')
    return
  }
  uploading.value = true
  try {
    const body = new FormData()
    body.append('file', file.value)
    body.append('title', upload.title)
    body.append('competition', upload.competition)
    body.append('teams', upload.teams)
    body.append('sensitivity', upload.sensitivity)
    body.append('analysisMode', upload.analysisMode)
    const { data } = await api.post('/videos', body)
    ElMessage.success('已创建分析任务')
    await loadTasks()
    await selectTask(data.task.id)
  } finally {
    uploading.value = false
  }
}

async function loadTasks() {
  const { data } = await api.get('/tasks', { params: { includeArchived: includeArchived.value } })
  tasks.value = data
}

async function selectTask(id) {
  if (selectedTask.value?.id !== id) {
    eventSelection.value = 'current'; queueMode.value = 'A'; selectedKey.value = null
    queryStart.value = queryEnd.value = undefined; sourceOpen.value = false; manualPosition.value = undefined; page.value = 1
  }
  const archived = tasks.value.find(task => task.id === id && task.archivedAt)
  if (archived) { selectedTask.value = { ...archived, events: [] }; selectedEvent.value = null; return }
  const selectedEventId = selectedEvent.value?.id
  const { data } = await api.get(`/tasks/${id}`, { params: historyParams() })
  selectedTask.value = data
  if (isPilotTask.value) {
    pilotSummary.value = (await api.get(`/tasks/${id}/contact-annotations`)).data.summary
    reviewerId.value = data.assignedToUserId ?? null
    if (currentUser?.role === 'ADMIN') referees.value = (await api.get('/users')).data.filter(u => u.enabled && u.role === 'REFEREE')
  }
  const row = selectedRow.value || queueRows.value[0]
  if (row) {
    selectedKey.value = row.key
    await selectEvent(row.linked.find(e => e.id === selectedEventId) || row.event)
  }
  else selectedEvent.value = null
}

async function selectRow(row) { stopPreview(); selectedKey.value = row.key; await selectEvent(row.event) }
function stopPreview() {
  if (previewIndex.value >= 0) sourcePlayer.value?.pause()
  previewIndex.value = -1
}
function seekSource() {
  const row = previewRow.value
  sourcePlayer.value.currentTime = row ? (row.window.startMs - row.origin) / 1000 : queryStart.value || 0
}
async function startPreview() {
  previewIndex.value = 0
  sourceOpen.value = true
  await nextTick()
  if (sourcePlayer.value.readyState) seekSource()
  try { await sourcePlayer.value.play() }
  catch { if (previewRow.value) { stopPreview(); ElMessage.error('连播失败，请检查原片或手动播放') } }
}
function advancePreview() {
  const row = previewRow.value, video = sourcePlayer.value
  if (!row || video.seeking || video.currentTime * 1000 < row.window.endMs - row.origin) return
  if (previewIndex.value + 1 === queueRows.value.length) stopPreview()
  else { previewIndex.value++; seekSource() }
}
async function openPreviewRow() {
  page.value = Math.floor(previewIndex.value / pageSize) + 1
  await selectRow(previewRow.value)
  detail.value?.$el.scrollIntoView({ block: 'start' })
}
async function locateSource() { stopPreview(); sourceOpen.value = true; await nextTick(); seekSource() }
function captureManual() { if (sourcePlayer.value?.readyState) manualPosition.value = Math.round(sourcePlayer.value.currentTime * 1000) }
async function manualCreated(event) {
  queueMode.value = 'A'; queryStart.value = queryEnd.value = undefined
  await refreshSelectedTask()
  const row = queueRows.value.find(r => r.event.id === event.id)
  if (row) await selectRow(row)
}

async function refreshSelectedTask() {
  if (selectedTask.value) {
    await selectTask(selectedTask.value.id)
  }
}

async function assignReviewer() {
  assigning.value = true
  try {
    await api.patch(`/videos/${selectedTask.value.videoId}/assignment`, { assignedToUserId: reviewerId.value || null })
    await refreshSelectedTask(); ElMessage.success('裁判分配已保存，请由本人登录复核')
  } catch { ElMessage.error('分配失败，请选择已启用且不同于所有者的裁判账号') }
  finally { assigning.value = false }
}

async function selectEvent(event) {
  selectedEvent.value = event
  const { data } = await api.get(`/events/${event.id}`)
  if (selectedEvent.value?.id === event.id) selectedEvent.value = data
}

async function cancelTask() {
  await api.post(`/tasks/${selectedTask.value.id}/cancel`)
  await refreshSelectedTask()
}

async function retryTask() {
  await api.post(`/tasks/${selectedTask.value.id}/retry`)
  ElMessage.success('任务已重新提交')
  await refreshSelectedTask()
}

function historyParams() {
  return eventSelection.value.startsWith('attempt:')
    ? { attemptId: eventSelection.value.slice(8) }
    : { scope: eventSelection.value }
}

async function archiveTask() {
  await api.delete(`/tasks/${selectedTask.value.id}`)
  selectedTask.value = null; selectedEvent.value = null
  ElMessage.success('已归档，历史复核与媒体已保留')
  await loadTasks()
}

async function restoreTask() {
  const id = selectedTask.value.id
  await api.post(`/tasks/${id}/restore`)
  await loadTasks(); await selectTask(id)
}

async function downloadReport(format) {
  try {
    const id = selectedTask.value.id
    const endpoint = format === 'pdf' ? 'report' : 'results.json'
    const { data } = await api.get(`/tasks/${id}/${endpoint}`, {
      params: historyParams(),
      responseType: 'blob'
    })
    const url = URL.createObjectURL(data)
    const link = document.createElement('a')
    link.href = url
    link.download = `referee-review-report-task-${id}.${format}`
    document.body.appendChild(link)
    link.click()
    link.remove()
    URL.revokeObjectURL(url)
  } catch (error) {
    ElMessage.error(error.response?.data?.message || '报告导出失败')
  }
}

async function exportPilot() {
  const { data } = await api.get(`/tasks/${selectedTask.value.id}/contact-annotations`)
  const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' }))
  const link = document.createElement('a'); link.href = url; link.download = 'contact-pilot-annotations.json'; link.click(); URL.revokeObjectURL(url)
}

function riskTag(risk) {
  if (risk === 'HIGH') return 'danger'
  if (risk === 'MEDIUM') return 'warning'
  if (risk === 'LOW') return 'success'
  return 'info'
}

function progressStatus(status) {
  if (status === 'FAILED') return 'exception'
  if (status === 'SUCCEEDED') return 'success'
  return ''
}

function formatTime(ms) {
  return `${(ms / 1000).toFixed(2)}s`
}

function isImagePath(path = '') {
  return /\.(png|jpe?g|webp|gif)$/i.test(path)
}

onMounted(() => {
  loadTasks()
  timer = setInterval(async () => {
    await loadTasks()
    if (selectedTask.value && ['PENDING', 'RUNNING', 'CANCEL_REQUESTED'].includes(selectedTask.value.status)) await refreshSelectedTask()
  }, 2500)
})

onUnmounted(() => clearInterval(timer))
</script>
