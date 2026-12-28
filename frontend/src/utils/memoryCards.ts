export interface MemoryMessage {
  id: number
  is_sender: boolean
  timestamp: number
  text: string
}

export interface MemoryCard {
  id: number
  kind: string
  content: string
  timestamp: number
  evidence: MemoryMessage[]
  saved: boolean
}

export interface MemoryPage {
  ok: boolean
  cards?: MemoryCard[]
  next_offset?: number | null
  error?: string
}

export interface MemoryContext {
  ok: boolean
  messages?: MemoryMessage[]
  error?: string
}

export interface MemoryExcerpt extends MemoryCard {
  savedFactIds: number[]
}

function exactExcerptKey(evidence: MemoryMessage[]) {
  if (!evidence.length || evidence.some(message => !message.timestamp)) return ''
  return JSON.stringify(evidence.map(message =>
    JSON.stringify([message.timestamp, message.is_sender, message.text.trim()])
  ).sort())
}

export function foldMemoryExcerpts(cards: MemoryCard[]): MemoryExcerpt[] {
  const excerpts: MemoryExcerpt[] = []
  const indexed = new Map<number, Set<number>>()
  const exact = new Map<string, number>()
  const evidenceByExcerpt: Set<number>[] = []
  const seenFactIds = new Set<number>()

  for (const card of cards) {
    if (seenFactIds.has(card.id)) continue
    seenFactIds.add(card.id)
    const messageIds = new Set(card.evidence.map(message => message.id).filter(id => id > 0))
    const signature = exactExcerptKey(card.evidence)
    const exactIndex = signature ? exact.get(signature) : undefined
    const candidates = new Map<number, number>()
    for (const id of messageIds) {
      for (const index of indexed.get(id) || []) {
        candidates.set(index, (candidates.get(index) || 0) + 1)
      }
    }

    const matches = [...candidates].filter(([index, overlap]) => {
      const existing = evidenceByExcerpt[index]
      const sameIds = overlap === messageIds.size && overlap === existing.size
      return sameIds || (overlap >= 2 && overlap * 3 >= Math.max(messageIds.size, existing.size) * 2)
    })
    // Compare with the original representative. Overlap through an intermediate excerpt
    // can otherwise chain distinct parts of a long conversation into a single entry.
    const duplicateIndex = exactIndex ?? (matches.length === 1 ? matches[0][0] : undefined)
    if (duplicateIndex !== undefined) {
      const excerpt = excerpts[duplicateIndex]
      if (card.saved) {
        excerpt.saved = true
        excerpt.savedFactIds.push(card.id)
      }
      continue
    }

    const index = excerpts.length
    excerpts.push({ ...card, savedFactIds: card.saved ? [card.id] : [] })
    evidenceByExcerpt.push(messageIds)
    if (signature) exact.set(signature, index)
    for (const id of messageIds) {
      let indices = indexed.get(id)
      if (!indices) indexed.set(id, indices = new Set())
      indices.add(index)
    }
  }
  return excerpts
}

export function pickMemoryQuote({ evidence, content }: Pick<MemoryCard, 'evidence' | 'content'>): MemoryMessage | undefined {
  const summary = content.toLowerCase().replace(/[^\p{L}\p{N}]/gu, '')
  let best: MemoryMessage | undefined
  let bestScore = -Infinity
  for (const message of evidence) {
    const words = Array.from(message.text.toLowerCase().replace(/[^\p{L}\p{N}]/gu, ''))
    if (!message.text.trim()) continue

    // Keep the original message intact. Reuse the stored summary only to rank its evidence.
    const pairs = new Set(words.slice(1).map((word, index) => words[index] + word))
    const overlap = [...pairs].filter(pair => summary.includes(pair)).length
    const score = Math.min(words.length, 36) + (words.length >= 6 ? 4 * overlap : 0)
    if (score > bestScore) {
      best = message
      bestScore = score
    }
  }
  return best
}

export function memoryMonth(timestamp: number): string {
  const date = new Date(timestamp > 1e12 ? timestamp : timestamp * 1000)
  if (!timestamp || !Number.isFinite(date.getTime())) return '日期未知'
  return date.toLocaleDateString('zh-CN', { year: 'numeric', month: 'long' })
}

