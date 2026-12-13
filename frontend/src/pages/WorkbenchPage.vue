<template>
  <div class="workspace-grid">
    <section v-if="!selectedTask" class="library">
      <div class="library-hero">
        <h1>比赛录像</h1>
        <p>选择一场比赛，回看争议片段</p>
        <div class="library-actions">
          <el-button type="primary" :icon="Plus" @click="openIntake('upload')">上传录像</el-button>
          <el-button :icon="FolderOpened" @click="openIntake('import')">导入结果</el-button>
        </div>
      </div>
      <div class="catalogue">
        <div class="catalogue-tools">
          <div class="filters" role="group" aria-label="筛选比赛">
            <button v-for="tab in filters" :key="tab.id" :aria-pressed="filter === tab.id" @click="filter = tab.id">
              {{ tab.name }}<span>{{ tab.count }}</span>
            </button>
          </div>
          <el-input v-model="search" class="search" :prefix-icon="Search" placeholder="搜索比赛名称" clearable aria-label="搜索比赛名称" />
        </div>
        <div class="task-list">
          <div class="table-head"><span>比赛</span><span>创建时间</span><span>分析状态</span><span>操作</span></div>
          <button v-for="task in filteredTasks" :key="task.id" class="task-row" :disabled="opening !== null" @click="openTask(task)">
            <div class="task-info">
              <div class="thumbnail">
                <el-icon><Film /></el-icon>
                <video v-if="task.analysisMode === 'REAL_CONTACT' && !task.archivedAt && !task.stage?.includes('IMPORTED')"
                  preload="metadata" :src="fileUrl('video',task.videoId)" playsinline muted
                  @loadedmetadata="seekThumbnail($event, task.id)" @seeked="$event.target.classList.add('ready')" />
                <span class="thumb-play" v-if="durations[task.id]">{{ durations[task.id] }}</span>
              </div>
              <div class="task-name">
                <strong class="task-row-title">{{ task.videoTitle }}</strong>
                <small>任务 {{ task.id }}<span>·</span>{{ modeLabel(task) }}</small>
                <small v-if="task.errorMessage" class="task-error">{{ task.errorMessage }}</small>
              </div>
            </div>
            <time :datetime="task.createdAt">{{ dateLabel(task.createdAt) }}</time>
            <span class="task-state" :class="task.archivedAt ? 'archived' : task.status">
              <el-icon v-if="task.status === 'SUCCEEDED' && !task.archivedAt"><CircleCheckFilled /></el-icon>
              {{ statusLabel(task) }}
            </span>
            <span class="open-label">{{ opening === task.id ? '打开中…' : task.archivedAt ? '查看归档' : task.status === 'SUCCEEDED' ? '进入复核' : '查看详情' }} <el-icon><Right /></el-icon></span>
          </button>
          <p v-if="!filteredTasks.length" class="no-items">{{ loadFailed ? '读取失败，请检查服务后刷新' : !loaded ? '正在读取比赛…' : search ? '没有匹配的比赛' : filter === 'all' ? '尚无比赛，请上传录像或导入结果' : '当前分类下暂无比赛' }}</p>
        </div>
        <div class="catalogue-footer">
          <el-checkbox v-model="includeArchived" @change="loadTasks">包含归档比赛</el-checkbox>
          <button class="quiet-button" @click="loadTasks"><el-icon><Refresh /></el-icon>刷新</button>
        </div>
      </div>
    </section>

    <el-drawer v-model="intakeOpen" :title="intake === 'upload' ? '上传比赛录像' : '导入已有结果'" size="min(440px, 100vw)" :close-on-click-modal="false">
      <section v-show="intake === 'upload'">
      <el-form label-position="top">
        <el-form-item label="标题">
          <el-input v-model="upload.title" />
        </el-form-item>
        <el-form-item label="赛事">
          <el-input v-model="upload.competition" />
        </el-form-item>
        <el-form-item label="队伍">
          <el-input v-model="upload.teams" placeholder="主队 对 客队" />
        </el-form-item>
        <el-form-item label="灵敏度">
          <el-select v-model="upload.sensitivity" style="width: 100%">
            <el-option label="高召回" value="HIGH_RECALL" />
            <el-option label="均衡" value="BALANCED" />
            <el-option label="低误报" value="LOW_FALSE_POSITIVE" />
          </el-select>
        </el-form-item>
        <el-form-item label="分析模式">
          <el-select v-model="upload.analysisMode"><el-option label="真实接触分析" value="REAL_CONTACT" /><el-option label="模拟演示" value="MOCK" /></el-select>
        </el-form-item>
        <el-form-item label="视频文件">
          <input type="file" accept="video/*" @change="onFile" />
        </el-form-item>
        <el-button type="primary" :loading="uploading" @click="submitUpload">上传并分析</el-button>
      </el-form>
      </section>
      <section v-show="intake === 'import'">
      <p class="muted">选择已有分析结果目录，需包含清单文件 bundle.json 和对应媒体。</p>
      <input type="file" webkitdirectory multiple @change="onBundleFiles" aria-label="真实候选包目录" />
      <el-button :loading="importing" :disabled="!bundleFiles.length" @click="importBundle">导入并复核</el-button>
      </section>
    </el-drawer>

    <section v-if="selectedTask" class="studio">
      <header class="match-bar">
        <button class="back" @click="backToLibrary"><el-icon><ArrowLeft /></el-icon>比赛库</button>
        <h1>{{ selectedTask.videoTitle }}</h1>
        <span class="task-state" :class="selectedTask.status">{{ statusLabel(selectedTask) }}</span>
        <div class="match-actions">
          <el-button :icon="Refresh" title="刷新任务" aria-label="刷新任务" @click="refreshSelectedTask" />
          <el-button v-if="canCancel" @click="cancelTask">取消分析</el-button>
          <el-button v-if="!selectedTask.archivedAt && selectedTask.status === 'FAILED'" type="warning" @click="retryTask">重试</el-button>
          <el-button v-if="selectedTask.archivedAt" @click="restoreTask">恢复归档</el-button>
          <el-button v-else :disabled="!canArchive" @click="archiveTask">归档</el-button>
        <el-button v-if="canAdd" :icon="Plus" @click="manualPosition = undefined; manualOpen = true">补录</el-button>
          <el-dropdown trigger="click" @command="downloadReport" :disabled="!canExportReport">
            <el-button type="primary" :disabled="!canExportReport" :icon="Download">导出报告<el-icon><ArrowDown /></el-icon></el-button>
            <template #dropdown><el-dropdown-menu>
              <el-dropdown-item command="pdf">导出 PDF 报告</el-dropdown-item>
              <el-dropdown-item command="json">导出 JSON 数据</el-dropdown-item>
            </el-dropdown-menu></template>
          </el-dropdown>
        </div>
      </header>
      <el-alert v-if="selectedTask.errorMessage" :title="selectedTask.errorMessage" type="error" :closable="false" show-icon />
      <div class="tools-strip">
        <el-select v-model="eventSelection" :disabled="Boolean(selectedTask.archivedAt)" @change="refreshSelectedTask" aria-label="结果版本">
          <el-option label="当前结果" value="current" />
          <el-option label="全部历史" value="all" />
          <el-option label="未归属记录" value="legacy" />
          <el-option v-for="attempt in selectedTask.attempts || []" :key="attempt.id" :label="statusLabel(attempt) + ' · ' + dateLabel(attempt.createdAt) + ' · ' + attempt.id.slice(0,6)" :value="'attempt:' + attempt.id" />
        </el-select>
        <template v-if="isUpload">
          <span><el-icon><Timer /></el-icon>争议时间</span>
          <el-input-number v-model="queryStart" :min="0" :controls="false" placeholder="起点（秒）" aria-label="争议时间起点（秒）" />
          <span>—</span>
          <el-input-number v-model="queryEnd" :min="queryStart || 0" :controls="false" placeholder="终点（秒）" aria-label="争议时间终点（秒，可选）" />
          <el-button :icon="Aim" @click="locateSource">定位原片</el-button>
          <el-button v-if="queryStart != null || queryEnd != null" text @click="queryStart = queryEnd = undefined">清除时间查询</el-button>
        </template>
        <span class="count-hint" v-if="isContactTask && !isPilotTask && !selectedTask.archivedAt">
          原 A 候选 <b>{{ originalCount.toLocaleString('zh-CN') }}</b> 条
          <template v-if="hasV1"><i></i>V1 精选 <b>{{ v1Count.toLocaleString('zh-CN') }}</b> 个过程</template>
        </span>
      </div>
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
      <div v-if="!selectedTask.archivedAt" class="studio-grid">
        <aside class="queue">
          <el-radio-group v-if="isContactTask && !isPilotTask" v-model="queueMode" aria-label="片段筛选">
            <el-radio-button label="A">全部候选</el-radio-button>
            <el-radio-button v-if="hasV1" label="V1">V1 精选</el-radio-button>
            <el-radio-button v-if="isUpload" label="QUICK">5 分钟速览</el-radio-button>
          </el-radio-group>
          <div class="queue-heading">
            <strong>播放列表</strong><span>{{ queueRows.length.toLocaleString('zh-CN') }} 段</span>
          </div>
          <p v-if="queueMode === 'V1'" class="muted">精选可能遗漏，可回看全部候选。</p>
          <div v-if="queueMode === 'QUICK'" class="quick-start">
            <p class="muted">按评分选取不重叠片段，共约 {{ previewSeconds }} 秒。速览可能遗漏接触。</p>
            <el-button :icon="VideoPlay" :disabled="!queueRows.length" @click="startPreview">从头连播</el-button>
          </div>
          <div ref="queueList" class="event-grid" role="group" aria-label="播放列表，方向键移动，回车选择" @keydown="moveQueueFocus">
            <button v-for="(row,i) in displayedEvents" :key="row.key" class="event-card" :aria-pressed="selectedKey === row.key"
              :tabindex="i === tabStop ? 0 : -1"
              :class="{active:selectedKey === row.key}" @click="selectRow(row)">
              <img v-if="isImagePath(row.event.keyframePath)" :src="fileUrl('event',row.event.id,'keyframe')" alt="" />
              <span v-else class="seq">{{ String((page-1)*pageSize+i+1).padStart(2,'0') }}</span>
              <span class="event-card-body">
                <b>{{ row.window ? formatTime(row.window.startMs - row.origin) + ' – ' + formatTime(row.window.endMs - row.origin) : formatTime(row.event.timestampMs) }}</b>
                <small>
                  <template v-if="row.window">{{ ((row.window.endMs - row.window.startMs) / 1000).toFixed(2) }} 秒</template>
                  <template v-if="!row.window || row.processes.length || row.event.externalId.startsWith('MANUAL-')">{{ row.window ? ' · ' : '' }}{{ rowType(row) }}</template>
                  <template v-if="row.processes.length > 1"> · 共 {{ row.processes.length }} 个过程</template>
                  <template v-else-if="row.linked.length > 1"> · {{ row.linked.length }} 条候选</template>
                </small>
                <small v-if="eventSelection !== 'current'">{{ row.event.attemptId?.slice(0,8) || '未归属' }}</small>
              </span>
            </button>
          </div>
          <el-pagination v-if="queueRows.length > pageSize" v-model:current-page="page" :page-size="pageSize"
            :total="queueRows.length" small layout="prev,slot,next">
            <label class="page-jump">第
              <input type="number" inputmode="numeric" min="1" :max="pageCount" :value="page" aria-label="跳转到页码"
                @focus="$event.target.select()" @keydown.enter="$event.target.blur()" @change="jumpPage($event.target)" />
              / {{ pageCount }} 页
            </label>
          </el-pagination>
        </aside>
        <EventDetail v-if="selectedEvent" ref="detail" :event="selectedEvent" :related-events="relatedEvents"
          :playback="selectedRow" :continuous="continuous" :source-video-id="selectedTask.videoId" @select-event="selectEvent" @reviewed="refreshSelectedTask" />
        <p v-else class="no-items">{{ canCancel ? '正在分析比赛，完成后将显示复核片段' : '没有符合条件的片段，请切换列表或调整时间范围' }}</p>
      </div>
      <p v-else class="no-items">本场已归档，恢复后可查看原片和历史记录。</p>
      <el-dialog v-if="isUpload" v-model="sourceOpen" title="原片回看" width="min(920px,94vw)" destroy-on-close @close="stopPreview" @open="onSourceOpen">
        <video ref="sourcePlayer" class="review-video" controls preload="metadata"
          :src="fileUrl('video', selectedTask.videoId)" @loadedmetadata="seekSource" @timeupdate="advancePreview" />
        <div class="frame-toolbar">
          <el-button v-if="previewRow" type="primary" @click="openPreviewRow">查看第 {{ previewIndex + 1 }} / {{ queueRows.length }} 段证据</el-button>
          <el-button v-if="canAdd" @click="captureManual">用原片当前时间补录</el-button>
        </div>
      </el-dialog>
      <el-dialog v-if="canAdd" v-model="manualOpen" title="补录争议事件" width="min(600px,94vw)" destroy-on-close>
        <ManualEventForm :task-id="selectedTask.id" :contact="isContactTask" :position-ms="manualPosition" @created="manualCreated" />
      </el-dialog>
    </section>
  </div>
