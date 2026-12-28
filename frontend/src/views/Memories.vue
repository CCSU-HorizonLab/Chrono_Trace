<template>
  <section class="memories-page ct-page" aria-label="回忆">
    <header class="panel memories-header">
      <CtAvatar v-if="demo || contact" class="memories-avatar" :src="demo ? undefined : contact?.avatar" :name="contactName" :size="44" />
      <div class="memories-heading">
        <h1>{{ demo || contact ? contactName : '回忆' }}</h1>
        <FiltersBar
          v-if="!demo && contacts.length"
          :conversations="contacts"
          :selected-conversation-id="sharedContactId"
          :loading="loadingContacts"
          class="memories-tools"
          @update:conversation-id="sharedContactId = $event"
        />
        <span v-if="demo" class="memories-demo-note">虚构示例</span>
      </div>
      <button type="button" class="btn" @click="toggleDemo">
        {{ demo ? '返回我的回忆' : '查看示例' }}
      </button>
    </header>

    <div v-if="demo || contact" class="panel memories-controls">
      <div class="memories-filters" role="group" aria-label="回忆筛选">
        <button
          v-for="entry in recallFilters"
          :key="entry.key"
          type="button"
          class="btn"
          :class="{ active: activeFilter === entry.key }"
          :aria-pressed="activeFilter === entry.key"
          @click="activeFilter = entry.key"
        >
          {{ entry.label }}
        </button>
      </div>
      <div class="memories-navigation">
        <label v-if="monthGroups.length > 1" class="memories-month-picker">
          <CalendarDays :size="16" aria-hidden="true" />
          <select aria-label="跳到月份" @change="jumpToSelectedMonth">
            <option value="" disabled selected>跳到月份</option>
            <option v-for="(group, index) in monthGroups" :key="group.month" :value="index">{{ group.month }}</option>
          </select>
        </label>
        <button v-if="!demo" type="button" class="btn memories-refresh" :disabled="loadingCards" @click="resetCards">
          <RefreshCw :size="14" aria-hidden="true" /> 刷新
        </button>
      </div>
    </div>

    <div v-if="lastHiddenId !== null && !hiddenOnly" class="memories-undo" role="status">
      <span>这条回忆已隐藏</span>
      <button type="button" class="btn" :disabled="changingHidden" @click="changeHidden(lastHiddenId, false)">撤销</button>
    </div>
    <p v-if="actionError" class="memories-alert" role="alert">{{ actionError }}</p>
    <div v-if="!demo && (contactError || cardError)" class="panel memories-empty" role="alert">
      <p>{{ contactError || cardError }}</p>
      <button type="button" class="btn" @click="retry">重试</button>
    </div>
    <div v-else-if="!demo && (loadingContacts || (loadingCards && !cards.length))" class="panel memories-empty" role="status">
      正在读取回忆…
    </div>
    <div v-else-if="!visibleCards.length && (demo || nextOffset === null)" class="panel memories-empty">
      <BookOpen :size="27" aria-hidden="true" />
      <h2>{{ emptyTitle }}</h2>
      <p v-if="!demo && !contact">导入单聊记录后，就可以在这里选择联系人。</p>
      <p v-else-if="hiddenOnly">在这里可以恢复隐藏的回忆。</p>
      <p v-else-if="!demo && !savedOnly">可以在设置的联系人记忆里查看已有记忆和构建状态。</p>
      <p v-else-if="savedOnly">收藏一段对话后，它会显示在这里。</p>
      <button v-if="!demo && !contact" type="button" class="btn primary" @click="openSettingsTab('account')">
        去导入微信数据
      </button>
      <button v-else-if="savedOnly || hiddenOnly" type="button" class="btn" @click="activeFilter = 'featured'">
        浏览精选回忆
      </button>
    </div>
    <div v-else-if="!visibleCards.length" class="panel memories-empty">这一段历史暂时没有精选回忆，可以继续往前翻。</div>
    <div v-else class="panel memories-stream">
      <section v-for="(group, index) in monthGroups" :id="'recall-month-' + index" :key="group.month" class="memory-month">
        <h2 class="memory-month-title" tabindex="-1">{{ group.month }}</h2>
        <article
          v-for="card in group.excerpts"
          :key="card.id"
          class="memory-fragment"
          :aria-label="'对话片段 · ' + formatMemoryDate(card.timestamp)"
        >
          <div class="memory-fragment-head">
            <CtAvatar
              class="memory-preview-avatar"
              :src="card.quote?.is_sender ? displayUserAvatar : (demo ? undefined : contact?.avatar)"
              :name="card.quote?.is_sender ? '我' : contactName"
              :alt="card.quote?.is_sender ? '我的头像' : contactName + '的头像'"
              :size="34"
            />
            <button
              type="button"
              class="memory-preview"
              :aria-expanded="expandedExcerpts.has(card.id)"
              :aria-controls="'memory-excerpt-' + card.id"
              @click="toggleExcerpt(card.id)"
            >
              <span class="memory-preview-meta">
                <span>{{ formatMemoryDate(card.quote?.timestamp || card.timestamp) }}</span>
              </span>
              <span class="memory-preview-quote">{{ card.quote?.text || '查看对话片段' }}</span>
              <ChevronDown :size="17" class="memory-preview-arrow" aria-hidden="true" />
            </button>
            <div class="memory-preview-actions">
              <button
                v-if="!hiddenOnly"
                type="button"
                class="btn memory-save"
                :class="{ 'is-saved': card.saved }"
                :aria-pressed="card.saved"
                :aria-label="card.saved ? '取消收藏' : '收藏'"
                :title="card.saved ? '取消收藏' : '收藏'"
                :disabled="isSaving(card.id)"
                @click="toggleSaved(card)"
              >
                <Bookmark :size="17" :fill="card.saved ? 'currentColor' : 'none'" aria-hidden="true" />
              </button>
              <button
                type="button"
                class="btn memory-hide"
                :aria-label="hiddenOnly ? '恢复回忆' : '从回忆隐藏'"
                :title="hiddenOnly ? '恢复回忆' : '从回忆隐藏'"
                :disabled="changingHidden"
                @click="changeHidden(card.id, !hiddenOnly)"
              >
                <Undo2 v-if="hiddenOnly" :size="17" aria-hidden="true" />
                <EyeOff v-else :size="17" aria-hidden="true" />
              </button>
            </div>
          </div>
          <div :id="'memory-excerpt-' + card.id" v-show="expandedExcerpts.has(card.id)">
            <template v-if="expandedExcerpts.has(card.id)">
              <div
                :id="'memory-conversation-' + card.id"
                class="memory-fragment-dialogue"
                :aria-busy="Boolean(contexts[card.id]?.loading)"
              >
                <MemoryDialogue
                  :messages="messagesFor(card)"
                  :contact-name="contactName"
                  :contact-avatar="demo ? undefined : contact?.avatar"
                  :user-avatar="displayUserAvatar"
                />
              </div>
              <footer class="memory-fragment-actions">
                <button
                  type="button"
                  class="btn memory-context-button"
                  :aria-expanded="Boolean(contexts[card.id]?.expanded && contexts[card.id]?.messages)"
                  :aria-controls="'memory-conversation-' + card.id"
                  :disabled="contexts[card.id]?.loading"
                  @click="toggleContext(card)"
                >
                  <ChevronsUpDown :size="16" aria-hidden="true" /> {{ contextLabel(card.id) }}
                </button>
                <p v-if="contexts[card.id]?.error" class="memories-alert" role="alert">{{ contexts[card.id].error }}</p>
                <p v-else-if="contexts[card.id]?.expanded && contexts[card.id]?.messages?.length === card.evidence.length" class="memory-context-note" role="status">
                  附近没有更多对话。
                </p>
              </footer>
            </template>
          </div>
        </article>
      </section>
    </div>

    <button
      v-if="!demo && nextOffset !== null && !contactError && !cardError"
      type="button"
      class="btn memories-more"
      :disabled="loadingCards"
      @click="loadMore"
    >
      {{ loadingCards ? '正在读取…' : '加载更多' }}
    </button>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { Bookmark, BookOpen, CalendarDays, ChevronDown, ChevronsUpDown, EyeOff, RefreshCw, Undo2 } from 'lucide-vue-next'
