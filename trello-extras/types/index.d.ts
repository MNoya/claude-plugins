export type Card = { name: string; url: string }

declare module 'claude-code' {
  interface PluginState {
    'trello-extras': { card: Card | null }
  }
}