const dateFormatter = new Intl.DateTimeFormat('zh-CN', { dateStyle: 'medium' })
const timeFormatter = new Intl.DateTimeFormat('zh-CN', { dateStyle: 'medium', timeStyle: 'short' })

export function formatMemoryDate(timestamp: number, withTime = false): string {
  const date = new Date(timestamp > 1e12 ? timestamp : timestamp * 1000)
  if (!timestamp || !Number.isFinite(date.getTime())) return '日期未知'
  return (withTime ? timeFormatter : dateFormatter).format(date)
}

const ts = (value: string) => Date.parse(value + '+08:00') / 1000
const turn = (id: number, sent: boolean, at: string, text: string): MemoryMessage => ({
  id, is_sender: sent, timestamp: ts(at), text,
})

export const demoMemoryCards: MemoryCard[] = [
  {
    id: 1, kind: 'shared_memory', saved: false, timestamp: ts('2026-05-21T21:10:00'),
    content: '海边那卷胶片\n五月初翻出了还没冲洗的胶片。两周后照片洗出来了，你们终于弄清楚是谁把手指拍进了画面。',
    evidence: [
      turn(801, false, '2026-05-06T20:00:00', '刚翻到咱们以前出去玩拍的那卷胶片，居然还没冲。'),
      turn(802, true, '2026-05-06T20:00:30', '是海边那卷吗？我只记得有张照片你把手指拍进去了。'),
      turn(803, false, '2026-05-06T20:01:00', '就是那卷。等冲出来我发你。'),
      turn(1001, false, '2026-05-21T21:10:00', '胶片冲出来了。海边那张是你把手指拍进去了，不是我。'),
      turn(1002, true, '2026-05-21T21:10:30', '行，这张留着。第一张反而忘了是谁拍的。'),
    ],
  },
  {
    id: 2, kind: 'event', saved: false, timestamp: ts('2026-04-11T12:00:00'),
    content: '在楼下等到十一点半\n那天你不太想一个人待着。对方在楼下等到你发来「睡得着了」，才起身离开。',
    evidence: [
      turn(601, true, '2026-04-11T12:00:00', '你昨天是不是在我家楼下坐到十二点？'),
      turn(602, false, '2026-04-11T12:00:30', '十一点半吧，看到你发「睡得着了」我就走了。'),
      turn(603, true, '2026-04-11T12:01:00', '其实没发生什么大事，就是那晚不太想一个人待着。谢谢你。'),
    ],
  },
  {
    id: 3, kind: 'preference', saved: false, timestamp: ts('2026-04-02T14:30:00'),
    content: '冰美式，不加糖\n下午三点以后更想喝茶，太晚喝咖啡会睡不着。',
    evidence: [
      turn(501, false, '2026-04-02T14:30:00', '我一般喝冰美式，不加糖。下午三点以后就喝茶，不然晚上睡不着。'),
      turn(502, true, '2026-04-02T14:30:30', '好，下次帮你带。'),
    ],
  },
  {
    id: 4, kind: 'event', saved: false, timestamp: ts('2026-03-19T18:40:00'),
    content: '在坡顶等你\n一起骑车那天，对方在坡顶停下来等你。到家时，你的衣服还在滴水。',
    evidence: [
      turn(401, true, '2026-03-19T18:40:00', '你今天在坡顶停下来等我，我还以为你早就骑下去了。'),
      turn(402, false, '2026-03-19T18:40:30', '说好了一起骑嘛。下次带件干衣服，你那件到家还在滴水。'),
    ],
  },
]

export const demoMemoryContext: Record<number, MemoryMessage[]> = {
  1: [
    turn(800, true, '2026-05-06T19:59:00', '我上次收拾柜子还翻到几张以前的车票。'),
    turn(804, true, '2026-05-06T20:01:30', '行，我还以为那卷放丢了。'),
    turn(1003, false, '2026-05-21T21:11:00', '我晚点发你原图，手机截图压得不清楚。'),
  ],
  2: [turn(604, false, '2026-04-11T12:01:30', '不用谢，下次想找个人说说话就给我发消息。')],
  3: [turn(503, false, '2026-04-02T14:31:00', '好呀，你过来的时候给我带就行。')],
  4: [turn(403, true, '2026-03-19T18:41:00', '好，今天到家我就去找备用的。')],
};