import { api } from '@/api/bridge'
import FiltersBar from '@/components/analytics/FiltersBar.vue'
import CtAvatar from '@/components/base/CtAvatar.vue'
import MemoryDialogue from '@/components/memory/MemoryDialogue.vue'
import { sharedContactId } from '@/utils/contactScope'
import { openSettingsTab } from '@/utils/settingsBus'
import { safeGetItem, safeSetItem } from '@/utils/safeStorage'
import { demoMemoryCards, demoMemoryContext, foldMemoryExcerpts, formatMemoryDate, memoryMonth, pickMemoryQuote, type MemoryCard, type MemoryExcerpt, type MemoryMessage } from '@/utils/memoryCards'

type Contact = {
  id: number
  name: string
  username?: string
  avatar?: string
  message_count: number
  conversation_type?: 'private' | 'group'
}

const DEMO_SAVED_KEY = 'chrono_demo_memory_bookmarks'
const DEMO_HIDDEN_KEY = 'chrono_demo_memory_hidden'
type RecallFilter = 'featured' | 'saved' | 'hidden'

const recallFilters: { key: RecallFilter; label: string }[] = [
  { key: 'featured', label: '精选回忆' },
  { key: 'saved', label: '已收藏' },
  { key: 'hidden', label: '已隐藏' },
]

