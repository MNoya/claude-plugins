import { atom, read, update } from 'claude-code'
import type { EngineInterface, Register, SessionMessage } from 'claude-code'

import type { Card } from '../types'

const card = atom({ plugin: 'trello-extras', key: 'card' } as const, null)
export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    await $.command.register({
      name: 'card',
      description: 'Set the Trello card shown under the prompt: /card <card URL>, or /card clear',
    })

    const started = await next(e)
    await restoreCardFromTranscript($)
    return started
  })

  on('command.run', { command: 'card' }, async ($, e) => {
    const arg = e.args.trim()
    if (arg === 'clear') {
      await update($, card, () => null)
      return { text: 'Trello card cleared.' }
    }

    const shortLink = shortLinkIn(arg) ?? (/^[A-Za-z0-9]{8}$/.test(arg) ? arg : undefined)
    if (shortLink === undefined) {
      return { text: 'Usage: /card <Trello card URL>, or /card clear' }
    }

    const found = await fetchCard($, { card: shortLink })
    if (found === null) {
      return { text: `Couldn't load Trello card ${shortLink}.` }
    }

    await update($, card, () => found)
    return { text: `Trello card: ${found.name}` }
  })

  on('tool.call', async ($, e, next) => {
    const ran = await next(e)
    if (ran.deny !== undefined || ran.isError === true) {
      return ran
    }

    const touched = cardTouchedBy(e.tool, e as unknown as Record<string, unknown>, ran.result)
    if (touched !== undefined) {
      $.clock.after(0, () => void showTouchedCard($, touched, ran.result))
    }

    return ran
  }).catch(($, e, next) => next(e))

  on('ui.render', { component: 'SessionMode' }, async ($, e, next) => {
    const current = await read($, card)
    if (current === null) {
      return next(e)
    }

    const { Box, Button } = $.ui.resolve(e)

    return (
      <Box alignItems="center" columnGap="xs">
        {await next(e)}
        <Box flexShrink={0} minWidth={current.name.length + 2}>
          <Button key="open" label={current.name} plain onPress={() => openInBrowser($, current)}>
            {current.name}
          </Button>
        </Box>
      </Box>
    )
  })
}

const openInBrowser = async ($: EngineInterface, current: Card) => {
  if (!current.url.startsWith('https://trello.com/')) {
    return
  }

  const { platform } = await $.session.info()
  const opened = await $.process.run(openCommand(platform, current.url))
  if (opened.exitCode !== 0) {
    $.ui.toast(`Couldn't open ${current.url}`)
  }
}

const openCommand = (platform: string | undefined, url: string): string[] => {
  if (platform === 'macos') {
    return ['open', url]
  }
  if (platform === 'windows' || platform === 'wsl') {
    return ['cmd.exe', '/c', 'start', '', url]
  }
  return ['xdg-open', url]
}

const showTouchedCard = async ($: EngineInterface, touched: Touch, result: unknown) => {
  const found = cardInResult(result) ?? (await fetchCard($, touched))
  if (found !== null) {
    await update($, card, () => found)
  }
}

const cardInResult = (result: unknown): Card | null => {
  try {
    return cardFrom(JSON.parse(textOf(result)) as FetchedAnswer)
  } catch {
    return null
  }
}

const restoreCardFromTranscript = async ($: EngineInterface) => {
  if ((await read($, card)) !== null) {
    return
  }

  const messages = await $.session.messages()
  if (!Array.isArray(messages)) {
    return
  }

  const lastTouched = lastCardTouchedIn(messages)
  if (lastTouched !== undefined) {
    await restoreCard($, { card: lastTouched.card }, 0)
  }
}

const RESTORE_RETRY_DELAYS = [1_000, 2_000, 4_000, 8_000, 15_000]

const restoreCard = async ($: EngineInterface, touched: Touch, attempt: number) => {
  if ((await read($, card)) !== null) {
    return
  }

  const found = await fetchCard($, touched)
  if (found !== null) {
    await update($, card, () => found)
    return
  }

  const delay = RESTORE_RETRY_DELAYS[attempt]
  if (delay !== undefined) {
    $.clock.after(delay, () => void restoreCard($, touched, attempt + 1))
  }
}