</template>

<script setup>
import { computed, nextTick, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { Plus, FolderOpened, Search, Film, CircleCheckFilled, Refresh, Right, ArrowLeft, ArrowDown, Download, Timer, Aim, VideoPlay } from '@element-plus/icons-vue'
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
const pageCount = computed(() => Math.ceil(queueRows.value.length / pageSize))
const tabStop = computed(() => Math.max(0, displayedEvents.value.findIndex(row => row.key === selectedKey.value)))
const previewIndex = ref(-1), detail = ref()
const previewRow = computed(() => queueRows.value[previewIndex.value])
const previewSeconds = computed(() => Math.round(queueRows.value.reduce((sum, {window: w}) => sum + w.endMs - w.startMs, 0) / 1000))
watch(queueRows, stopPreview)
const selectedIndex = computed(() => queueRows.value.findIndex(row => row.key === selectedKey.value))
const selectedRow = computed(() => queueRows.value[selectedIndex.value])
const continuous = computed(() => continuousWindow(queueRows.value,selectedRow.value))
const relatedEvents = computed(() => selectedRow.value?.linked || [])
watch([queueMode,queryStart,queryEnd],() => {
  page.value = Math.floor(Math.max(0, selectedIndex.value) / pageSize) + 1
  if (!selectedRow.value) queueRows.value[0] ? selectRow(queueRows.value[0]) : (selectedEvent.value = null)
})
let timer = null

const upload = reactive({
  title: '争议片段测试',
  competition: '校园足球赛',
  teams: '蓝队 对 红队',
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
    intakeOpen.value = false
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
    intakeOpen.value = false
    ElMessage.success('已创建分析任务')
    await loadTasks()
    await selectTask(data.task.id)
  } finally {
    uploading.value = false
  }
}

async function loadTasks() {
  try {
    const { data } = await api.get('/tasks', { params: { includeArchived: includeArchived.value } })
    tasks.value = data
    loadFailed.value = false
    loaded.value = true
  } catch {
    if (!loadFailed.value && loaded.value) ElMessage.error('无法刷新比赛，已保留上一次的列表')
    loadFailed.value = true
  }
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
function moveQueueFocus(event) {
  const delta = {ArrowUp:-1, ArrowLeft:-1, ArrowDown:1, ArrowRight:1}[event.key]
  if (!delta || event.altKey || event.ctrlKey || event.metaKey) return
  event.preventDefault()
  const target = delta > 0 ? event.target.nextElementSibling : event.target.previousElementSibling
  target?.focus()
}
function jumpPage(input) {
  const n = input.valueAsNumber
  if (Number.isInteger(n)) page.value = Math.max(1, Math.min(n, pageCount.value))
  input.value = page.value
}
function stopPreview() {
  if (previewIndex.value >= 0) sourcePlayer.value?.pause()
  previewIndex.value = -1
}
function seekSource() {
  const row = previewRow.value
  sourcePlayer.value.currentTime = row ? (row.window.startMs - row.origin) / 1000 : queryStart.value || 0
}
function startPreview() {
  detail.value?.pauseVideo()
  previewIndex.value = 0
  sourceOpen.value = true
}
async function onSourceOpen() {
  if (previewIndex.value < 0) return
  await nextTick()
  if (!sourcePlayer.value) return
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
  sourceOpen.value = false
  await selectRow(previewRow.value)
  detail.value?.$el.scrollIntoView({ block: 'start' })
}
function locateSource() { stopPreview(); detail.value?.pauseVideo(); sourceOpen.value = true }
function captureManual() {
  if (!sourcePlayer.value?.readyState) return
  manualPosition.value = Math.round(sourcePlayer.value.currentTime * 1000)
  sourceOpen.value = false
  manualOpen.value = true
}
async function manualCreated(event) {
  manualOpen.value = false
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

const filter = ref('all'), search = ref(''), opening = ref(null), loaded = ref(false), loadFailed = ref(false)
const intakeOpen = ref(false), intake = ref('upload'), manualOpen = ref(false), queueList = ref(null)
const canAdd = computed(() => !selectedTask.value?.archivedAt && (!isContactTask.value || isUpload.value))
const filters = computed(() => [
  { id:'all', name:'全部比赛', count:tasks.value.length },
  { id:'done', name:'已完成', count:tasks.value.filter(t => t.status === 'SUCCEEDED').length },
  { id:'running', name:'进行中', count:tasks.value.filter(inProgress).length }
])
const filteredTasks = computed(() => tasks.value.filter(t =>
  (filter.value === 'all' || (filter.value === 'done' ? t.status === 'SUCCEEDED' : inProgress(t))) &&
  t.videoTitle?.toLowerCase().includes(search.value.trim().toLowerCase())
))
function inProgress(task) { return ['PENDING','RUNNING','CANCEL_REQUESTED'].includes(task.status) }
function statusLabel(task) {
  if (task.archivedAt) return '已归档'
  const status = { PENDING:'等待中', RUNNING:'分析中', SUCCEEDED:'已完成', FAILED:'失败', CANCEL_REQUESTED:'正在取消', CANCELLED:'已取消', CANCELED:'已取消' }
  const stage = { DETECTING:'检测中', TRACKING:'跟踪中', EVENT_ANALYSIS:'分析事件', CLIPPING:'生成片段' }
  return task.status === 'RUNNING' ? (stage[task.stage] || '分析中') + ' ' + task.progressPercent + '%' : status[task.status] || '待确认'
}
function modeLabel(task) {
  return task.stage === 'CONTACT_PILOT_IMPORTED' ? '试标素材' : task.stage === 'REAL_CONTACT_IMPORTED' ? '已导入候选' : task.analysisMode === 'REAL_CONTACT' ? '接触分析' : '模拟演示'
}
function dateLabel(value) {
  return value ? value.slice(0,16).replace('T',' ').replaceAll('-','.') : '—'
}
const durations = reactive({})
function seekThumbnail({ target }, id) {
  if (!Number.isFinite(target.duration)) return
  durations[id] = formatTime(Math.floor(target.duration) * 1000).split('.')[0]
  target.currentTime = target.duration / 3
}
function rowType(row) {
  if (isPilotTask.value) return '试标素材'
  if (row.event.externalId.startsWith('MANUAL-')) return '人工补录'
  if (row.processes.length) return '精选过程 ' + row.processes[0].id
  return {CONTACT:'接触候选', FOUL:'争议动作', HANDBALL:'手球', OFFSIDE:'越位'}[row.event.eventType] || '候选片段'
}
function openIntake(mode) { intake.value = mode; intakeOpen.value = true }
async function openTask(task) {
  opening.value = task.id
  try { await selectTask(task.id); window.scrollTo(0,0) }
  catch { ElMessage.error('打开失败，请刷新后重试') }
  finally { opening.value = null }
}
function backToLibrary() {
  stopPreview()
  selectedTask.value = null
  selectedEvent.value = null
  sourceOpen.value = manualOpen.value = false
  window.scrollTo(0,0)
}
defineExpose({backToLibrary})
watch(selectedIndex, index => {
  if (index >= 0) page.value = Math.floor(index / pageSize) + 1
})
watch([page, selectedKey, queryStart, queryEnd], () => {
  const list = queueList.value
  const active = list?.querySelector('.active')
  if (!active) return list?.scrollTo(0,0)
  const box = list.getBoundingClientRect(), item = active.getBoundingClientRect()
  list.scrollBy(Math.min(0,item.left-box.left) + Math.max(0,item.right-box.right),
    Math.min(0,item.top-box.top) + Math.max(0,item.bottom-box.bottom))
}, {flush:'post'})
function formatTime(ms) {
  const s = Math.max(0, Math.round(ms / 10))
  const two = n => String(n).padStart(2,'0')
  return two(Math.floor(s / 6000)) + ':' + two(Math.floor(s / 100) % 60) + '.' + two(s % 100)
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