function readDemoIds(key: string): number[] {
  try {
    const saved = JSON.parse(safeGetItem(key) || '[]')
    return Array.isArray(saved) ? saved.filter(Number.isInteger) : []
  } catch {
    return []
  }
}

const contacts = ref<Contact[]>([])
const account = ref('')
const cards = ref<MemoryCard[]>([])
const demoSaved = ref(readDemoIds(DEMO_SAVED_KEY))
const demoHidden = ref(readDemoIds(DEMO_HIDDEN_KEY))
const demo = ref(false)
const activeFilter = ref<RecallFilter>('featured')
const savedOnly = computed(() => activeFilter.value === 'saved')
const hiddenOnly = computed(() => activeFilter.value === 'hidden')
const userAvatar = ref('')
const displayUserAvatar = computed(() => demo.value ? undefined : userAvatar.value)
const changingHidden = ref(false)
const lastHiddenId = ref<number | null>(null)
const loadingContacts = ref(true)
const loadingCards = ref(false)
const contactError = ref('')
const cardError = ref('')
const actionError = ref('')
const nextOffset = ref<number | null>(null)
const saving = reactive(new Set<string>())
const expandedExcerpts = reactive(new Set<number>())
const contexts = reactive<Record<number, { expanded: boolean; loading: boolean; messages: MemoryMessage[] | null; error: string }>>({})
let contactRequest = 0
let cardRequest = 0
let disposed = false

const contact = computed(() => contacts.value.find(item => item.id === sharedContactId.value))
const contactName = computed(() => demo.value ? '阿宁' : (contact.value?.name || contact.value?.username || '联系人'))
const visibleCards = computed(() => {
  const source = demo.value
    ? demoMemoryCards
      .filter(card => demoHidden.value.includes(card.id) === hiddenOnly.value)
      .map(card => ({ ...card, saved: demoSaved.value.includes(card.id) }))
    : cards.value
  const excerpts = foldMemoryExcerpts(source)
  return savedOnly.value ? excerpts.filter(card => card.saved) : excerpts
})

