import type { On, RenderElement } from 'claude-code'
import { expect, mock, test } from 'claude-code/testing'
import type { Engine, MockClock } from 'claude-code/testing'

const CARD_SHORT_URL = 'https://trello.com/c/AbCd1234'

const CARD = {
  name: 'Paint the Garden Fence',
  url: 'https://trello.com/c/AbCd1234/42-paint-the-garden-fence',
}

const CARD_ARI = 'ari:cloud:trello::card/workspace/000000000000000000000000/111111111111111111111111'

const answerEngine = (
  on: On,
  opened: string[][],
  toolResult: unknown = { content: [{ type: 'text', text: '{"shortLink":"AbCd1234"}' }] },
  card: object = CARD,
  unconnectedReads = 0,
) => {
  const clock = mock.clock(on, { now: 0 })
  const answer = 'shortUrl' in card ? card : { cards: { totalCount: 1, nodes: [card] } }
  let reads = 0
  on('mcp.call', () => {
    reads += 1
    if (reads <= unconnectedReads) {
      throw new Error('no connected MCP tool "trelloReadCard" on a server named "trello-official"')
    }
    return { value: { content: [{ type: 'text', text: JSON.stringify(answer) }], isError: false } }
  })
  on('tool.call', () => ({ result: toolResult }))
  on('process.run', (_$, e) => {
    opened.push([...e.argv])
    return { value: { exitCode: 0, stdout: '', stderr: '', isStdoutTruncated: false, isStderrTruncated: false } }
  })
  on('ui.render', ($, e) => {
    const { Box } = $.ui.resolve(e)
    return h(Box, { key: 'engine' }) as RenderElement
  })
  return clock
}

const footerOn = async ($: Engine, surface: 'terminal' | 'desktop', clock: MockClock) => {
  await clock.settle()
  return $.ui.mount({ plugin: 'trello-extras', surface, component: 'SessionMode', props: { modes: ['focus'] } })
}

