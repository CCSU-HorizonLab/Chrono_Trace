<template>
  <section v-for="group in groups" :key="group[0].id" class="memory-conversation">
    <div class="memory-conversation-time">{{ formatMemoryDate(group[0].timestamp, true) }}</div>
    <ol class="memory-turns">
      <li v-for="turn in group" :key="turn.id" class="memory-turn" :class="{ 'is-self': turn.is_sender }">
        <CtAvatar
          :src="turn.is_sender ? userAvatar : contactAvatar"
          :name="turn.is_sender ? '我' : contactName"
          :size="30"
          class="memory-turn-avatar"
        />
        <div class="memory-turn-content" :aria-label="turn.is_sender ? '我' : contactName">
          <p class="memory-turn-text">{{ turn.text }}</p>
        </div>
      </li>
    </ol>
  </section>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import CtAvatar from '@/components/base/CtAvatar.vue'
import { formatMemoryDate, type MemoryMessage } from '@/utils/memoryCards'

const props = defineProps<{
  messages: MemoryMessage[]
  contactName: string
  contactAvatar?: string
  userAvatar?: string
}>()

const groups = computed(() => {
  const ordered = [...props.messages].sort((a, b) => a.timestamp - b.timestamp || a.id - b.id)
  const result: MemoryMessage[][] = []
  for (const message of ordered) {
    const current = result[result.length - 1]
    const previous = current?.[current.length - 1]
    if (!previous || message.timestamp - previous.timestamp > 1200 ||
        formatMemoryDate(previous.timestamp) !== formatMemoryDate(message.timestamp)) {
      result.push([message])
    } else {
      current.push(message)
    }
  }
  return result
})
</script>

<style scoped>
.memory-conversation + .memory-conversation {
  margin-top: var(--ct-space-lg);
}
.memory-conversation-time {
  width: fit-content;
  max-width: 100%;
  margin: 0 auto 11px;
  padding: 3px 10px;
  border-radius: var(--ct-radius-full);
  background: var(--ct-bg-sunken);
  color: var(--ct-text-secondary);
  font-size: var(--ct-text-xs);
}
.memory-turns {
  display: grid;
  gap: 8px;
  margin: 0;
  padding: 0;
  list-style: none;
}
.memory-turn {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  min-width: 0;
}
.memory-turn.is-self { flex-direction: row-reverse; }
.memory-turn-avatar { flex: none; }
.memory-turn-content {
  display: grid;
  justify-items: start;
  min-width: 0;
  max-width: min(620px, 85%);
}
.is-self .memory-turn-content { justify-items: end; }
.memory-turn-text {
  min-width: 0;
  max-width: 100%;
  box-sizing: border-box;
  margin: 0;
  padding: 7px 11px;
  border-radius: 4px 12px 12px;
  color: var(--ct-text-primary);
  background: var(--ct-bg-sunken);
  font-size: var(--ct-text-base);
  line-height: 1.65;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.is-self .memory-turn-text {
  background: var(--ct-color-primary-tint);
  border-radius: 12px 4px 12px 12px;
}
</style>