const monthGroups = computed(() => {
  const groups = new Map<string, (MemoryExcerpt & { quote?: MemoryMessage })[]>()
  for (const excerpt of visibleCards.value) {
    const month = memoryMonth(excerpt.timestamp)
    const entries = groups.get(month) || []
    entries.push({ ...excerpt, quote: pickMemoryQuote(excerpt) })
    groups.set(month, entries)
  }
  return [...groups].map(([month, excerpts]) => ({ month, excerpts }))
})

function jumpToSelectedMonth(event: Event) {
  const picker = event.currentTarget as HTMLSelectElement
  const index = picker.value
  if (index === '') return
  picker.value = ''
  const target = document.getElementById('recall-month-' + index)
  if (!target) return
  target.scrollIntoView({
    block: 'start',
    behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth',
  })
  target.querySelector<HTMLElement>('h2')?.focus({ preventScroll: true })
}

const emptyTitle = computed(() => {
  if (hiddenOnly.value) return '还没有隐藏的回忆'
  if (savedOnly.value) return '还没有收藏'
  return contact.value ? '这个联系人暂时没有精选回忆' : '还没有联系人'
})

async function loadContacts(currentAccount?: string) {
  const request = ++contactRequest
  loadingContacts.value = true
  contactError.value = ''
  try {
    let wxid = currentAccount
    if (wxid === undefined) {
      const result = await api.get_wechat_accounts()
      if (!result?.ok) throw new Error('读取微信账号失败，请重试。')
      wxid = result.active_account_wxid || ''
    }
    const result = await api.get_conversation_list(wxid)
    if (request !== contactRequest) return
    if (!result?.ok) throw new Error('读取联系人失败，请重试。')
    account.value = wxid || ''
    contacts.value = (result.conversations || []).filter((item: Contact) => item.conversation_type !== 'group')
    if (!contact.value) sharedContactId.value = contacts.value[0]?.id ?? null
  } catch (error) {
    if (request === contactRequest) {
      contacts.value = []
      contactError.value = error instanceof Error ? error.message : '读取联系人失败，请重试。'
    }
  } finally {
    if (request === contactRequest) loadingContacts.value = false
  }
}

async function fetchCards(offset: number) {
  const convId = contact.value?.id
  if (demo.value || !convId || loadingContacts.value) return
  const request = ++cardRequest
  loadingCards.value = true
  cardError.value = ''
  try {
    const result = await api.list_memory_cards(convId, account.value, savedOnly.value, offset, hiddenOnly.value)
    if (request !== cardRequest) return
    if (!result?.ok) throw new Error(result?.error || '读取回忆失败，请重试。')
    cards.value = offset > 0 ? [...cards.value, ...(result.cards || [])] : (result.cards || [])
    nextOffset.value = result.next_offset ?? null
  } catch (error) {
    if (request === cardRequest) {
      cardError.value = error instanceof Error ? error.message : '读取回忆失败，请重试。'
    }
  } finally {
    if (request === cardRequest) loadingCards.value = false
  }
}

function resetCards() {
  cardRequest++
  loadingCards.value = false
  cards.value = []
  cardError.value = ''
  actionError.value = ''
  nextOffset.value = null
  expandedExcerpts.clear()
  for (const key of Object.keys(contexts)) delete contexts[Number(key)]
  void fetchCards(0)
}

function loadMore() {
  if (!loadingCards.value && nextOffset.value !== null) void fetchCards(nextOffset.value)
}

function retry() {
  if (contactError.value) void loadContacts()
  else if (nextOffset.value !== null && cards.value.length) loadMore()
  else resetCards()
}

function toggleDemo() {
  demo.value = !demo.value
  activeFilter.value = 'featured'
}

function saveKey(convId: number | undefined, wxid: string, id: number) {
  return JSON.stringify([wxid, convId, id])
}

function isSaving(id: number) {
  return !demo.value && saving.has(saveKey(contact.value?.id, account.value, id))
}