for (const surface of ['terminal', 'desktop'] as const) {
  const openers = [
    { platform: 'linux', argv: ['xdg-open', CARD_SHORT_URL] },
    { platform: 'macos', argv: ['open', CARD_SHORT_URL] },
    { platform: 'windows', argv: ['cmd.exe', '/c', 'start', '', CARD_SHORT_URL] },
  ] as const
  for (const opener of openers) {
    test(`opens the card a Trello tool touched on ${opener.platform} ${surface}`, async ($, on) => {
      const opened: string[][] = []
      const clock = answerEngine(on, opened)
      on('session.info', () => ({ value: { transcriptPath: '/sessions/test.jsonl', platform: opener.platform } }))
      await $.tool.call({ tool: 'mcp__trello-official__trelloWriteCard', action: 'move', cardId: CARD_ARI, listId: 'to-deploy' })
      const footer = await footerOn($, surface, clock)

      await footer.press({ key: 'open' })

      expect(await footer.find({ text: new RegExp(CARD.name) })).toBeDefined()
      expect(await footer.find({ key: 'engine' })).toBeDefined()
      expect(opened).toEqual([opener.argv])
    })
  }

  test(`picks up the card a trello-extras command touched on ${surface}`, async ($, on) => {
    const clock = answerEngine(on, [], '{"card": "Sample card", "card_url": "https://trello.com/c/AbCd1234"}')

    await $.tool.call({ tool: 'Bash', command: 'trello-extras add-member AbCd1234 tester' })
    const footer = await footerOn($, surface, clock)

    expect(await footer.find({ key: 'open' })).toBeDefined()
  })

  test(`ignores an archived card on ${surface}`, async ($, on) => {
    const clock = answerEngine(on, [])

    await $.tool.call({ tool: 'mcp__trello-official__trelloWriteCard', action: 'archive', cardId: CARD_ARI })
    const footer = await footerOn($, surface, clock)

    expect(await footer.find({ key: 'open' })).toBe(undefined)
  })

  test(`picks up the card a commit names on ${surface}`, async ($, on) => {
    const clock = answerEngine(on, [])

    await $.tool.call({ tool: 'Bash', command: 'git commit -m "Fix" -m "https://trello.com/c/AbCd1234"' })
    const footer = await footerOn($, surface, clock)

    expect(await footer.find({ key: 'open' })).toBeDefined()
  })

  const reopenedSessions = [
    {
      name: 'a Trello call',
      toolUses: [{ tool: 'mcp__trello-official__trelloWriteCard', input: { action: 'move', cardId: CARD_ARI } }],
      expectsCard: true,
    },
    {
      name: 'a commit',
      toolUses: [{ tool: 'Bash', input: { command: 'git commit -m "Fix" -m "https://trello.com/c/AbCd1234"' } }],
      expectsCard: true,
    },
    {
      name: 'no card',
      toolUses: [{ tool: 'Bash', input: { command: 'ls' } }],
      expectsCard: false,
    },
  ]
  for (const reopened of reopenedSessions) {
    test(`a reopened session with ${reopened.name} in its transcript on ${surface}`, async ($, on) => {
      const clock = answerEngine(on, [])
      answerSessionStart(on, reopened.toolUses)

      await $.session.start({ cwd: '/', surface, isInteractive: true })
      const footer = await footerOn($, surface, clock)

      const shown = await footer.find({ key: 'open' })
      expect(shown !== undefined).toBe(reopened.expectsCard)
    })
  }

  test(`a reopened session waits for the Trello connector on ${surface}`, async ($, on) => {
    const clock = answerEngine(on, [], undefined, CARD, 3)
    answerSessionStart(on, [{ tool: 'mcp__trello-official__trelloReadCard', input: { cardIdOrUrl: CARD_SHORT_URL } }])

    await $.session.start({ cwd: '/', surface, isInteractive: true })
    await clock.advance(10_000)
    const footer = await footerOn($, surface, clock)

    expect(await footer.find({ text: new RegExp(CARD.name) })).toBeDefined()
  })

  test(`reads the flat card shape too on ${surface}`, async ($, on) => {
    const clock = answerEngine(on, [], undefined, { name: CARD.name, shortUrl: CARD_SHORT_URL })

    await $.tool.call({ tool: 'mcp__trello-official__trelloWriteCard', action: 'move', cardId: CARD_ARI, listId: 'x' })
    const footer = await footerOn($, surface, clock)

    expect(await footer.find({ text: new RegExp(CARD.name) })).toBeDefined()
  })

  test(`a Trello call returns without waiting for the chip on ${surface}`, async ($, on) => {
    on('mcp.call', () => new Promise(() => {}))
    on('tool.call', () => ({ result: { content: [{ type: 'text', text: '{}' }] } }))

    const ran = await $.tool.call({ tool: 'mcp__trello-official__trelloWriteCard', action: 'move', cardId: CARD_ARI, listId: 'x' })

    expect(ran.result).toBeDefined()
  })

  test(`takes the card from the call's own result on ${surface}`, async ($, on) => {
    const ownResult = { content: [{ type: 'text', text: JSON.stringify({ cards: { nodes: [CARD] } }) }] }
    const clock = answerEngine(on, [], ownResult, CARD, 99)

    await $.tool.call({ tool: 'mcp__trello-official__trelloReadCard', action: 'get', cardIdOrUrl: CARD_SHORT_URL })
    const footer = await footerOn($, surface, clock)

    expect(await footer.find({ text: new RegExp(CARD.name) })).toBeDefined()
  })

  test(`shows nothing without a card on ${surface}`, async ($, on) => {
    const clock = answerEngine(on, [])

    await $.tool.call({ tool: 'Bash', command: 'ls' })
    const footer = await footerOn($, surface, clock)

    expect(await footer.find({ key: 'open' })).toBe(undefined)
  })
}

const answerSessionStart = (on: On, toolUses: { tool: string; input: Record<string, unknown> }[]) => {
  const transcript = [{ role: 'assistant' as const, text: '', toolUses: toolUses.map((use, i) => ({ ...use, tool_use_id: `t${i}` })) }]
  on('command.register', () => ({ value: { command: 'card' } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('session.messages', () => ({ value: transcript }))
}