const lastCardTouchedIn = (messages: SessionMessage[]): Touch | undefined => {
  for (const message of [...messages].reverse()) {
    for (const use of [...message.toolUses].reverse()) {
      if (use.isError === true) {
        continue
      }

      const touched = cardTouchedBy(use.tool, use.input, use.result ?? use.text)
      if (touched !== undefined) {
        return touched
      }
    }
  }
  return undefined
}

type Touch = { card: string; server?: string }

const cardTouchedBy = (tool: string, input: Record<string, unknown>, result: unknown): Touch | undefined => {
  if (tool === 'Bash') {
    const named = cardNamedByCommand(String(input.command ?? ''), result)
    return named === undefined ? undefined : { card: named }
  }

  const trelloTool = trelloToolNamed(tool)
  if (trelloTool === undefined || input.action === 'archive') {
    return undefined
  }

  if (trelloTool.name === 'trelloWriteCard' && input.action === 'create') {
    const created = shortLinkIn(textOf(result))
    return created === undefined ? undefined : { card: created, server: trelloTool.server }
  }

  const cardId = input.cardId ?? input.cardIdOrUrl
  return typeof cardId === 'string' && cardId !== '' ? { card: cardId, server: trelloTool.server } : undefined
}

const cardNamedByCommand = (command: string, result: unknown): string | undefined => {
  if (/^\s*trello-extras\s/.test(command)) {
    return shortLinkIn(textOf(result))
  }
  return /\bgit\b.*\bcommit\b/s.test(command) ? shortLinkIn(command) : undefined
}

const trelloToolNamed = (tool: string): { server: string; name: string } | undefined => {
  const { server, name } = /^mcp__(?<server>.+)__(?<name>trello[A-Z]\w*)$/.exec(tool)?.groups ?? {}
  return server === undefined || name === undefined ? undefined : { server, name }
}

const trelloServerOf = async ($: EngineInterface): Promise<string> => {
  for (const tool of await $.tool.list()) {
    const trelloTool = trelloToolNamed(tool.name)
    if (trelloTool?.name === 'trelloReadCard') {
      return trelloTool.server
    }
  }
  return 'trello-official'
}

const fetchCard = async ($: EngineInterface, touched: Touch): Promise<Card | null> => {
  const cardIdOrUrl = /^[A-Za-z0-9]{8}$/.test(touched.card) ? `https://trello.com/c/${touched.card}` : touched.card
  try {
    const server = touched.server ?? (await trelloServerOf($))
    const answer = await $.mcp.call(server, 'trelloReadCard', { action: 'get', cardIdOrUrl })
    if (answer.isError) {
      $.ui.log(`trello-extras: trelloReadCard refused ${cardIdOrUrl}: ${textOf(answer).slice(0, 300)}`, { to: 'debug' })
      return null
    }

    const text = textOf(answer)
    const found = cardFrom(JSON.parse(text) as FetchedAnswer)
    if (found === null) {
      $.ui.log(`trello-extras: trelloReadCard gave no card for ${cardIdOrUrl}: ${text.slice(0, 300)}`, { to: 'debug' })
    }
    return found
  } catch (error) {
    $.ui.log(`trello-extras: couldn't read ${cardIdOrUrl}: ${String(error)}`, { to: 'debug' })
    return null
  }
}

type FetchedCard = {
  name?: unknown
  shortUrl?: unknown
  url?: unknown
}

type FetchedAnswer = FetchedCard & { cards?: { nodes?: FetchedCard[] } }

const cardFrom = (answer: FetchedAnswer): Card | null => {
  const fetched = answer.cards?.nodes?.[0] ?? answer
  const shortLink = shortLinkIn(String(fetched.shortUrl ?? fetched.url ?? ''))
  if (typeof fetched.name !== 'string' || shortLink === undefined) {
    return null
  }

  return { name: fetched.name, url: `https://trello.com/c/${shortLink}` }
}

const shortLinkIn = (text: string): string | undefined => /trello\.com\/c\/([A-Za-z0-9]+)/.exec(text)?.[1]

const textOf = (result: unknown): string => {
  if (typeof result === 'string') {
    return result
  }

  const blocks = Array.isArray(result) ? result : (result as { content?: unknown } | null)?.content
  if (!Array.isArray(blocks)) {
    return JSON.stringify(result ?? '')
  }

  let text = ''
  for (const block of blocks) {
    if (typeof (block as { text?: unknown }).text === 'string') {
      text += (block as { text: string }).text
    }
  }
  return text
}
