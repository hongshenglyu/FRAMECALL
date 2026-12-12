<template>
  <LoginPage v-if="!session.user" @logged-in="handleLogin" />
  <div v-else class="app-shell">
    <header class="site-head">
      <div class="head-inner">
        <button class="brand" aria-label="返回比赛库" @click="go('workbench')">
          <img src="/brand/logo.svg" alt="" />刻界
        </button>
        <nav aria-label="主导航">
          <button v-for="item in navigation" :key="item.id" class="nav-button"
            :aria-current="section === item.id ? 'page' : undefined" @click="go(item.id)">
            <el-icon><component :is="item.icon" /></el-icon>{{ item.text }}
          </button>
        </nav>
        <div class="account">
          <button class="icon-button" :aria-label="darkMode ? '浅色主题' : '深色主题'" :title="darkMode ? '浅色主题' : '深色主题'" @click="toggleTheme">
            <el-icon><Sunny v-if="darkMode" /><Moon v-else /></el-icon>
          </button>
          <span class="user-badge"><el-icon><UserFilled /></el-icon></span>
          <span class="profile-name" :title="session.user.displayName">{{ roleLabel }}</span>
          <button class="icon-button" title="退出登录" aria-label="退出登录" @click="logout"><el-icon><SwitchButton /></el-icon></button>
        </div>
      </div>
    </header>
    <main class="main">
      <WorkbenchPage v-if="section === 'workbench'" ref="workbench" />
      <template v-else>
        <h1 class="page-title">{{ navigation.find(item => item.id === section)?.text }}</h1>
        <UserPage v-if="section === 'users'" />
        <AnnotationPage v-if="section === 'annotations'" />
        <VideoAnnotationPage v-if="section === 'videoAnnotation'" />
      </template>
    </main>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import {Film, EditPen, Collection, User, UserFilled, SwitchButton, Moon, Sunny} from '@element-plus/icons-vue'
import LoginPage from './pages/LoginPage.vue'
import WorkbenchPage from './pages/WorkbenchPage.vue'
import UserPage from './pages/UserPage.vue'
import AnnotationPage from './pages/AnnotationPage.vue'
import VideoAnnotationPage from './pages/VideoAnnotationPage.vue'
import { api } from './api/client'
import { ElMessage } from 'element-plus'

const section = ref('workbench')
const darkMode = ref(localStorage.getItem('theme') !== 'light')
const session = reactive({
  user: null
})

const workbench = ref(null)
const roleLabel = computed(() => ({ ADMIN: '管理员', REFEREE: '裁判员', USER: '用户' }[session.user?.role] || session.user?.displayName))
const navigation = computed(() => [
  { id:'workbench', text:'比赛库', icon:Film },
  ...(session.user?.role === 'ADMIN' ? [
    { id:'annotations', text:'标注管理', icon:EditPen },
    { id:'videoAnnotation', text:'历史标注', icon:Collection },
    { id:'users', text:'用户管理', icon:User }
  ] : [])
])
function go(id) {
  if (id === 'workbench') workbench.value?.backToLibrary()
  section.value = id
}

async function handleLogin(payload) {
  localStorage.setItem('token', payload.token)
  try {
    await api.post('/files/session')
    localStorage.setItem('user', JSON.stringify(payload.user))
    session.user = payload.user
  } catch {
    localStorage.removeItem('token')
    localStorage.removeItem('user')
    ElMessage.error('媒体认证失败，请重新登录')
  }
}

async function logout() {
  try {
    await api.delete('/files/session')
    localStorage.removeItem('token')
    localStorage.removeItem('user')
    section.value = 'workbench'
    session.user = null
  } catch {
    ElMessage.error('退出失败，请重试')
  }
}

function applyTheme() {
  document.documentElement.classList.toggle('light-theme', !darkMode.value)
  localStorage.setItem('theme', darkMode.value ? 'dark' : 'light')
}

function toggleTheme() {
  darkMode.value = !darkMode.value
  applyTheme()
}

onMounted(async () => {
  applyTheme()
  const user = localStorage.getItem('user')
  if (user && localStorage.getItem('token')) {
    await handleLogin({ token: localStorage.getItem('token'), user: JSON.parse(user) })
  }
})
</script>
