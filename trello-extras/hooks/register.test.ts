import type { On, RenderElement } from 'claude-code'
import { expect, mock, test } from 'claude-code/testing'
import type { Engine, MockClock } from 'claude-code/testing'

const CARD_SHORT_URL = 'https://trello.com/c/AbCd1234'

const CARD = {
  name: 'Paint the Garden Fence',
  url: 'https://trello.com/c/AbCd1234/42-paint-the-garden-fence',
}

const CARD_ARI = 'ari:cloud:trello::card/workspace/000000000000000000000000/111111111111111111111111'

type EngineAnswers = {
  opened?: string[][]
  toolResult?: unknown
  card?: object
  unconnectedReads?: number
  trelloServer?: string
  readsFrom?: string[]
}

const answerEngine = (on: On, answers: EngineAnswers = {}) => {
  const {
    opened = [],
    toolResult = { content: [{ type: 'text', text: '{"shortLink":"AbCd1234"}' }] },
    card = CARD,
    unconnectedReads = 0,
    trelloServer = 'trello-official',
    readsFrom = [],
  } = answers
  const clock = mock.clock(on, { now: 0 })
  const answer = 'shortUrl' in card ? card : { cards: { totalCount: 1, nodes: [card] } }
  let reads = 0
  on('mcp.call', (_$, e) => {
    readsFrom.push(e.server)
    reads += 1
    if (reads <= unconnectedReads) {
      throw new Error(`no connected MCP tool "trelloReadCard" on a server named "${e.server}"`)
    }
    return { value: { content: [{ type: 'text', text: JSON.stringify(answer) }], isError: false } }
  })
  on('tool.list', () => ({
    value: [
      { name: 'Bash', description: 'Runs a command', mcp: false },
      { name: `mcp__${trelloServer}__trelloReadCard`, description: 'Reads a card', mcp: true },
    ],
  }))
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
      const clock = answerEngine(on, { opened })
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
    const clock = answerEngine(on, { toolResult: '{"card": "Sample card", "card_url": "https://trello.com/c/AbCd1234"}' })

    await $.tool.call({ tool: 'Bash', command: 'trello-extras add-member AbCd1234 tester' })
    const footer = await footerOn($, surface, clock)

    expect(await footer.find({ key: 'open' })).toBeDefined()
  })

  test(`ignores an archived card on ${surface}`, async ($, on) => {
    const clock = answerEngine(on)

    await $.tool.call({ tool: 'mcp__trello-official__trelloWriteCard', action: 'archive', cardId: CARD_ARI })
    const footer = await footerOn($, surface, clock)

    expect(await footer.find({ key: 'open' })).toBe(undefined)
  })

  test(`picks up the card a commit names on ${surface}`, async ($, on) => {
    const clock = answerEngine(on)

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
      const clock = answerEngine(on)
      answerSessionStart(on, reopened.toolUses)

      await $.session.start({ cwd: '/', surface, isInteractive: true })
      const footer = await footerOn($, surface, clock)

      const shown = await footer.find({ key: 'open' })
      expect(shown !== undefined).toBe(reopened.expectsCard)
    })
  }

  test(`a reopened session waits for the Trello connector on ${surface}`, async ($, on) => {
    const clock = answerEngine(on, { unconnectedReads: 3 })
    answerSessionStart(on, [{ tool: 'mcp__trello-official__trelloReadCard', input: { cardIdOrUrl: CARD_SHORT_URL } }])

    await $.session.start({ cwd: '/', surface, isInteractive: true })
    await clock.advance(10_000)
    const footer = await footerOn($, surface, clock)

    expect(await footer.find({ text: new RegExp(CARD.name) })).toBeDefined()
  })

  test(`reads the flat card shape too on ${surface}`, async ($, on) => {
    const clock = answerEngine(on, { card: { name: CARD.name, shortUrl: CARD_SHORT_URL } })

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
    const clock = answerEngine(on, { toolResult: ownResult, unconnectedReads: 99 })

    await $.tool.call({ tool: 'mcp__trello-official__trelloReadCard', action: 'get', cardIdOrUrl: CARD_SHORT_URL })
    const footer = await footerOn($, surface, clock)

    expect(await footer.find({ text: new RegExp(CARD.name) })).toBeDefined()
  })

  const trelloServers = [
    { setup: 'the trello-official server', server: 'trello-official' },
    { setup: "the desktop app's claude.ai connector", server: '5d8f94a4-174b-41c5-8d79-e8b7a14ea226' },
    { setup: "the CLI's claude.ai connector", server: 'claude_ai_Trello' },
  ]
  for (const connector of trelloServers) {
    test(`reads the card back from ${connector.setup} that touched it on ${surface}`, async ($, on) => {
      const readsFrom: string[] = []
      const clock = answerEngine(on, { trelloServer: 'not-the-one-that-touched-it', readsFrom })

      await $.tool.call({ tool: `mcp__${connector.server}__trelloWriteCard`, action: 'move', cardId: CARD_ARI, listId: 'x' })
      const footer = await footerOn($, surface, clock)

      expect(await footer.find({ text: new RegExp(CARD.name) })).toBeDefined()
      expect(readsFrom).toEqual([connector.server])
    })

    test(`finds ${connector.setup} for a card a commit names on ${surface}`, async ($, on) => {
      const readsFrom: string[] = []
      const clock = answerEngine(on, { trelloServer: connector.server, readsFrom })

      await $.tool.call({ tool: 'Bash', command: 'git commit -m "Fix" -m "https://trello.com/c/AbCd1234"' })
      const footer = await footerOn($, surface, clock)

      expect(await footer.find({ text: new RegExp(CARD.name) })).toBeDefined()
      expect(readsFrom).toEqual([connector.server])
    })
  }

  test(`a reopened session reads its card from the Trello connector it has now on ${surface}`, async ($, on) => {
    const readsFrom: string[] = []
    const clock = answerEngine(on, { trelloServer: 'claude_ai_Trello', readsFrom })
    answerSessionStart(on, [{ tool: 'mcp__trello-official__trelloWriteCard', input: { action: 'move', cardId: CARD_ARI } }])

    await $.session.start({ cwd: '/', surface, isInteractive: true })
    const footer = await footerOn($, surface, clock)

    expect(await footer.find({ text: new RegExp(CARD.name) })).toBeDefined()
    expect(readsFrom).toEqual(['claude_ai_Trello'])
  })

  test(`ignores a tool that isn't Trello's on ${surface}`, async ($, on) => {
    const readsFrom: string[] = []
    const clock = answerEngine(on, { readsFrom })

    await $.tool.call({ tool: 'mcp__linear__update_issue', cardId: CARD_ARI })
    const footer = await footerOn($, surface, clock)

    expect(await footer.find({ key: 'open' })).toBe(undefined)
    expect(readsFrom).toEqual([])
  })

  test(`shows nothing without a card on ${surface}`, async ($, on) => {
    const clock = answerEngine(on)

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

