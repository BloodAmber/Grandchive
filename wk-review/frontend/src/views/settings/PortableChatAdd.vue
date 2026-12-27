<template>
  <SettingDrawer :visible="true" title="添加对话模型" icon="chat" :z-index="2300"
    description="OpenAI 兼容接口，支持多选。默认开启图片输入。" :confirm-text="confirmText"
    :confirm-loading="saving" :confirm-disabled="!canSubmit" :cancel-disabled="saving"
    :close-on-overlay-click="!saving" :close-on-esc-keydown="!saving"
    @update:visible="v => { if (!v) close() }" @cancel="close" @confirm="save">
    <div class="quick-chat" :inert="saving || undefined">
      <div class="field">
        <label for="provider-base">接口地址 <span>Base URL</span></label>
        <input id="provider-base" v-model="address" class="entry" type="url" autocomplete="off" spellcheck="false"
          placeholder="https://api.openai.com/v1" @keydown.enter.prevent="discover" />
        <small v-if="address.trim() && !base" class="error">请填写 HTTPS 接口地址或本机地址，密钥请单独填写。</small>
        <small v-else-if="base && base !== address.trim().replace(/\/+$/, '')">使用 {{ base }}</small>
        <small v-else>本机服务可填 http://127.0.0.1:1234/v1</small>
      </div>
      <div class="field">
        <label for="provider-key">API Key <span>免鉴权时留空</span></label>
        <t-input id="provider-key" v-model="key" type="password" autocomplete="new-password"
          placeholder="输入服务商提供的密钥" @enter="discover" />
      </div>
      <div class="actions">
        <t-button theme="primary" :variant="ids.length ? 'outline' : 'base'" :loading="fetching"
          :disabled="!base || checking" @click="discover">
          <template #icon><t-icon :name="ids.length ? 'refresh' : 'download'" /></template>
          {{ ids.length ? '刷新列表' : '获取模型' }}
        </t-button>
        <t-button variant="text" theme="primary" :disabled="checking || fetching" @click="manual = !manual">
          {{ manual ? '收起手动填写' : '手动填写' }}
        </t-button>
      </div>
      <div v-if="notice" role="alert" class="notice">{{ notice }}</div>
      <div v-if="manual" class="field">
        <label for="manual-id">模型 ID <span>多个用逗号或换行分隔</span></label>
        <textarea id="manual-id" v-model="typed" class="entry" rows="2" spellcheck="false"
          placeholder="例如 deepseek-chat" />
        <small v-if="invalid" class="error">每个模型 ID 最多 100 个字符，不能包含控制字符。</small>
        <small v-else-if="skipped">已忽略 {{ skipped }} 个已添加的模型。</small>
      </div>
      <section v-if="ids.length" class="choices">
        <div class="summary">
          <strong>选择模型</strong>
          <span aria-live="polite">已选 {{ chosen.length }} / {{ ids.length }}</span>
          <button v-if="chosen.length" type="button" @click="chosen = []">清空选择</button>
        </div>
        <input v-model="filter" class="entry" placeholder="搜索模型 ID" aria-label="搜索模型 ID" />
        <div class="options" role="group" aria-label="选择对话模型">
          <label v-for="id in matches" :key="id" :class="{ picked: chosen.includes(id), muted: existing.has(id) }">
            <input v-model="chosen" type="checkbox" :value="id" :disabled="existing.has(id)" />
            <span>{{ id }}</span>
            <small v-if="existing.has(id)">已添加</small>
          </label>
          <small v-if="!matches.length" class="empty">没有匹配的模型</small>
        </div>
        <small>列表由服务商返回，请只勾选对话模型。其他类型请在高级设置中添加。</small>
      </section>
      <div v-if="testResult" role="status" :class="testOK ? 'success' : 'error'">{{ testResult }}</div>
      <button class="advanced" type="button" :disabled="busy || selected.length > 1" @click="openAdvanced">
        <t-icon name="setting" size="17px" /> 高级设置
        <span>{{ selected.length > 1 ? '仅适用于单个模型' : '模型类型、厂商、协议及参数' }}</span>
        <t-icon name="chevron-right" size="18px" />
      </button>
    </div>
    <template #footer-extra>
      <div v-if="problem" class="notice" role="alert">{{ problem }}</div>
      <small v-if="progress" role="status">{{ progress }}</small>
      <small v-else-if="base && !isLocal">使用云端模型时，提示词、图片和相关文档片段可能会发送给所选服务商。</small>
    </template>
    <template #footer-left>
      <t-button v-if="selected.length === 1" variant="outline" :loading="checking" :disabled="!canSubmit"
        title="向所选模型发送一条测试消息，服务商可能计费" @click="test">测试连接</t-button>
    </template>
  </SettingDrawer>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { MessagePlugin } from 'tdesign-vue-next'