async function toggleSaved(card: MemoryExcerpt) {
  const saved = !card.saved
  const ids = saved ? [card.id] : card.savedFactIds
  if (demo.value) {
    demoSaved.value = saved
      ? [...new Set([...demoSaved.value, card.id])]
      : demoSaved.value.filter(id => !ids.includes(id))
    safeSetItem(DEMO_SAVED_KEY, JSON.stringify(demoSaved.value))
    return
  }
  const convId = contact.value?.id
  const wxid = account.value
  if (!convId) return
  const key = saveKey(convId, wxid, card.id)
  if (saving.has(key)) return
  const stillHere = () => !disposed && !demo.value && contact.value?.id === convId && account.value === wxid
  saving.add(key)
  actionError.value = ''
  try {
    for (const id of ids) {
      const result = await api.set_memory_card_saved(convId, id, saved, wxid)
      if (!result?.ok) throw new Error(result?.error || '收藏保存失败，请重试。')
      if (stillHere()) {
        cards.value = cards.value.map(item => item.id === id ? { ...item, saved: Boolean(result.saved) } : item)
      }
    }
    if (stillHere() && savedOnly.value && !saved) resetCards()
  } catch (error) {
    if (stillHere()) actionError.value = error instanceof Error ? error.message : '收藏保存失败，请重试。'
  } finally {
    saving.delete(key)
  }
}

async function changeHidden(id: number, hidden: boolean) {
  if (changingHidden.value) return
  if (demo.value) {
    demoHidden.value = hidden ? [...new Set([...demoHidden.value, id])] : demoHidden.value.filter(item => item !== id)
    safeSetItem(DEMO_HIDDEN_KEY, JSON.stringify(demoHidden.value))
    if (hidden || lastHiddenId.value === id) lastHiddenId.value = hidden ? id : null
    return
  }

  const convId = contact.value?.id
  const wxid = account.value
  if (!convId) return
  const stillHere = () => !disposed && !demo.value && contact.value?.id === convId && account.value === wxid
  changingHidden.value = true
  actionError.value = ''
  try {
    const result = await api.set_memory_card_hidden(convId, id, hidden, wxid)
    if (!stillHere()) return
    if (!result?.ok) throw new Error(result?.error || '更新回忆失败，请重试。')
    if (hidden || lastHiddenId.value === id) lastHiddenId.value = hidden ? id : null
    resetCards()
  } catch (error) {
    if (stillHere()) actionError.value = error instanceof Error ? error.message : '更新回忆失败，请重试。'
  } finally {
    changingHidden.value = false
  }
}

function toggleExcerpt(id: number) {
  if (expandedExcerpts.delete(id)) {
    const context = contexts[id]
    if (context) context.expanded = false
  } else {
    expandedExcerpts.add(id)
  }
}

function messagesFor(card: MemoryCard): MemoryMessage[] {
  const context = contexts[card.id]
  return context?.expanded && context.messages ? context.messages : card.evidence
}

function contextLabel(id: number) {
  const context = contexts[id]
  if (context?.loading) return '读取中…'
  if (context?.error) return '重试展开前后对话'
  return context?.expanded ? '收起前后对话' : '展开前后对话'
}

async function toggleContext(card: MemoryCard) {
  const current = contexts[card.id]
  if (current?.loading) return
  if (current?.messages) {
    current.expanded = !current.expanded
    return
  }

  contexts[card.id] = { expanded: true, loading: true, messages: null, error: '' }
  const context = contexts[card.id]
  try {
    if (demo.value) {
      context.messages = [...card.evidence, ...(demoMemoryContext[card.id] || [])]
      return
    }
    const convId = contact.value?.id
    if (!convId) return
    const result = await api.get_memory_card_context(convId, card.id, account.value)
    if (disposed || contexts[card.id] !== context) return
    if (!result?.ok || !result.messages?.length) throw new Error(result?.error || '读取前后对话失败。')
    context.messages = result.messages
  } catch (error) {
    if (!disposed && contexts[card.id] === context) {
      context.error = error instanceof Error ? error.message : '读取前后对话失败。'
    }
  } finally {
    if (!disposed && contexts[card.id] === context) context.loading = false
  }
}

