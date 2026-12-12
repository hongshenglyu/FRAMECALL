<template>
  <div class="panel" style="margin-top: 16px">
    <div class="panel-title">手动补录争议事件</div>
    <el-form :model="form" inline>
      <el-form-item v-if="!contact" label="类型">
        <el-select v-model="form.eventType" style="width: 140px">
          <el-option label="犯规" value="FOUL" />
          <el-option label="手球" value="HANDBALL" />
          <el-option label="越位" value="OFFSIDE" />
        </el-select>
      </el-form-item>
      <el-form-item label="时间（毫秒）">
        <el-input-number v-model="form.timestampMs" :min="0" />
      </el-form-item>
      <el-form-item label="轨迹编号">
          <el-input v-model="trackText" placeholder="用逗号分隔，可留空" style="width: 180px" />
      </el-form-item>
      <el-form-item label="备注">
        <el-input v-model="form.summary" style="width: 260px" />
      </el-form-item>
      <el-button @click="create">添加</el-button>
    </el-form>
  </div>
</template>

<script setup>
import { reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { api } from '../api/client'

const props = defineProps({ taskId: { type: Number, required: true }, contact: Boolean, positionMs: Number })
const emit = defineEmits(['created'])
const trackText = ref('')
const form = reactive({
  eventType: 'FOUL',
  timestampMs: 0,
  summary: '人工补录争议事件'
})
watch(() => props.positionMs, value => { if (Number.isFinite(value)) form.timestampMs = value }, { immediate: true })

async function create() {
  const involvedTrackIds = trackText.value
    .split(',')
    .filter(v => v.trim())
    .map((v) => Number(v.trim()))
    .filter((v) => !Number.isNaN(v))
  try {
    const { data } = await api.post('/events/manual', { ...form, eventType: props.contact ? 'CONTACT' : form.eventType,
      taskId: props.taskId, involvedTrackIds })
    ElMessage.success('已添加人工事件')
    emit('created', data)
  } catch { ElMessage.error('人工事件未保存') }
}
</script>