import SettingDrawer from '@/components/settings/SettingDrawer.vue'
import { post } from '@/utils/request'
import { createModel, listModels, type ModelConfig } from '@/api/model'
import { checkRemoteModel } from '@/api/initialization'

const props = defineProps<{ models: ModelConfig[] }>()
const emit = defineEmits<{
  close: []
  changed: []
  advanced: [draft: { baseUrl: string; apiKey: string; modelName: string }]
}>()

const address = ref('')
const key = ref('')
const typed = ref('')
const manual = ref(false)
const filter = ref('')
const ids = ref<string[]>([])
const chosen = ref<string[]>([])
const notice = ref('')
const problem = ref('')
const progress = ref('')
const saving = ref(false)
const checking = ref(false)
const fetching = ref(false)
const testResult = ref('')
const testOK = ref(false)
const busy = computed(() => saving.value || checking.value || fetching.value)
const saved = ref(new Set<string>())
let revision = 0
let pending: AbortController | undefined

// A bare host is shorthand for its OpenAI v1 root. Preserve explicit
// gateway prefixes and accept pasted /models and /chat/completions URLs.
function normalize(input = '') {
  const raw = input.trim()
  if (!raw || /[?#\\\s]/.test(raw) || (raw.includes('://') && !/^https?:\/\//i.test(raw))) return ''
  try {
    const withScheme = /^https?:\/\//i.test(raw) ? raw :
      (/^(localhost|127\.0\.0\.1)(:|\/|$)/i.test(raw) ? 'http://' : 'https://') + raw
    const u = new URL(withScheme)
    if (u.username || u.password || (u.protocol !== 'https:' && !['localhost', '127.0.0.1'].includes(u.hostname))) return ''
    const path = u.pathname.replace(/\/+$/, '')
    return u.origin + (path ? path.replace(/\/(chat\/completions|models)$/i, '') : '/v1')
  } catch { return '' }
}
const base = computed(() => normalize(address.value))
const isLocal = computed(() => !!base.value && ['localhost', '127.0.0.1'].includes(new URL(base.value).hostname))
function duplicates(rows: ModelConfig[]) {
  return new Set(rows.filter(m => m.type === 'KnowledgeQA' && m.source === 'remote' &&
    normalize(m.parameters.base_url) === base.value).map(m => m.name))
}
const existing = computed(() => new Set([...duplicates(props.models), ...saved.value]))
const manualIDs = computed(() => manual.value ?
  [...new Set(typed.value.split(/[,，\r\n]/).map(s => s.trim()).filter(Boolean))] : [])
const skipped = computed(() => manualIDs.value.filter(id => existing.value.has(id)).length)
const selected = computed(() => [...new Set([...chosen.value, ...manualIDs.value])].filter(id => !existing.value.has(id)))
const invalid = computed(() => selected.value.some(id => id.length > 100 || /[\x00-\x1F\x7F]/.test(id)))
const matches = computed(() => ids.value.filter(id => id.toLowerCase().includes(filter.value.trim().toLowerCase())))
const canSubmit = computed(() => !!base.value && selected.value.length > 0 && !invalid.value && !busy.value)
const confirmText = computed(() => selected.value.length > 1 ? '添加 ' + selected.value.length + ' 个模型' : '添加模型')

function invalidate() {
  revision++
  pending?.abort()
  pending = undefined
  fetching.value = checking.value = false
  testResult.value = problem.value = notice.value = ''
  ids.value = chosen.value = []
  filter.value = ''
}
watch([address, key], (_, old) => {
  const previous = normalize(old[0])
  if (previous !== base.value) {
    saved.value = new Set()
    if (previous && key.value && (!base.value || new URL(previous).origin !== new URL(base.value).origin)) {
      key.value = ''
    }
  }
  invalidate()
}, { flush: 'sync' })
watch(selected, () => { testResult.value = '' })
onBeforeUnmount(invalidate)
function close() {
  if (!saving.value) emit('close')
}
function openAdvanced() {
  if (busy.value || selected.value.length > 1) return
  emit('advanced', { baseUrl: base.value || address.value.trim(), apiKey: key.value.trim(), modelName: selected.value[0] || '' })
}

async function discover() {
  if (!base.value || busy.value) return
  const ticket = ++revision
  pending = new AbortController()
  fetching.value = true
  notice.value = problem.value = testResult.value = ''
  try {
    const res = await post('/api/v1/models/discover', { base_url: base.value, api_key: key.value.trim() },
      { headers: { 'X-WeKnora-Portable': '1' }, signal: pending.signal, timeout: 20000 })
    if (ticket !== revision) return
    if (!res.success || !Array.isArray(res.data)) {
      ids.value = chosen.value = []
      notice.value = res.message || '无法获取模型列表。'
      manual.value = true
      return
    }
    ids.value = res.data
    filter.value = ''
    chosen.value = chosen.value.filter(id => ids.value.includes(id) && !existing.value.has(id))
    if (ids.value.length === 1 && !existing.value.has(ids.value[0]) && !manualIDs.value.length) {
      chosen.value = [ids.value[0]]
    }
  } catch {
    if (ticket === revision) {
      ids.value = chosen.value = []
      notice.value = '获取模型超时或服务不可用，可手动填写模型 ID。'
      manual.value = true
    }
  } finally {
    if (ticket === revision) fetching.value = false
  }
}

async function test() {
  if (!canSubmit.value || selected.value.length !== 1) return
  const ticket = ++revision
  const modelName = selected.value[0]
  checking.value = true
  testResult.value = ''
  try {
    const result = await checkRemoteModel({ modelName, baseUrl: base.value, apiKey: key.value.trim(), provider: 'generic' })
    if (ticket !== revision || modelName !== selected.value[0] || selected.value.length !== 1) return
    testOK.value = result.available
    testResult.value = result.available ? '连接成功' : '连接失败，请核对模型 ID、地址和密钥。'
  } catch {
    if (ticket === revision) {
      testOK.value = false
      testResult.value = '测试失败，请检查服务和网络。'
    }
  } finally {
    if (ticket === revision) checking.value = false
  }
}

async function save() {
  if (!canSubmit.value) return
  const names = selected.value
  const base_url = base.value
  const api_key = key.value.trim()
  saving.value = true
  problem.value = testResult.value = ''
  let count = 0
  const failed: string[] = []
  try {
    // Re-check just before writing, including after a timeout or a second tab's save.
    const known = duplicates(await listModels())
    for (const [index, name] of names.entries()) {
      progress.value = '正在添加 ' + (index + 1) + ' / ' + names.length
      if (known.has(name)) {
        saved.value.add(name)
        continue
      }
      try {
        await createModel({ name, type: 'KnowledgeQA', source: 'remote', parameters: {
          base_url, provider: 'generic', ...(api_key ? { api_key } : {}),
        } })
        count++
        saved.value.add(name)
      } catch {
        failed.push(name)
      }
    }
    emit('changed')
    if (!failed.length) {
      if (count) MessagePlugin.success('已添加 ' + count + ' 个对话模型')
      else MessagePlugin.info('已添加过这些模型，无需重复保存。')
      emit('close')
      return
    }
    // Keep failed rows selected, including manually entered IDs. Never retry
    // successful writes when only a subset failed.
    const retry = new Set(failed)
    chosen.value = chosen.value.filter(id => retry.has(id))
    typed.value = manualIDs.value.filter(id => retry.has(id)).join('\n')
    filter.value = ''
    problem.value = '已添加 ' + count + ' 个，失败 ' + failed.length + ' 个。请检查地址和模型 ID 后重试。'
  } catch {
    problem.value = '无法核对已添加的模型，请稍后重试。'
  } finally {
    saving.value = false
    progress.value = ''
  }
}
</script>

<style scoped lang="less">
.quick-chat {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 18px;
  padding: 6px 2px 12px;
  font-size: var(--app-text-md);
  color: var(--td-text-color-primary);
}
.field, .choices { display: grid; gap: 8px; grid-template-columns: minmax(0, 1fr); }
.field label, .summary strong { font-weight: 550; }
.field label span, .advanced span, .summary span, small {
  font-size: var(--app-text-sm);
  color: var(--td-text-color-secondary);
  font-weight: 400;
  overflow-wrap: anywhere;
}
.field label span { margin-left: 5px; }
.entry {
  color: inherit;
  font: inherit;
  background: var(--td-bg-color-container);
  border: 1px solid var(--td-border-level-2-color);
  border-radius: var(--td-radius-default);
  padding: 0 10px;
  line-height: 30px;
  width: 100%;
  min-width: 0;
  box-sizing: border-box;
  &:focus { outline: 2px solid var(--td-brand-color-focus); border-color: var(--td-brand-color); }
  &::placeholder { color: var(--td-text-color-placeholder); }
}
textarea.entry { resize: vertical; line-height: 1.6; padding-block: 6px; }
.actions, .summary, .advanced { display: flex; align-items: center; gap: 10px; }
.summary button, .advanced {
  border: 0; background: transparent; font: inherit; padding: 0; cursor: pointer;
  &:disabled { opacity: .6; cursor: default; }
}
.summary button { margin-left: auto; color: var(--td-brand-color); font-size: var(--app-text-sm); }
.advanced {
  color: var(--td-text-color-primary); border-top: 1px solid var(--td-component-stroke);
  padding: 16px 0 4px; text-align: left; font-weight: 500;
  span { flex: 1; }
  &:not(:disabled):hover { color: var(--td-brand-color); }
}
.options {
  max-height: min(30vh, 320px); overflow: auto; overscroll-behavior: contain;
  border: 1px solid var(--td-component-stroke); border-radius: var(--app-radius-sm); padding: 4px;
  label {
    display: flex; gap: 10px; align-items: center; cursor: pointer; padding: 9px 8px;
    border-radius: var(--app-radius-sm);
    span { flex: 1; min-width: 0; overflow-wrap: anywhere; }
    &:hover { background: var(--td-bg-color-container-hover); }
    &.picked { background: var(--td-brand-color-light); color: var(--td-brand-color); }
    &.muted { cursor: default; color: var(--td-text-color-disabled); }
  }
  input { accent-color: var(--td-brand-color); width: 16px; height: 16px; margin: 0; }
  .empty { display: block; text-align: center; padding: 14px; }
}
.notice { color: var(--td-warning-color-8); background: var(--td-warning-color-1); padding: 10px 12px; border-radius: var(--app-radius-sm); }
.error { color: var(--td-error-color); }
.success { color: var(--td-success-color); }
</style>