function onAccountChange(event: Event) {
  const detail = (event as CustomEvent<{ wxid?: string }>).detail
  void loadContacts(detail?.wxid)
}

watch([sharedContactId, account, demo], () => { lastHiddenId.value = null })
watch([sharedContactId, account, activeFilter, demo, loadingContacts], resetCards)

watch(account, async (wxid, _previous, onCleanup) => {
  userAvatar.value = ''
  if (!wxid) return
  let current = true
  onCleanup(() => { current = false })
  try {
    const result = await api.get_current_user_profile(wxid)
    if (current && result?.ok) userAvatar.value = result.profile?.avatar || ''
  } catch {
    // CtAvatar supplies the same fallback as the other conversation views.
  }
})

onMounted(() => {
  window.addEventListener('chrono:wechat-account-changed', onAccountChange)
  void loadContacts()
})

onUnmounted(() => {
  disposed = true
  contactRequest++
  cardRequest++
  window.removeEventListener('chrono:wechat-account-changed', onAccountChange)
})
</script>

<style scoped>
.memories-page {
  max-width: 1080px;
  gap: var(--ct-space-lg);
  min-height: 0;
  overflow: auto;
}
.memories-page .panel { margin: 0; }
.memories-header {
  display: flex;
  align-items: center;
  gap: 14px;
  padding: 18px 20px;
  border: 1px solid var(--ct-border-color);
}
.memories-header > .btn, .memories-avatar { flex-shrink: 0; }
.memories-heading {
  display: grid;
  justify-items: start;
  gap: 6px;
  flex: 1;
  min-width: 0;
}
.memories-heading h1 {
  margin: 0;
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: var(--ct-text-xl);
  font-weight: var(--ct-font-bold);
  color: var(--ct-text-primary);
}
.memories-demo-note { color: var(--ct-text-secondary); font-size: var(--ct-text-sm); }
.memories-controls {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--ct-space-sm);
  flex-wrap: wrap;
  padding: var(--ct-space-sm) var(--ct-space-md);
}
.memories-filters, .memories-navigation {
  display: flex;
  align-items: center;
  gap: var(--ct-space-xs);
}
.memories-filters .btn, .memory-fragment-actions .btn { border-color: transparent; }
.memories-filters .btn.active, .memory-save.is-saved {
  color: var(--ct-color-primary);
  background: var(--ct-color-primary-tint);
  font-weight: var(--ct-font-semibold);
}
.memories-month-picker {
  display: inline-flex;
  align-items: center;
  gap: var(--ct-space-xs);
  color: var(--ct-text-secondary);
}
.memories-month-picker select {
  max-width: 100%;
  padding: 5px 7px;
  border: 1px solid var(--ct-border-color);
  border-radius: var(--ct-radius-md);
  font: inherit;
  font-size: var(--ct-text-sm);
  color: inherit;
  background: var(--ct-bg-card);
  cursor: pointer;
}
.memories-refresh, .memory-fragment-actions .btn {
  display: inline-flex;
  align-items: center;
  gap: var(--ct-space-xs);
  font-size: var(--ct-text-sm);
}
.memories-stream { padding: var(--ct-space-xl) clamp(12px, 3.2vw, 36px); }
.memory-month { min-width: 0; scroll-margin-top: var(--ct-space-lg); }
.memory-month + .memory-month { margin-top: var(--ct-space-xl); }
.memory-month-title {
  margin: 0;
  padding-bottom: var(--ct-space-sm);
  border-bottom: 1px solid var(--ct-border-color);
  color: var(--ct-text-primary);
  font-size: var(--ct-text-base);
  font-weight: var(--ct-font-bold);
}
.memory-fragment + .memory-fragment { border-top: 1px solid var(--ct-border-color); }
.memory-fragment-head {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: center;
  position: relative;
  border-radius: var(--ct-radius-md);
}
.memory-fragment-head:hover, .memory-fragment-head:focus-within {
  background: var(--ct-bg-hover);
}
.memory-preview {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: center;
  gap: var(--ct-space-xs) var(--ct-space-md);
  width: 100%;
  padding: var(--ct-space-md) var(--ct-space-xs) var(--ct-space-md) 52px;
  border: 0;
  border-radius: var(--ct-radius-md);
  background: transparent;
  text-align: left;
  color: var(--ct-text-primary);
  cursor: pointer;
}
.memory-preview-meta {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 2px var(--ct-space-sm);
  color: var(--ct-text-secondary);
  font-size: var(--ct-text-xs);
  overflow-wrap: anywhere;
}
.memory-preview-quote {
  grid-row: 2;
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
  overflow: hidden;
  overflow-wrap: anywhere;
  font-size: var(--ct-text-base);
  font-weight: var(--ct-font-medium);
  line-height: var(--ct-leading-normal);
}
.memory-preview[aria-expanded="true"] .memory-preview-quote {
  display: block;
  white-space: pre-wrap;
}
.memory-preview-arrow {
  grid-column: 2;
  grid-row: 1 / span 2;
  color: var(--ct-text-secondary);
}
.memory-preview[aria-expanded="true"] .memory-preview-arrow { transform: rotate(180deg); }
.memories-undo {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--ct-space-sm);
  color: var(--ct-text-secondary);
  font-size: var(--ct-text-sm);
}
.memory-preview-avatar {
  position: absolute;
  top: 50%;
  left: var(--ct-space-sm);
  transform: translateY(-50%);
  pointer-events: none;
}
.memory-preview-actions {
  display: flex;
  align-items: center;
  gap: var(--ct-space-xs);
  padding-right: var(--ct-space-xs);
}
.memory-preview-actions .btn {
  display: grid;
  place-items: center;
  width: 34px;
  height: 34px;
  padding: 0;
  border-color: transparent;
}
.memory-fragment-dialogue {
  max-width: 730px;
  margin: 0 auto;
  padding: var(--ct-space-lg) 0 var(--ct-space-sm);
}
.memory-fragment-actions {
  display: flex;
  align-items: flex-start;
  flex-wrap: wrap;
  gap: var(--ct-space-sm);
  max-width: 730px;
  margin: 0 auto;
  padding-bottom: var(--ct-space-sm);
}
.memory-context-note {
  margin: var(--ct-space-xs) 0 0;
  color: var(--ct-text-secondary);
  font-size: var(--ct-text-xs);
}
.memories-more { align-self: center; }
.memories-empty {
  display: grid;
  justify-items: center;
  gap: var(--ct-space-sm);
  padding: var(--ct-space-xl);
  text-align: center;
  color: var(--ct-text-secondary);
}
.memories-empty h2, .memories-empty p { margin: 0; }
.memories-empty h2 { color: var(--ct-text-primary); font-size: var(--ct-text-lg); }
.memories-alert { color: var(--ct-color-error-hover); margin: var(--ct-space-xs) 0; }
@media (max-width: 620px) {
  .memories-page { padding: var(--ct-space-md); }
  .memories-header { flex-wrap: wrap; padding: var(--ct-space-md); }
  .memories-heading { flex-basis: calc(100% - 58px); }
  .memories-tools :deep(.left), .memories-tools :deep(.conversation-select) { min-width: 0; }
  .memories-tools :deep(.conversation-select > label) { display: none; }
  .memories-tools :deep(.searchable-select), .memories-tools :deep(.select-input) { min-width: 0; }
  .memories-tools { max-width: 100%; }
}
</style>
