import { describe, expect, it } from 'vitest'
import { foldMemoryExcerpts, pickMemoryQuote, type MemoryCard } from '@/utils/memoryCards'

function card(id: number, ids: number[], saved = false): MemoryCard {
  return {
    id, kind: 'event', content: '一段回忆', timestamp: 1700000000, saved,
    evidence: ids.map(messageId => ({
      id: messageId, is_sender: false, timestamp: 1700000000 + messageId, text: '消息 ' + messageId,
    })),
  }
}

describe('foldMemoryExcerpts', () => {
  it('folds the same source window even when a later page has a different fact ID or order', () => {
    const excerpts = foldMemoryExcerpts([card(14, [1, 2, 3]), card(21, [3, 2, 1], true), card(14, [1, 2, 3])])
    expect(excerpts.map(({ id, saved, savedFactIds }) => ({ id, saved, savedFactIds }))).toEqual([
      { id: 14, saved: true, savedFactIds: [21] },
    ])
  })

  it('keeps track of every bookmarked duplicate', () => {
    const excerpts = foldMemoryExcerpts([card(1, [1, 2, 3], true), card(2, [2, 3, 4], true)])
    expect(excerpts).toHaveLength(1)
    expect(excerpts[0].savedFactIds).toEqual([1, 2])
  })

  it('does not chain distinct phases or fold when just one message overlaps', () => {
    const excerpts = foldMemoryExcerpts([
      card(1, [1, 2, 3]), card(2, [2, 3, 4]), card(3, [3, 4, 5]),
    ])
    expect(excerpts.map(item => item.id)).toEqual([1, 3])
  })

  it('treats a reimport with identical source turns and timestamps as a duplicate', () => {
    const original = card(1, [1, 2])
    const reimport = { ...original, id: 2, evidence: original.evidence.map(message => ({ ...message, id: message.id + 100 })) }
    expect(foldMemoryExcerpts([original, reimport])).toHaveLength(1)
    const anotherDay = {
      ...reimport, evidence: reimport.evidence.map(message => ({ ...message, timestamp: message.timestamp + 86400 })),
    }
    expect(foldMemoryExcerpts([original, anotherDay])).toHaveLength(2)
  })
})

describe('pickMemoryQuote', () => {
  it('uses a topical original message ahead of a brief acknowledgment or unrelated long text', () => {
    const memory = card(1, [1, 2, 3])
    memory.content = '那卷胶片冲出来了，海边照片里拍进了一只手。'
    memory.evidence[0].text = '好好好。'
    memory.evidence[1].text = '胶片冲出来了。海边那张是你把手指拍进去了，不是我。'
    memory.evidence[2].text = '我刚去超市，买了面包、鸡蛋、牛奶和蘑菇。收银还送了一张下周满五十减五的券。'

    expect(pickMemoryQuote(memory)).toBe(memory.evidence[1])
  })

  it('preserves a brief quote when that is the only available message', () => {
    const memory = card(1, [1])
    memory.evidence[0].text = '到了。'
    expect(pickMemoryQuote(memory)).toBe(memory.evidence[0])
    expect(pickMemoryQuote({ ...memory, evidence: [] })).toBeUndefined()
  })
})
